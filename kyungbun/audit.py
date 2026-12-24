"""저장된 모든 스냅샷·초안·발송본에 발송 전 불변 조건 검사(invariants)를 돌려 오류 종류(error_catalog)별로 셈 (안정화 4단계).

  python -m kyungbun audit [--since 2026-12-07] [--json 파일]

읽기만, AI·외부 요청 없음(네트워크를 막고 실행). 세 가지를 센다.
- 스냅샷: 저장된 값 자체의 오류 (기준 날짜·수급 합계·오래된 시세)
- 초안·발송본: 그때 글에 있던 오류 = '수정 전'
- 새 코드: 같은 스냅샷을 지금 코드로 다시 만든 글(숫자 줄, AI 문장 없음)에 남은 오류 = '수정 후'
자동 배포는 새 코드 열을 항목(날짜·종류)별로 저장해 두고, 다음 커밋이 같은 항목에서 더 나빠지면 배포를 멈춘다 (worse).
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from . import basis, invariants, ledger, releases, streaks
from .config import ALL_KINDS, DATA_DIR, KIND_LABEL, market_of

START = streaks.FIRST_RECORD
CLASSES = {"A": "기준일·기준가", "B": "앞선 값 재사용", "C": "연속·누적·수급", "D": "발표 결과", "E": "일정·날짜", "F": "반복", "G": "말투",
           "H": "내부 문구", "I": "형식", "J": "출처·내용", "K": "운영(시세 시각)", "L": "빠진 내용"}
BUDGET = 140                 # 초 (배포 뒤 점검은 항목당 3분 제한)
SNAP_NAME = re.compile(r"^(\d{4}-\d\d-\d\d)_(\d{4})_(\w+)\.json$")
CASES = 3


def _read(p) -> dict | None:
    try:
        got = json.loads(Path(p).read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else None
    except (OSError, ValueError, TypeError):
        return None


class Data:
    """서버 data 폴더를 한 번만 읽어 둠."""

    def __init__(self, data_dir: Path, since: date):
        self.dir, self.since = data_dir, since
        self.snaps: dict[str, tuple[date, str, str, dict]] = {}
        for p in sorted((data_dir / "snapshots").glob("*.json")):
            m = SNAP_NAME.match(p.name)
            if m and m[3] in ALL_KINDS and (s := _read(p)):
                s.setdefault("kind", m[3])
                self.snaps[p.name] = (date.fromisoformat(m[1]), m[2], m[3], s)
        self.drafts = sorted((d for d in (_read(data_dir / "drafts.json") or {}).values()
                              if d.get("kind") in ALL_KINDS and not d.get("test") and str(d.get("created_at", ""))[:10] >= since.isoformat()),
                             key=lambda d: d.get("created_at", ""))
        self._closes: dict[tuple[str, date], float] = {}
        rows = [(day, hm, r) for day, hm, _, s in self.snaps.values() for k in ("global_markets", "us_indexes", "us_sectors")
                for r in s.get(k) or [] if isinstance(r, dict) and r.get("price")]
        for same_day in (False, True):            # 다음 날 한국 아침 값 먼저, 없으면 그날 파일 (collect._prev_close_from_snapshots 와 같은 순서)
            for day, _, r in rows:
                us = us_day(r)
                if us and day == us + timedelta(days=0 if same_day else 1):
                    self._closes.setdefault((r.get("symbol"), us), float(r["price"]))

    def close(self, symbol, day) -> float | None:
        return self._closes.get((symbol, day))

    def snap_of(self, d: dict) -> dict | None:
        got = self.snaps.get(Path(d.get("snapshot_path") or "").name)
        return got[3] if got else _read(d.get("snapshot_path"))

    def morning(self, snap: dict) -> dict | None:
        """같은 날 아침 스냅샷 (장중·마감이 옮긴 아침 값 대조용)."""
        if snap.get("kind") not in ("early", "midday", "closing"):
            return None
        return next((s for day, _, k, s in reversed(self.snaps.values()) if k == "morning" and day.isoformat() == str(snap.get("as_of"))[:10]), None)

    def scheduled(self, snap: dict) -> list[tuple[datetime, str]]:
        """앞 브리핑 일정에 있었고 이 브리핑 전에 발표된 핵심 지표 (발송 전 검사와 같은 releases.scheduled)."""
        return releases.scheduled([s for _, _, _, s in self.snaps.values()], snap)


us_day = invariants.us_day


def _prev_records(data: Data, snap: dict, holidays) -> dict:
    """전날 마감 수급 기록: 상태 파일에 있으면 그것, 없으면(12/24 이전) 스냅샷들로 다시 셈."""
    from . import closingctx, state
    if snap.get("flow_records_prev"):
        return snap["flow_records_prev"]
    now = basis.as_of_dt(snap)
    if not now or not (snap.get("investor_flows") or snap.get("investor_flows_intraday")):
        return {}
    prev = basis.previous_trading_day(now.date(), holidays)
    got = state.load(prev, data.dir / "state").get("flow_records")
    if got:
        return got
    load = closingctx._load(None, data.dir / "snapshots")
    flows = load(prev)
    return streaks.closing_record(prev, flows, load, holidays) if flows else {}


def _no_network():
    """audit 은 저장된 데이터만 본다: 실수로라도 외부 요청이 나가면 바로 실패하게."""
    import requests

    def blocked(*a, **k):
        raise requests.ConnectionError("audit: 외부 요청 막음")
    requests.sessions.Session.request = blocked


def run(settings, since: date = START, data_dir: Path | None = None, budget: float = BUDGET, clock=time.monotonic) -> dict:
    """{"snapshots"|"drafts"|"replay": {"날짜 종류": {종류: 건수}}, "cases": {열: {종류: [사례]}}, "counts": …, "skipped": …}"""
    from . import regen, remarks, writer
    from .mood import pick_mood
    t0, data = clock(), Data(data_dir or DATA_DIR, since)
    holidays = getattr(settings, "extra_holidays", ()) or ()
    out = {"snapshots": {}, "drafts": {}, "replay": {}, "cases": {k: defaultdict(list) for k in ("snapshots", "drafts", "replay")},
           "counts": Counter(), "skipped": [], "errors": [], "sent": {"blocked": 0, "suspect": [], "phrase": 0}}
    prev_cache: dict = {}

    def prev_of(snap):
        key = str(snap.get("as_of"))[:10] + ("L" if snap.get("investor_flows_intraday") else "C")
        if key not in prev_cache:
            prev_cache[key] = _prev_records(data, snap, holidays)
        return prev_cache[key]

    def add(col, item, found, seen):
        box = out[col].setdefault(item, {})
        for f in found:
            if (f.cls, f.why) in seen:
                continue
            seen.add((f.cls, f.why))
            box[f.cls] = box.get(f.cls, 0) + 1
            out["cases"][col][f.cls].append(f"{item}: {'❌' if f.level == invariants.FAIL else '⚠️'} {f.why}")

    # 1) 스냅샷 값
    seen_by = defaultdict(set)
    for name, (day, hm, kind, snap) in data.snaps.items():
        if day < since:
            continue
        out["counts"]["snapshots"] += 1
        item = f"{day.isoformat()} {kind}"
        add("snapshots", item, invariants.snapshot_findings(snap, data.close), seen_by["s", item])
    # 2) 초안·발송본 (장부는 그날 앞서 발송한 것으로 다시 만듦)
    sent: dict[str, list] = defaultdict(list)
    for d in data.drafts:
        snap, day = data.snap_of(d), str(d["created_at"])[:10]
        item = f"{day} {d['kind']}"
        out["counts"]["published" if d.get("status") == "published" else "drafts"] += 1
        if not snap:
            out["skipped"].append(f"{item}: 스냅샷 없음 (글만 검사)")
        snap = snap or {"kind": d["kind"], "as_of": str(d["created_at"])[:16].replace("T", " ")}
        before = [x for x in sent[day] if market_of(x["kind"]) == market_of(d["kind"]) and x["kind"] != d["kind"]]
        try:
            for text in dict.fromkeys(t for t in (d.get("original"), d.get("text")) if t):
                found = invariants.check(text, snap, data.close, prev_of(snap), data.scheduled(snap), before, holidays, data.morning(snap))
                add("drafts", item, found, seen_by["d", item])
        except Exception as e:  # noqa: BLE001 - 한 건이 깨져도 나머지는 계속
            out["errors"].append(f"{item} 초안: {type(e).__name__}: {e}")
        if d.get("status") == "published":
            _judge_sent(out["sent"], item, d["text"], snap, (data, prev_of(snap), before, holidays))
            sent[day].append({"kind": d["kind"], "label": KIND_LABEL[d["kind"]], "entries": ledger.entries(d["text"])})
    # 3) 같은 스냅샷을 새 코드로 (숫자 줄). 한마디 기록 파일은 건드리지 않음
    items = sorted({(day, kind) for day, _, kind, _ in data.snaps.values() if day >= since}, reverse=True)
    for i, (day, kind) in enumerate(items):
        item = f"{day.isoformat()} {kind}"
        if clock() - t0 > budget:
            out["skipped"].append(f"시간 제한 {budget:.0f}초: 새 코드 재현 {len(items) - i}개 못 함 ({day.isoformat()} 이전)")
            break
        try:
            got = regen.replay(settings, day, kind, data.dir / "snapshots")
            if not got:
                continue
            snap = basis.normalize(got[0], holidays)
            add_real, remarks.add = remarks.add, lambda *a, **k: None
            try:
                text = writer.TemplateWriter().write(snap, pick_mood(snap, settings.mood_threshold_pct))
            finally:
                remarks.add = add_real
            out["counts"]["replay"] += 1
            found = [*invariants.snapshot_findings(snap, data.close),
                     *invariants.check(text, snap, data.close, prev_of(snap), data.scheduled(snap), None, holidays, data.morning(snap))]
            add("replay", item, found, seen_by["r", item])
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{item} 재현: {type(e).__name__}: {e}")
    out["seconds"] = round(clock() - t0, 1)
    out["commit"] = _commit()
    return out


def _judge_sent(box: dict, item: str, text: str, snap: dict, ctx) -> None:
    """실제로 나간 글에 지금 검사를 돌려 ❌ 가 뜨는 글과 오탐 의심을 셈.
    오탐 의심 = 저장된 값·달력으로 다시 계산해 틀렸다고 확인되지 않은 ❌ (맞는 글인지는 기계가 정할 수 없어 '의심'). 그중 금지 문구 규칙(G·H·I)은 따로 셈."""
    from . import validate
    data, prev, before, holidays = ctx
    found = [f for f in invariants.check(text, snap, data.close, prev, data.scheduled(snap), before, holidays, data.morning(snap)) if f.level == invariants.FAIL]
    found += [invariants.Finding(k, invariants.FAIL, w) for k, ws in (("E", validate.check_day_scope(text)), ("K", validate.check_futures_times(text, snap))) for w in ws]
    box["blocked"] += bool(found)
    doubt = [f for f in found if not f.proven]
    box["phrase"] += sum(f.cls in "GHI" for f in doubt)
    box["suspect"] += [(f.cls in "GHI", f"{item}: [{f.cls}] {f.why}") for f in doubt]


def sent_line(res: dict) -> list[str]:
    """요약 맨 위: 정상 발송본이 막히는지 (DM 이 잘려도 첫 줄은 남음)."""
    n, box = res["counts"]["published"], res["sent"]
    if not n:
        return ["[발송본 오탐] 발송본 0개 → 확인 못 함"]
    k = len(box["suspect"])
    out = [f"[발송본 오탐] 발송본 {n}개 중 ❌ 뜬 글 {box['blocked']}개, 오탐 의심 {k}건 (다시 계산해 틀렸다고 확인되지 않은 ❌, 그중 금지 문구 {box['phrase']}건)"]
    return out + [f"  의심 {w[:170]}" for _, w in sorted(box["suspect"], key=lambda x: x[0])[:CASES]]


def _commit() -> str:
    from .postcheck import current_commit
    return current_commit()


def totals(res: dict, col: str) -> Counter:
    c: Counter = Counter()
    for box in res[col].values():
        c.update(box)
    return c


def report(res: dict, since: date = START) -> str:
    c = res["counts"]
    s, d, r = (totals(res, k) for k in ("snapshots", "drafts", "replay"))
    out = [*sent_line(res), f"[audit] {since.isoformat()} 이후 스냅샷 {c['snapshots']}개 · 초안 {c['drafts']}개 · 발송본 {c['published']}개 · "
           f"새 코드 재현 {c['replay']}개 ({res['seconds']}초, AI·외부 요청 없음)",
           "종류별 건수: 저장된 값 / 그때 글(수정 전) → 새 코드(수정 후)"]
    out += [f"{k} {n}: {s[k]} / {d[k]} → {r[k]}" for k, n in CLASSES.items()]
    out.append(f"합계: {sum(s.values())} / {sum(d.values())} → {sum(r.values())}")
    out.append("(새 코드 열은 숫자 줄만: AI 문장(F·G·H 일부)은 다시 쓰지 않아 비교 대상이 아님. J 는 자동으로 셀 수 있는 것만)")
    for col, title in (("replay", "새 코드에 남은 사례"), ("drafts", "그때 글의 사례"), ("snapshots", "저장된 값의 사례")):
        cases = res["cases"][col]
        if any(cases.values()):
            out += ["", f"■ {title} (종류마다 최근 {CASES}건)"]
            out += [f"{k}. {x[:190]}" for k in CLASSES for x in sorted(cases.get(k) or [], reverse=True)[:CASES]]
    if res["errors"]:
        out += ["", f"■ 검사 오류 {len(res['errors'])}건"] + res["errors"][:5]
    if res["skipped"]:
        out += ["", f"■ 확인 못 함 {len(res['skipped'])}건"] + res["skipped"][:5]
    return "\n".join(out)


def compact(res: dict) -> dict:
    """배포 비교용: 새 코드 열만 {항목: {종류: 건수}} (0건 항목도 남겨 '검사했음'을 표시)."""
    return {"commit": res.get("commit", ""), "items": res["replay"], "errors": len(res["errors"]),
            "cases": {k: v[:20] for k, v in res["cases"]["replay"].items()}}


def worse(old: dict | None, new: dict) -> list[str]:
    """앞 배포 때와 같은 항목(날짜·종류)에서 건수가 늘어난 오류 종류. 비교할 기록이 없으면 []."""
    if not old or "items" not in old:
        return []
    both, out = set(old["items"]) & set(new["items"]), []
    for k, name in CLASSES.items():
        a, b = (sum(x["items"][i].get(k, 0) for i in both) for x in (old, new))
        if b > a:
            up = [i for i in sorted(both, reverse=True) if new["items"][i].get(k, 0) > old["items"][i].get(k, 0)]
            case = next((c for c in new.get("cases", {}).get(k) or [] if c.startswith(up[0])), up[0])
            out.append(f"{k} {name}: {a}건 → {b}건 (예: {case[:160]})")
    if new.get("errors", 0) > old.get("errors", 0):
        out.append(f"검사 자체 오류: {old.get('errors', 0)}건 → {new['errors']}건")
    return out


def main(settings, since: date | None = None, json_out: str = "") -> str:
    _no_network()
    since = since or START
    res = run(settings, since)
    if json_out:
        Path(json_out).write_text(json.dumps(compact(res), ensure_ascii=False), encoding="utf-8")
    return report(res, since)
