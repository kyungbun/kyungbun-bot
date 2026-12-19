"""그날 시장 분위기로 경분이 표정(상승/하락/횡보)을 고릅니다."""
from __future__ import annotations

MOODS = {
    "up": {"label": "상승", "line": "시장 분위기가 밝습니다. 오늘 흐름을 차분히 짚어보겠습니다.", "emoji": "😺📈"},
    "down": {"label": "하락", "line": "시장이 크게 흔들렸습니다. 오늘은 조심스럽게 장을 지켜보겠습니다.", "emoji": "😿📉"},
    "flat": {"label": "보합", "line": "뚜렷한 방향 없이 숨을 고르는 장입니다.", "emoji": "😼➖"},
}


WEEKLY_LINES = {
    "up": "지난주 국내 증시는 오름세로 한 주를 마쳤습니다.",
    "down": "지난주 국내 증시는 약세로 한 주를 마쳤습니다.",
    "flat": "지난주 국내 증시는 큰 방향 없이 한 주를 보냈습니다.",
}

MONDAY_WORD = {"up": "오름세로", "down": "약세로", "flat": "보합권에서"}


def _pct(rows: list[dict], key: str, value: str) -> float | None:
    for r in rows or []:
        if r.get(key) == value and r.get("change_pct") is not None:
            return r["change_pct"]
    return None


def pick_mood(snap: dict, threshold: float = 0.3) -> str:
    if snap.get("kind") == "weekly":
        pct = _pct(snap.get("last_week", []), "symbol", "^KS11")
    elif snap.get("kind") in ("us_close", "us_weekly"):      # 미국 채널: S&P500·나스닥 종가(주간은 주간) 등락 평균
        rows = snap.get("us_indexes" if snap["kind"] == "us_close" else "us_week_indexes", [])
        vals = [v for v in (_pct(rows, "symbol", "^GSPC"), _pct(rows, "symbol", "^IXIC")) if v is not None]
        pct = sum(vals) / len(vals) if vals else None
    elif snap.get("kind") == "us_pre":                       # 미국 프리뷰: 지수 선물 등락 평균
        rows = snap.get("us_futures", [])
        vals = [v for v in (_pct(rows, "symbol", "ES=F"), _pct(rows, "symbol", "NQ=F")) if v is not None]
        pct = sum(vals) / len(vals) if vals else None
    elif snap.get("kind") == "morning":
        rows = snap.get("global_markets", [])
        vals = [v for v in (_pct(rows, "symbol", "^GSPC"), _pct(rows, "symbol", "^IXIC")) if v is not None]
        pct = sum(vals) / len(vals) if vals else None
    else:
        pct = _pct(snap.get("kr_indexes", []), "code", "KOSPI")
    if pct is None:
        return "flat"
    if pct >= threshold:
        return "up"
    if pct <= -threshold:
        return "down"
    return "flat"
