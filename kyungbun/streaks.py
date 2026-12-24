"""연속 순매수·순매도 일수와 누적을 세는 유일한 곳 (2026-12-24 안정화, error_catalog 종류 C).

장중(10:00·12:30)·마감 모두 records() 하나만 쓰고, 오늘을 넣는지는 include_today 로 반드시 밝힌다.
- include_today=True : 오늘 값과 같은 방향으로 이어진 기록 (오늘 포함). 마감 '12일 연속 · 누적', 장중 '12일 연속 흐름'
- include_today=False: 전 거래일 마감까지의 기록 (오늘 제외). '12일 연속 순매도 뒤 매수 전환'의 12일
같은 날 장중 N일이면 마감도 N일이다(방향이 그대로일 때). 전환 표기(turn_tail)·흐름 표기(run_tail)도 여기서만 만든다.
"""
from __future__ import annotations

from datetime import date

from .basis import previous_trading_day

FIRST_RECORD = date(2026, 12, 7)   # 서버에 마감 수급이 저장되기 시작한 날. 이보다 앞은 기록이 없는 게 정상
LOOKBACK = 60                 # 거슬러 보는 거래일 (기록이 끊기면 바로 멈춤)
ACTORS = (("외국인", "외국인(억원)"), ("기관", "기관(억원)"), ("개인", "개인(억원)"), ("기타법인", None))
INVESTORS3 = ACTORS[:3]


def value(f: dict | None, key: str | None) -> float | None:
    """수급 dict 에서 주체 값(억원). key None = 기타법인(실제 값, 없으면 3주체 합의 반대로 추정)."""
    if not f:
        return None
    if key is not None:
        return f.get(key)
    for k in ("기타법인(억원)", "기타법인 등(억원, 추정)"):
        if f.get(k) is not None:
            return f[k]
    vals = [f.get(k) for _, k in INVESTORS3]
    return None if any(v is None for v in vals) else round(-sum(vals))


def estimated(f: dict | None) -> bool:
    """기타법인 값이 실제가 아니라 추정인가 (네이버는 3주체만 줌)."""
    return bool(f) and f.get("기타법인(억원)") is None


def side_of(v: float) -> str:
    return "순매수" if v > 0 else "순매도"


def count(today_value: float | None, prev, include_today: bool) -> dict | None:
    """prev: 최근 → 과거 순서의 (날짜, 값, 수급 dict). 반환 {days, side, sign, amounts:[(날짜, 값)], total, ended}.
    ended: 'flip'(반대 방향·0 으로 끊김) / 'missing'(그날 값 없음 → 일수는 최소값) / 'cap'(LOOKBACK 까지 이어짐).
    (records() 는 값 없는 날이 FIRST_RECORD 보다 앞이면 'start' = 기록을 시작한 날까지 빠짐없이 이어짐으로 바꿈.
    그 뒤의 빈 날은 몇 개가 비었든, 앞에 기록이 있든 없든 'missing')"""
    amounts, sign, ended, used, gap = [], 0, "cap", [], None
    if include_today:
        if not today_value:
            return None
        sign = 1 if today_value > 0 else -1
    for d, v, f in prev:
        if v is None:
            ended, gap = "missing", d.isoformat()
            break
        if not v or (sign and v * sign < 0):
            ended = "flip"
            break
        sign = sign or (1 if v > 0 else -1)
        amounts.append((d.isoformat(), float(v)))
        used.append(f)
    if not include_today and not amounts:
        return None
    return {"days": len(amounts) + (1 if include_today else 0), "sign": sign, "side": side_of(sign), "past": amounts,
            "used": used, "ended": ended, "gap": gap}


class _Days:
    """전 거래일들의 수급을 필요한 만큼만 읽음 (기록이 끊기면 더 읽지 않음)."""

    def __init__(self, today: date, load, holidays):
        self.day, self.load, self.holidays, self.rows = today, load, holidays, []

    def __iter__(self):
        i = 0
        while i < LOOKBACK:
            if i == len(self.rows):
                self.day = previous_trading_day(self.day, self.holidays)
                self.rows.append((self.day, self.load(self.day) or {}))
            yield self.rows[i]
            i += 1


def records(today: date, flows: dict, load, holidays=(), *, include_today: bool, actors=ACTORS) -> list[dict]:
    """[{code, actor, label, days, side, sign, amounts(오늘 포함이면 첫 항목이 오늘), total, amount(오늘 값), estimated, ended}]"""
    days, out = _Days(today, load, holidays), []
    for code, f in (flows or {}).items():
        for actor, key in actors:
            now = value(f, key)
            r = count(now, ((d, value(pf.get(code), key), pf.get(code)) for d, pf in days), include_today)
            if not r:
                continue
            if r["ended"] == "missing" and date.fromisoformat(r["gap"]) < FIRST_RECORD:
                r["ended"] = "start"
            est = key is None and (estimated(f) or any(estimated(x) for x in r["used"]))
            amounts = ([(today.isoformat(), float(now))] if include_today else []) + r["past"]
            out.append({"code": code, "actor": actor, "label": actor + ("(추정)" if est else ""), "days": r["days"],
                        "side": r["side"], "sign": r["sign"], "amounts": amounts, "total": round(sum(a for _, a in amounts), 1),
                        "amount": now, "estimated": est, "ended": r["ended"], "gap": r["gap"]})
    return out


def known(recs: list[dict], min_days: int, notes: list[str] | None = None, index_name=None) -> list[dict]:
    """일수를 확정할 수 있는 기록만. 중간 날 마감 수급이 없으면 일수·누적은 최소값일 뿐이라 본문에 쓰지 않고 검수 메모로 (안정화 사례 4).
    메모는 최소값이 min_days 보다 짧아도 남김 (실제로는 길 수 있음)."""
    out = []
    for r in recs:
        if r["ended"] != "missing":
            if r["days"] >= min_days:
                out.append(r)
        elif notes is not None:
            d = date.fromisoformat(r["gap"])
            notes.append(f"{(index_name or {}).get(r['code'], r['code'])} {r['label']} 연속 {r['side']} 일수 확인 못 함: "
                         f"{d.month}/{d.day} 마감 수급 기록 없음 (최소 {r['days']}일) → 본문에 쓰지 않음")
    return out


def turned(rec: dict) -> bool:
    """include_today=False 기록에서 오늘 방향이 바뀌었나 (0·값 없음은 전환 아님)."""
    return bool(rec["amount"]) and rec["amount"] * rec["sign"] < 0


# ---- 표기 (수급 블록 줄 끝 괄호) ----
def run_tail(days: int, side: str, live: bool, total_text: str = "") -> str:
    return f"({days}일 연속 {side} 흐름)" if live else f"({days}일 연속 {side} · 누적 {total_text})"


def turn_tail(days: int, prev_side: str, side: str) -> str:
    return f"({days}일 연속 {prev_side} 뒤 {side[-2:]} 전환)"


# ---- 하루 기록 (마감 뒤 저장 → 다음 날 이어지는지 검사) ----
def closing_record(today: date, flows: dict, load, holidays=()) -> dict:
    """{code: {actor: {days, side, total, ended, gap}}} 마감 확정치 기준 (상태 파일 flow_records)."""
    out: dict = {}
    for r in records(today, flows, load, holidays, include_today=True):
        out.setdefault(r["code"], {})[r["actor"]] = {k: r[k] for k in ("days", "side", "total", "ended", "gap")}
    return out


def expected(prev: dict | None, amount: float) -> tuple[int, float] | None:
    """전날 마감 기록 + 오늘 값 → (일수, 누적). 전날 기록이 없으면 None."""
    if not prev:
        return None
    if prev["side"] == side_of(amount):
        return prev["days"] + 1, round(prev["total"] + amount, 1)
    return 1, round(float(amount), 1)
