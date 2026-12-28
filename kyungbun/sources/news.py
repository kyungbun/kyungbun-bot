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
# 12/15 [E]: 연예·스포츠 등 비경제 매체 제외 [실제: 12/15 아침 체크포인트가 '야간선물 0.94% 하락 (톱스타뉴스)' 인용]
NON_ECON_SOURCE = re.compile(r"톱스타|스타뉴스|스타투데이|스포츠|OSEN|엑스포츠|마이데일리|텐아시아|뉴스엔|iMBC\s?연예|"
                             r"연예|엔터|디스패치|bntnews|싱글리스트|티브이데일리|TV리포트|STARNEWS", re.I)


# 12/17 [G]3: 같은 목록을 기사·전문가 시각·본문 검증 모든 곳에 적용. 전문가 출처는 도메인으로 오기도 함
# [실제: 12/17 12:30 전문가 시각 출처 'topstarnews.net']
NON_ECON_DOMAIN = re.compile(r"topstarnews|starnews|stoo\.com|osen|xportsnews|mydaily|tenasia|newsen|dispatch|sportsseoul|"
                             r"sportschosun|sportsworldi|sports\.|spotvnews|isplus|tvdaily|tvreport|slist|bntnews|entertain", re.I)
# 12/17 [G]2: 가상자산 위주 매체는 증시 사건 근거에서 제외 (가상자산 기사 자체는 남김)
# [실제: 12/17 아침 '애플과 마이크론 85억달러 계약' 출처 이코노미블록]. 매체 성격은 이름 기준 판단 (확인 못 함)
CRYPTO_SOURCE = re.compile(r"이코노미블록|economyblock|블록미디어|blockmedia|코인데스크|coindesk|디센터|decenter|토큰포스트|"
                           r"tokenpost|코인니스|coinness|블루밍비트|bloomingbit|코인리더스|블록체인투데이|비트코인뉴스", re.I)
CRYPTO_TOPIC = re.compile(r"비트코인|가상자산|가상화폐|암호화폐|코인|이더리움|블록체인|스테이블", re.I)


# 12/28 [I]1: 톱뉴스(seoultopnews.kr)·호주 톱뉴스(topdigital.com.au) [실제: 12/28 구글 뉴스 검색 - 같은 날 드라마 시청률·날씨·
# 구청 보도자료·'[오늘 증시 전망]'을 함께 내는 종합 매체, 트럼프가 공화당 의원들에게 보낸 메시지를 '백악관 경고'로 바꿔 씀
# (같은 사건: 연합뉴스·뉴스핌·한국경제 '트럼프, 與의원들에 … 경고')] → 시황·사건 근거 매체에서 뺌
LOW_SOURCE = re.compile(r"^(?:호주\s?)?톱뉴스$")
LOW_DOMAIN = re.compile(r"seoultopnews\.kr|topdigital\.com\.au", re.I)


def excluded_source(src: str, url: str = "", title: str = "") -> str:
    """모든 섹션 공통 제외 매체: 사유, 아니면 ''."""
    s = f"{src or ''} {url or ''}".strip()
    if NON_ECON_SOURCE.search(src or "") or NON_ECON_DOMAIN.search(s):
        return f"비경제 매체({src or url})"
    if LOW_SOURCE.match((src or "").strip()) or LOW_DOMAIN.search(s):
        return f"종합·연예 혼합 매체({src or url}) - 시황·사건 근거 제외"
    if CRYPTO_SOURCE.search(s) and not CRYPTO_TOPIC.search(title or ""):
        return f"가상자산 위주 매체({src or url}) - 증시 사건 근거 제외"
    return ""


def unrelated(item: dict) -> str:
    """한국·미국 시장과 관계없는 기사면 사유, 아니면 ''."""
    title, src = item.get("title", ""), item.get("source", "")
    if FOREIGN_SOURCE.search(src.strip()):
        return f"해외 매체({src})"
    why = excluded_source(src.strip(), item.get("link", ""), title)
    if why:
        return why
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
        return parse_feed(hit[1], max_age_hours)
    content = _fetch(url, get)
    if cache_ttl:
        _cache[url] = (time.time(), content)
    return parse_feed(content, max_age_hours)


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
