"""야후 파이낸스 차트 API: 미국 지수, 환율, 선물, 원자재."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import json
import random
import threading
import time

import requests

from . import req_timeout, sleep as budget_sleep, UA, to_float
from ..config import DATA_DIR

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")

# ---- 요청 제한(429) 대응: 짧은 캐시 + 간격 두기 + 재시도(호스트 번갈아) + 오늘 횟수 기록 ----
CACHE_TTL = {"1d": 60, "1mo": 900, "5d": 300}     # range 별 캐시 초 (같은 실행 안에서 같은 값을 다시 받지 않게)
MIN_GAP = 0.35                                       # 야후 요청 사이 최소 간격(초)
RETRY_WAITS = (2.0, 5.0, 10.0)                       # 429 일 때 기다렸다 다시 (총 4번 시도)
STATS_FILE = DATA_DIR / "yahoo_stats.json"
_cache: dict[tuple, tuple[float, dict]] = {}
_lock = threading.Lock()
_last = [0.0]
_bad_hosts: set[str] = set()


def _stat(key: str) -> None:
    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    with _lock:
        try:
            st = json.loads(STATS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        day = st.setdefault(today, {})
        day[key] = day.get(key, 0) + 1
        st = {k: v for k, v in st.items() if k >= today[:8] + "01" or k == today}       # 이번 달만 보관
        try:
            STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATS_FILE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def stats(day=None) -> dict:
    """오늘 야후 요청 제한 기록: {"429": 맞은 횟수, "recovered": 재시도로 받은 횟수, "failed": 끝내 실패}."""
    day = (day or datetime.now(ZoneInfo("Asia/Seoul")).date()).isoformat()
    try:
        return json.loads(STATS_FILE.read_text(encoding="utf-8")).get(day, {})
    except (OSError, ValueError):
        return {}


def get_json(url: str, params: dict | None = None) -> dict:
    key = (url, tuple(sorted((params or {}).items())))
    ttl = CACHE_TTL.get((params or {}).get("range", ""), 60)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    hit429 = False
    for attempt in range(len(RETRY_WAITS) + 1):
        with _lock:
            wait = _last[0] + MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        host = HOSTS[attempt % 2] if HOSTS[1] not in _bad_hosts else HOSTS[0]
        try:
            r = requests.get(url.replace(HOSTS[0], host), params=params, headers=UA, timeout=req_timeout())
        except requests.RequestException:
            if host == HOSTS[0] or attempt >= len(RETRY_WAITS):
                raise
            _bad_hosts.add(host)              # 보조 호스트에 연결이 안 되면 이후엔 기본 호스트만
            continue
        if r.status_code == 429:
            hit429 = True
            _stat("429")
            if attempt < len(RETRY_WAITS):
                budget_sleep(RETRY_WAITS[attempt] + random.random())
                continue
            _stat("failed")
        r.raise_for_status()
        data = r.json()
        if hit429:
            _stat("recovered")
        _cache[key] = (time.time(), data)
        return data
    raise RuntimeError("unreachable")

# 아침 브리핑에 쓰는 기본 종목: (심볼, 표시 이름)
MORNING_SYMBOLS = [
    ("^GSPC", "S&P500"),
    ("^IXIC", "나스닥"),
    ("^DJI", "다우"),
    ("^SOX", "필라델피아 반도체"),
    ("^VIX", "VIX(공포지수)"),
    ("EWY", "한국 ETF(EWY)"),
    ("ES=F", "S&P500 선물"),
    ("NQ=F", "나스닥100 선물"),      # 나스닥 종합(^IXIC)과 다른 지수 → 이름으로 구분
    ("KRW=X", "원/달러 환율"),
    ("^TNX", "미국 10년물 금리"),
    ("CL=F", "WTI 유가"),
    ("GC=F", "금"),
    ("BTC-USD", "비트코인(달러)"),
]
FX_SYMBOL = ("KRW=X", "원/달러 환율")
FUTURES = [("NQ=F", "나스닥100 선물"), ("ES=F", "S&P500 선물")]   # 표시 순서
RATE_SYMBOLS = {"^TNX", "^TYX"}   # 값 자체가 금리(%)인 종목 (^TYX 30년물은 미국 채널만 씀)


def is_rate(r: dict) -> bool:
    """값 자체가 금리(%)인 줄인가. 기준을 몰라 bp 를 비운 줄도 금리다 (안정화 I)."""
    return r.get("symbol") in RATE_SYMBOLS or r.get("change_bp") is not None


def parse_chart(data: dict) -> dict:
    """range=1d 응답 기준: 현재가 regularMarketPrice, 전일 종가 previousClose(없으면 chartPreviousClose)."""
    result = data["chart"]["result"][0]
    meta = result.get("meta", {})
    closes = [c for c in (result.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
    price = to_float(meta.get("regularMarketPrice")) or (closes[-1] if closes else None)
    prev = to_float(meta.get("previousClose")) or to_float(meta.get("chartPreviousClose"))
    change = price - prev if price is not None and prev else None
    pct = change / prev * 100 if change is not None and prev else None
    return {"price": price, "prev_close": prev, "change": change, "change_pct": pct,
            "market_time": meta.get("regularMarketTime")}


def quote(symbol: str) -> dict:
    data = get_json(URL.format(symbol=symbol), params={"range": "1d", "interval": "5m"})
    return parse_chart(data)


def _bars(symbol: str, rng: str) -> list[tuple[float, float]]:
    """5분봉 [(봉 시작 시각(epoch), 종가)] - 값이 빈 봉은 버림."""
    data = get_json(URL.format(symbol=symbol), params={"range": rng, "interval": "5m"})
    r = data["chart"]["result"][0]
    ts = r.get("timestamp") or []
    closes = (r.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    return [(t, c) for t, c in zip(ts, closes) if c is not None]


def price_at(bars: list[tuple[float, float]], when: float, max_gap: float = 30 * 60) -> float | None:
    """when 시각의 값 = when 직전에 시작한 5분봉의 종가 (예: 15:30 → 15:25~15:30 봉). 30분 넘게 비었으면 None."""
    before = [(t, c) for t, c in bars if t < when]
    if not before or when - before[-1][0] > max_gap:
        return None
    return before[-1][1]


SEOUL_FX_CLOSE = (15, 30)      # 서울 외환시장 주간 종가 시각


def seoul_fx_close(day) -> float | None:
    """그날 서울 외환시장 종가(15:30 KST) 시점의 원/달러 (야후 KRW=X 5분봉)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    when = datetime(day.year, day.month, day.day, *SEOUL_FX_CLOSE, tzinfo=ZoneInfo("Asia/Seoul")).timestamp()
    return price_at(_bars(FX_SYMBOL[0], "5d"), when)


def since_us_close(symbol: str, now_ts: float) -> dict | None:
    """미국 지수 선물: 가장 최근 미국 정규장 마감(뉴욕 16:00 = 한국 06:00, 서머타임 05:00) 이후 변화.
    {'price', 'base', 'change', 'change_pct', 'base_ts'} / 계산할 수 없으면 None."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    bars = _bars(symbol, "5d")
    if not bars:
        return None
    day = datetime.fromtimestamp(now_ts, et).date()
    for _ in range(7):
        close = datetime(day.year, day.month, day.day, 16, 0, tzinfo=et).timestamp()
        if close <= now_ts and day.weekday() < 5:
            base = price_at(bars, close, max_gap=10 * 60)
            if base:
                after = [(t, c) for t, c in bars if close <= t <= now_ts]
                price = after[-1][1] if after else base
                change = price - base
                return {"price": price, "base": base, "change": change, "change_pct": change / base * 100,
                        "base_ts": close, "price_ts": after[-1][0] if after else close}
        day -= timedelta(days=1)
    return None


# 일요일 브리핑의 미국장 섹션(지난주 마지막 세션)에 쓰는 종목
US_INDEX_SYMBOLS = [
    ("^GSPC", "S&P500"),
    ("^IXIC", "나스닥"),
    ("^DJI", "다우"),
    ("^RUT", "러셀2000(중소형주)"),
    ("^SOX", "필라델피아 반도체"),
    ("^VIX", "VIX(변동성 지수)"),
    ("^TNX", "미국 10년물 금리"),
    ("DX-Y.NYB", "달러 인덱스"),
]
# S&P500 11개 업종 대표 ETF
SECTOR_SYMBOLS = [
    ("XLK", "기술"), ("XLC", "커뮤니케이션"), ("XLY", "임의소비재"), ("XLP", "필수소비재"),
    ("XLF", "금융"), ("XLV", "헬스케어"), ("XLI", "산업재"), ("XLE", "에너지"),
    ("XLB", "소재"), ("XLU", "유틸리티"), ("XLRE", "부동산"),
]
BIGTECH_SYMBOLS = [
    ("NVDA", "엔비디아"), ("AAPL", "애플"), ("MSFT", "마이크로소프트"), ("GOOGL", "알파벳"),
    ("AMZN", "아마존"), ("META", "메타"), ("AVGO", "브로드컴"), ("TSLA", "테슬라"),
]

# 주간 브리핑 '지난주 성적표'에 쓰는 종목
WEEKLY_SYMBOLS = [
    ("^KS11", "코스피"),
    ("^KQ11", "코스닥"),
    ("^GSPC", "S&P500"),
    ("^IXIC", "나스닥"),
    ("^SOX", "필라델피아 반도체"),
    ("KRW=X", "원/달러 환율"),
    ("BTC-USD", "비트코인(달러)"),
]


ALWAYS_OPEN = {"BTC-USD", "KRW=X"}   # 주말에도 값이 바뀌는 종목: 지금 시세와 7일 전 종가를 비교


def _daily(result: dict, tz) -> list[tuple]:
    """[(날짜, 종가)] - 값이 빈(None) 날은 버립니다."""
    ts = result.get("timestamp") or []
    closes = result.get("indicators", {}).get("quote", [{}])[0].get("close") or []
    return [(datetime.fromtimestamp(t, tz).date(), c) for t, c in zip(ts, closes) if c is not None]


def parse_weekly(data: dict, days: int = 7, price: float | None = None, today=None, until=None, extra=(), base_day=None) -> dict:
    """일봉 '날짜' 기준 1주 등락률: 마지막 종가(또는 price)와, 그 날짜 7일 전(없으면 그 직전 거래일) 종가 비교.
    base_day(마지막 종가 날짜) → 기준일 을 주면 7일 전 대신 그 날짜 종가와 비교 (지수: basis.week_base_day).
    그날 종가가 없으면 다른 날로 대신하지 않고 등락을 비움 (want_base_date 는 남음).

    봉 개수로 세면 휴장일·빈 값(None) 때문에 기간이 틀어지므로 날짜로 찾습니다.
    """
    result = data["chart"]["result"][0]
    tz = ZoneInfo(result.get("meta", {}).get("exchangeTimezoneName") or "UTC")
    daily = [(d, c) for d, c in _daily(result, tz) if until is None or d <= until]   # until: 과거 시점 재현용
    daily = sorted({**dict(extra), **dict(daily)}.items())           # extra: 야후 일봉에 빈 날의 종가 (다른 출처)
    if not daily:
        raise ValueError("주간 비교에 필요한 일봉이 없습니다")
    last_date, last = daily[-1]
    if price is not None:
        last, last_date = price, today or last_date
    if base_day is not None:
        want = base_day(last_date)
        week, base_close = [(d, c) for d, c in daily if want < d <= last_date], dict(daily).get(want)
        change = None if base_close is None else last - base_close
        return {"price": last, "date": last_date.isoformat(), "week_ago": base_close, "want_base_date": want.isoformat(),
                "week_ago_date": want.isoformat() if base_close is not None else None,
                "change": change, "change_pct": None if base_close is None else change / base_close * 100,
                "week_high": max(c for _, c in week), "week_low": min(c for _, c in week), "week_days": [d.isoformat() for d, _ in week]}
    target = last_date - timedelta(days=days)
    base = [(d, c) for d, c in daily if d <= target]
    if not base:
        raise ValueError("주간 비교에 필요한 일봉이 부족합니다")
    base_date, base_close = base[-1]
    # 주간 고점·저점: 1주 전 기준일 다음 날부터 마지막 날까지의 '종가' 중 최고·최저
    week = [c for d, c in daily if base_date < d <= last_date]
    if price is not None:
        week.append(price)
    return {"price": last, "date": last_date.isoformat(), "week_ago": base_close, "week_ago_date": base_date.isoformat(),
            "change": last - base_close, "change_pct": (last - base_close) / base_close * 100,
            "week_high": max(week) if week else None, "week_low": min(week) if week else None}


def weekly(symbols: list[tuple[str, str]], live: dict[str, float] | None = None,
           today=None, until=None, fill=None, base_day=None) -> tuple[list[dict], list[str]]:
    """live: 같은 메시지에서 이미 받은 시세 {심볼: 가격}. 주말에도 움직이는 종목은 이 값을 그대로 써서
    한 메시지 안에서 같은 종목 숫자가 두 가지로 나오지 않게 합니다.
    base_day(심볼, 마지막 종가 날짜) → 기준일. 주말에도 움직이는 종목(ALWAYS_OPEN)에는 쓰지 않음(7일 전 그대로).
    fill(심볼, 지금까지의 줄) → [(날짜, 종가)]: 일봉에 빈 날(마지막 거래일·기준일)을 채울 값. 더 채울 것이 없으면 []."""
    rows, errors = [], []
    for sym, name in symbols:
        try:
            data = get_json(URL.format(symbol=sym), params={"range": "1mo", "interval": "1d"})
            p = (live or {}).get(sym) if sym in ALWAYS_OPEN else None
            opts = {"price": p, "today": today if p is not None else None, "until": until}
            if base_day and sym not in ALWAYS_OPEN:
                opts["base_day"] = lambda last, sym=sym: base_day(sym, last)
            r, extra = parse_weekly(data, 7, **opts), {}
            while fill and (got := fill(sym, r)):            # 마지막 날을 채우면 기준일도 다시 정해짐
                extra.update(got)
                r = parse_weekly(data, 7, extra=extra.items(), **opts)
            r["basis"] = "실시간, 7일 전 대비" if p is not None else "종가, 1주 전 대비"
            rows.append({"symbol": sym, "name": name, **r})
        except Exception as e:  # noqa: BLE001
            errors.append(f"yahoo weekly {sym}: {e}")
    return rows, errors


FLAT_FALLBACK = {"CL=F", "BZ=F", "GC=F", "SI=F", "HG=F", "NG=F"}
_WD = "월화수목금토일"


def last_session_change(symbol: str, get=None) -> dict | None:
    """일봉 마지막 두 종가로 '마지막 거래일 등락' (12/14 [D]: 월요일 아침 선물 재개 전엔 1일 시세가 전일 종가=현재가라
    +0.00% 로 나옴 [실제: 12/14 07:58 야후 CL=F 77.20, 일봉 81.91→77.20]). 못 구하면 None."""
    data = (get or get_json)(URL.format(symbol=symbol), params={"range": "5d", "interval": "1d"})
    r = data["chart"]["result"][0]
    pts = [(t, c) for t, c in zip(r.get("timestamp") or [], ((r.get("indicators", {}).get("quote") or [{}])[0].get("close") or []))
           if c is not None]
    if len(pts) < 2:
        return None
    (_, prev), (t, last) = pts[-2], pts[-1]
    from datetime import datetime
    from zoneinfo import ZoneInfo
    d = datetime.fromtimestamp(t, ZoneInfo("America/New_York")).date()
    return {"price": last, "prev_close": prev, "change": last - prev, "change_pct": (last - prev) / prev * 100,
            "vs": f"{d.month}/{d.day}({_WD[d.weekday()]}) 마감, 전 거래일 대비"}


def daily_bars(symbol: str, get=None, tz: str = "America/New_York") -> dict:
    """{미국 동부 날짜: (종가, 수정 종가)} 최근 1개월 일봉. 수정 종가는 분배금·분할 반영(전일 대비 등락 계산용).
    tz: 날짜를 셀 시간대. 국내 종목(.KS·.KQ)은 'Asia/Seoul' (일봉 시각이 한국 09:00 = 뉴욕 전날이라
    뉴욕 날짜로 세면 하루 앞당겨짐 [실제: 12/23 005930.KS 일봉 180,800 이 뉴욕 12/22 로 잡힘])."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    data = (get or get_json)(URL.format(symbol=symbol), params={"range": "1mo", "interval": "1d"})
    r = data["chart"]["result"][0]
    q = (r.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    adj = ((r.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose")) or q
    out = {}
    for t, c, a in zip(r.get("timestamp") or [], q, adj):
        if c is not None:
            out[_dt.fromtimestamp(t, ZoneInfo(tz)).date()] = (c, a if a is not None else c)
    return out


def corporate_events(symbol: str, since_ts: float, get=None) -> dict:
    """since_ts 이후 분배금(배당) 합계와 분할 비율 {"div": 달러, "div_dates": [ts], "split": 비율(없으면 1)}.
    12/17 [G]1: EWY 12/15 분배금 16.082달러 [실제: 야후 EWY 일봉 events] → 전날 가격×등락률 검사에 반영."""
    data = (get or get_json)(URL.format(symbol=symbol), params={"range": "1mo", "interval": "1d", "events": "div|split"})
    ev = (data["chart"]["result"][0].get("events") or {})
    divs = [(float(v.get("date") or k), float(v.get("amount") or 0)) for k, v in (ev.get("dividends") or {}).items()]
    divs = [(t, a) for t, a in divs if t > since_ts]
    split = 1.0
    for k, v in (ev.get("splits") or {}).items():
        if float(v.get("date") or k) > since_ts and v.get("numerator") and v.get("denominator"):
            split *= float(v["numerator"]) / float(v["denominator"])
    return {"div": sum(a for _, a in divs), "div_dates": [t for t, _ in divs], "split": split}


def quotes(symbols: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for sym, name in symbols:
        try:
            q = quote(sym)
            if sym in RATE_SYMBOLS and q.get("change") is not None:
                # 금리는 %등락률(예: +0.8%)이 아니라 bp 변화로 (4.10%→4.15% = +5bp)
                q["change_bp"] = round(q["change"] * 100, 1)
                q["change_pct"] = None
                # 12/14 [D]: 금리 수준은 소수 둘째 자리로 (아침 '4.883%' / 주간 '4.88%' 섞임). bp 는 반올림 전 값으로 계산
                # 12/29 [J]4: 반올림 전 값을 남김 → 기준가를 바꿔 bp 를 다시 셀 때도 반올림 전 값으로
                # [실제: 12/29 07:18 미국장 마감 5.04% +1.2bp (=5.04-5.028) vs 아침 +0.8bp (=5.036-5.028, 야후 일봉)]
                q["price_raw"] = q.get("price")
                q["price"] = round(q["price"], 2) if q.get("price") is not None else None
                q["prev_close"] = round(q["prev_close"], 2) if q.get("prev_close") is not None else None
            if sym in FLAT_FALLBACK and q.get("change") == 0 and q.get("price") is not None:
                try:
                    q.update(last_session_change(sym) or {})
                except Exception as e:  # noqa: BLE001
                    errors.append(f"yahoo {sym} 일봉(마지막 거래일 등락): {e}")
            rows.append({"symbol": sym, "name": name, **q})
        except Exception as e:  # noqa: BLE001 - 한 종목 실패가 전체를 막지 않게
            errors.append(f"yahoo {sym}: {e}")
    return rows, errors


# ---- 미국 채널 (2026-12-19) ----
US_NAMES = {"AAPL": "애플", "MSFT": "마이크로소프트", "NVDA": "엔비디아", "AMZN": "아마존", "GOOGL": "알파벳",
            "META": "메타", "TSLA": "테슬라", "AVGO": "브로드컴", "TSM": "TSMC", "PLTR": "팔란티어"}


def premarket(symbol: str, et_day, get=None) -> dict | None:
    """그날(뉴욕 날짜 et_day) 프리마켓 마지막 가격과 전일 종가 대비 등락. includePrePost=true 5분봉.
    프리마켓 봉이 없거나(장 시작 전 거래 없음·주말·다른 날짜) 전일 종가가 없으면 None → 그 줄은 생략 (추측 금지)."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    data = (get or get_json)(URL.format(symbol=symbol), params={"range": "1d", "interval": "5m", "includePrePost": "true"})
    r = data["chart"]["result"][0]
    meta = r.get("meta") or {}
    pre = (meta.get("currentTradingPeriod") or {}).get("pre") or {}
    start, end = pre.get("start"), pre.get("end")
    et = ZoneInfo("America/New_York")
    if not start or not end or _dt.fromtimestamp(start, et).date() != et_day:
        return None
    closes = ((r.get("indicators", {}).get("quote") or [{}])[0].get("close")) or []
    bars = [(t, c) for t, c in zip(r.get("timestamp") or [], closes) if c is not None and start <= t < end]
    # 12/21 [실제: 월요일 22:45 us_pre 초안, 테슬라 398.29 🔺+5.92%]: 장 시작 전 1일 차트의 chartPreviousClose 는
    # '마지막 정규장(금)의 전날(목)' 종가였음 (376.03, 일봉 확인) → 정규장이 그날 전에 끝났으면 regularMarketPrice(금 종가)가 기준
    rmt = meta.get("regularMarketTime")
    if rmt and _dt.fromtimestamp(rmt, et).date() < et_day and to_float(meta.get("regularMarketPrice")):
        base = to_float(meta.get("regularMarketPrice"))
    else:
        base = to_float(meta.get("chartPreviousClose")) or to_float(meta.get("previousClose"))
    base_date = None
    if rmt and _dt.fromtimestamp(rmt, et).date() < et_day and to_float(meta.get("regularMarketPrice")):
        base_date = _dt.fromtimestamp(rmt, et).date().isoformat()     # 기준가(정규장 종가)의 뉴욕 날짜
    if not bars or not base:
        return None
    t, price = bars[-1]
    return {"price": price, "prev_close": base, "change": price - base, "change_pct": (price - base) / base * 100,
            "price_ts": t, **({"base_date": base_date} if base_date else {})}
