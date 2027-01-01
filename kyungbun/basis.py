"""기준(무엇과 비교한 숫자인가)을 만드는 유일한 곳 (2026-12-24 안정화, error_catalog 종류 A).

- 달력: 국내(market_calendar)·미국(us_calendar) 개장일과 '직전 거래일'. 다른 모듈은 여기 함수만 쓴다.
- 값: 모든 시세 줄은 quote = {value, base, base_date, ts} 를 갖는다 (normalize). 등락률은 pct(value, base) 로만.
- 기준가: 야후 previousClose 를 믿지 않고 날짜가 붙은 일봉에서 '달력상 직전 거래일' 종가를 찾는다 (dated_base).
  그 날짜가 일봉에 없으면 앞선 스냅샷, 그래도 없으면 BaseMissing → 등락률을 쓰지 않는다
  [실제: 야후 ^GSPC previousClose 7,349.16 = 12/21 종가, 12/24 17:50 KST 작업 환경 조회. 맞는 기준은 12/22 7,318.07].
- 표기: '12/23(수) 서울 종가 대비' 같은 기준 문구와 '전일'·'간밤' 이라는 말은 여기서만 만든다
  (tests/test_stabilize_basis.py 가 다른 수집·작성 모듈에 이 단어가 새로 생기면 실패시킴).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import market_calendar as kr_cal
from . import us_calendar as us_cal

KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
WEEKDAYS = "월화수목금토일"
PREV, OVERNIGHT = "전일", "간밤"
TOL = 0.05                          # %p: 다시 계산한 등락률과 이보다 크게 다르면 틀린 값

# ---- 달력 ----
is_trading_day = kr_cal.is_trading_day
previous_trading_day = kr_cal.previous_trading_day
next_trading_day = kr_cal.next_trading_day
is_us_trading_day = us_cal.is_us_trading_day
previous_us_trading_day = us_cal.previous_us_trading_day
next_us_trading_day = us_cal.next_us_trading_day


# ---- 표기 ----
def day_label(d: date) -> str:
    return f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]})"


def session_label(session: date, today: date, word: str) -> str:
    """바로 전날이면 word('간밤'/'전일'), 주말·휴일을 건너뛰었으면 '지난 금요일(12/4)'. 오늘 데이터면 '오늘'(테스트 실행)."""
    if session >= today:
        return f"오늘({session.month}/{session.day})"
    if (today - session).days <= 1:
        return word
    return f"지난 {WEEKDAYS[session.weekday()]}요일({session.month}/{session.day})"


def kr_session_label(session: date, today: date) -> str:
    return session_label(session, today, PREV)


def us_session_label(session: date, today: date, kr_break: bool = False) -> str:
    """kr_break: 국내만 쉰 다음 날 (예: 수요일 국내 휴장 → 목요일 아침의 수요일 밤 미국장). 이날은 '간밤'도 쓰지 않는 규칙(12/21 [5])이라
    바로 전날 밤이어도 실제 날짜 (2027-01-01: 코드가 쓴 제목 '간밤 미국장'이 검사 check_break_words 에 걸림)."""
    label = session_label(session, today, OVERNIGHT)
    return f"지난 {WEEKDAYS[session.weekday()]}요일({session.month}/{session.day})" if kr_break and label == OVERNIGHT else label


def us_channel_label(session: date, now: datetime) -> str:
    """미국 채널: '간밤'은 직전 세션이 바로 전날 밤(뉴욕 날짜 = 한국 날짜 - 1일)일 때만. 아니면 '미국 12/18(목) 장'."""
    today = now.astimezone(KST).date()
    return OVERNIGHT if session == today - timedelta(days=1) else f"미국 {day_label(session)} 장"


def vs_seoul(base_day: date) -> str:
    return f"{day_label(base_day)} 서울 종가 대비"


def vs_us_close(base_day: date, today: date) -> str:
    """'12/22(화) 미국 정규장 마감 대비' / 휴장을 건너뛰면 '지난 금요일(12/18) 미국 정규장 마감 대비'."""
    word = us_session_label(base_day, today)
    return f"{day_label(base_day) if word == OVERNIGHT else word} 미국 정규장 마감 대비"


KR_INDEXES = ("^KS11", "^KQ11")     # 국내 달력을 쓰는 야후 심볼 (나머지 지수는 미국 달력)


def week_base_day(symbol: str, last: date, holidays=()) -> date:
    """주간 등락의 기준일 = 마지막 종가(last)가 속한 주의 월요일 전 마지막 거래일. 달력 7일 전이 아님
    [실제: 12/27 주간 초안, 12/25 휴장이라 마지막 종가 12/24 → 7일 전 12/17 을 골라 코스피 +1.80%. 맞는 기준은 12/18, +1.86%].
    holidays 는 그 시장의 추가 휴장일."""
    monday = last - timedelta(days=last.weekday())
    return (previous_trading_day if symbol in KR_INDEXES else previous_us_trading_day)(monday, holidays)


def missing_days(symbol: str, base_day: date, last: date, have, holidays=()) -> list[date]:
    """기준일 다음 날부터 last 까지의 거래일 가운데 have(ISO 날짜들)에 없는 날."""
    is_open = is_trading_day if symbol in KR_INDEXES else is_us_trading_day
    days = (base_day + timedelta(days=k) for k in range(1, (last - base_day).days + 1))
    return [d for d in days if is_open(d, holidays) and d.isoformat() not in have]


def week_vs(d: date) -> str:
    return f"{day_label(d)} 종가 대비"


def us_title(session_date: str | None) -> str:
    """미국장 섹션 제목: '12/24(목)' → '목요일 미국장'. 날짜를 모르면 '직전 미국장' (요일을 짐작하지 않음)."""
    m = re.search(rf"\(([{WEEKDAYS}])\)", session_date or "")
    return f"{m[1]}요일 미국장" if m else "직전 미국장"


VS_DATE = re.compile(r"(\d{1,2})/(\d{1,2})(?:\([월화수목금토일]\))?")


def label_date(text: str, near: date) -> date | None:
    """기준 문구 속 첫 날짜 → date (연도는 near 에 가장 가까운 해)."""
    m = VS_DATE.search(text or "")
    if not m:
        return None
    best = None
    for y in (near.year - 1, near.year, near.year + 1):
        try:
            d = date(y, int(m[1]), int(m[2]))
        except ValueError:
            continue
        if best is None or abs((d - near).days) < abs((best - near).days):
            best = d
    return best


# ---- 계산 ----
def pct(value: float | None, base: float | None) -> float | None:
    return None if value is None or not base else (value / base - 1) * 100


def same_change(shown: float, right: float, base: float | None = None) -> bool:
    """적힌 등락률 shown 이 다시 계산한 right 와 같은 기준으로 볼 만한가 (등락률 대조는 모두 여기서).
    같은 날 종가도 출처마다 끝자리가 다름 → shown 에서 역산한 기준값과 우리 기준값 base 의 차이가 0.02 와 0.05% 가운데 큰 것(+ 등락률 반올림 오차) 안이면 같음
    [실제: ^VIX 12/21 종가 야후 일봉 17.00, 스냅샷 기록 17.01 → 17.35 는 +2.06% / +2.00%]. base 를 모르면 등락률 차이로만."""
    if abs(shown - right) <= TOL + 0.005:
        return True
    if not base or shown <= -100:
        return False
    value = base * (1 + right / 100)
    return abs(value / (1 + shown / 100) - base) <= max(0.02, abs(base) * 0.0005) + abs(value) * 0.00005 + 1e-9


class BaseMissing(Exception):
    """직전 거래일 종가를 어디서도 못 찾음 → 등락률을 만들지 않는다."""

    def __init__(self, want: date, have: date | None):
        self.want, self.have = want, have
        super().__init__(f"일봉에 {want:%m/%d} 종가 없음" + (f"({have:%m/%d}이 직전)" if have else ""))


def dated_base(symbol: str, bars: dict, day: date, prev_close_of=None, extra=None) -> tuple[float, float, date, str]:
    """일봉 {날짜: (종가, 수정 종가)} → (그날 종가, 기준가, 기준 날짜, 출처). 기준 날짜는 언제나 달력상 직전 거래일.
    기준가는 분배금·분할을 반영(수정 종가 비율)해 그날 가격과 비교할 수 있게 맞춘 값."""
    if day not in bars:
        raise BaseMissing(day, max((d for d in bars if d < day), default=None))
    want = previous_us_trading_day(day, extra)
    c, a = bars[day]
    if want in bars:
        pa = bars[want][1]
        return c, (c / a * pa if a else pa), want, "일봉"
    prev = prev_close_of(symbol, want) if prev_close_of else None
    if prev:
        return c, float(prev), want, "앞선 스냅샷"
    raise BaseMissing(want, max((d for d in bars if d < day), default=None))


def set_change(r: dict, value: float, base: float, base_day: date | None, rate: bool = False) -> dict:
    """등락(가격·기준가·등락률·bp)을 한곳에서 계산해 줄에 넣음."""
    if rate:
        r.update(price=round(value, 2), prev_close=round(base, 2), change=value - base,
                 change_bp=round((value - base) * 100, 1), change_pct=None)
    else:
        r.update(price=value, prev_close=base, change=value - base, change_pct=pct(value, base))
    if base_day:
        r["base_date"] = r["prev_close_date"] = base_day.isoformat()
    return r


def drop_change(r: dict, why: str) -> dict:
    """기준을 확인하지 못한 줄: 값은 두고 등락(%, bp, 기준가)만 비움 (틀린 등락률보다 빈칸이 낫다)."""
    r["prev_unverified"] = why
    r.update(change_pct=None, change=None, prev_close=None, **({"change_bp": None} if "change_bp" in r else {}))
    r.pop("vs", None)
    return r


COMMODITY = {"CL=F", "BZ=F", "GC=F", "SI=F", "HG=F", "NG=F"}
LIVE_DAILY = COMMODITY | {"^TNX", "^TYX", "^VIX", "DX-Y.NYB"}
ROLL_ET_HOUR = 18                   # 선물 원자재는 뉴욕 18:00 에 거래일이 바뀜 (지수·금리·달러인덱스는 안 바뀜)


def live_base_day(symbol: str, ts: float, extra=None, bars=None) -> date | None:
    """실시간 값의 기준 거래일 = 시세 날짜의 직전 미국 거래일. 선물 원자재의 뉴욕 18시 이후 시세는 다음 거래일 것이라
    일봉에 새 거래일이 이미 있을 때만 '그날'로 정하고, 모르면 None."""
    t = datetime.fromtimestamp(ts, ET)
    if symbol in COMMODITY and t.hour >= ROLL_ET_HOUR and is_us_trading_day(t.date(), extra):
        return t.date() if bars and t.date() in bars and max(bars) > t.date() else None
    return previous_us_trading_day(t.date(), extra)


def rebase_live(rows: list[dict], symbols, bars_of, rates=(), extra=None, prev_close_of=None) -> list[str]:
    """실시간 값(유가·금·금리·VIX·달러인덱스)의 기준가를 날짜 붙은 일봉의 직전 거래일 종가로 바꿈. 일봉에 없으면 앞선 스냅샷
    종가(prev_close_of), 그래도 없으면 등락을 비움. 바꾸거나 비운 이유를 돌려줌."""
    notes = []
    for r in rows:
        if r.get("symbol") not in symbols or r.get("base_date") or r.get("price") is None:
            continue
        name, rate, bars, err = r.get("name") or r["symbol"], r["symbol"] in rates, {}, ""
        try:
            bars = bars_of(r["symbol"]) or {}
        except Exception as e:  # noqa: BLE001
            err = type(e).__name__
        want = live_base_day(r["symbol"], r["market_time"], extra, bars) if r.get("market_time") else None
        base = bars[want][0] if want in bars else None
        if base is None and want and prev_close_of:
            base = prev_close_of(r["symbol"], want)
            if base:
                r["prev_close_source"] = "앞선 스냅샷"
        if not base:
            why = err or (f"{want:%m/%d} 종가 없음" if want else "기준 거래일 모름" if r.get("market_time") else "시세 시각 없음")
            notes.append(f"{name} 기준 날짜 확인 못 함({why}) → 등락률을 쓰지 않음")
            drop_change(r, why)
            continue
        old = r.get("change_pct")
        if rate:
            raw = r.get("price_raw") if r.get("price_raw") is not None else r["price"]      # 12/29 [J]4: 반올림 전 값으로
            r.update(prev_close=round(base, 2), change=raw - base, change_bp=round((raw - base) * 100, 1))
        else:
            set_change(r, r["price"], base, want)
            if old is not None and abs(old - r["change_pct"]) > TOL:
                notes.append(f"{name} 기준가 보정: 출처 {old:+.2f}% → {want:%m/%d} 종가 대비 {r['change_pct']:+.2f}%")
        r["base_date"] = want.isoformat()
    return notes


# ---- 스냅샷 전체를 (값, 기준값, 기준 날짜, 시세 시각) 으로 ----
ROW_KEYS = ("global_markets", "kr_previous_close", "kr_indexes", "fx", "us_futures", "us_indexes", "us_sectors", "us_watch",
            "us_movers", "us_macro", "us_premarket", "last_week", "last_week_kr", "last_week_live", "us_week_indexes", "us_week_sectors",
            "us_week_watch", "us_week_macro")


def rows_of(snap: dict):
    """(섹션 키, 줄) 전부."""
    for k in ROW_KEYS:
        for r in (snap or {}).get(k) or []:
            if isinstance(r, dict):
                yield k, r
    for name, r in ((snap or {}).get("us_stock_quotes") or {}).items():       # {이름: 줄} 꼴 (아침 기사 속 미국 종목)
        if isinstance(r, dict):
            r.setdefault("name", name)
            yield "us_stock_quotes", r
    us = (snap or {}).get("us_last_session") or {}
    for k in ("indexes", "sectors", "bigtech"):
        for r in us.get(k) or []:
            yield f"us_last_session.{k}", r


def as_of_dt(snap: dict) -> datetime | None:
    try:
        return datetime.strptime(str((snap or {}).get("as_of", ""))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    except ValueError:
        return None


def quote_of(r: dict) -> dict:
    """줄 하나를 {value, base, base_date, ts} 로 (예전 스냅샷 줄도). 모르는 값은 None (지어내지 않음)."""
    base = r.get("prev_close") if r.get("prev_close") is not None else r.get("week_ago")
    if base is None and r.get("price") is not None and r.get("change") is not None:
        base = round(r["price"] - r["change"], 6)
    ts = r.get("price_ts") or r.get("market_time")
    if not ts and len(str(r.get("traded_at") or "")) > 10:          # 날짜만 있으면 시각은 모름
        try:
            t = datetime.fromisoformat(str(r["traded_at"]))
            ts = (t if t.tzinfo else t.replace(tzinfo=KST)).timestamp()
        except ValueError:
            ts = None
    return {"value": r.get("price"), "base": base,
            "base_date": r.get("base_date") or r.get("prev_close_date") or r.get("week_ago_date"), "ts": ts}


def normalize(snap: dict, extra_holidays=()) -> dict:
    """모든 시세 줄에 quote 를 붙임. 국내 지수의 기준 날짜는 국내 직전 거래일로 채움."""
    now = as_of_dt(snap)
    for key, r in rows_of(snap):
        q = quote_of(r)
        if not q["base_date"] and key in ("kr_indexes", "kr_previous_close") and now:
            day = str(r.get("traded_at") or "")[:10]
            ref = now.date() if key == "kr_indexes" else (date.fromisoformat(day) if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else None)
            if ref:
                q["base_date"] = previous_trading_day(ref, extra_holidays).isoformat()
        r["quote"] = q
    return snap
