"""브리핑 종류별 발송 채널 고르기 (2026-12-19 미국주식 채널 추가).

- 국내(kr): .env CHANNEL_KR (지금까지와 같음)
- 미국(us): data/channels.json 의 {"us": "@아이디"} 가 있으면 그 값, 없으면 .env CHANNEL_US
  data/channels.json 은 관리자 텔레그램 명령 /setchannel us @아이디 가 저장 (재시작·SSH 없이 바로 적용, 커밋 안 함)
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import DATA_DIR, market_of

FILE = DATA_DIR / "channels.json"


def load(path: Path | None = None) -> dict:
    try:
        data = json.loads((path or FILE).read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(market: str, chat: str, title: str = "", path: Path | None = None) -> dict:
    p = path or FILE
    data = load(p)
    data[market] = chat
    if title:
        data.setdefault("titles", {})[market] = title
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def channel_us(settings, path: Path | None = None) -> str:
    return str(load(path).get("us") or getattr(settings, "channel_us", "") or "").strip()


def channel_for(settings, kind: str, path: Path | None = None) -> str:
    """kind 의 발송 채널 ('' = 미설정). 지표 속보(flash)·국내 속보(alert)는 국내 채널."""
    if market_of(kind) == "us":
        return channel_us(settings, path)
    return str(getattr(settings, "channel_kr", "") or "")


def source_of_us(settings, path: Path | None = None) -> str:
    """미국 채널 값이 어디서 왔는지 (/status·check 표시용)."""
    if load(path).get("us"):
        return "data/channels.json"
    return ".env CHANNEL_US" if getattr(settings, "channel_us", "") else ""
