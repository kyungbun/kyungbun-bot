"""보조 경제 캘린더 (ForexFactory 주간 JSON). 나스닥 캘린더가 그날 빈 응답을 줄 때만 대신 씁니다.

각 일정 시각이 '2026-12-08T20:30:00-05:00'처럼 시간대(오프셋)까지 붙어 있어 날짜 해석이 확실합니다.
이번 주(일~토)와 다음 주 파일만 제공됩니다.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests

from . import req_timeout, sleep as budget_sleep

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
    ("USD", r"^New Home Sales$", "New Home Sales"),        # [실제: ff_calendar_thisweek 12/23 10:00 ET]
    ("CNY", r"^CPI y/y$", "CPI"),
    ("CNY", r"^GDP q/y$", "GDP"),
    ("CNY", r"^USD-Denominated Trade Balance$", "Trade Balance (USD)"),
    ("JPY", r"^BOJ Policy Rate$", "BoJ Interest Rate Decision"),
    ("EUR", r"^Main Refinancing Rate$", "ECB Interest Rate Decision"),
]


CACHE_FRESH = 30 * 60          # 이 안이면 다시 받지 않음 (ForexFactory 는 자주 받으면 막음 - 12/10 22:30 빈 응답)
CACHE_KEEP = 8 * 24 * 3600     # 받기 실패하면 이 안의 마지막 값 사용 (예상치·전년비/전월비 구분용)


def _cache_file():
    from ..config import DATA_DIR
    return DATA_DIR / "ff_cache.json"


def _load_cache() -> dict:
    import json
    try:
        return json.loads(_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(rows: list[dict]) -> None:
    import json
    import time
    try:
        f = _cache_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"ts": time.time(), "rows": rows}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _download() -> list[dict]:
    rows = []
    for url in URLS:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=req_timeout())
            r.raise_for_status()
            rows += r.json() or []
        except Exception:  # noqa: BLE001 - 다음 주 파일은 주 후반에만 있는 등 없을 수 있음
            continue
    return rows


def fetch() -> list[dict]:
    """30분 안에 받은 값이 있으면 그대로, 아니면 새로 받고, 실패(빈 응답 포함)하면 최근 8일 안의 저장값."""
    import time
    c = _load_cache()
    age = time.time() - float(c.get("ts") or 0)
    if c.get("rows") and age < CACHE_FRESH:
        return c["rows"]
    rows = _download()
    if rows:
        _save_cache(rows)
        return rows
    return c.get("rows") or [] if age < CACHE_KEEP else []


def _plain(v) -> str:
    """부등호 제거: ForexFactory 'BOJ Policy Rate' 예상 '<1.50%'·이전 '<1.25%' [실제: 12/15 16:5x 조회] → '1.50%'
    (나스닥은 같은 지표를 1.50%·1.25% 로 줌, 12/15 [E] 브리핑마다 표기가 달랐음)."""
    return str(v or "").strip().lstrip("<>≤≥ ").strip()


def covers(rows: list[dict], et_day: date) -> bool:
    """ForexFactory 응답에 그 미국 동부 날짜의 일정이 (나라 상관없이) 하나라도 있나 = 그날을 다루는 주간 자료인가.
    다루는 날인데 미국 대상 지표가 없으면 '수집 실패'가 아니라 '그날 대상 지표 없음' (12/20: 12/21 월요일)."""
    for e in rows or []:
        try:
            if datetime.fromisoformat(str(e.get("date"))).astimezone(ET).date() == et_day:
                return True
        except ValueError:
            continue
    return False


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
                    "consensus": _plain(e.get("forecast")), "previous": _plain(e.get("previous")), "ff_title": title})
    return out
