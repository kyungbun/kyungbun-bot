"""뉴스 정리 (요청 6·7).

6) 같은 언론사의 같은 주제 기사는 한 건으로 합칩니다 (나머지 제목은 also 에 보관).
7) 기사 제목 속 시세 숫자(환율 '1,314.4원', 코스피 '2,512.3포인트')가 이 브리핑 데이터(시세)와 다르면
   숫자만 지우고 의미는 남깁니다: '환율 1,314.4원 마감…' → '환율 마감…'.
   기사 시점과 브리핑 시점이 달라 생기는 숫자 충돌을 막기 위함입니다.
"""
from __future__ import annotations

import re

STOP = {"속보", "종합", "마감", "시황", "오늘", "출발", "단독", "뉴스", "미국", "증시", "국내", "투자", "전망", "시장"}


def _tokens(title: str) -> set[str]:
    words = re.findall(r"[가-힣A-Za-z0-9]{2,}", re.sub(r"\[.*?\]", " ", title))
    return {w for w in words if w not in STOP and not w.isdigit()}


def same_topic(a: str, b: str) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    common = ta & tb
    return len(common) >= 2 or len(common) / min(len(ta), len(tb)) >= 0.5


def merge_same_source(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """앞(최신)부터 보면서, 같은 언론사·같은 주제 기사는 앞 기사 하나로 합침."""
    out, notes = [], []
    for r in rows:
        twin = next((o for o in out if o.get("source") and o.get("source") == r.get("source")
                     and same_topic(o.get("title", ""), r.get("title", ""))), None)
        if twin:
            twin.setdefault("also", []).append(r.get("title", ""))
            notes.append(f"같은 언론사·주제 합침: {r.get('title', '')[:40]} → {twin.get('title', '')[:40]} ({r.get('source')})")
        else:
            out.append(r)
    return out, notes


# (이름, 기사에서 찾는 말, 숫자 뒤 단위)
INSTRUMENTS = [
    ("환율", r"환율|원[·/]?달러|달러[·/]?원", r"원"),
    ("코스피", r"코스피|KOSPI", r"(?:포인트|pt)"),
    ("코스닥", r"코스닥|KOSDAQ", r"(?:포인트|pt)"),
]


def _values(snap: dict, name: str) -> list[float]:
    rows = [r for k in ("global_markets", "fx", "kr_indexes", "kr_previous_close") for r in snap.get(k) or []
            if isinstance(r, dict)]
    if name == "환율":
        rows = [r for r in rows if r.get("symbol") == "KRW=X" or "환율" in str(r.get("name", ""))]
    else:
        rows = [r for r in rows if str(r.get("name", "")).startswith(name) or r.get("code") == {"코스피": "KOSPI", "코스닥": "KOSDAQ"}[name]]
    vals = []
    for r in rows:
        p = r.get("price")
        if p is None:
            continue
        vals.append(float(p))
        if r.get("prev_close") is not None:
            vals.append(float(r["prev_close"]))
        if r.get("change") is not None:
            vals.append(float(p) - float(r["change"]))
    return vals


def _matches(v: float, vals: list[float]) -> bool:
    return any(abs(v - x) <= max(0.05, abs(x) * 0.0005) for x in vals)


def price_mismatches(text: str, snap: dict) -> list[tuple[str, str]]:
    """text 안에서 데이터와 다른 시세 숫자 [(이름, '1,314.4원'), ...]. 데이터가 없는 종목은 건너뜀."""
    out = []
    for name, trigger, unit in INSTRUMENTS:
        if not re.search(trigger, text):
            continue
        vals = _values(snap, name)
        if not vals:
            continue
        num = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{3,}(?:\.\d+)?)"
        # 정확한 값('1,314.4원') 또는 구간 표현('1,319원대', '5,300선', '5,300포인트대')
        for m in re.finditer(rf"{num}(\s?{unit})?(대(?!비)|선(?!물|행|거|발|택|두|수|박))?", text):
            if not m.group(2) and not m.group(3):
                continue
            v = float(m.group(1).replace(",", ""))
            if m.group(3):
                if not _in_range(m.group(1), m.group(3), vals):
                    out.append((name, m.group(0)))
            elif not _matches(v, vals):
                out.append((name, m.group(0)))
    return out


def _in_range(raw: str, suffix: str, vals: list[float]) -> bool:
    """'1,319원대' → 1,319 이상 1,320 미만, '1,310원대' → 1,310 이상 1,320 미만, '5,300선'·'5,300대' → 5,300 이상 5,400 미만
    (끝자리 0 개수로 구간 폭)."""
    if "." in raw:
        return _matches(float(raw.replace(",", "")), vals)
    digits = raw.replace(",", "")
    v = int(digits)
    width = 10 ** (len(digits) - len(digits.rstrip("0")))
    return any(v <= x < v + width for x in vals)


def scrub_prices(rows: list[dict], snap: dict) -> tuple[list[dict], list[str]]:
    notes = []
    for r in rows:
        for key in ("title",):
            t = r.get(key) or ""
            bad = price_mismatches(t, snap)
            for name, num in bad:
                t = t.replace(num, "")
                notes.append(f"기사 시세 숫자 삭제({name} 데이터와 다름): '{num}' ← {r.get('title', '')[:40]} ({r.get('source', '')})")
            if bad:
                r[key] = re.sub(r"\s{2,}", " ", re.sub(r"\s+([,…·])", r"\1", t)).strip()
    return rows, notes


# 12/23 [17]: 주식과 무관한 채권·금리 기사는 장중 재료에서 뺌 [실제: 사용자 전달 12/23 12:30 '국고 3년 금리' 기사]
BOND = re.compile(r"국고채?|국채|채권|회사채|크레딧|CD\s?금리|단기\s?금리|채금리|금리\s?(?:상승|하락|급등|급락|반등)|\d+년물|\d+년\s?금리|스와프")
EQUITY = re.compile(r"[가-힣]{1,4}주(?=[\s,…·]|가|는|도|$)|증시|코스피|코스닥|주가|주식|종목|상장|시총|시가총액|매수|매도|외국인|기관|반도체|업종|테마|특징주|급등주|ETF")


def is_bond_only(title: str) -> bool:
    return bool(BOND.search(title or "")) and not EQUITY.search(title or "")


def drop_bond_news(rows: list[dict]) -> tuple[list[dict], list[str]]:
    keep, notes = [], []
    for r in rows or []:
        if is_bond_only(r.get("title", "")):
            notes.append(f"제외(주식과 무관한 채권·금리 기사): {r.get('title', '')[:40]} ({r.get('source', '')})")
            continue
        keep.append(r)
    return keep, notes


# 12/24 [6]: 신규 상장·개별 종목 기사는 시장 재료가 아니라 특징주 몫 [실제: 사용자 전달 12/24 12:30 '제논 상장 첫날 급등'이 재료로]
STOCK_ONLY = re.compile(r"상장\s?첫날|신규\s?상장|(?:코스닥|유가증권시장|코스피)\s?(?:시장\s?)?상장\s?(?:첫|직후|후)|공모(?:가|주)|따상|\[?특징주\]?|"
                        r"상한가|하한가|급등주|급락주")


def is_stock_only(title: str) -> bool:
    return bool(STOCK_ONLY.search(title or ""))


def mark_stock_only(rows: list[dict]) -> list[str]:
    """개별 종목 기사에 stock_only 표시 (기사는 남겨 특징주 이유로 쓰고, 재료엔 쓰지 않음)."""
    notes = []
    for r in rows or []:
        if is_stock_only(r.get("title", "")) and not r.get("stock_only"):
            r["stock_only"] = True
            notes.append(f"개별 종목 기사(재료 제외, 특징주로): {r.get('title', '')[:40]}")
    return notes


def clean(snap: dict) -> None:
    """스냅샷의 뉴스를 정리하고 사유를 news_audit 에 남김."""
    if not snap.get("news"):
        return
    n0 = []
    if snap.get("kind") in ("early", "midday"):
        snap["news"], n0 = drop_bond_news(snap["news"])
        n0 += mark_stock_only(snap["news"])
    rows, n1 = merge_same_source(snap["news"])
    rows, n2 = scrub_prices(rows, snap)
    snap["news"] = rows
    if n0 or n1 or n2:
        snap.setdefault("news_audit", []).extend(n0 + n1 + n2)
