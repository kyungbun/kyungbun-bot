"""직전 발송본과 같은 표현 반복 경고 (발송은 막지 않음).

- previous_sent: 같은 종류(같은 시간대) 브리핑 중 오늘 이전에 채널로 나간 마지막 발송본 = 전날 같은 시간대
- previous_sent_today: 오늘 바로 앞에 채널로 나간 발송본(종류 무관, 예: 10:00 이면 07:45 아침)
  둘 다 첫 인사 문장과 '경분이 한마디'만 비교
- check: 오늘 첫 인사·한마디의 각 문장을 직전 발송본의 각 문장과 '문장 안에서만' 비교해
  띄어쓰기를 뺀 MIN_RUN 글자 이상 같은 구절이 있으면 경고. 시장 상용 표현(변동성이 이어질, FOMC를 앞두고 등)과
  흔한 어미는 반복으로 보지 않음.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

from . import remarks
from .config import DATA_DIR

MIN_RUN = 6                 # 띄어쓰기를 뺀 같은 구절 최소 글자 수 ('세워 둔 원칙을' = 6)
MIN_LEFT = 5                # 상용 표현·어미를 빼고도 남아야 하는 글자 수
# 시장 상용 표현: 매일 나와도 반복으로 보지 않음 (띄어쓰기 없이 비교)
COMMON = [
    "변동성이이어질", "변동성이이어지", "변동성이커질", "변동성이확대", "변동성확대", "변동성이", "변동성",
    "를앞두고", "을앞두고", "를앞둔", "을앞둔", "를앞", "을앞", "앞두고", "앞둔",
    "FOMC", "CPI", "PCE", "PPI", "연준", "금리인하", "금리인상", "금리", "기준금리", "실적발표", "실적시즌", "실적",
    "경계감", "관망세", "관망", "투자심리", "차익실현", "저가매수", "매물", "수급", "외국인", "기관", "개인",
    "순매수", "순매도", "반도체", "지수", "상승", "하락", "약세", "강세", "보합", "마감", "출발", "장세", "흐름",
    "국내증시", "미국증시", "뉴욕증시", "증시", "코스피", "코스닥", "나스닥", "오늘", "시장", "투자자", "여러분", "하루",
    "지켜보", "주목", "이어질", "이어지", "가능성", "전망", "예상",
]
COMMON.sort(key=len, reverse=True)
ENDINGS = re.compile(r"(?:하겠|했|겠|있|없|됩|입|합|습|드립|봅|갑|옵)?니다|[,!?…·'\"‘’“”()]")


def opening(text: str) -> str:
    """제목 다음 첫 인사 줄 (이모지 빼고)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("🧪 스냅샷 재현")]
    if len(lines) < 2:
        return ""
    return re.sub(r"^[^\w가-힣]+", "", lines[1]).strip()


def _published(path: Path | None) -> list[dict]:
    p = path or DATA_DIR / "drafts.json"
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    return [d for d in raw.values() if d.get("status") == "published" and d.get("text")]


def _ref(d: dict, label: str) -> dict:
    return {"date": str(d["created_at"])[:10], "kind": d.get("kind"), "label": label,
            "opening": opening(d["text"]), "remark": remarks.extract(d["text"])}


def previous_sent(kind: str, today: date, path: Path | None = None) -> dict | None:
    """전날(직전 거래일) 같은 시간대 발송본."""
    sent = [d for d in _published(path) if d.get("kind") == kind and str(d.get("created_at", ""))[:10] < today.isoformat()]
    if not sent:
        return None
    return _ref(max(sent, key=lambda d: d.get("created_at", "")), "전날 같은 시간대 발송본")


def previous_sent_today(kind: str, now: datetime, path: Path | None = None) -> dict | None:
    """오늘 바로 앞에 나간 발송본 (다른 시간대 포함, 지금 만드는 것보다 먼저 만든 것)."""
    from .config import market_of
    day = now.date().isoformat()
    cut = now.isoformat()
    sent = [d for d in _published(path) if str(d.get("created_at", ""))[:10] == day
            and str(d.get("created_at", "")) < cut
            and market_of(d.get("kind", "")) == market_of(kind)]      # 같은 채널(국내/미국) 발송본만 (2026-12-19)
    if not sent:
        return None
    return _ref(max(sent, key=lambda d: d.get("created_at", "")), "오늘 직전 발송본")


# 12/23 [14]: '남은 거래일은 이틀'·'거래일 하루' 같은 고유어, 괄호 날짜도 [실제: 사용자 전달 12/23 아침·12:30·마감 모두 '이번 주 남은 거래일 N일']
_DAYS = r"(?:\d+\s?(?:거래)?일|하루|이틀|사흘|나흘|닷새)"
TRADING_DAYS = re.compile(rf"(?:남은|이번\s?주)[^.\n]{{0,15}}?거래일[^.\n]{{0,15}}?{_DAYS}|거래일(?:은|이|도)?\s?(?:\([^)]*\)\s?)?{_DAYS}")


WEEK_END = re.compile(r"이번\s?주[^.\n]{0,20}?(?:마지막\s?(?:국내\s?)?거래일|거래를\s?(?:마칩|마감합|마쳤|마감했|마무리)|거래가\s?(?:끝|마무리))")


def is_trading_days_fact(s: str) -> re.Match | None:
    """'이번 주 거래일이 며칠 남았나'를 말하는 문장인가 (숫자·우리말·'마지막 거래일'·'오늘로 거래를 마칩니다' 모두 같은 사실).
    장부(⚠️)는 이것 전부를, 자동 제외와 ❌ 는 일수를 말한 문장(TRADING_DAYS)만 봄: 넓힌 WEEK_END 는 ⚠️ 로만 알리고 지우지 않음
    (문장을 지우는 것도 자동 수정, 사용자 지시 2026-12-25)."""
    return TRADING_DAYS.search(s or "") or WEEK_END.search(s or "")


def sent_today_points(kind: str, now: datetime, path: Path | None = None) -> list[dict]:
    """12/22 [9]: 오늘 앞서 나간 발송본(같은 채널)의 체크포인트·한마디 문장 → 되풀이 검사용 (스냅샷에 저장)."""
    from .config import market_of
    day, cut = now.date().isoformat(), now.isoformat()
    out = []
    for d in sorted(_published(path), key=lambda d: d.get("created_at", "")):
        c = str(d.get("created_at", ""))
        if c[:10] != day or c >= cut or market_of(d.get("kind", "")) != market_of(kind):
            continue
        out.append({"kind": d.get("kind"), "time": c[11:16],
                    "lines": checkpoint_lines(d["text"]) + split_sentences(remarks.extract(d["text"])),
                    "trading_days": any(TRADING_DAYS.search(ln) for ln in d["text"].splitlines()[1:]),
                    "week_end": any(WEEK_END.search(ln) for ln in d["text"].splitlines()[1:])})
    return out


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?。])\s+|\n+", text or "") if s.strip()]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", ENDINGS.sub(" ", s or "")).rstrip(".")


def _left(phrase: str) -> int:
    """상용 표현을 빼고 남는 글자 수."""
    for c in COMMON:
        phrase = phrase.replace(c, "")
    return len(phrase)


def common_phrases(a: str, b: str, n: int = MIN_RUN) -> list[str]:
    """문장 a 와 문장 b 사이에서만, 띄어쓰기·어미를 뺀 뒤 n글자 이상 겹치는 구절 (상용 표현만으로 된 것은 제외)."""
    x, y = _norm(a), _norm(b)
    found = set()
    for i in range(len(x) - n + 1):
        if x[i:i + n] in y:
            j = i + n
            while j < len(x) and x[i:j + 1] in y:
                j += 1
            found.add(x[i:j])
    out = []
    for f in sorted(found, key=len, reverse=True):
        if _left(f) >= MIN_LEFT and not any(f in o for o in out):
            out.append(f)
    return out


def check(text: str, snap: dict) -> list[str]:
    """경고 목록 (발송 차단 아님). 비교 대상: 전날 같은 시간대 발송본, 오늘 직전 발송본."""
    out = []
    for key, name in (("previous_sent", "전날 같은 시간대 발송본"), ("previous_sent_today", "오늘 직전 발송본")):
        prev = snap.get(key) or {}
        if not prev:
            continue
        before = split_sentences(prev.get("opening", "")) + split_sentences(prev.get("remark", ""))
        for label, cur in (("첫 문장", opening(text)), ("한마디", remarks.extract(text))):
            same, exact = [], []
            for s in split_sentences(cur):
                for p in before:
                    if _norm(s) and _norm(s) == _norm(p):
                        exact.append(s)
                    same += [f for f in common_phrases(s, p) if f not in same]
            if exact:
                out.append(f"{name}({prev.get('date', '?')})과 글자 그대로 같은 문장({label}): {exact[0][:40]}")
            elif same:
                out.append(f"{name}({prev.get('date', '?')})과 같은 표현 반복({label}): {', '.join(same[:3])}")
    return out


def _share(a: str, b: str) -> tuple[float, list[str]]:
    """a 가 b 와 얼마나 겹치나: (겹친 글자 비율, 겹친 구절)."""
    same = common_phrases(a, b, n=MIN_RUN)
    na = len(_norm(a)) or 1
    return sum(len(s) for s in same) / na, same


def checkpoint_lines(text: str) -> list[str]:
    """'체크포인트' 제목 아래 항목들."""
    out, inside = [], False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            inside = False
            continue
        if "체크포인트" in s and not s.startswith("•"):
            inside = True
            continue
        if inside and s.startswith("•"):
            out.append(s.lstrip("• "))
    return out


def self_check(text: str, snap: dict) -> list[str]:
    """경고: 첫 문장이 전문가 코멘트를 거의 그대로 옮김 / 체크포인트가 첫 문장 내용을 반복."""
    out = []
    first = opening(text)
    if not first:
        return out
    for v in snap.get("expert_views") or []:
        src = " ".join(x for x in (v.get("quote"), v.get("headline"), v.get("summary")) if x)
        ratio, same = _share(first, src)
        if same and (ratio >= 0.4 or max(map(len, same)) >= 12):
            out.append(f"첫 문장이 전문가 코멘트와 거의 같음({v.get('firm', '')} {v.get('name', '')}): "
                       f"{', '.join(same[:2])} → 첫 문장은 지수·수급 숫자로 직접 쓰기")
            break
    for cp in checkpoint_lines(text):
        for s in split_sentences(first):
            same = [f for f in common_phrases(cp, s) if len(f) >= 8]
            if same:
                out.append(f"체크포인트가 첫 문장 내용을 반복: {', '.join(same[:2])}")
                break
    return out


def _section_lines(text: str, words: tuple[str, ...]) -> list[str]:
    """제목에 words 중 하나가 든 섹션의 줄 (전문가 시각·일정 섹션)."""
    out, inside = [], False
    for line in text.splitlines():
        t = line.strip()
        if not t:
            inside = False
            continue
        if not t.startswith(("•", "·", "-")):
            inside = any(w in t for w in words)
            continue
        if inside:
            out.append(t.lstrip("•·- "))
    return out


def cross_repeat(text: str, snap: dict) -> tuple[list[str], list[str]]:
    """12/22 [9]: 체크포인트·한마디가 같은 글의 전문가 시각·일정 섹션, 오늘 앞선 발송본의 체크포인트·한마디를 되풀이하는가.
    (실패, 경고). 실패: 오늘 앞선 발송본이 이미 말한 '이번 주 (남은) 거래일 N일'을 또 씀
    [실제: 사용자 전달 12/22 '이번 주 남은 거래일 2일'이 아침·12:30·마감에 반복]. 경고: 8글자 이상 같은 구절."""
    mine = checkpoint_lines(text) + split_sentences(remarks.extract(text))
    fails, warns = [], []
    earlier = snap.get("sent_today_points") or []
    said = [p for p in earlier if p.get("trading_days")]
    if said:                                   # 12/23 [14]: 체크포인트·한마디뿐 아니라 본문 전체 (제목 줄 제외)
        body = [l for l in text.splitlines()[1:] if l.strip()]
        hit = next((m for m in body if TRADING_DAYS.search(m)), None)
        if hit:
            fails.append(f"오늘 앞선 발송본({said[0].get('time', '?')})이 이미 말한 거래일 수를 또 씀: "
                         f"'{TRADING_DAYS.search(hit).group(0)}' → 빼기")
    if not mine:
        return fails, warns
    others = [("전문가·일정 섹션", l) for l in _section_lines(text, ("전문가", "일정"))]
    others += [(f"오늘 {p.get('time', '?')} 발송본", l) for p in earlier for l in p.get("lines") or []]
    for m in mine:
        for where, o in others:
            same = [f for f in common_phrases(m, o) if len(f) >= 8]
            if same:
                warns.append(f"체크포인트·한마디가 {where} 문장을 되풀이: {', '.join(same[:2])}")
                break
    return fails, sorted(set(warns))[:3]


def week_end_repeat(text: str, snap: dict) -> list[str]:
    """⚠️: 앞선 발송본이 이미 말한 '이번 주 거래일' 사실을 '마지막 거래일'·'거래를 마칩니다'로 바꿔 또 씀 (또는 그 반대)."""
    said = [p for p in (snap or {}).get("sent_today_points") or [] if p.get("trading_days") or p.get("week_end")]
    for ln in text.splitlines()[1:] if said else ():
        m = is_trading_days_fact(ln)
        if m and not (TRADING_DAYS.search(ln) and any(p.get("trading_days") for p in said)):      # 그 경우는 cross_repeat 가 ❌
            return [f"오늘 앞선 발송본({said[0].get('time', '?')})이 이미 말한 이번 주 거래일 이야기를 또 씀: '{m.group(0)}' → 직접 확인"]
    return []


def drop_sent_today_repeats(text: str, snap: dict) -> tuple[str, list[str]]:
    """12/23 [14]: 같은 날 이미 보낸 브리핑에 있던 문장이면 발송 전에 뺌 → (고친 글, 뺀 것 목록).
    ① 오늘 앞선 발송본이 이미 말한 이번 주 (남은) 거래일 수 문장 ② 앞선 발송본 체크포인트·한마디와 글자 그대로 같은 문장."""
    earlier = (snap or {}).get("sent_today_points") or []
    if not earlier or not text:
        return text, []
    said = any(p.get("trading_days") for p in earlier)
    before = {_norm(l) for p in earlier for l in p.get("lines") or [] if _norm(l)}
    lines, dropped = text.splitlines(), []
    out = lines[:1]
    for line in lines[1:]:
        st = line.strip()
        if not st or st.startswith("⚠️"):
            out.append(line)
            continue
        bullet = re.match(r"^(\s*[•·-]\s*)", line)
        head = bullet.group(1) if bullet else ""
        mark = remarks.MARK if remarks.MARK in line else ""
        body = line[len(head):]
        prefix = ""
        if mark:
            prefix, body = body.split(mark, 1)
            prefix += mark + " "
            body = body.strip()
        kept = []
        for sent in split_sentences(body) or [body]:
            if (said and TRADING_DAYS.search(sent)) or (_norm(sent) and _norm(sent) in before):
                dropped.append(sent)
                continue
            kept.append(sent)
        if not kept and (head or not mark):
            if body.strip():
                continue                       # 문장이 전부 빠진 줄은 통째로 뺌
        out.append(head + prefix + " ".join(kept) if (kept or mark) else line)
    if not dropped:
        return text, []
    from .writer import drop_empty_sections
    return drop_empty_sections("\n".join(out)), dropped
