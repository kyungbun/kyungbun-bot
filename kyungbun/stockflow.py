"""종목 줄의 수급·순위 주장 검증 (12/9 현대모비스 '외국인·기관 순매수 1위' 오류 재발 방지).

- 종목 섹션(특징주·대형주·종목…)의 줄에서 '외국인 순매수', '외국인·기관 순매수 1위', '기관 매도' 같은 주장을 찾고
  네이버 종목별 투자자 데이터(당일 확정치, snap['stock_flows'])와 방향을 대조합니다.
- 그 종목의 오늘 데이터가 없거나, 방향이 틀리거나, '1위·상위' 같은 순위 주장인데 근거 목록(snap['flow_rank'])이
  없으면 그 주장 부분을 지웁니다. 이유가 다 지워지면 그 종목 줄을 뺍니다.
- 기사에서는 사건만 가져오고 수급·등락률 숫자는 우리 데이터로 채운다는 원칙의 마지막 안전장치입니다.
"""
from __future__ import annotations

import re

ACTOR = r"(?:외국인|외인|기관|개인|연기금|기타법인|투신|사모펀드|금융투자)"
BUY = r"(?:순매수|매수세(?:\s*유입)?|매수|사자|러브콜|쌍끌이\s*매수|쌍끌이|담았|사들)"
SELL = r"(?:순매도|매도세(?:\s*출회)?|매도|팔자|던졌|팔아)"
FLOW_CLAIM = re.compile(
    rf"(?P<actors>{ACTOR}(?:\s*(?:[·/,]|및|와|과)\s*{ACTOR})*)(?:\s*(?:투자자|이|가|의|도))?\s*"
    rf"(?:동시\s*|동반\s*|집중\s*|대량\s*|연속\s*)?(?P<dir>{BUY}|{SELL})"
    r"(?P<rank>\s*(?:상위\s*)?\d+\s*위|\s*상위(?:권)?|\s*최대|\s*톱)?")
# 주장 뒤에 붙는 조사·연결어 (함께 지움)
TAIL = re.compile(r"^\s*(?:(?:에\s*힘입어|에도|에|으로|로|속에|속|하며|해|과|와|이어|이)(?=[\s,·]|$))?\s*[,·]?\s*")
STOCK_HEAD = re.compile(r"특징주|대형주|종목|상승률|하락률|빅테크|시가총액|시총|강세|약세")
SOURCE_TAIL = re.compile(r"\s*\([^()]*\)\s*$")
NAME_ALIAS = {"외인": "외국인"}


def _actors(s: str) -> list[str]:
    return [NAME_ALIAS.get(a, a) for a in re.findall(ACTOR, s)]


def _direction(word: str) -> int:
    return -1 if re.fullmatch(SELL, word.strip()) else 1


def _names(snap: dict) -> list[str]:
    names = {r.get("name") for rows in (snap.get("rankings") or {}).values() for r in rows if r.get("name")}
    names |= set((snap.get("stock_flows") or {}).keys())
    return sorted((n for n in names if n), key=len, reverse=True)


def _today(snap: dict) -> str:
    return str(snap.get("as_of", ""))[:10]


def judge(name: str | None, m: re.Match, snap: dict) -> tuple[bool, str]:
    """(근거 있음?, 이유). 근거 = 그 종목 오늘 투자자 데이터와 같은 방향 + 순위 주장은 순위 목록에 있음."""
    if not name:
        return False, "어느 종목인지 못 찾음"
    f = (snap.get("stock_flows") or {}).get(name)
    if not f or f.get("date") != _today(snap):
        return False, "오늘 종목별 투자자 데이터 없음"
    want = _direction(m["dir"])
    for a in _actors(m["actors"]):
        v = f.get(a)
        if v is None:
            return False, f"{a} 데이터 없음"
        if (v > 0) != (want > 0) or v == 0:
            return False, f"{a} 실제 {v:+,.0f}주({'순매수' if v > 0 else '순매도'}) [네이버 {f['date'][5:].replace('-', '/')}]"
    if m["rank"]:
        ranks = snap.get("flow_rank") or {}
        for a in _actors(m["actors"]):
            top = ranks.get(a) or []
            if name not in top:
                return False, "순위 근거 데이터(순매수 상위 목록) 없음" if not top else f"{a} 순매수 상위 목록에 없음"
    return True, ""


def _strip(reason: str, m: re.Match) -> str:
    before = reason[:m.start()].rstrip()
    after = TAIL.sub("", reason[m.end():], count=1)
    before = re.sub(r"[,·]\s*$", "", before).rstrip()
    if not after.strip():                      # '훈풍에 [외국인 매수세]' → '훈풍'
        before = re.sub(r"(?<=[가-힣])(?:에도|에|속|와|과|으로|로)$", "", before)
    out = f"{before} {after}".strip() if before and after else (before or after)
    return re.sub(r"\s{2,}", " ", out).strip(" ,·")


def fix(text: str, snap: dict | None) -> tuple[str, list[str]]:
    """근거 없는 수급·순위 주장을 지운 본문과 지운 내역(검수 메시지용)."""
    if not snap:
        return text, []
    names = _names(snap)
    out, notes, inside = [], [], False
    for line in text.split("\n"):
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = bool(STOCK_HEAD.search(st))
        if not (inside and st.startswith("•") and FLOW_CLAIM.search(st)):
            out.append(line)
            continue
        name = next((n for n in names if n in st), None)
        parts = re.split(r"(\s[-–—]\s)", line, maxsplit=1)
        head, sep, rest = parts if len(parts) == 3 else (line, "", "")
        target = rest if sep else head
        src = SOURCE_TAIL.search(target)
        tail = src.group(0) if src else ""
        reason = target[: src.start()] if src else target
        changed = False
        while True:
            m = next((x for x in FLOW_CLAIM.finditer(reason) if not judge(name, x, snap)[0]), None)
            if not m:
                break
            why = judge(name, m, snap)[1]
            notes.append(f"수급·순위 주장 삭제: {name or '?'} '{m.group(0).strip()}' → {why}")
            reason, changed = _strip(reason, m), True
        if not changed:
            out.append(line)
            continue
        if sep and not re.search(r"[가-힣A-Za-z]{2,}", reason):
            notes.append(f"  └ 이유가 남지 않아 {name or '그'} 종목 줄을 뺌")
            continue
        out.append(head + sep + reason + tail if sep else reason + tail)
    return "\n".join(out), notes


def check(text: str, snap: dict | None) -> list[str]:
    """남아 있는 근거 없는 수급·순위 주장 (fix 를 거치지 않은 본문용, 발송 막음)."""
    _, notes = fix(text, snap)
    return [n for n in notes if not n.startswith("  └")]
