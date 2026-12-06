"""한국거래소 개장일 판단."""
from __future__ import annotations

from datetime import date

import holidays


def is_trading_day(d: date, extra_holidays: list[str] | None = None) -> bool:
    if d.weekday() >= 5:  # 토, 일
        return False
    if d.isoformat() in set(extra_holidays or []):
        return False
    if (d.month, d.day) in {(12, 31), (5, 1)}:  # 연말 휴장, 근로자의 날
        return False
    return d not in holidays.KR(years=d.year)
