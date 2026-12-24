"""네이버 검색 API 하루 호출 수 (12/24 [11]: 2027-01-25 스펙 변경 대비, 하루 한도 5,000건).
/status 에 표시하고, ALERT_AT 을 넘으면 관리자에게 하루 한 번 알림. 실행 데이터는 data/naver_usage.json (커밋 안 함)."""
from __future__ import annotations

import json
import threading
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import DATA_DIR

FILE = DATA_DIR / "naver_usage.json"
DAILY_LIMIT = 5000
ALERT_AT = 4000
KEEP_DAYS = 14
_lock = threading.Lock()


def _today() -> str:
    return datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(n: int = 1, path: Path | None = None, day: str | None = None) -> int:
    """호출 n건 기록, 그날 누적 반환. 읽기 전용 모드(KYUNGBUN_READONLY)면 파일에 쓰지 않음."""
    from .state import readonly
    path = path or FILE
    day = day or _today()
    with _lock:
        data = _load(path)
        data[day] = {**data.get(day, {}), "count": int(data.get(day, {}).get("count", 0)) + n}
        if not readonly():
            for k in sorted(data)[:-KEEP_DAYS]:
                data.pop(k, None)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data[day]["count"]


def count(day: date | str | None = None, path: Path | None = None) -> int:
    d = str(day or _today())
    return int(_load(path or FILE).get(d, {}).get("count", 0))


def status_line(day: date | str | None = None, path: Path | None = None) -> str:
    n = count(day, path)
    return f"• 🔎 네이버 검색 API 오늘 {n:,}건 / 한도 {DAILY_LIMIT:,}건" + (" ⚠️ 알림 기준 넘음" if n > ALERT_AT else "")


def should_alert(day: date | str | None = None, path: Path | None = None) -> bool:
    """오늘 ALERT_AT 을 넘었고 아직 알리지 않았으면 True (알림 표시를 남김)."""
    from .state import readonly
    path = path or FILE
    d = str(day or _today())
    with _lock:
        data = _load(path)
        row = data.get(d, {})
        if int(row.get("count", 0)) <= ALERT_AT or row.get("alerted"):
            return False
        row["alerted"] = True
        data[d] = row
        if not readonly():
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return True
