"""한국거래소 개장일 판단."""
from __future__ import annotations

from datetime import date, timedelta

import holidays


def is_trading_day(d: date, extra_holidays: list[str] | None = None) -> bool:
    if d.weekday() >= 5:  # 토, 일
        return False
    if d.isoformat() in set(extra_holidays or []):
        return False
    if (d.month, d.day) in {(12, 31), (5, 1)}:  # 연말 휴장, 근로자의 날
        return False
    return d not in holidays.KR(years=d.year)


def previous_trading_day(d: date, extra_holidays: list[str] | None = None) -> date:
    """d 이전의 가장 가까운 개장일."""
    p = d - timedelta(days=1)
    while not is_trading_day(p, extra_holidays):
        p -= timedelta(days=1)
    return p


def next_trading_day(d: date, extra_holidays: list[str] | None = None) -> date:
    """d 다음의 가장 가까운 개장일 (금요일 → 월요일, 공휴일 전날 → 다음 개장일)."""
    n = d + timedelta(days=1)
    while not is_trading_day(n, extra_holidays):
        n += timedelta(days=1)
    return n
