"""미국장 프리뷰(us_pre) 보강 (12/23 요청).

12/22 23:30 프리뷰가 선물 2줄·프리마켓 3줄·일정 1줄뿐이라 빈약했음 [실제: 사용자 전달 12/22 us_pre 발송본].
- premarket_movers: 프리마켓 ±3% 이상 종목 + 이유 기사(못 찾으면 이유 없이 숫자만)
- since_closing: 오늘 국내 마감시황(16:00) 때 선물 등락 → 지금 등락
- kr_link: 프리마켓 주도 업종과 같은 업종의 국내 대형주 오늘 종가 등락
값은 모두 실제 수집 값만 씀 (못 받으면 그 줄을 만들지 않음).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

MOVER_MIN_PCT = 3.0
NEWS_MAX_AGE_HOURS = 14

# 미국 종목 → 업종 → 같은 업종 국내 대형주 (collect.KR_STOCK_CODES 에 있는 이름)
US_SECTOR = {"NVDA": "반도체", "AVGO": "반도체", "TSM": "반도체", "AMD": "반도체", "MU": "반도체", "QCOM": "반도체",
             "INTC": "반도체", "TSLA": "전기차·2차전지", "GOOGL": "인터넷 플랫폼", "META": "인터넷 플랫폼",
             "AMZN": "인터넷 플랫폼", "NFLX": "인터넷 플랫폼"}
KR_PEERS = {"반도체": ["삼성전자", "SK하이닉스"], "전기차·2차전지": ["LG에너지솔루션", "삼성SDI"],
            "인터넷 플랫폼": ["네이버", "카카오"]}
_SRC_TAIL = re.compile(r"\s+-\s+[^-]{1,30}$")


def _aliases(row: dict) -> list[str]:
    out = [row.get("name") or ""]
    if row.get("symbol"):
        out.append(row["symbol"])
    return [a for a in out if a]


def premarket_movers(rows: list[dict], news_rows: list[dict], now: datetime, search=None,
                      failed: list[str] | None = None) -> list[dict]:
    """±3% 이상 프리마켓 종목. 이유는 제목에 그 종목이 나온 최근 기사(언론사 포함) 하나, 없으면 reason=None.
    search(name) -> 기사 목록: 종목별로 한 번 더 찾음 (일반 기사 목록에 없을 때).
    검색 자체가 실패한 종목은 failed 에 이유를 남김 (기사가 없는 것과 구분, 안정화 L)."""
    out = []
    cutoff = now.timestamp() - NEWS_MAX_AGE_HOURS * 3600
    for r in rows or []:
        pct = r.get("change_pct")
        if pct is None or abs(pct) < MOVER_MIN_PCT:
            continue
        names = _aliases(r)
        pool = list(news_rows or [])
        art = _pick_article(pool, names, cutoff)
        if not art and search:
            try:
                art = _pick_article(search(r.get("name") or r.get("symbol")), names, cutoff)
            except Exception as e:  # noqa: BLE001
                art = None
                if failed is not None:
                    failed.append(f"{r.get('name')} {pct:+.2f}% 이유 기사 검색 실패: {type(e).__name__}: {e}")
        m = {"name": r.get("name"), "symbol": r.get("symbol"), "price": r.get("price"), "change_pct": pct,
             "reason": None, "source": None}
        if art:
            m["reason"] = _SRC_TAIL.sub("", art.get("title", "")).strip()
            m["source"] = art.get("source") or None
            m["link"] = art.get("link", "")
        out.append(m)
    return sorted(out, key=lambda m: -abs(m["change_pct"]))


def _pick_article(rows: list[dict], names: list[str], cutoff: float) -> dict | None:
    for a in rows or []:
        title = a.get("title", "")
        ts = a.get("published_ts")
        if ts and ts < cutoff:
            continue
        if any(n and n in title for n in names) and a.get("source"):
            return a
    return None


def closing_snapshot(day: date, settings=None, folder: Path | None = None) -> dict | None:
    from . import daystate
    return daystate.load_snapshot(day, "closing", settings, folder)


def _hm(ts, fallback: str) -> str:
    if not ts:
        return fallback
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.fromtimestamp(float(ts), ZoneInfo("Asia/Seoul")).strftime("%H:%M")


def since_closing(futures: list[dict], closing: dict | None, now: datetime) -> list[dict]:
    """국내 마감시황 때(16:00) 선물 등락 → 지금. 두 값의 기준(직전 미국 정규장 마감)이 같을 때만.
    [{name, then_hm, then_pct, now_hm, now_pct, text}]  예: '나스닥100 선물 16:00 -0.64% → 22:35 -1.41%'
    12/23 [4]: 시각은 수집 시각이 아니라 시세 시각(price_ts·market_time) [실제: 12/23 22:45 초안, 시세 22:35 인데 '22:45']."""
    if not closing:
        return []
    then_rows = {r.get("symbol"): r for r in closing.get("us_futures") or [] if r.get("change_pct") is not None}
    snap_hm = str(closing.get("as_of", ""))[11:16]
    out = []
    for r in futures or []:
        t = then_rows.get(r.get("symbol"))
        if not t or r.get("change_pct") is None or not snap_hm:
            continue
        if t.get("prev_close") and r.get("prev_close") and abs(t["prev_close"] - r["prev_close"]) > 1e-6:
            continue                                  # 기준 종가가 다르면 비교하지 않음
        then_hm = _hm(t.get("price_ts") or t.get("market_time"), snap_hm)
        now_hm = _hm(r.get("price_ts") or r.get("market_time"), f"{now:%H:%M}")
        out.append({"name": r.get("name"), "then_hm": then_hm, "then_pct": t["change_pct"], "now_hm": now_hm,
                    "now_pct": r["change_pct"],
                    "text": f"{r.get('name')} {then_hm} {t['change_pct']:+.2f}% → {now_hm} {r['change_pct']:+.2f}%"})
    return out


def leading_sector(rows: list[dict]) -> tuple[str, list[dict]] | None:
    """프리마켓 등락 절댓값 평균이 가장 큰 업종 (US_SECTOR 에 있는 종목만)."""
    groups: dict[str, list[dict]] = {}
    for r in rows or []:
        sec = US_SECTOR.get(r.get("symbol", ""))
        if sec and r.get("change_pct") is not None:
            groups.setdefault(sec, []).append(r)
    if not groups:
        return None
    sec = max(groups, key=lambda s: abs(sum(x["change_pct"] for x in groups[s]) / len(groups[s])))
    return sec, groups[sec]


def kr_link(rows: list[dict], today: date, stock_of=None, kr_open: bool = True, bars_of=None,
            warns: list[str] | None = None) -> dict | None:
    """주도 업종의 국내 대형주 오늘 KRX 정규장 종가 등락. 오늘 국내 휴장이거나 종가를 두 출처로 확인 못 하면 그 종목 생략.
    12/23 [1]: 22:45 네이버 시세는 넥스트레이드 애프터마켓 가격이었음 (삼성전자 +1.90% → 실제 KRX +1.06%) → naver.krx_close."""
    if not kr_open:
        return None
    lead = leading_sector(rows)
    if not lead:
        return None
    sec, us_rows = lead
    from .collect import KR_STOCK_CODES
    from .sources import naver
    kr = []
    for name in KR_PEERS.get(sec, []):
        code = KR_STOCK_CODES.get(name)
        if not code:
            continue
        q, note = naver.krx_close(code, today, quote=stock_of, bars_of=bars_of)
        if note and warns is not None:
            warns.append(f"국내 장 연결 {name}: {note}")
        if not q or q.get("change_pct") is None:
            continue
        kr.append({"name": name, "price": q.get("price"), "change_pct": q["change_pct"], "source": q.get("source")})
    if not kr:
        return None
    us_txt = " · ".join(f"{r['name']} {r['change_pct']:+.2f}%" for r in us_rows)
    kr_txt = " · ".join(f"{k['name']} {k['change_pct']:+.2f}%" for k in kr)
    return {"sector": sec, "us": [r.get("name") for r in us_rows], "kr": kr,
            "basis": f"{today.month}/{today.day} 국내 종가",
            "text": f"{sec}: 프리마켓 {us_txt} / 오늘 국내 {kr_txt}"}
