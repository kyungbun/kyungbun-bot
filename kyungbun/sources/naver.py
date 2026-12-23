"""네이버 증권(모바일) 공개 API: 국내 지수, 투자자별 수급, 상승/하락/시총 순위.

네이버가 응답 형식을 바꾸면 필드 이름이 달라질 수 있어 여러 후보 이름을 차례로 찾습니다.
`python -m kyungbun check` 로 서버에서 정상 동작을 확인하세요.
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
        **({"session": d["marketSessionType"]} if d.get("marketSessionType") else {}),        # 12/23 [1] regular/afterMarket
        **({"exchange": d["stockExchangeType"]["code"]}
           if isinstance(d.get("stockExchangeType"), dict) and d["stockExchangeType"].get("code") else {}),
    }


def index_basic(code: str) -> dict:
    """code: KOSPI / KOSDAQ / KPI200"""
    return parse_index_basic(get_json(f"{BASE}/index/{code}/basic"), code)


def stock_basic(code: str) -> dict:
    """종목 현재가 (예: 005930 삼성전자). 형식은 지수 basic 과 같음."""
    return parse_index_basic(get_json(f"{BASE}/stock/{code}/basic"), code)


# ---------- 국내 종목 KRX 정규장 종가 (12/23 [1]) ----------
# 정규장 마감(15:30) 뒤 네이버 종목 basic 의 closePrice 는 넥스트레이드(NXT) 애프터마켓까지 반영한 가격이고, 등락은
# KRX 전일 종가 대비 [실제: 12/23 20:20 네이버 005930 182,300 +1.90%·000660 1,187,000 +0.42%, marketSessionType
# afterMarket / KRX 정규장 종가는 180,800 +1.06%·1,177,000 -0.42% (파이낸셜뉴스·위키트리 마감 기사), 야후 005930.KS 180,800].
# 그래서 장 마감 뒤에는 야후 .KS/.KQ 일봉(KRX 정규장)의 오늘 종가를 쓰고, 전일 종가를 네이버(가격 - 등락폭 = KRX 전일 종가)와 대조.
REGULAR_CLOSE_HM = "15:40"        # 이 시각 이후 네이버 시세는 정규장 종가가 아님 (NXT 애프터마켓 15:40~20:00)


def regular_session_quote(q: dict | None, day) -> bool:
    """네이버 시세가 그날 정규장 시간(~15:40) 안의 값인가."""
    ta = str((q or {}).get("traded_at") or "")
    return ta[:10] == day.isoformat() and ta[11:16] <= REGULAR_CLOSE_HM and \
        str((q or {}).get("session") or "regular").lower() in ("regular", "")


def krx_close(code: str, day, quote=None, bars_of=None) -> tuple[dict | None, str]:
    """(그날 KRX 정규장 종가 {code, price, change, change_pct, traded_at, source} | None, 경고).
    야후 일봉(KRX) 종가 + 전일 종가를 네이버와 대조. 야후가 안 되거나 값이 다르면 None (그 줄 생략, 경고는 DM)."""
    from . import yahoo
    try:
        q = (quote or stock_basic)(code)
    except Exception as e:  # noqa: BLE001
        return None, f"{code} 네이버 시세: {type(e).__name__}: {e}"
    if not q or str(q.get("traded_at") or "")[:10] != day.isoformat():
        return None, f"{code} 네이버 시세 날짜 {str((q or {}).get('traded_at') or '없음')[:10]} ≠ {day}"
    naver_base = q["price"] - q["change"] if q.get("price") is not None and q.get("change") is not None else None
    sym = f"{code}.{'KQ' if q.get('exchange') == 'KQ' else 'KS'}"
    try:
        bars = (bars_of or (lambda s: yahoo.daily_bars(s, tz="Asia/Seoul")))(sym)
    except Exception as e:  # noqa: BLE001
        return None, f"{code} KRX 종가 대조 못 함: 야후 {sym} 일봉 {type(e).__name__}: {e} → 줄 생략"
    if day not in (bars or {}):
        return None, f"{code} KRX 종가 대조 못 함: 야후 {sym} 일봉에 {day} 없음 → 줄 생략"
    close = bars[day][0]
    older = sorted(d for d in bars if d < day)
    prev = bars[older[-1]][0] if older else None
    if not prev:
        return None, f"{code} KRX 전일 종가 없음 (야후 {sym}) → 줄 생략"
    if naver_base is not None and abs(prev - naver_base) > 0.5:
        return None, f"{code} KRX 전일 종가 불일치: 야후 {prev:,.0f} ≠ 네이버 {naver_base:,.0f} → 줄 생략"
    if regular_session_quote(q, day) and abs(q["price"] - close) > 0.5:
        return None, f"{code} KRX 종가 불일치: 야후 {close:,.0f} ≠ 네이버 정규장 {q['price']:,.0f} → 줄 생략"
    note = "" if regular_session_quote(q, day) else \
        f"{code} 네이버 {q.get('price') or 0:,.0f}({q.get('change_pct') or 0:+.2f}%)는 정규장 뒤 시세라 안 씀 → KRX 종가 {close:,.0f}"
    return {"code": code, "price": close, "change": close - prev, "change_pct": (close - prev) / prev * 100,
            "prev_close": prev, "traded_at": f"{day.isoformat()}T15:30:00+09:00",
            "source": "야후 KRX 일봉 (전일 종가 네이버 대조)"}, note


def parse_index_range(d: dict) -> dict | None:
    """/index/{code}/integration 의 totalInfos 에서 전일·고가·저가."""
    vals = {i.get("code"): to_float(i.get("value")) for i in (d or {}).get("totalInfos") or []}
    prev, high, low = vals.get("lastClosePrice"), vals.get("highPrice"), vals.get("lowPrice")
    if not (prev and high and low):
        return None
    return {"prev_close": prev, "high": high, "low": low}


def index_range(code: str) -> dict | None:
    """오늘 장중 고가·저가와 전일 종가 (하루 변동폭 계산용)."""
    return parse_index_range(get_json(f"{BASE}/index/{code}/integration"))


def parse_daily(rows: list, code: str, name: str, before: str) -> dict | None:
    """일별 시세(/index/{code}/price)에서 before(YYYY-MM-DD) 이전의 마지막 거래일 종가."""
    for d in rows or []:
        day = str(d.get("localTradedAt", ""))[:10]
        if day and day < before:
            r = parse_index_basic(d, code)
            r.update({"name": name, "market_status": "CLOSE", "traded_at": day})
            return r
    return None


def last_close(code: str, name: str, before: str) -> dict | None:
    """장 시작 전(PREOPEN) 네이버 기본 시세는 어제 종가를 오늘 날짜·0.00%로 주므로, 일별 시세에서 직전 거래일 종가를 씀."""
    return parse_daily(get_json(f"{BASE}/index/{code}/price", {"pageSize": 3, "page": 1}), code, name, before)


def parse_index_trend(d: dict | list) -> dict:
    if isinstance(d, list):
        d = d[0] if d else {}
    return {
        "date": _pick(d, "bizdate", "localTradedAt"),
        "개인(억원)": to_float(_pick(d, "personalValue", "individualValue")),
        "외국인(억원)": to_float(_pick(d, "foreignValue", "foreignerValue")),
        "기관(억원)": to_float(_pick(d, "institutionalValue", "institutionValue")),
    }


FLOW_KEYS = ("개인(억원)", "외국인(억원)", "기관(억원)")
OTHER_KEY = "기타법인(억원)"


def check_flows(f: dict, tolerance: float = 100.0, big: float = 1000.0) -> dict:
    """수급 검증: 개인+외국인+기관+기타법인 4주체 합이 0 근처여야 정상.

    - 네이버는 3주체만 주므로 기타법인이 없으면 '나머지 = -(3주체 합)'으로 추정해 넣고 estimated=True.
    - 실제 기타법인 값이 있으면 4주체 합이 tolerance(억원)를 넘을 때 경고.
    - 기타법인 순매수(또는 순매도)가 big 억원 이상이면 마감시황에 한 줄로 쓰도록 note 를 만듭니다.
    """
    vals = [f.get(k) for k in FLOW_KEYS]
    out = {"ok": True, "warning": None, "note": None, "estimated": False}
    if any(v is None for v in vals):
        out.update(ok=False, warning="수급 값 일부가 비어 있음")
        return out
    other = f.get(OTHER_KEY)
    if other is None:
        other = -sum(vals)
        out["estimated"] = True
        f["기타법인 등(억원, 추정)"] = round(other)
    else:
        total = sum(vals) + other
        if abs(total) > tolerance:
            out.update(ok=False, warning=f"4주체 합이 {total:,.0f}억원으로 0에서 벗어남")
    if abs(other) >= big:
        side = "순매수" if other > 0 else "순매도"
        out["note"] = f"기타법인{' 등' if out['estimated'] else ''} {abs(other):,.0f}억 {side}" + (
            "(추정)" if out["estimated"] else "")
    return out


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


def parse_stock_trend(d: dict | list) -> dict | None:
    """종목별 투자자 순매수(주) 최신 1일: /stock/{code}/trend → {'date': 'YYYY-MM-DD', '개인', '외국인', '기관'}."""
    if isinstance(d, list):
        d = d[0] if d else {}
    day = str(_pick(d or {}, "bizdate") or "")
    if len(day) != 8 or not day.isdigit():
        return None
    out = {"date": f"{day[:4]}-{day[4:6]}-{day[6:]}",
           "개인": to_float(_pick(d, "individualPureBuyQuant")),
           "외국인": to_float(_pick(d, "foreignerPureBuyQuant")),
           "기관": to_float(_pick(d, "organPureBuyQuant"))}
    return out if any(out[k] is not None for k in ("개인", "외국인", "기관")) else None


def stock_trend(code: str) -> dict | None:
    """종목별 투자자 순매수 (네이버 일별 확정치, 단위 주). 당일 값은 장 마감 뒤 늦게 올라올 수 있음."""
    return parse_stock_trend(get_json(f"{BASE}/stock/{code}/trend", {"pageSize": 1}))
