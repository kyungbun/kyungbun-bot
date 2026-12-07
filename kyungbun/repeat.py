"""전날(직전) 발송본과 같은 표현 반복 막기.

- previous_sent: 같은 종류 브리핑 중 오늘 이전에 채널로 나간 마지막 발송본의 첫 인사 문장과 '경분이 한마디'
- check: 오늘 초안의 첫 인사 문장·한마디가 직전 발송본과 같은 표현(띄어쓰기·어미를 빼고 5글자 이상 같은 구절)을 쓰면 실패
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from . import remarks
from .config import DATA_DIR

MIN_RUN = 5          # 띄어쓰기를 뺀 같은 구절 글자 수
# 같은 구절로 치지 않는 흔한 어미·표현 (매일 나와도 반복으로 보지 않음)
ENDINGS = re.compile(r"(?:하겠|했|겠|있|없|됩|입|합|습|드립|봅|갑|옵)?니다|[.,!?…·'\"‘’“”()]|"
                     r"오늘|시장|투자자|여러분|하루|지켜보|국내 ?증시[는가도의]?|미국 ?증시[는가도의]?|코스피[는가도의]?|코스닥[은이도의]?|뉴욕 ?증시[는가도의]?")


def opening(text: str) -> str:
    """제목 다음 첫 인사 줄 (이모지 빼고)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("🧪 스냅샷 재현")]
    if len(lines) < 2:
        return ""
    return re.sub(r"^[^\w가-힣]+", "", lines[1]).strip()


def previous_sent(kind: str, today: date, path: Path | None = None) -> dict | None:
    p = path or DATA_DIR / "drafts.json"
    if not p.exists():
        return None
    raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    sent = [d for d in raw.values() if d.get("kind") == kind and d.get("status") == "published"
            and str(d.get("created_at", ""))[:10] < today.isoformat() and d.get("text")]
    if not sent:
        return None
    d = max(sent, key=lambda d: d.get("created_at", ""))
    return {"date": str(d["created_at"])[:10], "opening": opening(d["text"]), "remark": remarks.extract(d["text"])}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", ENDINGS.sub(" ", s or ""))


def common_phrases(a: str, b: str, n: int = MIN_RUN) -> list[str]:
    """띄어쓰기·흔한 어미를 뺀 뒤 n글자 이상 겹치는 구절 (가장 긴 것부터, 서로 포함되는 것은 하나만)."""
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
        if not any(f in o for o in out):
            out.append(f)
    return out


def check(text: str, snap: dict) -> list[str]:
    prev = snap.get("previous_sent") or {}
    if not prev:
        return []
    today = {"첫 문장": opening(text), "한마디": remarks.extract(text)}
    before = " ".join([prev.get("opening", ""), prev.get("remark", "")])
    fails = []
    for label, cur in today.items():
        same = common_phrases(cur, before)
        if same:
            fails.append(f"직전 발송본({prev.get('date', '?')})과 같은 표현 반복({label}): {', '.join(same[:3])}")
    return fails
