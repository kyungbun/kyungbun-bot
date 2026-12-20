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
