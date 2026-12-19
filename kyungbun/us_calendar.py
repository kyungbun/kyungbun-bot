"""미국(NYSE) 개장일·정규장 시각 판단. 시각 계산은 모두 뉴욕 시간(ET) 기준 → 서머타임 자동 반영."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import holidays

ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")
OPEN, CLOSE, EARLY_CLOSE = time(9, 30), time(16, 0), time(13, 0)


def is_us_trading_day(d: date, extra_holidays: list[str] | None = None) -> bool:
    if d.weekday() >= 5 or d.isoformat() in set(extra_holidays or []):
        return False
    return d not in holidays.NYSE(years=d.year)


def previous_us_trading_day(d: date, extra: list[str] | None = None) -> date:
    p = d - timedelta(days=1)
    while not is_us_trading_day(p, extra):
        p -= timedelta(days=1)
    return p


def next_us_trading_day(d: date, extra: list[str] | None = None) -> date:
    n = d + timedelta(days=1)
    while not is_us_trading_day(n, extra):
        n += timedelta(days=1)
    return n


def is_early_close(d: date, extra_early: list[str] | None = None) -> bool:
    """13:00 조기 폐장: 추수감사절 다음 날, 거래일인 7/3·12/24 + config 지정일."""
    if not is_us_trading_day(d):
        return False
    if d.isoformat() in set(extra_early or []):
        return True
    thanksgiving = [k for k, v in holidays.NYSE(years=d.year).items() if "Thanksgiving" in v]
    if thanksgiving and d == thanksgiving[0] + timedelta(days=1):
        return True
    return (d.month, d.day) in {(7, 3), (12, 24)}


def session_kst(d: date, extra_early: list[str] | None = None) -> tuple[datetime, datetime]:
    """ET 날짜 d 정규장의 (개장, 마감) 한국 시간."""
    close = EARLY_CLOSE if is_early_close(d, extra_early) else CLOSE
    return (datetime.combine(d, OPEN, ET).astimezone(KST), datetime.combine(d, close, ET).astimezone(KST))


def last_closed_session(now: datetime, extra: list[str] | None = None, extra_early: list[str] | None = None) -> date:
    """now 시점에 이미 마감된 가장 최근 정규장 (ET 날짜)."""
    d = now.astimezone(ET).date()
    while True:
        if is_us_trading_day(d, extra) and session_kst(d, extra_early)[1] <= now.astimezone(KST):
            return d
        d -= timedelta(days=1)


def is_dst(d: date) -> bool:
    return bool(datetime.combine(d, time(12), ET).dst())


def kst_hm(d: date, t: time) -> str:
    """ET 날짜·시각을 한국 시각 문자열로: '23:30' (다음 날이면 '익일 05:00' 대신 날짜 포함)."""
    k = datetime.combine(d, t, ET).astimezone(KST)
    return k.strftime("%H:%M") if k.date() == d else f"{k.month}/{k.day} {k:%H:%M}"


# ---- 아래는 브리핑 문구용 보조 (위 판단 함수는 그대로) ----
HOLIDAY_KO = {"New Year's Day": "새해 첫날", "Martin Luther King Jr. Day": "마틴 루서 킹 데이",
              "Washington's Birthday": "대통령의 날", "Good Friday": "성금요일", "Memorial Day": "메모리얼 데이",
              "Juneteenth National Independence Day": "준틴스", "Independence Day": "독립기념일", "Labor Day": "노동절",
              "Thanksgiving Day": "추수감사절", "Christmas Day": "크리스마스"}


def closed_reason(d: date, extra_holidays: list[str] | None = None) -> str:
    """휴장 사유 ('주말', '크리스마스 대체 휴일', 'config 지정 휴장'). 개장일이면 ''."""
    if is_us_trading_day(d, extra_holidays):
        return ""
    if d.weekday() >= 5:
        return "주말"
    name = holidays.NYSE(years=d.year).get(d)
    if not name:
        return "휴장일 지정"
    observed = "(observed)" in name
    base = name.replace(" (observed)", "").strip()
    return HOLIDAY_KO.get(base, base) + (" 대체 휴일" if observed else "")
