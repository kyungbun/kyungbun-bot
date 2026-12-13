"""연준(FOMC) 회의 일정: federalreserve.gov 공식 달력에서 금리 결정일(회의 둘째 날, 미국 동부 기준)을 가져옵니다.

나스닥 캘린더의 FOMC 날짜를 이 공식 일정과 맞춰 봅니다(econcal.collect).
"""
from __future__ import annotations

import re
from datetime import date

import requests

from . import req_timeout, sleep as budget_sleep

URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
MONTHS = {m[:3]: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"], 1)}


def parse(html: str) -> set[date]:
    """'2026 FOMC Meetings' 블록마다 월·날짜('27-28', '17-18*', 'Oct/Nov 31-1')를 읽어 결정일 집합으로."""
    out: set[date] = set()
    parts = re.split(r"(\d{4}) FOMC Meetings", html)
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), parts[i + 1]
        for month, days in re.findall(
                r'fomc-meeting__month[^>]*>\s*<strong>([A-Za-z/]+)</strong>.*?fomc-meeting__date[^>]*>\s*([\d\-–]+)',
                body, flags=re.S):
            names = [m[:3] for m in month.split("/") if m[:3] in MONTHS]
            nums = [int(x) for x in re.split(r"[-–]", days) if x]
            if not names or not nums:
                continue
            last_month = MONTHS[names[-1]]
            try:
                out.add(date(year, last_month, nums[-1]))
            except ValueError:
                continue
    return out


def decision_days() -> set[date]:
    r = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=req_timeout())
    r.raise_for_status()
    days = parse(r.text)
    if not days:
        raise ValueError("FOMC 일정 형식을 읽지 못했습니다")
    return days
