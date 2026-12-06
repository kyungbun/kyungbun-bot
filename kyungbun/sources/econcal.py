"""주요 일정 자동 수집: 경제지표 발표(나스닥 경제 캘린더) + 미국 대형주 실적 발표(나스닥 실적 캘린더) + 국내 옵션만기일.

- 나스닥 캘린더의 시각은 미국 동부 시간이라 한국 시간으로 바꿔서 날짜별로 묶습니다.
- 지표는 시장에 영향이 큰 것만 골라 한국어 이름으로 바꿉니다 (아래 KEY_EVENTS).
- 공식 API가 아니어서 형식이 바뀌면 이 부분만 빠지고, 직접 등록한 일정(/event)은 그대로 나옵니다.
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from . import TIMEOUT

ECON_URL = "https://api.nasdaq.com/api/calendar/economicevents"
EARN_URL = "https://api.nasdaq.com/api/calendar/earnings"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "application/json, text/plain, */*"}
ET, KST = ZoneInfo("America/New_York"), ZoneInfo("Asia/Seoul")
WEEKDAYS = "월화수목금토일"

FLAG = {"United States": "🇺🇸", "China": "🇨🇳", "Japan": "🇯🇵", "Euro Zone": "🇪🇺", "South Korea": "🇰🇷"}
# (나라, 지표 이름 정규식) -> 한국어 이름.  위에서부터 처음 맞는 것을 씁니다.
KEY_EVENTS = [
    ("United States", r"^Fed Interest Rate Decision$", "미국 FOMC 금리 결정"),
    ("United States", r"^FOMC Press Conference$", "파월 의장 기자회견"),
    ("United States", r"^FOMC (Meeting )?Minutes$", "FOMC 의사록 공개"),
    ("United States", r"Powell Speaks", "파월 연준 의장 발언"),
    ("United States", r"^Core CPI$", "미국 근원 소비자물가지수(CPI)"),
    ("United States", r"^CPI$", "미국 소비자물가지수(CPI)"),
    ("United States", r"^Core PPI$", "미국 근원 생산자물가지수(PPI)"),
    ("United States", r"^PPI$", "미국 생산자물가지수(PPI)"),
    ("United States", r"^Core PCE Price Index$", "미국 근원 PCE 물가"),
    ("United States", r"^PCE Price Index$", "미국 PCE 물가"),
    ("United States", r"^Nonfarm Payrolls$", "미국 비농업 고용"),
    ("United States", r"^Unemployment Rate$", "미국 실업률"),
    ("United States", r"^JOLT[sS] Job Openings$", "미국 JOLTS 구인건수"),
    ("United States", r"^Core Retail Sales$", "미국 근원 소매판매"),
    ("United States", r"^Retail Sales$", "미국 소매판매"),
    ("United States", r"^GDP$", "미국 GDP"),
    ("United States", r"^ISM Manufacturing PMI$", "미국 ISM 제조업 PMI"),
    ("United States", r"^ISM (Non-Manufacturing|Services) PMI$", "미국 ISM 서비스업 PMI"),
    ("United States", r"^CB Consumer Confidence$", "미국 소비자신뢰지수"),
    ("United States", r"^Michigan Consumer Sentiment$", "미국 미시간대 소비자심리"),
    ("South Korea", r"Interest Rate Decision", "한국은행 기준금리 결정"),
    ("South Korea", r"^GDP$", "한국 GDP"),
    ("South Korea", r"^CPI$", "한국 소비자물가지수"),
    ("South Korea", r"^Exports$", "한국 수출"),
    ("China", r"^CPI$", "중국 소비자물가지수"),
    ("China", r"^GDP$", "중국 GDP"),
    ("China", r"^Trade Balance \(USD\)$", "중국 무역수지"),
    ("Japan", r"BoJ Interest Rate Decision|^Interest Rate Decision$", "일본은행 금리 결정"),
    ("Euro Zone", r"Deposit Facility Rate|ECB Interest Rate Decision|^Interest Rate Decision$", "유럽중앙은행(ECB) 금리 결정"),
]

# 실적 발표를 꼭 챙길 미국 종목 (시가총액 기준과 별개로 항상 포함)
EARN_NAMES = {
    "NVDA": "엔비디아", "AAPL": "애플", "MSFT": "마이크로소프트", "GOOGL": "알파벳", "GOOG": "알파벳",
    "AMZN": "아마존", "META": "메타", "AVGO": "브로드컴", "TSLA": "테슬라", "MU": "마이크론", "ORCL": "오라클",
    "ADBE": "어도비", "COST": "코스트코", "NFLX": "넷플릭스", "AMD": "AMD", "TSM": "TSMC", "INTC": "인텔",
    "QCOM": "퀄컴", "JPM": "JP모건", "NKE": "나이키", "FDX": "페덱스", "CRM": "세일즈포스", "PLTR": "팔란티어",
    "ASML": "ASML", "LLY": "일라이릴리", "WMT": "월마트", "V": "비자", "MA": "마스터카드", "BRK.B": "버크셔해서웨이",
}


def _clean(s) -> str:
    return re.sub(r"\s+", " ", html.unescape(str(s or "")).replace("\xa0", " ")).strip()


def _get(url: str, day: date) -> list[dict]:
    r = requests.get(url, params={"date": day.isoformat()}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return ((r.json() or {}).get("data") or {}).get("rows") or []


def korean_name(country: str, event: str) -> str | None:
    for c, pattern, name in KEY_EVENTS:
        if c == country and re.search(pattern, event):
            return name
    return None


def parse_econ(rows: list[dict], et_day: date) -> list[dict]:
    """한 날(미국 동부 기준)의 지표 중 주요 지표만: [{"kst": datetime|None, "kst_date": date, "text": str}]"""
    picked: dict[tuple, dict] = {}
    for r in rows:
        country, event = _clean(r.get("country")), _clean(r.get("eventName"))
        name = korean_name(country, event)
        if not name:
            continue
        t = _clean(r.get("gmt"))
        if re.fullmatch(r"\d{1,2}:\d{2}", t):
            h, m = map(int, t.split(":"))
            kst = datetime(et_day.year, et_day.month, et_day.day, h, m, tzinfo=ET).astimezone(KST)
            kst_date = kst.date()
        else:
            kst, kst_date = None, et_day
        key = (kst_date, kst, name)
        item = picked.setdefault(key, {"kst": kst, "kst_date": kst_date, "name": name, "flag": FLAG.get(country, ""),
                                       "consensus": [], "previous": []})
        for field, target in (("consensus", "consensus"), ("previous", "previous")):
            v = _clean(r.get(field))
            if v and v not in item[target]:
                item[target].append(v)
    out = []
    for it in picked.values():
        extra = []
        if it["consensus"]:
            extra.append("예상 " + "·".join(it["consensus"]))
        if it["previous"]:
            extra.append("이전 " + "·".join(it["previous"]))
        when = it["kst"].strftime("%H:%M ") if it["kst"] else ""
        text = f"{when}{it['flag']} {it['name']}" + (f" ({', '.join(extra)})" if extra else "")
        out.append({"kst": it["kst"], "kst_date": it["kst_date"], "text": text.strip()})
    return out


def _cap(r: dict) -> float:
    try:
        return float(_clean(r.get("marketCap")).replace("$", "").replace(",", ""))
    except ValueError:
        return 0.0


def parse_earnings(rows: list[dict], et_day: date, min_cap_billion: float = 100, max_items: int = 6) -> list[dict]:
    """미국 대형주 실적 발표. 장 마감 후 발표는 한국 시간으로 다음 날 새벽이라 그 날짜에 넣습니다."""
    big = [r for r in rows if _clean(r.get("symbol")) in EARN_NAMES or _cap(r) >= min_cap_billion * 1e9]
    big.sort(key=_cap, reverse=True)
    out = []
    for r in big[:max_items]:
        sym = _clean(r.get("symbol"))
        name = EARN_NAMES.get(sym) or re.sub(r",? (Inc|Corp|Corporation|Ltd|Limited|plc|N\.V\.|Co)\.?$", "",
                                             _clean(r.get("name")))
        timing = _clean(r.get("time"))
        if timing == "time-after-hours":
            kst_date, when = et_day + timedelta(days=1), "새벽, 미국 장 마감 후"
        elif timing == "time-pre-market":
            kst_date, when = et_day, "저녁, 미국 장 시작 전"
        else:
            kst_date, when = et_day, "미국 시간 미정"
        eps = _clean(r.get("epsForecast"))
        text = f"🇺🇸 {name}({sym}) 실적 발표 ({when}" + (f", 예상 EPS {eps}" if eps else "") + ")"
        out.append({"kst": None, "kst_date": kst_date, "text": text})
    return out


def kr_option_expiry(start: date, end: date, is_trading_day) -> list[dict]:
    """국내 옵션만기일: 매월 둘째 목요일 (휴장이면 앞 거래일). 3·6·9·12월은 선물·옵션 동시만기."""
    out, seen = [], set()
    d = start.replace(day=1)
    while d <= end:
        first_thu = d + timedelta(days=(3 - d.weekday()) % 7)
        exp = first_thu + timedelta(days=7)
        while not is_trading_day(exp):
            exp -= timedelta(days=1)
        if start <= exp <= end and exp not in seen:
            seen.add(exp)
            label = "선물·옵션 동시만기일" if exp.month in (3, 6, 9, 12) else "옵션만기일"
            out.append({"kst": None, "kst_date": exp, "text": f"🇰🇷 국내 {label}"})
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def collect(start: date, end: date, is_trading_day, min_cap_billion: float = 100,
            earnings_per_day: int = 6) -> tuple[list[dict], list[str]]:
    """한국 날짜 start~end 사이 일정. 미국 동부 날짜는 하루 앞부터 조회해 경계 일정을 놓치지 않습니다."""
    items, errors = [], []
    d = start - timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:
            try:
                items += parse_econ(_get(ECON_URL, d), d)
            except Exception as e:  # noqa: BLE001
                errors.append(f"econ calendar {d}: {type(e).__name__}: {e}")
            try:
                items += parse_earnings(_get(EARN_URL, d), d, min_cap_billion, earnings_per_day)
            except Exception as e:  # noqa: BLE001
                errors.append(f"earnings calendar {d}: {type(e).__name__}: {e}")
        d += timedelta(days=1)
    items += kr_option_expiry(start, end, is_trading_day)
    return [i for i in items if start <= i["kst_date"] <= end], errors


def group(items: list[dict], manual: list[dict] | None = None) -> list[dict]:
    """자동 일정 + 직접 등록한 일정(events.between 형식)을 날짜별로 합칩니다. 직접 등록한 일정이 먼저."""
    days: dict[str, list[str]] = {}
    for m in manual or []:
        days.setdefault(m["date"], []).extend(m["items"])
    for it in sorted(items, key=lambda i: (i["kst_date"], i["kst"] is None, i["kst"] or datetime.min.replace(tzinfo=KST))):
        bucket = days.setdefault(it["kst_date"].isoformat(), [])
        if it["text"] not in bucket:
            bucket.append(it["text"])
    return [{"date": k, "weekday": WEEKDAYS[date.fromisoformat(k).weekday()], "items": v} for k, v in sorted(days.items())]
