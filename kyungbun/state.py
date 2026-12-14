"""하루 단위 상태 파일 data/state/YYYY-MM-DD.json.

- prev_close: 아침에 저장한 국내 지수 '전일 종가'. 10:00·12:30·16:00 브리핑이 같은 기준을 씁니다.
- (이후) 언급한 종목·전문가·기사 URL 등 하루 중복 방지용 기록도 여기에 둡니다.
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from .config import DATA_DIR

FOLDER = DATA_DIR / "state"


def path(day: date, folder: Path | None = None) -> Path:
    return (folder or FOLDER) / f"{day.isoformat()}.json"


def load(day: date, folder: Path | None = None) -> dict:
    p = path(day, folder)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def readonly() -> bool:
    """배포 뒤 점검·/run 읽기 전용 실행 (postcheck 가 KYUNGBUN_READONLY=1 로 띄움): 상태·초안·기록 파일을 쓰지 않음."""
    return os.environ.get("KYUNGBUN_READONLY") == "1"


def update(day: date, folder: Path | None = None, **values) -> dict:
    data = load(day, folder)
    data.update(values)
    if readonly():
        return data
    p = path(day, folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def prev_close_from_indexes(rows: list[dict], today: date | None = None, preopen: bool = False) -> dict[str, float]:
    """오늘의 '전일 종가'.

    - 시세가 오늘 거래된 값이면: 지금가 - 등락폭
    - 아직 오늘 장이 안 열려 시세가 지난 거래일 값이면(아침 07:45): 그 값 자체가 전일 종가
    """
    out = {}
    for r in rows:
        if r.get("price") is None:
            continue
        traded = str(r.get("traded_at") or "")[:10]
        key = r.get("code") or r["symbol"]
        # preopen(09:00 전 아침): 장이 안 열렸으니 보이는 값이 곧 전일 종가. 12/14 [실제: 작업 환경 08:00 아침 미리보기가
        # 코스피 5,351.09(목요일 종가)를 기준으로 저장 → 마감 미리보기 '코스피 -4.11%' (네이버 +1.32%)]. 시세 날짜가 비어
        # '지금가 - 등락폭'(금요일 등락을 뺀 목요일 값)으로 간 것으로 보임 (그 시각 응답은 못 봐서 원인 확정 못 함)
        if preopen or (today and traded and traded < today.isoformat()):
            out[key] = r["price"]
        elif r.get("change") is not None:
            out[key] = round(r["price"] - r["change"], 2)
    return out


def apply_prev_close(rows: list[dict], prev: dict[str, float]) -> list[str]:
    """저장된 전일 종가로 등락폭·등락률을 다시 계산. 네이버 값과 0.05%p 넘게 다르면 경고 문구를 돌려줍니다."""
    warnings = []
    for r in rows:
        base = prev.get(r.get("code") or r.get("symbol"))
        if not base or r.get("price") is None:
            continue
        change = round(r["price"] - base, 2)
        pct = round(change / base * 100, 2)
        if r.get("change_pct") is not None and abs(pct - r["change_pct"]) > 0.05:
            warnings.append(f"{r.get('name')} 등락률이 기준과 다름: 네이버 {r['change_pct']}% / 아침 기준 {pct}%")
        r.update({"prev_close": base, "change": change, "change_pct": pct})
    return warnings
