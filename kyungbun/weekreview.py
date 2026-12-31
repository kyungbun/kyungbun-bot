"""주간 브리핑 '🔁 지난주 돌아보기' 데이터 (12/13 요청).

- releases: 지난주(월 00:00 ~ 지금) 발표된 주요 지표·실적 결과 줄. releases.collect 와 같은 규칙이라
  두 줄 지표는 전년비·전월비 라벨이 붙은 줄만 나오고(모르면 빠지고 경고), 예상 대비(상회·부합·하회)가 붙음.
- halts: 지난주 거래일마다 확인된 사이드카·서킷브레이커 (상태 파일 market_halts → 없으면 그날 10:00·12:30·마감 스냅샷).
- flows: 외국인·기관·개인 주간 순매수 합계 (거래일마다 마감 확정치 closing_flows). 하루라도 값이 없으면 그 주체는 뺌.
데이터가 하나도 없으면 섹션째 생략 (writer 규칙).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import state
from .closingctx import FLOW_ACTORS, INDEX_NAME, _closing_flows, fmt_eok
from .basis import is_trading_day

WEEKDAYS = "월화수목금토일"


def week_days(today: date, holidays=()) -> list[date]:
    """지난 거래 주(오늘이 일요일이면 6일 전 월요일 ~ 금요일)의 거래일."""
    monday = today - timedelta(days=today.weekday()) - (timedelta(days=7) if today.weekday() < 5 else timedelta())
    return [d for d in (monday + timedelta(days=i) for i in range(5)) if is_trading_day(d, holidays)]


def _label(d: date) -> str:
    return f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]})"


def _snapshot_halts(day: date, snap_dir: Path | None) -> list[dict]:
    from . import regen
    for kind in ("closing", "midday", "early"):
        for sp in reversed(regen.snapshot_candidates(day, kind, snap_dir)):
            try:
                found = json.loads(sp.read_text(encoding="utf-8")).get("market_halts") or []
            except Exception:  # noqa: BLE001
                continue
            if found:
                return found
    return []


def halts(days: list[date], snap_dir: Path | None = None, load=None, news_fill=None) -> list[dict]:
    """[{date, text}] '12/11(금) 코스피 매도 사이드카 발동 (09:07)'.
    news_fill(빠진 날짜들) → {날짜 iso: [..]}: 서버 기록(상태·스냅샷)이 없는 날만 기사 2곳 이상으로 보충 (12/14 [C]).
    보충한 줄은 basis 에 '기사 N곳'이 남음 (검수 경고용)."""
    load = load or (lambda d: state.load(d).get("market_halts") or _snapshot_halts(d, snap_dir))
    stored = {d: load(d) or [] for d in days}
    filled = {}
    missing = [d for d in days if not stored[d]]
    if news_fill and missing:
        try:
            filled = news_fill(missing) or {}
        except Exception:  # noqa: BLE001
            filled = {}
    out = []
    for d in days:
        seen = set()
        from_news = not stored[d]
        for h in stored[d] or filled.get(d.isoformat()) or []:
            t = h.get("text")
            if t and t not in seen:
                seen.add(t)
                out.append({"date": d.isoformat(), "text": f"{_label(d)} {t}",
                            **({"basis": h.get("basis") or "기사"} if from_news else {})})
    return out


def flows(days: list[date], snap_dir: Path | None = None, load=None) -> list[dict]:
    """[{code, text, actors: {주체: {total, amounts}}}] 시장마다 한 줄:
    '코스피 외국인 -2조 9,758억 · 기관 +1조 2,000억 · 개인 +1조 5,000억 (12/7~12/11 마감 확정치 합계)'.
    거래일 중 하루라도 그 주체 값이 없으면 그 주체는 뺌 (추정 합계 금지)."""
    load = load or (lambda d: _closing_flows(d, snap_dir))
    if not days:
        return []
    per_day = [(d, load(d) or {}) for d in days]
    codes = sorted({c for _, f in per_day for c in f}, key=lambda c: list(INDEX_NAME).index(c) if c in INDEX_NAME else 9)
    out = []
    for code in codes:
        actors = {}
        for actor, key in FLOW_ACTORS:
            amounts = [(d.isoformat(), (f.get(code) or {}).get(key)) for d, f in per_day]
            if any(v is None for _, v in amounts):
                continue
            actors[actor] = {"total": round(sum(float(v) for _, v in amounts), 1),
                             "amounts": [(d, float(v)) for d, v in amounts]}
        if not actors:
            continue
        span = f"{days[0].month}/{days[0].day}~{days[-1].month}/{days[-1].day}" if len(days) > 1 else _label(days[0])
        body = " · ".join(f"{a} {fmt_eok(v['total'])}" for a, v in actors.items())
        out.append({"code": code, "actors": actors,
                    "text": f"{INDEX_NAME.get(code, code)} {body} ({span} {len(days)}거래일 마감 확정치 합계)"})
    return out


def release_lines(settings, now: datetime, errors: list[str], days: list[date], collect=None) -> tuple[list[str], list[str]]:
    """(지난주 발표 결과 줄, 경고). 시장 반응 없이 결과만."""
    from . import releases
    if not days:
        return [], []
    start = datetime.combine(days[0], time(0, 0), tzinfo=now.tzinfo)
    rels, warns = (collect or releases.collect)(settings, now, errors, start=start, reactions_on=False,
                                       extra_targets=releases.WEEKLY_EXTRA)          # 12/14 [C]: 실업수당 포함
    warns = list(warns or []) + releases.mark_revised(rels)
    lines, lost = [], []
    for r in rels:
        for i, ln in enumerate(r.get("lines") or []):               # 2027-01-01 [D]1: '확인 못 함'은 본문이 아니라 검수 경고로
            (lost if r.get("unconfirmed") else lines).append(f"{ln} ({r['time']} 발표)" if i == 0 and r.get("time") else ln)
    return lines, warns + [f"발표 결과 본문에서 뺌: {ln}" for ln in merge_unconfirmed(lost)]


DAY_FAIL = re.compile(r"^미국 (\d+)/(\d+)\(현지\) (.+?): 결과 확인 못 함 \((.+)\)$")


def merge_unconfirmed(lines: list[str]) -> list[str]:
    """날짜만 다르고 내용·이유가 같은 '미국 M/D(현지) … 결과 확인 못 함 (이유)' 줄을 한 줄로 (12/20: 10줄 반복).
    '미국 12/14~12/18(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음, 5일)'. 날짜가 하나면 그대로."""
    groups: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for ln in lines:
        m = DAY_FAIL.match(ln)
        if m:
            groups.setdefault((m.group(3), m.group(4)), []).append((int(m.group(1)), int(m.group(2))))
    out, done = [], set()
    for ln in lines:
        m = DAY_FAIL.match(ln)
        if not m:
            out.append(ln)
            continue
        key = (m.group(3), m.group(4))
        days = groups[key]
        if len(days) == 1:
            out.append(ln)
        elif key not in done:
            done.add(key)
            (m1, d1), (m2, d2) = days[0], days[-1]
            out.append(f"미국 {m1}/{d1}~{m2}/{d2}(현지) {key[0]}: 결과 확인 못 함 ({key[1]}, {len(days)}일)")
    return out


def _halt_news(missing: list[date], now: datetime) -> dict:
    from .sources import halts as halts_src
    return halts_src.detect_days(missing, now)


def build(settings, now: datetime, errors: list[str], snap_dir: Path | None = None, collect=None,
          halt_news=None) -> dict:
    days = week_days(now.date(), getattr(settings, "extra_holidays", ()) or ())
    rel, warns = [], []
    try:
        rel, warns = release_lines(settings, now, errors, days, collect)
    except Exception as e:  # noqa: BLE001
        errors.append(f"지난주 발표 결과: {type(e).__name__}: {e}")
    if halt_news is None:
        halt_news = lambda miss: _halt_news(miss, now)                     # noqa: E731
    hs = halts(days, snap_dir, news_fill=halt_news)
    warns = list(warns) + [f"지난주 돌아보기: {h['text']} 은 서버 기록이 없어 기사로 보충 ({h['basis']}) - 확인 필요"
                           for h in hs if h.get("basis")]
    out = {"releases": rel, "halts": hs, "flows": flows(days, snap_dir),
           "days": [d.isoformat() for d in days]}
    return {"week_review": out if (out["releases"] or out["halts"] or out["flows"]) else {},
            "week_review_warnings": warns}
