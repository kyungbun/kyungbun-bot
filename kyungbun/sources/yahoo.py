"""야후 파이낸스 차트 API: 미국 지수, 환율, 선물, 원자재."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import get_json, to_float

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

# 아침 브리핑에 쓰는 기본 종목: (심볼, 표시 이름)
MORNING_SYMBOLS = [
    ("^GSPC", "S&P500"),
    ("^IXIC", "나스닥"),
    ("^DJI", "다우"),
    ("^SOX", "필라델피아 반도체"),
    ("^VIX", "VIX(공포지수)"),
    ("EWY", "한국 ETF(EWY)"),
    ("ES=F", "S&P500 선물"),
    ("NQ=F", "나스닥 선물"),
    ("KRW=X", "원/달러 환율"),
    ("^TNX", "미국 10년물 금리"),
    ("CL=F", "WTI 유가"),
    ("GC=F", "금"),
    ("BTC-USD", "비트코인(달러)"),
]
FX_SYMBOL = ("KRW=X", "원/달러 환율")
RATE_SYMBOLS = {"^TNX"}   # 값 자체가 금리(%)인 종목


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


# 일요일 브리핑 '금요일 미국장'에 쓰는 종목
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


def parse_weekly(data: dict, days: int = 7, price: float | None = None, today=None, until=None) -> dict:
    """일봉 '날짜' 기준 1주 등락률: 마지막 종가(또는 price)와, 그 날짜 7일 전(없으면 그 직전 거래일) 종가 비교.

    봉 개수로 세면 휴장일·빈 값(None) 때문에 기간이 틀어지므로 날짜로 찾습니다.
    """
    result = data["chart"]["result"][0]
    tz = ZoneInfo(result.get("meta", {}).get("exchangeTimezoneName") or "UTC")
    daily = [(d, c) for d, c in _daily(result, tz) if until is None or d <= until]   # until: 과거 시점 재현용
    if not daily:
        raise ValueError("주간 비교에 필요한 일봉이 없습니다")
    last_date, last = daily[-1]
    if price is not None:
        last, last_date = price, today or last_date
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
           today=None, until=None) -> tuple[list[dict], list[str]]:
    """live: 같은 메시지에서 이미 받은 시세 {심볼: 가격}. 주말에도 움직이는 종목은 이 값을 그대로 써서
    한 메시지 안에서 같은 종목 숫자가 두 가지로 나오지 않게 합니다."""
    rows, errors = [], []
    for sym, name in symbols:
        try:
            data = get_json(URL.format(symbol=sym), params={"range": "1mo", "interval": "1d"})
            p = (live or {}).get(sym) if sym in ALWAYS_OPEN else None
            r = parse_weekly(data, 7, price=p, today=today if p is not None else None, until=until)
            r["basis"] = "실시간, 7일 전 대비" if p is not None else "종가, 1주 전 대비"
            rows.append({"symbol": sym, "name": name, **r})
        except Exception as e:  # noqa: BLE001
            errors.append(f"yahoo weekly {sym}: {e}")
    return rows, errors


def quotes(symbols: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for sym, name in symbols:
        try:
            q = quote(sym)
            if sym in RATE_SYMBOLS and q.get("change") is not None:
                # 금리는 %등락률(예: +0.8%)이 아니라 bp 변화로 (4.10%→4.15% = +5bp)
                q["change_bp"] = round(q["change"] * 100, 1)
                q["change_pct"] = None
            rows.append({"symbol": sym, "name": name, **q})
        except Exception as e:  # noqa: BLE001 - 한 종목 실패가 전체를 막지 않게
            errors.append(f"yahoo {sym}: {e}")
    return rows, errors
