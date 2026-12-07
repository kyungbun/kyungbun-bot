"""발송 전 검증 체크리스트 (개선요청서 '발송 전 검증 체크리스트').

check(text, snap) -> 실패 항목 문구 목록. 비어 있으면 통과.
하나라도 실패하면 자동 발송하지 않고, 검수 요청 DM에 실패 항목을 보여줍니다 (bot.py).
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import writer
from .freshness import MAX_AGE_HOURS

# 소수점이 있는 숫자만 검사 ('2% 넘게', '5,000선' 같은 어림수 표현은 제외)
PCT = re.compile(r"([+-]?\d+\.\d+)%")
PRICE = re.compile(r"(?<![\d/.])((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?![\d%/])")
DATE_WD = re.compile(r"(\d{1,2})/(\d{1,2})\(([월화수목금토일])\)")
WEEKDAYS = "월화수목금토일"
KST = ZoneInfo("Asia/Seoul")


def _rows(snap: dict) -> list[dict]:
    """메시지에 숫자로 나올 수 있는 항목들 (이름·가격·등락률이 있는 것)."""
    rows = []
    for key in ("global_markets", "kr_previous_close", "kr_indexes", "fx", "last_week"):
        rows += [r for r in snap.get(key) or [] if isinstance(r, dict)]
    us = snap.get("us_last_session") or {}
    for key in ("indexes", "sectors", "bigtech"):
        rows += [r for r in us.get(key) or [] if isinstance(r, dict)]
    return [r for r in rows if r.get("name")]


def _short(name: str) -> str:
    """'비트코인(달러)' -> '비트코인'. 메시지에서는 괄호 설명을 빼고 쓰는 경우가 많아서."""
    return re.sub(r"\(.*?\)", "", name).strip()


def _values(text: str, rx: re.Pattern) -> list[float]:
    out = []
    for m in rx.findall(text):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def check_numbers(text: str, snap: dict) -> list[str]:
    """[1] 메시지 안 같은 지표 값이 모두 데이터(한 시점 스냅샷)와 같은가."""
    fails = []
    by_name: dict[str, list[dict]] = {}
    for r in _rows(snap):
        by_name.setdefault(_short(r["name"]), []).append(r)
    names = sorted(by_name, key=len, reverse=True)
    for line in text.splitlines():
        hits, rest = [], line
        for n in names:            # 긴 이름부터 ('나스닥 선물'이 '나스닥'보다 먼저)
            # 앞은 단어 경계, 한 글자 이름('금')은 뒤도 경계 ('금리', '금요일'과 구분)
            if len(n) == 1:   # '(금)' 요일 표기, '금리'와 구분: 앞뒤가 띄어쓰기·글머리표일 때만
                pat = rf"(?:^|(?<=[\s•·])){re.escape(n)}(?=\s|$)"
            else:
                pat = rf"(?<![가-힣A-Za-z]){re.escape(n)}"
            if n and re.search(pat, rest):
                hits.append(n)
                rest = re.sub(pat, " ", rest)
        if not hits:
            continue
        rows = [r for n in hits for r in by_name[n]]
        label = "/".join(hits)
        pcts = {round(r["change_pct"], 2) for r in rows if r.get("change_pct") is not None}
        prices = [r["price"] for r in rows if r.get("price") is not None]
        changes = [abs(r["change"]) for r in rows if r.get("change") is not None]
        if pcts:
            for v in _values(line, PCT):
                if not any(abs(v - p) < 0.011 for p in pcts) and not any(abs(v - p) < 0.006 for p in prices):
                    fails.append(f"숫자 불일치: '{label}' 줄의 {v:+.2f}% 가 데이터"
                                 f"({', '.join(f'{p:+.2f}%' for p in sorted(pcts))})와 다름")
        if prices:
            for v in _values(line, PRICE):
                if any(abs(v - p) <= 0.006 for p in prices + changes):
                    continue
                fails.append(f"숫자 불일치: '{label}' 값 {v:,.2f} 가 데이터({', '.join(f'{p:,.2f}' for p in prices)})와 다름")
    return sorted(set(fails))


def check_week_vs_day(snap: dict) -> list[str]:
    """[3] 주간 등락의 끝 값이 같은 날 일간 값과 같은가 (서로 다른 시점 숫자가 섞이지 않았는지)."""
    fails = []
    daily = {r.get("symbol"): r for r in (snap.get("global_markets") or []) + (snap.get("kr_previous_close") or [])
             if r.get("symbol") or r.get("code")}
    for w in snap.get("last_week") or []:
        d = daily.get(w.get("symbol"))
        if not d or d.get("price") is None or w.get("price") is None or "실시간" not in str(w.get("basis", "")):
            continue
        if abs(d["price"] - w["price"]) > 0.005:   # 같은 스냅샷 값을 써야 하므로 완전히 같아야 함
            fails.append(f"주간/일간 모순: {w['name']} 주간표 {w['price']:,.2f} vs 시세 {d['price']:,.2f}")
    return fails


def _as_of_ts(snap: dict) -> float | None:
    try:
        return datetime.strptime(str(snap.get("as_of"))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def check_news_age(snap: dict, now_ts: float | None = None) -> list[str]:
    """[5] 모든 기사·코멘트가 48시간 이내인가."""
    now_ts = now_ts or snap.get("as_of_ts") or _as_of_ts(snap) or time.time()
    old = [r for key in ("news", "expert_views") for r in snap.get(key) or []
           if not r.get("published_ts") or now_ts - r["published_ts"] > MAX_AGE_HOURS * 3600]
    return [f"오래되었거나 날짜 모르는 기사 {len(old)}건: " + " / ".join(r.get("title") or r.get("headline", "")
                                                           for r in old[:3])] if old else []


def check_dates(text: str, year: int, month: int = 6) -> list[str]:
    """[6] 메시지에 쓴 'M/D(요일)'의 요일이 실제 달력과 맞는가 (KST 변환 오류 탐지)."""
    fails = []
    for m, d, wd in DATE_WD.findall(text):
        y = year
        if month == 12 and int(m) <= 2:       # 12월에 쓴 1/4 는 다음 해
            y = year + 1
        elif month == 1 and int(m) == 12:     # 1월에 쓴 12/30 은 지난해
            y = year - 1
        try:
            real = WEEKDAYS[date(y, int(m), int(d)).weekday()]
        except ValueError:
            continue
        if real != wd:
            fails.append(f"날짜/요일 불일치: {m}/{d}({wd}) → 실제 {real}요일")
    return fails


def check_cleanliness(text: str) -> list[str]:
    """[7] 빈 섹션·내부 문구가 없는가."""
    fails = [f"내부 문구 포함: '{p}'" for p in writer.BANNED_PHRASES if p in text]
    if writer.drop_empty_sections(text) != re.sub(r"\n\s*\n", "\n\n", text).strip():
        fails.append("내용 없는 섹션 제목이 남아 있음")
    return fails


def check_repeats(text: str, snap: dict) -> list[str]:
    """[8] 오늘 이미 보낸 종목·전문가를 반복하지 않았는가 (snap['already_sent'] 기준)."""
    sent = snap.get("already_sent") or {}
    fails = [f"오늘 이미 소개한 전문가 반복: {n}" for n in sent.get("experts", []) if n and n in text]
    return fails


def check(text: str, snap: dict | None) -> list[str]:
    if not snap:
        return ["검증용 데이터(스냅샷)를 찾지 못함"]
    year = int(str(snap.get("as_of", "2026"))[:4])
    fails = []
    fails += check_numbers(text, snap)
    fails += [f"기준가/수급 경고: {w}" for w in snap.get("warnings") or []]      # [2][4]
    fails += check_week_vs_day(snap)
    fails += check_news_age(snap)
    fails += check_dates(text, year, int(str(snap.get("as_of", "2026-06"))[5:7] or 6))
    fails += check_cleanliness(text)
    fails += check_repeats(text, snap)
    return fails
