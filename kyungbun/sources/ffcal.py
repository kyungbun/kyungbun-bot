"""보조 경제 캘린더 (ForexFactory 주간 JSON). 나스닥 캘린더가 그날 빈 응답을 줄 때만 대신 씁니다.

각 일정 시각이 '2026-12-08T20:30:00-05:00'처럼 시간대(오프셋)까지 붙어 있어 날짜 해석이 확실합니다.
이번 주(일~토)와 다음 주 파일만 제공됩니다.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests

from . import TIMEOUT

URLS = ["https://nfs.faireconomy.media/ff_calendar_thisweek.json",
        "https://nfs.faireconomy.media/ff_calendar_nextweek.json"]
ET, KST = ZoneInfo("America/New_York"), ZoneInfo("Asia/Seoul")
COUNTRY = {"USD": "United States", "CNY": "China", "JPY": "Japan", "EUR": "Euro Zone", "KRW": "South Korea"}
# (통화, 제목 정규식) -> 나스닥 지표 이름 (econcal.KEY_EVENTS 로 한국어 이름을 붙이기 위해)
TITLES = [
    ("USD", r"^Federal Funds Rate$", "Fed Interest Rate Decision"),
    ("USD", r"^FOMC Press Conference$", "FOMC Press Conference"),
    ("USD", r"^FOMC Meeting Minutes$", "FOMC Minutes"),
    ("USD", r"^Core CPI m/m$", "Core CPI"),
    ("USD", r"^CPI (m/m|y/y)$", "CPI"),
    ("USD", r"^Core PPI m/m$", "Core PPI"),
    ("USD", r"^PPI m/m$", "PPI"),
    ("USD", r"^Core PCE Price Index m/m$", "Core PCE Price Index"),
    ("USD", r"^Non-Farm Employment Change$", "Nonfarm Payrolls"),
    ("USD", r"^Unemployment Rate$", "Unemployment Rate"),
    ("USD", r"^Unemployment Claims$", "Initial Jobless Claims"),
    ("USD", r"^JOLTS Job Openings$", "JOLTs Job Openings"),
    ("USD", r"^Core Retail Sales m/m$", "Core Retail Sales"),
    ("USD", r"^Retail Sales m/m$", "Retail Sales"),
    ("USD", r"^(Advance|Prelim|Final) GDP q/q$", "GDP"),
    ("USD", r"^ISM Manufacturing PMI$", "ISM Manufacturing PMI"),
    ("USD", r"^ISM Services PMI$", "ISM Services PMI"),
    ("USD", r"^CB Consumer Confidence$", "CB Consumer Confidence"),
    ("USD", r"UoM Consumer Sentiment$", "Michigan Consumer Sentiment"),
    ("CNY", r"^CPI y/y$", "CPI"),
    ("CNY", r"^GDP q/y$", "GDP"),
    ("CNY", r"^USD-Denominated Trade Balance$", "Trade Balance (USD)"),
    ("JPY", r"^BOJ Policy Rate$", "BoJ Interest Rate Decision"),
    ("EUR", r"^Main Refinancing Rate$", "ECB Interest Rate Decision"),
]


def fetch() -> list[dict]:
    rows = []
    for url in URLS:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT)
            r.raise_for_status()
            rows += r.json() or []
        except Exception:  # noqa: BLE001 - 다음 주 파일은 주 후반에만 있는 등 없을 수 있음
            continue
    return rows


def to_nasdaq_rows(rows: list[dict], et_day: date) -> list[dict]:
    """미국 동부 날짜 et_day 의 일정을 나스닥 응답과 같은 모양으로 (econcal.parse_econ 에 그대로 넣기 위해)."""
    out = []
    for e in rows:
        cur, title = e.get("country"), str(e.get("title", "")).strip()
        name = next((n for c, rx, n in TITLES if c == cur and re.search(rx, title)), None)
        if not name or cur not in COUNTRY:
            continue
        try:
            when = datetime.fromisoformat(str(e.get("date"))).astimezone(ET)
        except ValueError:
            continue
        if when.date() != et_day:
            continue
        timed = not (when.hour == 0 and when.minute == 0)     # 00:00 은 '하루 종일/시각 미정'
        out.append({"gmt": when.strftime("%H:%M") if timed else "", "country": COUNTRY[cur], "eventName": name,
                    "consensus": e.get("forecast") or "", "previous": e.get("previous") or ""})
    return out
