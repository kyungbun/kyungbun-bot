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


def test_expert_direction_conflict():
    views = [{"firm": "키움증권", "name": "한지영", "headline": "코스피 상승 출발 예상", "summary": "반등 시도"},
             {"firm": "A증권", "name": "김철수", "headline": "변동성 확대", "summary": "하락 압력"}]
    kept, warns = freshness.drop_contradicting(views, -1.2)
    assert [v["name"] for v in kept] == ["김철수"] and "한지영" in warns[0]
    assert freshness.drop_contradicting(views, -0.2) == (views, [])
