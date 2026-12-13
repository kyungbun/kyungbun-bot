"""운영자가 직접 등록하는 주요 일정 (data/events_local.yaml, git 추적 안 함).

data/events.yaml 은 저장소에 들어 있는 예시 파일입니다. 봇이 이 파일을 고치면 서버 작업 폴더가
'수정됨' 상태가 되어 자동 배포가 멈추므로, 봇은 data/events_local.yaml 에만 씁니다.
(events_local.yaml 이 아직 없으면 예전 data/events.yaml 내용을 읽어 이어받습니다)


AI가 일정을 지어내지 않도록, 브리핑의 '일정' 섹션은 여기 등록된 것만 씁니다.
텔레그램에서 /event, /events, /delevent 명령으로 관리할 수 있습니다.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import yaml

from .config import DATA_DIR

EVENTS_FILE = DATA_DIR / "events_local.yaml"
LEGACY_FILE = DATA_DIR / "events.yaml"
WEEKDAYS = "월화수목금토일"
HEADER = """# 주요 일정 (아침 브리핑 '오늘 일정', 일요일 주간 브리핑 '다음 주 일정'에 쓰입니다)
# 텔레그램에서 봇에게  /event 12-10 22:30 미국 CPI 발표  처럼 보내면 자동으로 추가됩니다.
# 직접 고쳐도 됩니다. 형식:  "2026-12-10": ["22:30 미국 CPI 발표", ...]
"""


def load(path: Path | None = None) -> dict[str, list[str]]:
    if path is None:
        path = EVENTS_FILE if EVENTS_FILE.exists() else LEGACY_FILE
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(k): [str(x) for x in (v or [])] for k, v in data.items()}


def save(events: dict[str, list[str]], path: Path | None = None) -> None:
    from .state import readonly
    if readonly():
        return
    path = path or EVENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in sorted(events.items()) if v}
    body = yaml.safe_dump(clean, allow_unicode=True, sort_keys=True) if clean else ""
    path.write_text(HEADER + "\n" + body, encoding="utf-8")


def on(day: date, path: Path | None = None) -> list[str]:
    return load(path).get(day.isoformat(), [])


def between(start: date, end: date, path: Path | None = None) -> list[dict]:
    """start~end (포함) 일정을 날짜순으로: [{"date": "2026-12-10", "weekday": "목", "items": [...]}]"""
    events = load(path)
    out, d = [], start
    while d <= end:
        items = events.get(d.isoformat())
        if items:
            out.append({"date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()], "items": items})
        d += timedelta(days=1)
    return out


def parse_date(text: str, today: date) -> date:
    """'2026-12-10', '12-10', '12/10', '1210' -> date. 연도가 없으면 오늘 이후 가장 가까운 날짜."""
    t = text.strip()
    m = re.fullmatch(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[-./](\d{1,2})", t) or re.fullmatch(r"(\d{2})(\d{2})", t)
    if m:
        d = date(today.year, int(m[1]), int(m[2]))
        return d if d >= today - timedelta(days=1) else date(today.year + 1, d.month, d.day)
    raise ValueError(f"날짜 형식을 모르겠어요: {text}")


def add(day: date, text: str, path: Path | None = None) -> None:
    events = load(path)
    events.setdefault(day.isoformat(), []).append(text.strip())
    save(events, path)


def remove(day: date, index: int, path: Path | None = None) -> str:
    """index 는 1부터. 지운 일정 문장을 돌려줍니다."""
    events = load(path)
    items = events.get(day.isoformat(), [])
    if not 1 <= index <= len(items):
        raise IndexError(f"{day.isoformat()} 에 {index}번 일정이 없어요")
    removed = items.pop(index - 1)
    events[day.isoformat()] = items
    save(events, path)
    return removed


def next_week_range(today: date) -> tuple[date, date]:
    """다음 주 월요일 ~ 일요일. (일요일에 실행하면 바로 다음 날부터)"""
    monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    return monday, monday + timedelta(days=6)
