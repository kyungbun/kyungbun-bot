"""장중 실시간 속보 판단 (지수 급변·환율 급변). 사실 정보만 다룹니다."""
from __future__ import annotations

import json
from pathlib import Path

from .config import DATA_DIR
from .writer import DISCLAIMER

STATE_FILE = DATA_DIR / "alerts_state.json"
INDEX_NAME = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}


def load_state(today: str, path: Path = STATE_FILE) -> dict:
    if path.exists():
        st = json.loads(path.read_text(encoding="utf-8") or "{}")
        if st.get("date") == today:
            return st
    return {"date": today, "count": 0, "levels": {}}


def save_state(st: dict, path: Path = STATE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def _crossed(st: dict, key: str, value: float | None, base: float, inc: float) -> float:
    """|value| 가 base, base+inc, base+2*inc ... 중 새 기준선을 (같은 방향으로) 처음 넘으면 그 기준선, 아니면 0."""
    if value is None or base <= 0 or abs(value) < base:
        return 0
    level = int((abs(value) - base) // inc) + 1
    k = f"{key}{'+' if value > 0 else '-'}"
    if level > st["levels"].get(k, 0):
        st["levels"][k] = level
        return base + (level - 1) * inc
    return 0


def evaluate(st: dict, indexes: list[dict], fx: dict | None, cfg: dict, time_label: str) -> list[str]:
    """새로 보낼 속보 문장 목록을 돌려주고 st 를 갱신합니다.
    지수: index_move_pct(기본 2%)를 넘으면 알림, 이후 1%p 씩 더 움직일 때마다 (2%, 3%, 4% ...)
    환율: fx_move_won(기본 10원)을 넘으면 알림, 이후 같은 폭씩 (10원, 20원, 30원 ...)"""
    messages = []
    max_per_day = int(cfg.get("max_per_day", 3))
    base = float(cfg.get("index_move_pct", 2.0))
    for r in indexes:
        if st["count"] + len(messages) >= max_per_day:
            break
        line = _crossed(st, r["code"], r.get("change_pct"), base, 1.0)
        if line:
            pct = r["change_pct"]
            word = "상승" if pct > 0 else "하락"
            mark = "🔺" if pct > 0 else "🔻"
            messages.append(
                f"🚨 경분이 속보 ({time_label} 기준)\n\n"
                f"{INDEX_NAME.get(r['code'], r['code'])} {mark}{pct:+.2f}% ({r['price']:,.2f})\n"
                f"장중 {line:g}% 넘게 {word}하고 있습니다. 변동성이 커진 만큼 차분하게 지켜보시길 바랍니다.\n\n{DISCLAIMER}")
    fx_base = float(cfg.get("fx_move_won", 10))
    if fx and st["count"] + len(messages) < max_per_day:
        line = _crossed(st, "USDKRW", fx.get("change"), fx_base, fx_base)
        if line:
            word = "급등(원화 약세)" if fx["change"] > 0 else "급락(원화 강세)"
            messages.append(
                f"🚨 경분이 속보 ({time_label} 기준)\n\n"
                f"원/달러 환율 {fx['price']:,.1f}원 (전일 대비 {fx['change']:+.1f}원)\n"
                f"환율이 전일보다 {line:g}원 넘게 {word}했습니다.\n\n{DISCLAIMER}")
    st["count"] += len(messages)
    return messages
