"""'경분이 한마디'를 매일 다르게 쓰기 위한 최근 문장 기록 (data/recent_remarks.json).

- AI가 쓸 때: 최근 문장 목록을 같이 보내 같은 말·같은 구조를 반복하지 않게 합니다.
- AI 없이 쓸 때: 아래 문장 모음에서 최근에 안 쓴 것을 고릅니다.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

from .config import DATA_DIR

FILE = DATA_DIR / "recent_remarks.json"
KEEP = 30
MARK = "경분이 한마디:"

# AI 없이 쓸 때 쓰는 문장 모음 (사람이 건네는 말투, 매수·매도 권유 없음)
POOL = {
    "down": [
        "흔들리는 날은 계좌를 조금 덜 들여다보는 것도 방법입니다. 시장은 늘 그랬듯 제자리를 찾아갑니다.",
        "급락장에서 가장 비싼 실수는 조급함이라고들 하죠. 오늘은 숨 한번 고르고 가시면 좋겠습니다.",
        "하락은 언제 겪어도 불편합니다. 그래도 지나고 보면 이런 날들도 결국 지나가 있었습니다.",
        "오늘 같은 날은 새로운 결정보다 처음 세워둔 원칙을 다시 한번 꺼내 보는 날로 삼으시면 어떨까요.",
        "변동성이 큰 날에는 쉬는 것도 투자라는 말을 떠올려 봅니다. 마음 너무 상하지 않으셨으면 합니다.",
        "시장이 겁을 줄수록 내 계획이 무엇이었는지 차분히 돌아보는 게 도움이 됩니다. 오늘도 같이 버텨보시죠.",
        "비가 오래 와도 그치지 않는 비는 없었습니다. 오늘 하루도 고생 많으셨습니다.",
        "마음 편한 장만 있을 수는 없겠지요. 너무 자책하지 마시고, 차분하게 함께 지켜보겠습니다.",
    ],
    "up": [
        "좋은 날일수록 한 걸음 물러서서 보는 여유가 필요한 것 같습니다.",
        "분위기가 좋을 때 들뜨지 않는 것, 오래 가는 투자자들의 공통된 습관이라고 생각합니다.",
        "수익이 난 분들께는 축하를 드립니다. 다만 들뜬 마음은 잠시 내려두셔도 좋겠습니다.",
        "볕 좋은 날에도 우산은 챙겨두는 것, 시장에서 배운 작은 지혜입니다.",
        "반가운 흐름이지만 내일도 오늘과 같은 마음으로 차분하게 보겠습니다.",
        "오르는 장에서도 원칙은 그대로입니다. 오늘의 좋은 흐름을 편하게 즐기시길 바랍니다.",
    ],
    "flat": [
        "방향이 없는 날은 쉬어가며 다음을 준비하는 날로 삼아도 충분합니다.",
        "조용한 장은 조금 지루하지만, 생각을 정리하기엔 좋은 시간입니다.",
        "큰 움직임이 없을 때 내 종목을 한 번 더 들여다봐 두면 나중에 힘이 됩니다.",
        "급할 것 없는 하루입니다. 오늘도 차분하게 함께 지켜보겠습니다.",
        "횡보도 시장의 일부입니다. 조급해하지 않는 하루 보내시길 바랍니다.",
    ],
}


def recent(n: int = 14, path: Path | None = None) -> list[str]:
    path = path or FILE
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))[-n:]
    except (ValueError, OSError):
        return []


def add(text: str, path: Path | None = None) -> None:
    if not text:
        return
    from .state import readonly
    if readonly():
        return
    path = path or FILE
    items = [t for t in recent(KEEP, path) if t != text] + [text]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items[-KEEP:], ensure_ascii=False, indent=1), encoding="utf-8")


def extract(briefing: str) -> str:
    """브리핑 본문에서 '경분이 한마디:' 뒤 문장을 꺼냅니다 (다음 줄로 이어지면 그 줄까지)."""
    m = re.search(rf"{re.escape(MARK)}\s*(.+?)(?:\n\s*\n|\n⚠️|$)", briefing, re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def pick(mood: str, rng: random.Random | None = None, path: Path | None = None) -> str:
    """최근에 안 쓴 문장 중 하나 (모두 썼으면 가장 오래전에 쓴 것)."""
    rng = rng or random.Random()
    used = recent(KEEP, path)
    pool = POOL.get(mood, POOL["flat"])
    fresh = [p for p in pool if p not in used]
    if fresh:
        return rng.choice(fresh)
    return min(pool, key=lambda p: used.index(p) if p in used else -1)


def sent_between(start, end, drafts_file: Path | None = None) -> list[dict]:
    """채널로 나간(published) 초안의 한마디 [{date, kind, mood, remark}] (톤 분석용, 읽기만 함, AI·외부 요청 없음)."""
    p = drafts_file or DATA_DIR / "drafts.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return []
    out = []
    for d in raw.values():
        day = str(d.get("created_at", ""))[:10]
        if d.get("status") != "published" or d.get("test") or not (start.isoformat() <= day <= end.isoformat()):
            continue
        r = extract(d.get("text", ""))
        if r:
            out.append({"date": day, "kind": d.get("kind", ""), "mood": d.get("mood", ""), "remark": r,
                        "created_at": d.get("created_at", "")})
    return sorted(out, key=lambda x: x["created_at"])
