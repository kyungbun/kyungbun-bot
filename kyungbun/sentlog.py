"""하루 발송 이력 (data/state/YYYY-MM-DD.json 의 'sent'): 채널로 실제 나간 브리핑에서 소개한 종목·전문가·기사·큰 이벤트.

다음 브리핑은 이 기록을 보고
- 같은 전문가는 하루 1회, 전문가 섹션은 하루 최대 2회
- 이미 쓴 기사(URL)는 다시 쓰지 않음
- 같은 종목을 같은 등락률(1%p 안쪽)로 다시 소개하지 않음 (새 정보가 있을 때만)
- FOMC 같은 큰 이벤트는 새 정보가 있을 때만 (경고)
"""
from __future__ import annotations

import re
from datetime import date

from . import state

EXPERT_DAILY_MAX = 2          # 전문가 섹션이 들어간 브리핑 수 (하루)
SAME_PCT = 1.0                # 이 안쪽 등락률 차이면 '같은 등락률'
BIG_EVENTS = ("FOMC", "연준 의장", "파월", "CPI", "소비자물가", "PCE", "고용보고서", "비농업", "금통위", "동시만기", "옵션만기")
PCT = re.compile(r"[+-]\d+(?:\.\d+)?%")


def empty() -> dict:
    return {"stocks": {}, "experts": [], "links": [], "events": {}, "expert_briefings": 0, "kinds": []}


def load(day: date) -> dict:
    sent = state.load(day).get("sent") or {}
    return {**empty(), **sent}


def stocks_in(text: str, snap: dict) -> dict[str, float]:
    """본문 줄 중 순위 목록(rankings)에 있는 종목명과 그 줄의 등락률 → {종목명: 등락률}."""
    names = sorted({r.get("name", "") for rows in (snap.get("rankings") or {}).values() for r in rows if r.get("name")},
                   key=len, reverse=True)
    out: dict[str, float] = {}
    for line in text.splitlines():
        if not PCT.search(line) or not line.strip().startswith("•"):
            continue
        # 한 줄에 종목이 여럿이면('삼성전자 +1.2% · LG에너지솔루션 +4.47%') 종목마다 바로 뒤 등락률
        spans = []
        for n in names:
            for mm in re.finditer(re.escape(n), line):
                if not any(mm.start() < e and s0 < mm.end() for s0, e, _ in spans):
                    spans.append((mm.start(), mm.end(), n))
        spans.sort()
        for i, (_, e, n) in enumerate(spans):
            seg = line[e: spans[i + 1][0] if i + 1 < len(spans) else len(line)]
            m = PCT.search(seg)
            if m:
                out.setdefault(n, float(m[0].rstrip("%")))
    return out


def mentions_expert(text: str, firm: str, name: str) -> bool:
    """본문에 '증권사 이름' 형식('키움증권 한지영', '한지영 키움증권 연구원')으로 나왔는가. 투자자 주체(외국인 등)는 아님."""
    from .sources.experts import INVESTORS
    if not name or not firm or name in INVESTORS:
        return False
    f, n = re.escape(firm), re.escape(name)
    return bool(re.search(rf"{f}\s*{n}|{n}\s*\(?{f}", text))


def experts_in(text: str, snap: dict) -> list[dict]:
    return [v for v in snap.get("expert_views") or [] if mentions_expert(text, v.get("firm", ""), v.get("name", ""))]


def _tokens(title: str) -> set[str]:
    return {t for t in re.findall(r"[가-힣A-Za-z0-9]{2,}", title or "")}


def news_used(text: str, snap: dict) -> list[str]:
    """본문에 쓰인 기사 링크: 제목 단어의 절반 이상이 본문에 있고 언론사 이름도 있는 기사."""
    out = []
    for n in snap.get("news") or []:
        toks = _tokens(n.get("title", ""))
        if n.get("link") and toks and n.get("source", "") in text and \
                sum(t in text for t in toks) >= max(2, len(toks) // 2):
            out.append(n["link"])
    return out


SCHEDULE_LINE = re.compile(r"\(D-\d+\)|^\s*[•\-·]\s*\d{1,2}/\d{1,2}\([월화수목금토일]\)|^\s*[•\-·]\s*(?:내일\([월화수목금토일]\)\s*)?\d{1,2}:\d{2}\s")


def events_in(text: str) -> list[str]:
    """본문에서 다룬 큰 이벤트. 12/18 [H4]4: 일정 줄(D-N·날짜·시각으로 시작하는 줄, '일정' 섹션)은 '다룸'으로 세지 않음
    [실제: 12/17 23:05 DM '큰 이벤트 재언급: PCE' - 그날 PCE 는 다가오는 일정 줄에만 있었음]."""
    keep, in_cal = [], False
    for ln in text.splitlines():
        st = ln.strip()
        if st and not st.startswith(("•", "-", "·")):
            in_cal = "일정" in st
        if in_cal or SCHEDULE_LINE.search(ln):
            continue
        keep.append(ln)
    body = "\n".join(keep)
    return [e for e in BIG_EVENTS if e in body]


def record(day: date, kind: str, text: str, snap: dict) -> dict:
    """채널로 나간 브리핑을 기록 (발송 성공 뒤 호출)."""
    sent = load(day)
    codes = {r.get("name"): r.get("code") for rows in (snap.get("rankings") or {}).values() for r in rows
             if r.get("name") and r.get("code")}
    for name, pct in stocks_in(text, snap).items():
        sent["stocks"][name] = {"pct": pct, "kind": kind, **({"code": codes[name]} if name in codes else {})}
    views = experts_in(text, snap)
    for v in views:
        if v["name"] not in sent["experts"]:
            sent["experts"].append(v["name"])
        line = next((ln for ln in text.splitlines() if v["name"] in ln), "")
        sent.setdefault("expert_notes", []).append({"name": v["name"], "firm": v.get("firm", ""), "kind": kind,
                                                    "quote": v.get("quote", ""), "line": line.strip()[:300]})
        sent.setdefault("expert_firms", {})[v["name"]] = v.get("firm", "")
        if v.get("link") and v["link"] not in sent["links"]:
            sent["links"].append(v["link"])
    if views:
        sent["expert_briefings"] += 1
    by_kind = sent.setdefault("links_by_kind", {}).setdefault(kind, [])
    for link in news_used(text, snap):
        if link not in sent["links"]:
            sent["links"].append(link)
        if link not in by_kind:
            by_kind.append(link)
    for e in events_in(text):
        sent["events"].setdefault(e, kind)
    sent["kinds"].append(kind)
    state.update(day, sent=sent)
    return sent


RECENT_DAYS = 3                # 같은 전문가·같은 요지는 날짜를 넘어 이 기간 반복 금지 (12/11 요청)
GIST_SAME = 0.5               # 요지 단어가 이만큼(작은 쪽 기준) 겹치면 같은 요지
STOP = {"있다", "했다", "이다", "것으로", "것이다", "있는", "있어", "대한", "위해", "따라", "통해", "이번", "최근", "다만", "하지만",
        "연구원", "센터장", "애널리스트", "증권", "말했다", "밝혔다", "설명했다", "분석했다", "전망했다", "판단했다"}


def gist_words(text: str) -> set[str]:
    """요지 단어(앞 2글자 어간). '• 증권사 이름:' 머리와 끝의 (언론사)는 뺌."""
    t = re.sub(r"^\s*[•·-]\s*\S+\s+[가-힣]{2,4}\s*[:：]", "", text or "")
    t = re.sub(r"\s*\([^()]*\)\s*$", "", t)
    return {w[:2] for w in re.findall(r"[가-힣A-Za-z]{2,}", t) if w not in STOP}


def same_gist(a: str, b: str) -> bool:
    x, y = gist_words(a), gist_words(b)
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= GIST_SAME


def recent_experts(day: date, days: int = RECENT_DAYS) -> list[dict]:
    """지난 days 일(오늘 제외) 채널에 나간 전문가 코멘트 [{name, firm, quote, line, day}]."""
    from datetime import timedelta
    out = []
    for back in range(1, days + 1):
        d = day - timedelta(days=back)
        for n in (state.load(d).get("sent") or {}).get("expert_notes") or []:
            out.append({**n, "day": d.isoformat()})
    return out


def filter_snapshot(snap: dict, sent: dict) -> list[str]:
    """수집 결과에서 이미 쓴 전문가·기사를 뺌 → 뺀 내역(검수 메시지용)."""
    notes = []
    views = snap.get("expert_views") or []
    if views and sent.get("expert_briefings", 0) >= EXPERT_DAILY_MAX:
        notes.append(f"전문가 시각: 오늘 이미 {sent['expert_briefings']}회 → 이번엔 생략")
        snap["expert_views"] = []
    elif views:
        keep = [v for v in views if v.get("name") not in sent.get("experts", []) and v.get("link") not in sent.get("links", [])]
        notes += [f"전문가 제외(오늘 이미 소개): {v.get('firm', '')} {v.get('name', '')}" for v in views if v not in keep]
        recent = snap.get("recent_experts") or []
        old = {id(v): r for v in keep for r in recent
               if r.get("name") == v.get("name") and same_gist(v.get("quote", ""), r.get("quote") or r.get("line", ""))}
        notes += [f"전문가 제외({old[id(v)]['day']}에 같은 요지 소개): {v.get('firm', '')} {v.get('name', '')}"
                  for v in keep if id(v) in old]
        snap["expert_views"] = [v for v in keep if id(v) not in old]
    if snap.get("news"):
        keep = [n for n in snap["news"] if n.get("link") not in sent.get("links", [])]
        if len(keep) < len(snap["news"]):
            notes.append(f"기사 {len(snap['news']) - len(keep)}건 제외(오늘 이미 씀)")
        snap["news"] = keep
    return notes


EXEMPT_HEADS = ("테마의 결말",)


def without_sections(text: str, heads: tuple[str, ...]) -> str:
    """제목에 heads 가 들어간 섹션(다음 빈 줄·제목까지)을 뺀 본문."""
    out, skip = [], False
    for line in text.splitlines():
        st = line.strip()
        if st and not st.startswith("•"):
            skip = any(h in st for h in heads)
        if not skip:
            out.append(line)
    return "\n".join(out)


def check(text: str, snap: dict) -> tuple[list[str], list[str]]:
    """(발송 막는 실패, 경고). 같은 종목·같은 등락률 반복은 실패, 큰 이벤트 재언급은 경고."""
    sent = snap.get("already_sent") or {}
    if not sent:
        return [], []
    fails, warns = [], []
    # 마감시황 '오늘 테마의 결말'은 그날 다룬 종목의 결과를 다시 보여주는 섹션 → 같은 종목·등락률 반복 검사에서 제외
    for name, pct in stocks_in(without_sections(text, EXEMPT_HEADS), snap).items():
        prev = (sent.get("stocks") or {}).get(name)
        if prev and abs(pct - prev["pct"]) < SAME_PCT:
            fails.append(f"오늘 이미 소개한 종목 반복: {name} ({prev['pct']:+.2f}% → {pct:+.2f}%, 새 정보 없으면 빼기)")
    for e in events_in(text):
        if e in (sent.get("events") or {}):
            warns.append(f"큰 이벤트 재언급: {e} (오늘 {sent['events'][e]} 브리핑에서 다룸, 새 정보가 있을 때만)")
    return fails, warns
