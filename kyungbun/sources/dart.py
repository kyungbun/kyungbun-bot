"""DART(금융감독원 전자공시) 오픈API: 공시 목록."""
from __future__ import annotations

from datetime import date

from . import get_json

URL = "https://opendart.fss.or.kr/api/list.json"
VIEW = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={no}"
MARKET = {"Y": "코스피", "K": "코스닥"}


def filter_disclosures(items: list[dict], keywords: list[str]) -> list[dict]:
    rows = []
    for it in items:
        title = it.get("report_nm", "")
        if keywords and not any(k in title for k in keywords):
            continue
        rows.append({
            "company": it.get("corp_name"),
            "market": MARKET.get(it.get("corp_cls", ""), it.get("corp_cls")),
            "title": " ".join(title.split()),
            "date": it.get("rcept_dt"),
            "link": VIEW.format(no=it.get("rcept_no")),
        })
    return rows


def disclosures(api_key: str, start: date, end: date, corp_cls: list[str], keywords: list[str],
                max_items: int = 10) -> list[dict]:
    rows: list[dict] = []
    for cls in corp_cls:
        data = get_json(URL, params={
            "crtfc_key": api_key, "bgn_de": start.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
            "corp_cls": cls, "page_no": 1, "page_count": 100,
        })
        status = data.get("status")
        if status == "013":  # 조회된 데이터 없음
            continue
        if status != "000":
            raise RuntimeError(f"DART status {status}: {data.get('message')}")
        rows += filter_disclosures(data.get("list", []), keywords)
    return rows[:max_items]
