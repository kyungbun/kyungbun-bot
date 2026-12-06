"""네이버 증권(모바일) 공개 API: 국내 지수, 투자자별 수급, 상승/하락/시총 순위.

네이버가 응답 형식을 바꾸면 필드 이름이 달라질 수 있어 여러 후보 이름을 차례로 찾습니다.
`python -m kyungbuni check` 로 서버에서 정상 동작을 확인하세요.
"""
from __future__ import annotations

from . import get_json, to_float

BASE = "https://m.stock.naver.com/api"


def _pick(d: dict, *names):
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    return None


def _signed_change(d: dict) -> float | None:
    """네이버는 등락 '폭'을 부호 없이 주고 방향을 따로 주는 경우가 있어 방향으로 부호를 맞춥니다."""
    change = to_float(_pick(d, "compareToPreviousClosePrice", "compareToPreviousPrice"))
    if change is None:
        return None
    direction = _pick(d, "compareToPreviousPrice")
    code = ""
    if isinstance(direction, dict):
        code = str(direction.get("code") or direction.get("name") or "")
    if code in ("4", "5", "FALLING", "LOWER_LIMIT") and change > 0:
        change = -change
    return change


def parse_index_basic(d: dict, code: str) -> dict:
    price = to_float(_pick(d, "closePrice", "nowPrice", "currentPrice"))
    pct = to_float(_pick(d, "fluctuationsRatio", "fluctuationRatio"))
    change = _signed_change(d)
    if pct is not None and change is not None and (pct < 0) != (change < 0) and change != 0:
        change = -change
    return {
        "code": code,
        "name": _pick(d, "stockName", "indexName") or code,
        "price": price,
        "change": change,
        "change_pct": pct,
        "market_status": _pick(d, "marketStatus"),
        "traded_at": _pick(d, "localTradedAt", "tradedAt"),
    }


def index_basic(code: str) -> dict:
    """code: KOSPI / KOSDAQ / KPI200"""
    return parse_index_basic(get_json(f"{BASE}/index/{code}/basic"), code)


def parse_index_trend(d: dict | list) -> dict:
    if isinstance(d, list):
        d = d[0] if d else {}
    return {
        "date": _pick(d, "bizdate", "localTradedAt"),
        "개인(억원)": to_float(_pick(d, "personalValue", "individualValue")),
        "외국인(억원)": to_float(_pick(d, "foreignValue", "foreignerValue")),
        "기관(억원)": to_float(_pick(d, "institutionalValue", "institutionValue")),
    }


def index_trend(code: str) -> dict:
    """투자자별 순매수(억원)."""
    return parse_index_trend(get_json(f"{BASE}/index/{code}/trend"))


def parse_ranking(d: dict | list, stocks_only: bool = True) -> list[dict]:
    """stocks_only: ETF·ETN·우선주는 빼고 보통주만 (하락장엔 인버스 상품이 상승률 상위를 다 차지함)."""
    items = d.get("stocks", d.get("result", [])) if isinstance(d, dict) else d
    rows = []
    for s in items or []:
        if stocks_only and s.get("stockEndType") not in (None, "", "stock"):
            continue
        code = str(_pick(s, "itemCode", "code") or "")
        if stocks_only and len(code) == 6 and not code.endswith("0"):  # 우선주(005935 등) 제외
            continue
        rows.append({
            "name": _pick(s, "stockName", "itemName", "name"),
            "code": _pick(s, "itemCode", "reutersCode", "code"),
            "price": to_float(_pick(s, "closePrice", "nowPrice")),
            "change_pct": to_float(_pick(s, "fluctuationsRatio", "fluctuationRatio")),
            "trading_value_million_krw": to_float(_pick(s, "accumulatedTradingValue")),  # 백만원
            "market_cap": _pick(s, "marketValueHangeul", "marketValue"),
        })
    return [r for r in rows if r["name"]]


def ranking(kind: str, market: str, size: int = 15) -> list[dict]:
    """kind: up(상승률) / down(하락률) / marketValue(시총) / quantTop(거래량)"""
    # ETF·ETN 을 걸러내도 size 개가 남도록 넉넉히 받아옵니다.
    data = get_json(f"{BASE}/stocks/{kind}/{market}", params={"page": 1, "pageSize": 100})
    return parse_ranking(data)[:size]
