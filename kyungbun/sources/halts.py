"""시장 조치 발동 (사이드카·서킷브레이커) - 기사 2곳 이상 일치로 확인 (12/11 요청).

거래소 공식 실시간 출처를 이 환경에서 쓸 수 없어 기사 제목으로 판단합니다.
- 오늘 장 시작(09:00) 뒤 발행된 기사만 (전날 일을 다룬 아침 기사 제외)
- 같은 시장·같은 조치(코스피 매도 사이드카 등)를 서로 다른 언론사 2곳 이상이 쓴 것만
- 발동 시각: 제목의 'HH시 MM분' 또는 '개장 N분 만에'(09:00+N분). 없으면 가장 이른 기사 시각을 '보도 HH:MM'으로
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

QUERIES = ("사이드카 발동", "서킷브레이커 발동")
MIN_SOURCES = 2
OPEN = (9, 0)
SIDECAR = re.compile(r"(매수|매도)\s?사이드카|사이드카")
CB = re.compile(r"서킷\s?브레이커|CB\s?발동")
TIME_HM = re.compile(r"(\d{1,2})시\s?(\d{1,2})분")
AFTER_OPEN = re.compile(r"개장\s?(\d{1,2})분\s?만")
NOT_NOW = re.compile(r"해제|가능성|우려|만약|역대|지난|어제|전날")


def _markets(title: str) -> list[str]:
    out = []
    if re.search(r"코스피|유가증권", title):
        out.append("코스피")
    if "코스닥" in title:
        out.append("코스닥")
    return out


def _kind(title: str) -> str | None:
    if CB.search(title):
        lv = re.search(r"([123])\s?단계", title)
        return f"서킷브레이커{' ' + lv.group(1) + '단계' if lv else ''}"
    m = SIDECAR.search(title)
    if m:
        return f"{m.group(1) or ''} 사이드카".strip()
    return None


def detect(now: datetime, search=None) -> list[dict]:
    """오늘 발동된 시장 조치 [{market, kind, time, basis, sources}]. 시각순."""
    if search is None:
        from . import news
        search = news.search
    start = now.replace(hour=OPEN[0], minute=OPEN[1], second=0, microsecond=0)
    rows = []
    for q in QUERIES:
        try:
            rows += search(q, max(1.0, (now - start).total_seconds() / 3600 + 0.5))
        except Exception:  # noqa: BLE001
            continue
    return _events(rows, start, now)


def detect_days(days: list, now: datetime, search=None) -> dict:
    """지난 날짜들의 시장 조치 {날짜 iso: [..]} - 서버 기록이 없는 날 보충용 (12/14 [C] 사이드카 기사 보충).
    검색은 검색어마다 한 번(최근 7일), 날짜마다 그날 09:00~24:00 KST 에 나온 기사 중 같은 시장·같은 조치를
    서로 다른 언론사 2곳 이상이 쓴 것만."""
    if not days:
        return {}
    if search is None:
        from . import news
        search = lambda q, h: news.search(q, h, when="7d", cache_ttl=news.CACHE_TTL)    # noqa: E731
    first = datetime(days[0].year, days[0].month, days[0].day, OPEN[0], OPEN[1], tzinfo=now.tzinfo)
    rows = []
    for q in QUERIES:
        try:
            rows += search(q, max(1.0, (now - first).total_seconds() / 3600 + 0.5))
        except Exception:  # noqa: BLE001
            continue
    out = {}
    for d in days:
        st = datetime(d.year, d.month, d.day, OPEN[0], OPEN[1], tzinfo=now.tzinfo)
        evs = _events(rows, st, min(now, st.replace(hour=23, minute=59, second=59)))
        if evs:
            out[d.isoformat()] = evs
    return out


def _events(rows: list[dict], start: datetime, end: datetime) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for r in rows:
        t, ts = r.get("title", ""), r.get("published_ts") or 0
        if not ts or ts < start.timestamp() or ts > end.timestamp() + 60 or NOT_NOW.search(t) \
                or ("발동" not in t and not _markets(t)):
            continue
        kind = _kind(t)
        if not kind:
            continue
        for mk in _markets(t) or ["코스피"]:
            ev = seen.setdefault((mk, kind), {"market": mk, "kind": kind, "sources": set(), "first_ts": ts, "times": []})
            ev["sources"].add(r.get("source") or t[:12])
            ev["first_ts"] = min(ev["first_ts"], ts)
            m = TIME_HM.search(t)
            if m and 9 <= int(m.group(1)) <= 15:
                ev["times"].append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
            m = AFTER_OPEN.search(t)
            if m:
                ev["times"].append(f"{(start + timedelta(minutes=int(m.group(1)))):%H:%M}")
    # '사이드카'(방향 모름)는 같은 시장의 매수·매도 사이드카가 있으면 합침
    for (mk, kind), ev in list(seen.items()):
        if kind == "사이드카":
            for side in ("매도 사이드카", "매수 사이드카"):
                if (mk, side) in seen:
                    seen[(mk, side)]["sources"] |= ev["sources"]
                    seen.pop((mk, kind), None)
                    break
    out = []
    for ev in seen.values():
        if len(ev["sources"]) < MIN_SOURCES:
            continue
        if ev["times"]:
            when = max(set(ev["times"]), key=ev["times"].count)
            basis = f"기사 {len(ev['sources'])}곳, 시각은 기사 본문 표기"
        else:
            when = f"{datetime.fromtimestamp(ev['first_ts'], start.tzinfo):%H:%M}"
            basis = f"기사 {len(ev['sources'])}곳, 시각은 첫 보도 시각(발동 시각 아님)"
        out.append({"market": ev["market"], "kind": ev["kind"], "time": when, "basis": basis,
                    "sources": sorted(ev["sources"])[:5],
                    "text": f"{ev['market']} {ev['kind']} 발동 ({when}{'' if ev['times'] else ' 보도'})"})
    return sorted(out, key=lambda e: e["time"])


EVENT_TERMS = re.compile(r"사이드카|서킷\s?브레이커|상한가|하한가|변동성\s?완화\s?장치|\bVI\b|거래\s?정지|매매\s?정지")
