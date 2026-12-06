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


def quotes(symbols: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for sym, name in symbols:
        try:
            q = quote(sym)
            rows.append({"symbol": sym, "name": name, **q})
        except Exception as e:  # noqa: BLE001 - 한 종목 실패가 전체를 막지 않게
            errors.append(f"yahoo {sym}: {e}")
    return rows, errors
