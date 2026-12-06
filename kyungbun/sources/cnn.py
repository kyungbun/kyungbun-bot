"""CNN 공포·탐욕 지수 (Fear & Greed Index). 공식 API가 아니라 CNN 사이트가 쓰는 데이터 주소입니다."""
from __future__ import annotations

from . import get_json, to_float

URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
RATING_KR = {"extreme fear": "극단적 공포", "fear": "공포", "neutral": "중립",
             "greed": "탐욕", "extreme greed": "극단적 탐욕"}


def parse_fear_greed(data: dict) -> dict:
    fg = data["fear_and_greed"]
    score = to_float(fg.get("score"))
    if score is None:
        raise ValueError("공포·탐욕 점수가 없습니다")
    rating = str(fg.get("rating", "")).lower()
    return {"score": round(score, 1), "rating": rating, "rating_kr": RATING_KR.get(rating, rating),
            "previous_close": _r(fg.get("previous_close")), "previous_1_week": _r(fg.get("previous_1_week")),
            "previous_1_month": _r(fg.get("previous_1_month")), "timestamp": fg.get("timestamp")}


def _r(v):
    f = to_float(v)
    return None if f is None else round(f, 1)


def fear_greed() -> dict:
    return parse_fear_greed(get_json(URL))
