"""그날 시장 분위기로 경분이 표정(상승/하락/횡보)을 고릅니다."""
from __future__ import annotations

MOODS = {
    "up": {"label": "상승 경분이", "line": "오늘 빨간불이다옹!", "emoji": "😺📈"},
    "down": {"label": "하락 경분이", "line": "파란불… 츄르로 버틴다옹", "emoji": "😿📉"},
    "flat": {"label": "횡보 경분이", "line": "오늘은 지켜보자옹.", "emoji": "😼➖"},
}


WEEKLY_LINES = {
    "up": "지난주는 빨간불이었다옹!",
    "down": "지난주는 파란불… 다음 주는 힘내자옹",
    "flat": "지난주는 숨 고르기였다옹.",
}

MONDAY_WORD = {"up": "빨간불이었", "down": "파란불이었", "flat": "숨 고르기였"}


def _pct(rows: list[dict], key: str, value: str) -> float | None:
    for r in rows or []:
        if r.get(key) == value and r.get("change_pct") is not None:
            return r["change_pct"]
    return None


def pick_mood(snap: dict, threshold: float = 0.3) -> str:
    if snap.get("kind") == "weekly":
        pct = _pct(snap.get("last_week", []), "symbol", "^KS11")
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
