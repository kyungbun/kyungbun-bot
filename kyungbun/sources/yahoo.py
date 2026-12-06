"""야후 파이낸스 차트 API: 미국 지수, 환율, 선물, 원자재."""
from __future__ import annotations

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
    ("^TNX", "미국 10년물 금리(%)"),
    ("CL=F", "WTI 유가"),
    ("GC=F", "금"),
    ("BTC-USD", "비트코인(달러)"),
]
FX_SYMBOL = ("KRW=X", "원/달러 환율")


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
    ("^TNX", "미국 10년물 금리(%)"),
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


def parse_weekly(data: dict, bars: int = 5) -> dict:
    """일봉 종가로 최근 bars 거래일(약 1주) 등락률."""
    result = data["chart"]["result"][0]
    closes = [c for c in (result.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
    if len(closes) < bars + 1:
        raise ValueError("주간 비교에 필요한 일봉이 부족합니다")
    last, base = closes[-1], closes[-1 - bars]
    return {"price": last, "week_ago": base, "change": last - base, "change_pct": (last - base) / base * 100}


def weekly(symbols: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for sym, name in symbols:
        try:
            data = get_json(URL.format(symbol=sym), params={"range": "1mo", "interval": "1d"})
            # 비트코인은 주말에도 거래되므로 7일 전과 비교
            rows.append({"symbol": sym, "name": name, **parse_weekly(data, 7 if sym == "BTC-USD" else 5)})
        except Exception as e:  # noqa: BLE001
            errors.append(f"yahoo weekly {sym}: {e}")
    return rows, errors


def quotes(symbols: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for sym, name in symbols:
        try:
            q = quote(sym)
            rows.append({"symbol": sym, "name": name, **q})
        except Exception as e:  # noqa: BLE001 - 한 종목 실패가 전체를 막지 않게
            errors.append(f"yahoo {sym}: {e}")
    return rows, errors
