"""하루 문장 장부 (2026-12-24 안정화, error_catalog 종류 F).

그날 채널로 나간 모든 브리핑의 문장과 사실을 data/state/날짜.json 의 'ledger' 에 남기고, 새 초안이 같은 사실이나
문장을 다시 말하면 경고한다. 같은 글 안의 섹션끼리도 같은 함수(compare)로 본다.
- 문장: 서술문 줄(헤드라인·체크포인트·한마디·재료·특징주 이유). 시세·일정·수급처럼 코드가 만드는 표 줄은 매번 나오는 게 맞아 뺀다.
- 사실: 표현이 달라도 같은 내용 (이번 주 남은 거래일 수, 'N일 연속', 휴장 날짜, 단위가 붙은 같은 숫자)
"""
from __future__ import annotations

import re
from datetime import date

from . import repeat, state
from .config import KIND_LABEL, market_of
from .remarks import MARK

ROW_HEADS = re.compile(r"💰|수급$|일정|지수|환율|원자재|선물|발표 결과|미국 증시|마감 숫자|장중 흐름|달라진 점|테마의 결말|아침 신호|돌아보기|업종 ETF|대형주|상승률|하락률|거래대금")
SCHEDULE = re.compile(r"\(D-\d+\)|^\d{1,2}/\d{1,2}\([월화수목금토일]\)|^\d{1,2}:\d{2}\s")
QUOTE_ROW = re.compile(r"^[^.]{1,30}?\s[+-]?\d[\d,.]*(?:원|달러|%|bp)?\s*[🔺🔽➖(]")
STREAK = re.compile(r"(외국인|기관|개인|기타법인)[^.\n]{0,25}?(\d+)\s?(?:거래)?일\s?(?:연속|째)")
CLOSED = re.compile(r"(\d{1,2}/\d{1,2})(?:\([월화수목금토일]\))?[^.\n]{0,14}?휴장|휴장[^.\n]{0,8}?(\d{1,2}/\d{1,2})")
AMOUNT = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?\s?(?:조(?:\s?[\d,]+억)?|억|%p|%|bp|배)")
MIN_SAME = 10                 # 띄어쓰기·어미를 뺀 같은 구절이 이만큼이면 '같은 문장'


def entries(text: str) -> list[dict]:
    """글 → [{section, sentence, facts}] (제목 줄·면책 줄·표 줄 제외)."""
    out, head = [], "헤드라인"
    lines = [ln.strip() for ln in (text or "").splitlines() if not ln.startswith("🧪 스냅샷 재현")]
    first = next((i for i, ln in enumerate(lines) if ln), 0)
    for ln in lines[first + 1:]:
        if not ln or ln.startswith("⚠️"):
            continue
        if MARK in ln:
            head, ln = "한마디", ln.split(MARK, 1)[1].strip()
        elif ln[0] not in "•·-" and out and not re.search(r"(?:다|요|죠)[.!]?$", ln):
            head = ln                              # 섹션 제목
            continue
        body = ln.lstrip("•·- ").strip()
        if head not in ("헤드라인", "한마디") and "체크포인트" not in head and (ROW_HEADS.search(head) or SCHEDULE.search(body) or QUOTE_ROW.match(body)):
            continue
        for s in repeat.split_sentences(body):
            out.append({"section": head, "sentence": s, "facts": facts(s)})
    return out


def facts(s: str) -> list[str]:
    out = []
    if repeat.TRADING_DAYS.search(s) or re.search(r"이번\s?주\s?(?:의\s?)?마지막\s?거래일", s):
        out.append("이번 주 거래일 수")
    out += [f"{m[0]} {m[1]}일 연속" for m in STREAK.findall(s)]
    out += [f"{a or b} 휴장" for a, b in CLOSED.findall(s)]
    out += [re.sub(r"[\s+]", "", m) for m in AMOUNT.findall(s) if len(re.sub(r"\D", "", m)) >= 3]
    return list(dict.fromkeys(out))


def compare(a: dict, b: dict) -> str:
    """두 항목이 같은 내용이면 이유, 아니면 ''."""
    same = [f for f in a["facts"] if f in b["facts"]]
    if same:
        return f"같은 사실 '{same[0]}'"
    if repeat._norm(a["sentence"]) == repeat._norm(b["sentence"]):
        return "같은 문장"
    got = [f for f in repeat.common_phrases(a["sentence"], b["sentence"]) if len(f) >= MIN_SAME]
    return f"같은 구절 '{got[0]}'" if got else ""


def record(day: date, kind: str, text: str, at: str = "") -> None:
    """채널 발송 뒤 저장 (국내·미국 모두)."""
    old = state.load(day).get("ledger") or []
    state.update(day, ledger=old + [{"kind": kind, "time": at[11:16], "entries": entries(text)}])


def load(day: date, kind: str) -> list[dict]:
    return [x for x in state.load(day).get("ledger") or [] if market_of(x["kind"]) == market_of(kind)]


def check(text: str, before: list[dict] | None = None) -> list[str]:
    """경고: ① 오늘 앞서 나간 브리핑과 같은 사실·문장 ② 같은 글의 다른 섹션끼리 ③ 한마디가 수급 블록 숫자를 다시 말함."""
    mine, out = entries(text), []
    for e in mine:
        for b in before or []:
            why = next((w for o in b["entries"] if (w := compare(e, o))), "")
            if why:
                out.append(f"오늘 {b.get('time') or ''} {KIND_LABEL.get(b['kind'], b['kind'])} 와 {why} "
                           f"({e['section'][:12]}: '{e['sentence'][:40]}')")
                break
    for i, e in enumerate(mine):
        for o in mine[:i]:
            why = compare(e, o) if e["section"] != o["section"] else ""
            if why:
                out.append(f"같은 글 안 반복: {o['section'][:12]} ↔ {e['section'][:12]} {why}")
                break
    flow = {n for block in re.split(r"\n\s*\n", text or "") if block.lstrip().startswith("💰")
            for n in (re.sub(r"[\s+]", "", x) for x in AMOUNT.findall(block)) if "억" in n or "조" in n}
    for e in mine:
        hit = [f for f in e["facts"] if e["section"] == "한마디" and f in flow]
        if hit:
            out.append(f"한마디가 수급 블록 숫자를 다시 말함: {', '.join(hit[:3])} → 다른 관점으로")
    return list(dict.fromkeys(out))
