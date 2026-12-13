"""구글 뉴스 RSS 검색 (한국어). 기사 원문은 가져오지 않고 제목·언론사·링크만 씁니다."""
from __future__ import annotations

import calendar
import time
from urllib.parse import quote_plus

import feedparser
import requests

from .. import freshness
from . import req_timeout, sleep as budget_sleep, UA

URL = "https://news.google.com/rss/search?q={q}+when:1d&hl=ko&gl=KR&ceid=KR:ko"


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


def search(query: str, max_age_hours: float = 18) -> list[dict]:
    r = requests.get(URL.format(q=quote_plus(query)), headers=UA, timeout=req_timeout())
    r.raise_for_status()
    return parse_feed(r.content, max_age_hours)


def collect(queries: list[str], max_items: int, max_age_hours: float = 18) -> tuple[list[dict], list[str]]:
    seen, rows, errors = set(), [], []
    for q in queries:
        try:
            for item in search(q, max_age_hours):
                key = item["title"][:40]
                if key in seen:
                    continue
                seen.add(key)
                rows.append({**item, "query": q, "collected_ts": time.time()})
        except Exception as e:  # noqa: BLE001
            errors.append(f"news '{q}': {e}")
    rows.sort(key=lambda r: r.get("published_ts") or 0, reverse=True)
    return rows[:max_items], errors
