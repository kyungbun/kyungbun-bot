"""저장된 모든 스냅샷·초안·발송본에 발송 전 불변 조건 검사(invariants)를 돌려 오류 종류(error_catalog)별로 셈 (안정화 4단계).

  python -m kyungbun audit [--since 2026-12-07] [--json 파일]

읽기만, AI·외부 요청 없음(네트워크를 막고 실행). 세 가지를 센다.
- 스냅샷: 저장된 값 자체의 오류 (기준 날짜·수급 합계·오래된 시세)
- 초안·발송본: 그때 글에 있던 오류 = '수정 전'
- 새 코드: 같은 스냅샷을 지금 코드로 다시 만든 글(숫자 줄, AI 문장 없음)에 남은 오류 = '수정 후'
자동 배포는 새 코드 열을 항목(날짜·종류)별로 저장해 두고, 다음 커밋이 같은 항목·같은 검사에서 더 나빠지면 배포를 멈춘다 (worse).
⚠️ 문장 검사는 발송본에서 [경고, 의심]을 따로 세어 ❌ 로 올려도 될지 관리자가 정하게 한다 (watch·promotion). 등급은 여기서 바꾸지 않는다.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from . import basis, checks, invariants, ledger, releases, streaks
from .config import ALL_KINDS, DATA_DIR, KIND_LABEL, market_of
from .market_calendar import is_trading_day

START = streaks.FIRST_RECORD
CLASSES = {"A": "기준일·기준가", "B": "앞선 값 재사용", "C": "연속·누적·수급", "D": "발표 결과", "E": "일정·날짜", "F": "반복", "G": "말투",
           "H": "내부 문구", "I": "형식", "J": "출처·내용", "K": "운영(시세 시각)", "L": "빠진 내용"}
BUDGET = 140                 # 초 (배포 뒤 점검은 항목당 3분 제한)
SNAP_NAME = re.compile(r"^(\d{4}-\d\d-\d\d)_(\d{4})_(\w+)\.json$")
CASES = 3
PROMOTE_DAYS = 7             # ⚠️ 문장 검사를 ❌ 로 올려도 되는지 볼 거래일 수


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


def main_missing(data: Data, snap: dict, text: str) -> int:
    """12/24 배포본이 셌을 '핵심 지표 결과 없음' 건수: 아침·미국 마감만, 앞 30시간 브리핑의 오늘·밤 일정, 일정 한 줄에 하나.
    배포 비교 건수(items)에만 씀. 지금 검사(releases.scheduled)는 범위가 넓어 그대로 세면 나빠지지 않은 자료도 늘어난 것으로 보임."""
    now, kind, lines = basis.as_of_dt(snap), snap.get("kind"), {}
    if not now or kind not in ("morning", "us_close"):
        return 0
    for _, _, k, s in data.snaps.values():
        at0 = basis.as_of_dt(s)
        if not at0 or market_of(k) != market_of(kind) or not (now - timedelta(hours=30) <= at0 < now):
            continue
        for line in map(str, [*(s.get("today_events") or []), *(s.get("tonight_events") or [])]):
            m, key = invariants.HHMM.match(line), releases.KEY_RESULTS.search(line)
            if not m or not key or int(m[1]) > 23 or "내일" in line[:4]:
                continue
            d = (basis.label_date(line, at0.date()) if invariants.DATED.match(line) else None) or at0.date()
            if at0 < datetime(d.year, d.month, d.day, int(m[1]), int(m[2]), tzinfo=basis.KST) < now - timedelta(minutes=10):
                lines[key.group(0)] = line
    body = "\n".join(invariants.result_lines(text)).replace("미국 3분기 GDP", "미국 GDP")
    return len({ln for key, ln in lines.items() if key not in body})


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


def _same(f) -> tuple[str, str]:
    """같은 오류를 '저장된 값'과 '글'에서 두 번 세지 않게 하는 열쇠."""
    why = f.why.split(": ", 1)[-1] if f.id.endswith(checks.REWORDED) else f.why
    return f.cls, why.split(" ← '")[0] if checks.CHECKS[f.id].group == "data" else why


def _merged(found: list) -> list:
    """같은 오류가 '저장된 값'과 '글'에서 두 번 나오면 하나만 세되, 대신한 문장 검사(covers)와 배포 비교 여부(gate)는 이어받음."""
    first: dict = {}
    for f in found:
        got = first.setdefault(_same(f), f)
        if f.covers and (not got.covers or checks.CHECKS[f.covers].origin == "main"):
            got.covers = f.covers
        got.gate = got.in_main or f.in_main
    return list(first.values())


def _no_network():
    """audit 은 저장된 데이터만 본다: 실수로라도 외부 요청이 나가면 바로 실패하게."""
    import requests

    def blocked(*a, **k):
        raise requests.ConnectionError("audit: 외부 요청 막음")
    requests.sessions.Session.request = blocked


def run(settings, since: date = START, data_dir: Path | None = None, budget: float = BUDGET, clock=time.monotonic) -> dict:
    """{"snapshots"|"drafts"|"replay": {"날짜 종류": {종류: 건수}}, "cases": {열: {종류: [사례]}}, "counts": …, "skipped": …}"""
    from . import regen, remarks, validate, writer
    from .mood import pick_mood
    t0, data = clock(), Data(data_dir or DATA_DIR, since)
    holidays = getattr(settings, "extra_holidays", ()) or ()
    out = {"snapshots": {}, "drafts": {}, "replay": {}, "cases": {k: defaultdict(list) for k in ("snapshots", "drafts", "replay")},
           "counts": Counter(), "skipped": [], "errors": [], "sent": {"blocked": 0, "suspect": [], "phrase": 0},
           "by_check": {}, "main_items": {}, "unseen_c": 0, "watch": {c.id: {"days": {}} for c in checks.watched()}, "holidays": list(holidays)}
    prev_cache: dict = {}
    main_cache: dict = {}

    def prev_of(snap):
        """이 스냅샷의 전날 마감 수급 기록. 수급이 없는 스냅샷(아침·미국)의 빈 값은 담지 않음 (그날 마감 검사가 꺼졌음, 12/27)."""
        if snap.get("flow_records_prev") or not (snap.get("investor_flows") or snap.get("investor_flows_intraday")):
            return _prev_records(data, snap, holidays)
        key = str(snap.get("as_of"))[:10]
        if key not in prev_cache:
            prev_cache[key] = _prev_records(data, snap, holidays)
        return prev_cache[key]

    def main_prev(snap):
        """12/24 배포본이 같은 자료에서 썼을 전날 기록: 그때의 열쇠와 호출 순서(초안 → 재현)대로. items 의 C 에만 씀.
        다시 센 기록의 '중간 기록 없음'은 그때는 몰랐으므로 뺌."""
        key = str(snap.get("as_of"))[:10] + ("L" if snap.get("investor_flows_intraday") else "C")
        if key not in main_cache:
            got = prev_of(snap)
            if not snap.get("flow_records_prev") and got is prev_cache.get(str(snap.get("as_of"))[:10]):
                got = {c: {a: r for a, r in rs.items() if not (r.get("ended") == "missing" and r.get("gap"))} for c, rs in got.items()}
            main_cache[key] = got
        return main_cache[key]

    @contextmanager
    def guard(item, what):
        """한 건이 깨져도 나머지는 계속하고 '검사 오류'로 셈."""
        try:
            yield
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{item} {what}: {type(e).__name__}: {e}")

    def add(col, item, found, seen):
        box = out[col].setdefault(item, {})
        for f in _merged(found):
            if _same(f) in seen:
                continue
            seen.add(_same(f))
            box[f.cls] = box.get(f.cls, 0) + 1
            if col == "replay":
                ids = out["by_check"].setdefault(item, {})
                ids[f.id] = ids.get(f.id, 0) + 1
                if f.in_main and f.cls != "C":    # C 는 아래 재현에서 그때의 전날 기록으로 따로. 12/24 배포본과 같은 것끼리 비교할 건수
                    old = out["main_items"].setdefault(item, {})
                    old[f.cls] = old.get(f.cls, 0) + 1
            out["cases"][col][f.cls].append(f"{item}: {'❌' if f.level == invariants.FAIL else '⚠️'} {f.why}")

    # 1) 스냅샷 값
    seen_by = defaultdict(set)
    for name, (day, hm, kind, snap) in data.snaps.items():
        if day < since:
            continue
        out["counts"]["snapshots"] += 1
        item = f"{day.isoformat()} {kind}"
        with guard(item, "저장된 값"):
            add("snapshots", item, invariants.snapshot_findings(snap, data.close, prev_of(snap), data.scheduled(snap), data.morning(snap)), seen_by["s", item])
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
        with guard(item, "초안"):
            for text in dict.fromkeys(t for t in (d.get("original"), d.get("text")) if t):
                main_prev(snap)                                       # 그때의 호출 순서를 따름
                found = invariants.check(text, snap, data.close, prev_of(snap), data.scheduled(snap), before, holidays, data.morning(snap))
                add("drafts", item, found + validate.text_findings(text, snap), seen_by["d", item])
        if d.get("status") == "published":
            with guard(item, "발송본"):
                ctx = (data, prev_of(snap), before, holidays)
                found = _sent_findings(d["text"], snap, ctx)
                _judge_sent(out["sent"], item, found)
                _watch(out["watch"], date.fromisoformat(day), d, snap, ctx, found)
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
            out["by_check"].setdefault(item, {})
            out["main_items"].setdefault(item, {})

            def find(prev):
                return [*invariants.snapshot_findings(snap, data.close, prev, data.scheduled(snap), data.morning(snap)),
                        *invariants.check(text, snap, data.close, prev, data.scheduled(snap), None, holidays, data.morning(snap))]
            prev, before = prev_of(snap), main_prev(snap)
            add("replay", item, find(prev), seen_by["r", item])
            runs = lambda p: sum(f.cls == "C" and f.in_main for f in _merged(find(p)))                                     # noqa: E731
            now_c = runs(prev)
            main_c = now_c if before == prev else min(now_c, runs(before))
            if main_c:
                out["main_items"][item]["C"] = main_c
            out["unseen_c"] += now_c - main_c
            if n := main_missing(data, snap, text):
                out["main_items"][item]["D"] = out["main_items"][item].get("D", 0) + n
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{item} 재현: {type(e).__name__}: {e}")
    out["seconds"] = round(clock() - t0, 1)
    out["commit"] = _commit()
    return out


def _sent_findings(text: str, snap: dict, ctx) -> list:
    from . import validate
    data, prev, before, holidays = ctx
    return [*invariants.check(text, snap, data.close, prev, data.scheduled(snap), before, holidays, data.morning(snap)), *validate.text_findings(text, snap)]


def _watch(box: dict, day: date, d: dict, snap: dict, ctx, sent: list) -> None:
    """발송본 하나에서 ⚠️ 문장 검사마다 [경고, 의심]을 셈 (관찰 시작일 이후, 그 검사가 적용되는 종류만).
    경고 = 초안과 나간 글에서 걸린 문장 수(같은 문장은 한 번). 의심 = 나간 글에 그대로 남았고 저장된 값·달력으로 틀렸다고 확인되지 않은 것.
    초안에서 걸리고 나간 글에서 사라진 것은 사람이 고친 것이라 의심이 아님. 데이터 검사가 같은 줄을 말한 것은 경고로만 셈."""
    on = [c for c in checks.watched() if day >= date.fromisoformat(c.since) and (not c.kinds or d["kind"] in c.kinds)]
    if not on:
        return
    draft = _sent_findings(d["original"], snap, ctx) if d.get("original") and d["original"] != d["text"] else []
    for c in on:
        got = box[c.id]["days"].setdefault(day.isoformat(), {"warn": 0, "suspect": 0})
        got["warn"] += len({f.why for f in draft + sent if c.id in (f.id, f.covers)})
        got["suspect"] += len({f.why for f in sent if f.id == c.id and not f.proven})


def watch_counts(res: dict) -> dict[str, dict]:
    """{검사 id: {warn, suspect, days}} 최근 7거래일. days = 발송본이 있던 국내 거래일 수 (주말·휴장일 발송본은 건수에만)."""
    out = {}
    for i, box in res["watch"].items():
        open_days = sorted(d for d in box["days"] if is_trading_day(date.fromisoformat(d), res.get("holidays")))[-PROMOTE_DAYS:]
        first = open_days[0] if len(open_days) == PROMOTE_DAYS else ""
        use = [v for d, v in box["days"].items() if d >= first]
        out[i] = {"warn": sum(v["warn"] for v in use), "suspect": sum(v["suspect"] for v in use), "days": len(open_days)}
    return out


def watch_lines(res: dict) -> list[str]:
    """⚠️ 문장 검사 요약. '올려도 됨'은 알림일 뿐, 등급은 관리자가 승인하면 checks.CHECKS 를 고쳐서 바꾼다."""
    if not res["counts"]["published"]:
        return ["[문장 검사] 발송본 0개 → 확인 못 함"]
    got = watch_counts(res)
    name = lambda i: f"{checks.CHECKS[i].what}({i})"                                                       # noqa: E731
    done = {i: v for i, v in got.items() if v["days"] >= PROMOTE_DAYS}
    out = [f"[문장 검사] {name(i)} 경고 {v['warn']}·의심 {v['suspect']} (거래일 {v['days']}/{PROMOTE_DAYS})" for i, v in got.items() if v["warn"] or v["suspect"]]
    out = out or ["[문장 검사] ⚠️ 문장 검사에 걸린 발송본 문장 없음"]
    ready = [name(i) for i, v in done.items() if v["warn"] and not v["suspect"]]
    quiet = [name(i) for i, v in done.items() if not v["warn"]]
    if ready:
        out.append(f"❌로 올려도 됨 ({PROMOTE_DAYS}거래일, 걸렸고 의심 0): " + ", ".join(ready))
    if quiet:
        out.append("오탐 0이지만 한 번도 안 걸림 → 판단 못 함: " + ", ".join(quiet))
    if waiting := len(got) - len(done):
        out.append(f"관찰 중 ({PROMOTE_DAYS}거래일 전): {waiting}개")
    return out + ["(의심 = 나간 글에 그대로 남은 경고 중 저장된 값·달력으로 틀렸다고 확인되지 않은 것. 오탐인지, 못 보고 넘긴 오류인지는 사람이 봐야 함. 승격은 관리자 승인 때만)"]


def _judge_sent(box: dict, item: str, sent: list) -> None:
    """실제로 나간 글에 지금 검사를 돌려 ❌ 가 뜨는 글과 오탐 의심을 셈.
    오탐 의심 = 저장된 값·달력으로 다시 계산해 틀렸다고 확인되지 않은 ❌ (맞는 글인지는 기계가 정할 수 없어 '의심'). 그중 금지 문구 규칙(G·H·I)은 따로 셈."""
    found = [f for f in sent if f.level == checks.FAIL]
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
    fresh = Counter()
    for box in res["by_check"].values():
        fresh.update({i: n for i, n in box.items() if checks.CHECKS[i].origin != "main"})
    out = [*sent_line(res), *watch_lines(res), f"[audit] {since.isoformat()} 이후 스냅샷 {c['snapshots']}개 · 초안 {c['drafts']}개 · 발송본 {c['published']}개 · "
           f"새 코드 재현 {c['replay']}개 ({res['seconds']}초, AI·외부 요청 없음)",
           "종류별 건수: 저장된 값 / 그때 글(수정 전) → 새 코드(수정 후)"]
    out += [f"{k} {n}: {s[k]} / {d[k]} → {r[k]}" for k, n in CLASSES.items()]
    out.append(f"합계: {sum(s.values())} / {sum(d.values())} → {sum(r.values())}")
    if fresh:
        out.append(f"새 검사 {sum(fresh.values())}건 (12/24 배포본에 없던 검사, 앞 배포와 비교 안 함): " + ", ".join(f"{i} {n}" for i, n in fresh.most_common(8)))
    if res.get("unseen_c"):
        out.append(f"새로 보이게 된 C {res['unseen_c']}건 (12/24 배포본은 전날 기록을 못 읽어 못 세던 것, 옛 형식 기록과 비교 안 함)")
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
    """배포 비교용: 새 코드 열만. by_check = {항목: {검사 id: 건수}}, ids = 이 코드에 있는 검사.
    items = {항목: {종류: 건수}} 는 12/24 배포본이 셀 수 있던 범위만 (Finding.gate·main_missing, 옛 형식 기록·옛 autodeploy 와 같은 것끼리 비교). 0건 항목도 남겨 '검사했음'을 표시."""
    return {"commit": res.get("commit", ""), "items": res["main_items"], "by_check": res["by_check"], "ids": sorted(checks.CHECKS), "errors": len(res["errors"]),
            "cases": {k: v[:20] for k, v in res["cases"]["replay"].items()}}


def _up(old: dict, new: dict, both: set, keys, label, prefix) -> list[str]:
    """같은 항목에서 건수가 늘어난 열쇠(종류 또는 검사 id)."""
    out = []
    for k in keys:
        a, b = (sum((x.get(i) or {}).get(k, 0) for i in both) for x in (old, new))
        if b > a:
            up = next(i for i in sorted(both, reverse=True) if (new.get(i) or {}).get(k, 0) > (old.get(i) or {}).get(k, 0))
            out.append(f"{label(k)}: {a}건 → {b}건 (예: {prefix(k, up)[:160]})")
    return out


def worse(old: dict | None, new: dict) -> list[str]:
    """앞 배포 때와 같은 항목(날짜·종류)에서 건수가 늘어난 검사. 양쪽에 다 있는 검사 id 만 비교하고 등급(❌/⚠️)은 보지 않음.
    앞 기록이 옛 형식(종류별 합)이면 종류별로. 비교할 기록이 없으면 []."""
    if not old or "items" not in old:
        return []
    case = lambda k, item: next((c for c in new.get("cases", {}).get(k) or [] if c.startswith(item)), item)               # noqa: E731
    both = set(old["items"]) & set(new["items"])
    if "by_check" in old and "by_check" in new:
        ids = sorted(set(old.get("ids") or ()) & set(new.get("ids") or ()))
        out = _up(old["by_check"], new["by_check"], both, ids, lambda i: f"{checks.CHECKS[i].cls} {checks.CHECKS[i].what}({i})", lambda i, item: case(checks.CHECKS[i].cls, item))
    else:
        out = _up(old["items"], new["items"], both, CLASSES, lambda k: f"{k} {CLASSES[k]}", case)
    if new.get("errors", 0) > old.get("errors", 0):
        out.append(f"검사 자체 오류: {old.get('errors', 0)}건 → {new['errors']}건")
    return out


def changed(old: dict | None, new: dict) -> list[str]:
    """배포를 멈추지는 않지만 알릴 것: 앞 기록에 없던 검사의 건수, 없어진 검사."""
    if not old or "by_check" not in new:
        return []
    main_ids = {i for i, c in checks.CHECKS.items() if c.origin == "main"}
    before = set(old["ids"]) if "ids" in old else main_ids                                                          # 옛 형식 기록 = 12/24 배포본의 검사
    n: Counter = Counter()
    for box in new["by_check"].values():
        n.update({i: v for i, v in box.items() if i not in before})
    out = [f"새 검사 {sum(n.values())}건(비교 안 함): " + ", ".join(f"{i} {v}" for i, v in n.most_common(8))] if n else []
    gone = sorted(before - set(new.get("ids") or before))
    return out + ([f"없어진 검사: {', '.join(gone[:8])}"] if gone else [])


def main(settings, since: date | None = None, json_out: str = "") -> str:
    _no_network()
    since = since or START
    res = run(settings, since)
    if json_out:
        Path(json_out).write_text(json.dumps(compact(res), ensure_ascii=False), encoding="utf-8")
    return report(res, since)
