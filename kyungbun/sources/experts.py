"""증권사 전문가 시각: 네이버 뉴스 검색 API에서 '○○ 연구원은 …' 처럼 전문가 발언이 인용된 기사 요약문을 모읍니다.

- NAVER API HUB (네이버 클라우드 콘솔) 의 'NAVER 검색 > 뉴스' Application 키가 필요합니다.
  (2026-07-31부터 developers.naver.com 에서는 검색 API 를 새로 신청할 수 없습니다.)
- 검색 API 의 pubDate 는 '네이버에 들어온 시각'이라 재송고·묶음 기사에서는 실제 발행일과 다를 수 있습니다.
  그래서 후보 기사마다 원문 페이지를 열어 (1) 실제 발행 시각을 확인하고 (2) 전문가 이름이 나온 원문 문장을
  quote 로 저장합니다. 발행 시각이나 원문 문장을 확인하지 못한 기사는 뺍니다 (verify).
- 브리핑에는 quote 를 요약한 한 줄만 쓰고, validate 가 숫자·방향·조건·시간 표현이 원문과 같은지 대조합니다.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import requests

from .. import freshness, numuse
from . import req_timeout, sleep as budget_sleep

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
# 투자자 주체: 사람 이름이 아님 (12/10 '외국인'을 전문가 이름으로 인식해 가짜 반복 실패)
INVESTORS = {"외국인", "기관", "개인", "기타법인", "연기금", "금융투자", "투신", "사모", "보험", "은행", "외인", "개미",
             "기관투자", "외국인투자"}
NOT_NAMES = {"이번", "오늘", "이날", "최근", "국내", "해외", "주요", "증권", "관련", "다만", "특히", "한편", "또한"} | INVESTORS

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


# 12/22 [10]: 밸류에이션 숫자 상식 범위 [실제: 사용자 전달 12/22 전문가 시각 '코스피 12개월 선행 PER 3.5배']
# 범위 표는 저장소에 이것 하나 (안정화 사례 10). 지수는 벗어나면 기사 오기·단위 착오, 개별 종목은 3~4배도 있을 수 있어 넓게
VALUATION_RANGE = {"지수": {"PER": (5.0, 40.0), "PBR": (0.3, 5.0)}, "종목": {"PER": (5.0, 100.0), "PBR": (0.2, 30.0)}}
VALUATION = re.compile(r"(?<![A-Za-z])(?P<kind>P/?E(?:R)?|P/?B(?:R)?|주가수익비율|주가순자산비율)(?P<gap>[^.\n%]{0,20}?)(?P<v>\d+(?:\.\d+)?)\s?배")
INDEX_WORD = re.compile(r"코스피|코스닥|(?:국내|한국|미국)\s?증시|S&P\s?500|나스닥|다우|지수")
SECTOR_WORD = re.compile(r"종목|상장사|기업|업종|[가-힣]+(?<!이번)(?<!다음)(?<!지난)(?<!전)주(?=[\s은는이가의도])")


def _scope(before: str, after: str) -> str:
    """배수 앞에서 가장 가까운 말이 지수면 '지수', 종목·업종이면 '종목'. 앞에 없으면 뒤에 나온 지수 이름으로."""
    from .. import usnews
    from ..collect import KR_STOCK_CODES
    names = [m.end() for m in INDEX_WORD.finditer(before)]
    stocks = [m.end() for m in SECTOR_WORD.finditer(before)] + [before.rfind(n) + len(n) for n in [*KR_STOCK_CODES, *usnews.us_names()] if n in before]
    if names or stocks:
        return "지수" if max(names, default=-1) > max(stocks, default=-1) else "종목"
    return "지수" if INDEX_WORD.search(after) else "종목"


def _named(text: str) -> bool:
    """이 문장이 스스로 무엇의 배수인지 말하는가."""
    from .. import usnews
    from ..collect import KR_STOCK_CODES
    return bool(INDEX_WORD.search(text) or SECTOR_WORD.search(text) or any(n in text for n in [*KR_STOCK_CODES, *usnews.us_names()]))


def _values(sent: str):
    """(지표, 값, 쓰임, 앞 문맥, 뒤 문맥): 지표 이름 뒤 첫 배수. 비교 배수가 값을 꾸미면 그 값도 봄 ('평균의 0.4배인 3.5배')."""
    for m in VALUATION.finditer(sent):
        use, v, after = numuse.multiple(m["gap"], sent[m.end():]), m["v"], sent[m.end():]
        yield m["kind"], v, use, sent[: m.start()], after
        n = re.match(r"인\s(\d+(?:\.\d+)?)\s?배", after)
        if use == numuse.MULTIPLE and n:
            yield m["kind"], n[1], numuse.multiple("", after[n.end():]), sent[: m.start()], after[n.end():]


def valuation_checks(text: str) -> list[tuple[str, str]]:
    """[(지수|종목|쓰임 모름, 'PER 3.5배 (상식 범위 5~40배 밖)')] 범위를 벗어난 배수만. 문장마다 무엇의 배수인지 가름.
    비교·증가 배수('평균보다 1.2배', '1.5배로 뛰었다')는 보지 않고, 지표 값인지 확실하지 않으면 '쓰임 모름' → 경고만 (numuse.multiple)."""
    out = []
    prev = ""                                          # 같은 줄의 바로 앞 문장 ("코스피는 저평가입니다. 선행 PER은 65배" - 2027-01-01)
    for sent in re.split(r"(?<=[다요])\.\s*|(\n)", text or ""):
        if not sent or sent == "\n":
            prev = "" if sent else prev
            continue
        last, prev = prev, sent
        for name, v, use, before, after in _values(sent):
            if use == numuse.MULTIPLE:
                continue
            k = name.replace("/", "").upper()
            kind = "PER" if k.startswith("PE") or k == "주가수익비율" else "PBR"
            scope = _scope(before, after)
            if scope == "종목" and last and INDEX_WORD.search(last) and not _named(before + after) and _scope(last, "") == "지수":
                scope, use = "지수", "앞 문장의 지수"            # 무엇의 배수인지 앞 문장으로만 짐작 → 경고만
            lo, hi = VALUATION_RANGE[scope][kind]
            if not lo <= float(v) <= hi:
                out.append((scope if use == numuse.VALUE else "쓰임 모름", f"{kind} {v}배 (상식 범위 {lo:g}~{hi:g}배 밖)"))
    return out


def valuation_problems(text: str, scope: str | None = None) -> list[str]:
    return [why for s, why in valuation_checks(text) if scope in (None, s)]


def known_press(source: str) -> bool:
    """12/22 [8]: 출처가 매체명(PRESS 에 있는 이름)인가. 도메인('ziksir.com')이면 False → 그 전문가 코멘트는 뺌
    [실제: 사용자 전달 12/22 전문가 출처 'ziksir.com']."""
    return bool(source) and source in set(PRESS.values())


def drop_unknown_press(views: list[dict]) -> tuple[list[dict], list[str]]:
    """(매체명을 아는 전문가 코멘트, 뺀 출처 목록)."""
    keep, dropped = [], []
    for v in views or []:
        if known_press(v.get("source", "")):
            keep.append(v)
        else:
            dropped.append(f"{v.get('firm', '')} {v.get('name', '')} ({v.get('source') or '출처 없음'})".strip())
    return keep, dropped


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
        link = it.get("link", "")
        if not known_press(press_name(it.get("originallink") or link)):
            continue                     # 12/22 [8]: 매체명을 모르는 출처(도메인)는 전문가 코멘트로 쓰지 않음
        if valuation_problems(f"{title}\n{desc}", "지수"):
            continue                     # 지수 PER 3.5배 같은 이상값이 든 발언은 쓰지 않음 (안정화 사례 10)
        val = valuation_problems(f"{title}\n{desc}")
        rows.append({**expert, "headline": title, "summary": desc,
                     **({"valuation_warnings": val} if val else {}),
                     "source": press_name(it.get("originallink") or link),
                     "link": it.get("originallink") or link,
                     "naver_link": link if NAVER_ARTICLE.match(link or "") else "",
                     "api_published_ts": ts, "published_ts": ts})
    return rows


DISPLAY_MAX = 20     # 12/24 [11]: 네이버 클라우드 공지 - 2027-01-25 16시부터 display 최대 20, sort=date 미제공


def search(query: str, client_id: str, client_secret: str, display: int = 20) -> dict:
    """네이버 뉴스 검색. 스펙 변경 전후 모두 동작하도록 display ≤ 20, sort 를 보내지 않음(정확도순)
    → 최신 기사 선별은 호출하는 쪽의 발행 시각 필터(max_age_hours)에 맡김. start·total 은 쓰지 않음."""
    from .. import naver_usage
    params = {"query": query, "display": max(1, min(int(display), DISPLAY_MAX))}
    naver_usage.record()
    r = requests.get(URL, params=params,
                     headers={"X-NCP-APIGW-API-KEY-ID": client_id, "X-NCP-APIGW-API-KEY": client_secret},
                     timeout=req_timeout())
    r.raise_for_status()
    return r.json()


NAVER_ARTICLE = re.compile(r"https?://n\.news\.naver\.com/")
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36"}
DATE_PATTERNS = [
    re.compile(r'data-date-time="(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)"'),          # 네이버 뉴스 '입력' 시각
    re.compile(r'<meta[^>]+property="article:published_time"[^>]+content="([^"]+)"'),
    re.compile(r'<meta[^>]+content="([^"]+)"[^>]+property="article:published_time"'),
    re.compile(r'"datePublished"\s*:\s*"([^"]+)"'),
]


def _page_ts(page: str) -> float | None:
    for rx in DATE_PATTERNS:
        m = rx.search(page)
        if not m:
            continue
        v = m.group(1).strip()
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:                     # 네이버 표기는 한국 시간
            dt = dt.replace(tzinfo=freshness.KST)
        return dt.timestamp()
    return None


def _body(page: str) -> str:
    m = re.search(r'id="dic_area"[^>]*>(.*?)</article>', page, re.S)
    raw = m.group(1) if m else " ".join(re.findall(r"<p[^>]*>(.*?)</p>", page, re.S))
    raw = re.sub(r"<br\s*/?>", " ", raw)
    return clean_text(raw)


def quote_sentences(body: str, name: str, limit: int = 1000) -> str:
    """원문에서 전문가 이름이 나온 문장 (+ 바로 뒤 인용 문장). 요약의 근거가 되는 원문."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+|(?<=다\.)", body) if x.strip()]
    picked: list[str] = []
    for i, sent in enumerate(sents):
        if name in sent:
            picked.append(sent)
            nxt = sents[i + 1] if i + 1 < len(sents) else ""
            if nxt and re.search(r"[\"“”']", nxt) and not find_expert(nxt):
                picked.append(nxt)
    out = ""
    for sent in dict.fromkeys(picked):          # 문장 단위로 자름 (중간에서 끊으면 대조가 틀어짐)
        if out and len(out) + len(sent) + 1 > limit:
            break
        out = f"{out} {sent}".strip()
    return out


def fetch_article(url: str) -> tuple[float | None, str]:
    r = requests.get(url, headers=BROWSER, timeout=req_timeout())
    r.raise_for_status()
    r.encoding = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else r.apparent_encoding
    return _page_ts(r.text), _body(r.text)


def verify(item: dict, fetch=None) -> str | None:
    """원문으로 발행일·인용 문장 확인. 성공하면 item 을 채우고 None, 실패하면 제외 사유."""
    fetch = fetch or fetch_article
    url = item.get("naver_link") or item.get("link")
    if not url:
        return "기사 주소 없음"
    try:
        ts, body = fetch(url)
    except Exception as e:  # noqa: BLE001
        return f"원문을 열지 못함({type(e).__name__})"
    if ts is None:
        return "원문에서 발행일을 확인할 수 없음"
    quote = quote_sentences(body, item["name"])
    if not quote:
        return "원문에서 전문가 발언 문장을 찾지 못함"
    item["published_ts"], item["quote"], item["verified_url"] = ts, quote, url
    return None


def collect(queries: list[str], client_id: str, client_secret: str, now_ts: float,
            max_age_hours: float = 16, max_items: int = 6, fetch=None) -> tuple[list[dict], list[str]]:
    """검색어별로 전문가 발언 기사를 모아, 원문으로 발행일·발언을 확인한 것만 한 사람당 최신 1건, 최대 max_items 명.

    errors 에는 수집 실패와 함께 '제외: …' 사유도 남깁니다 (검수 DM·regen 보고서에 표시).
    """
    fetch = fetch or fetch_article
    rows, errors = [], []
    for q in queries:
        try:
            rows += parse_items(search(q, client_id, client_secret))
        except Exception as e:  # noqa: BLE001
            errors.append(f"experts '{q}': {type(e).__name__}: {e}")
    rows.sort(key=lambda r: r["published_ts"] or 0, reverse=True)
    out, seen = [], set()
    for r in rows:
        key = (r["name"], r["firm"])
        if key in seen or len(out) >= max_items:
            continue
        if r["published_ts"] is None:
            errors.append(f"전문가 기사 제외: {r['firm']} {r['name']} - 검색 결과에 발행일 없음")
            continue
        if now_ts - r["published_ts"] > max_age_hours * 3600:     # 검색 날짜로 1차 거르기 (원문 열기 전)
            continue
        reason = verify(r, fetch) or (None if freshness.keep(r, now_ts, max_age_hours) else
                                      "원문 발행일 기준으로 오래됐거나 '다음 주' 같은 표현이 지금과 맞지 않음")
        if reason:
            errors.append(f"전문가 기사 제외: {r['firm']} {r['name']} - {reason}")
            continue
        seen.add(key)
        out.append(r)
    return out, errors
