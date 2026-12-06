"""증권사 전문가 시각: 네이버 뉴스 검색 API에서 '○○ 연구원은 …' 처럼 전문가 발언이 인용된 기사 요약문을 모읍니다.

- NAVER API HUB (네이버 클라우드 콘솔) 의 'NAVER 검색 > 뉴스' Application 키가 필요합니다.
  (2026-07-31부터 developers.naver.com 에서는 검색 API 를 새로 신청할 수 없습니다.)
- 기사 원문은 가져오지 않습니다. API 가 주는 제목·요약문(1~2문장)만 쓰고, 언론사를 표기합니다.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import requests

from . import TIMEOUT

URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"

# 전문가 직함
TITLES = r"(?:수석연구원|선임연구원|책임연구원|연구원|리서치센터장|센터장|애널리스트|전략가|팀장|본부장|이사|상무|전무|위원)"
FIRM = r"[가-힣A-Za-z0-9]{1,12}(?:증권|투자증권|금융투자|자산운용|투자|리서치|경제연구소|연구소)"
NAME = r"[가-힣]{2,4}"
# '한지영 키움증권 연구원' / '키움증권 한지영 연구원' 두 순서 모두
PATTERNS = [
    re.compile(rf"(?P<name>{NAME})\s+(?P<firm>{FIRM})\s+(?:\S+\s+)?(?P<title>{TITLES})"),
    re.compile(rf"(?P<firm>{FIRM})\s+(?P<name>{NAME})\s+(?P<title>{TITLES})"),
]
NOT_NAMES = {"이번", "오늘", "이날", "최근", "국내", "해외", "주요", "증권", "관련", "다만", "특히", "한편", "또한"}

# 언론사 도메인 -> 이름 (없으면 도메인 그대로)
PRESS = {
    "hankyung.com": "한국경제", "mk.co.kr": "매일경제", "edaily.co.kr": "이데일리", "news1.kr": "뉴스1",
    "newsis.com": "뉴시스", "yna.co.kr": "연합뉴스", "yonhapnews.co.kr": "연합뉴스", "mt.co.kr": "머니투데이",
    "fnnews.com": "파이낸셜뉴스", "sedaily.com": "서울경제", "asiae.co.kr": "아시아경제", "heraldcorp.com": "헤럴드경제",
    "chosun.com": "조선일보", "biz.chosun.com": "조선비즈", "joongang.co.kr": "중앙일보", "donga.com": "동아일보",
    "hani.co.kr": "한겨레", "khan.co.kr": "경향신문", "inews24.com": "아이뉴스24", "etoday.co.kr": "이투데이",
    "newspim.com": "뉴스핌", "infostockdaily.co.kr": "인포스탁데일리", "bizwatch.co.kr": "비즈워치",
    "thebell.co.kr": "더벨", "ajunews.com": "아주경제", "dt.co.kr": "디지털타임스", "etnews.com": "전자신문",
    "seoul.co.kr": "서울신문", "kmib.co.kr": "국민일보", "munhwa.com": "문화일보", "nocutnews.co.kr": "노컷뉴스",
    "ytn.co.kr": "YTN", "sbs.co.kr": "SBS", "mbn.co.kr": "MBN", "wowtv.co.kr": "한국경제TV",
    "einfomax.co.kr": "연합인포맥스", "sisajournal-e.com": "시사저널e", "businesspost.co.kr": "비즈니스포스트",
    "opinionnews.co.kr": "오피니언뉴스", "dnews.co.kr": "대한경제", "newstomato.com": "뉴스토마토",
}


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip()


def press_name(url: str) -> str:
    host = urlparse(url or "").netloc.lower().removeprefix("www.").removeprefix("m.")
    for domain, name in PRESS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host


def find_expert(text: str) -> dict | None:
    for p in PATTERNS:
        for m in p.finditer(text):
            if m["name"] in NOT_NAMES or m["firm"].startswith(m["name"]):
                continue
            return {"name": m["name"], "firm": m["firm"], "title": m["title"]}
    return None


def _parse_ts(value: str) -> float | None:
    """'Mon, 07 Dec 2026 07:10:00 +0900' 또는 '2026-12-07T07:10:00+09:00' -> timestamp."""
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            return parse(value).timestamp()
        except (TypeError, ValueError):
            continue
    return None


def parse_items(data: dict) -> list[dict]:
    rows = []
    for it in data.get("items", []):
        title, desc = clean_text(it.get("title")), clean_text(it.get("description"))
        expert = find_expert(desc) or find_expert(title)
        if not expert:
            continue
        ts = _parse_ts(it.get("pubDate", ""))
        rows.append({**expert, "headline": title, "summary": desc,
                     "source": press_name(it.get("originallink") or it.get("link")),
                     "link": it.get("originallink") or it.get("link", ""), "published_ts": ts})
    return rows


def search(query: str, client_id: str, client_secret: str, display: int = 30) -> dict:
    r = requests.get(URL, params={"query": query, "display": display, "sort": "date"},
                     headers={"X-NCP-APIGW-API-KEY-ID": client_id, "X-NCP-APIGW-API-KEY": client_secret},
                     timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def collect(queries: list[str], client_id: str, client_secret: str, now_ts: float,
            max_age_hours: float = 16, max_items: int = 6) -> tuple[list[dict], list[str]]:
    """검색어별로 전문가 발언 기사를 모아, 한 사람당 가장 최근 1건씩 최대 max_items 명."""
    rows, errors = [], []
    for q in queries:
        try:
            rows += parse_items(search(q, client_id, client_secret))
        except Exception as e:  # noqa: BLE001
            errors.append(f"experts '{q}': {type(e).__name__}: {e}")
    rows = [r for r in rows if r["published_ts"] and now_ts - r["published_ts"] <= max_age_hours * 3600]
    rows.sort(key=lambda r: r["published_ts"], reverse=True)
    out, seen = [], set()
    for r in rows:
        key = (r["name"], r["firm"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out[:max_items], errors
