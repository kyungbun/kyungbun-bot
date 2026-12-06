"""외부 데이터 수집기. 각 함수는 실패하면 예외를 던지고, collect.py 가 잡아서 기록합니다."""

import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; kyungbuni-bot/1.0)"}
TIMEOUT = 15


def get_json(url: str, params: dict | None = None) -> dict | list:
    r = requests.get(url, params=params, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def to_float(value) -> float | None:
    """'2,512.30' / '+1.2' / '-0.53%' / 12.3 / None -> float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).replace(",", "").replace("%", "").replace("+", "").strip()
    if s in ("", "-", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None
