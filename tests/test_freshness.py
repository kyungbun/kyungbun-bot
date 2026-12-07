"""0-5 뉴스 신선도·정합성."""
from datetime import datetime
from zoneinfo import ZoneInfo

from kyungbun import freshness

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 7, 7, 45, tzinfo=KST).timestamp()


def ts(*a):
    return datetime(*a, tzinfo=KST).timestamp()


def test_older_than_48h_or_unknown_dropped():
    assert freshness.keep({"title": "코스피 마감", "published_ts": ts(2026, 12, 5, 9)}, NOW, 72)
    assert not freshness.keep({"title": "코스피 마감", "published_ts": ts(2026, 12, 4, 20)}, NOW, 72)
    assert not freshness.keep({"title": "코스피 마감", "published_ts": None}, NOW)


def test_relative_week_and_day_mismatch():
    # 토요일(지난주)에 쓴 '다음주 증시 일정'은 월요일 기준으로는 이번 주 얘기라 뜻이 바뀜 → 제외
    assert not freshness.keep({"title": "다음주 증시 일정 FOMC 주목", "published_ts": ts(2026, 12, 5, 18)}, NOW)
    assert freshness.keep({"title": "이번 주 FOMC 주목", "published_ts": ts(2026, 12, 7, 6)}, NOW)
    assert not freshness.keep({"title": "오늘 코스피 상승 출발 예상", "published_ts": ts(2026, 12, 6, 7)}, NOW)
    assert freshness.keep({"title": "뉴욕증시 혼조 마감", "published_ts": ts(2026, 12, 6, 7)}, NOW)


def test_expert_direction_only_warns():
    views = [{"firm": "키움증권", "name": "한지영", "quote": "코스피 상승 출발 예상, 반등 시도"},
             {"firm": "A증권", "name": "김철수", "quote": "하락 압력이 이어질 것"}]
    warns = freshness.direction_warnings(views, -1.2)
    assert len(warns) == 1 and "한지영" in warns[0] and "확인 필요" in warns[0]
    assert freshness.direction_warnings(views, -0.2) == []


def test_direction_handles_negation_and_shrink():
    d = freshness.direction
    assert d("하락 우려 축소로 매수세 유입") == 1
    assert d("하락에 대한 우려가 완화되고 있다") == 1
    assert d("상승 폭 둔화 예상") == -1
    assert d("상승폭 축소") == -1
    assert d("추가 하락하지 않을 것") == 0
    assert d("조정은 제한적일 것") == 0
    assert d("하락 우려 확대") == -1
    assert d("반등이 나올 것") == 1
    assert d("급락 이후 반등 시도") == 0
