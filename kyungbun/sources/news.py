"""구글 뉴스 RSS 검색 (한국어). 기사 원문은 가져오지 않고 제목·언론사·링크만 씁니다."""
from __future__ import annotations

import calendar
import re
import time
from urllib.parse import quote_plus

import feedparser
import requests

from .. import freshness
from . import req_timeout, sleep as budget_sleep, UA

URL = "https://news.google.com/rss/search?q={q}+when:{w}&hl=ko&gl=KR&ceid=KR:ko"

# 12/14 [C] 무관 기사 제외 [실제: 12/13 23:25 주간 미리보기에 'VN 지수 … 전망 (Vietnam.vn)' 이 들어감]:
# 다른 나라 증시만 다룬 기사(한국·미국 시장 낱말 없음)와 그 나라 매체(.vn 등)는 뺌
FOREIGN_MARKET = re.compile(r"VN\s?-?\s?(?:지수|Index)|베트남|호치민|하노이|Sensex|센섹스|니프티|인도\s?증시|"
                            r"자카르타|인도네시아\s?증시|필리핀\s?증시|태국\s?증시|말레이시아\s?증시", re.I)
HOME_MARKET = re.compile(r"코스피|코스닥|국내\s?증시|한국\s?증시|국장|뉴욕\s?증시|미국\s?증시|미국장|S&P|나스닥|다우|"
                         r"외국인|원/달러|원·달러|FOMC|연준")
FOREIGN_SOURCE = re.compile(r"\.(?:vn|in|id|ph|th|my)$", re.I)
# 제외 매체 목록은 config.yaml news.excluded_sources 하나 (sources/grade.py, 2027-01-01 [E])
from .grade import excluded_source  # noqa: E402
NIGHT_FUTURES = re.compile(r"야간\s?선물[^\n]{0,30}?\d+(?:\.\d+)?\s?(?:%|p|포인트)|\d+(?:\.\d+)?\s?(?:%|p|포인트)[^\n]{0,15}?야간\s?선물")      # 코스피200 야간선물 수치 (CLAUDE.md 결정: 쓰지 않음)


def unrelated(item: dict) -> str:
    """한국·미국 시장과 관계없는 기사면 사유, 아니면 ''."""
    title, src = item.get("title", ""), item.get("source", "")
    if FOREIGN_SOURCE.search(src.strip()):
        return f"해외 매체({src})"
    why = excluded_source(src.strip(), item.get("link", ""), title)
    if why:
        return why
    if NIGHT_FUTURES.search(title):
        return "야간선물 수치 기사 (쓰지 않기로 한 출처)"
    if FOREIGN_MARKET.search(title) and not HOME_MARKET.search(title):
        return "다른 나라 증시 기사"
    return ""


def parse_feed(content: bytes, max_age_hours: float = 18) -> list[dict]:
    feed = feedparser.parse(content)
    now = time.time()
    rows = []
    for e in feed.entries:
        title = e.get("title", "").strip()
        source = (e.get("source") or {}).get("title", "")
        if source and title.endswith(f" - {source}"):
            title = title[: -len(f" - {source}")].strip()
        source = source.removeprefix("www.")
        published = e.get("published_parsed")
        ts = calendar.timegm(published) if published else None
        item = {"title": title, "source": source, "link": e.get("link", ""), "published_ts": ts}
        if not freshness.keep(item, now, max_age_hours):
            continue
        rows.append(item)
    return rows


RETRY_429 = (2.0, 4.0)       # 12/14 [C]: 구글 뉴스 429 [실제: 12/13 23:25 미리보기 오류] → 예산 안에서 두 번 더 시도
RETRY_AFTER_MAX = 8.0
CACHE_TTL = 300              # 브리핑 수집(collect)만 씀: 같은 검색어를 5분 안에 다시 받지 않음 (자동 속보는 캐시 안 씀)
_cache: dict[str, tuple[float, bytes]] = {}


def _fetch(url: str, get=None) -> bytes:
    get = get or requests.get
    waits = list(RETRY_429)
    while True:
        r = get(url, headers=UA, timeout=req_timeout())
        if r.status_code != 429 or not waits:
            r.raise_for_status()
            return r.content
        try:
            w = min(float(r.headers.get("Retry-After", "")), RETRY_AFTER_MAX)
        except (TypeError, ValueError):
            w = waits[0]
        waits.pop(0)
        budget_sleep(max(w, 0.5))          # 예산이 모자라면 BudgetExceeded (기다리지 않음)


def search(query: str, max_age_hours: float = 18, cache_ttl: float = 0, get=None, when: str = "1d") -> list[dict]:
    url = URL.format(q=quote_plus(query), w=when)
    hit = _cache.get(url) if cache_ttl else None
    if hit and time.time() - hit[0] < cache_ttl:
        return allowed(parse_feed(hit[1], max_age_hours))
    content = _fetch(url, get)
    if cache_ttl:
        _cache[url] = (time.time(), content)
    return allowed(parse_feed(content, max_age_hours))


def allowed(rows: list[dict]) -> list[dict]:
    """제외 매체 기사를 뺀 목록 (모든 섹션 공통: 검색 결과를 쓰는 곳은 이 함수를 지남)."""
    return [r for r in rows if not excluded_source(r.get("source", ""), r.get("link", ""), r.get("title", ""))]


def collect(queries: list[str], max_items: int, max_age_hours: float = 18) -> tuple[list[dict], list[str]]:
    seen, rows, errors = set(), [], []
    for q in queries:
        try:
            for item in search(q, max_age_hours, cache_ttl=CACHE_TTL):
                key = item["title"][:40]
                if key in seen or unrelated(item):
                    continue
                seen.add(key)
                rows.append({**item, "query": q, "collected_ts": time.time()})
        except Exception as e:  # noqa: BLE001
            errors.append(f"news '{q}': {e}")
    rows.sort(key=lambda r: r.get("published_ts") or 0, reverse=True)
    return rows[:max_items], errors
