"""12/20 주간 브리핑 초안 피드백: '결과 확인 못 함' 10줄 반복 → 한 줄로, 미국 공휴일·지표 없는 날을 '수집 실패'로 표시하지 않음.

값 표시:
- '결과 확인 못 함' 줄 문구는 [실제: 12/20 주간 브리핑 초안, 사용자 붙여넣기]
- ForexFactory 행(나라·제목·시각)은 [임의] (형식만 실제 응답과 같음)
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import releases, weekreview
from kyungbun.sources import econcal, ffcal

KST = ZoneInfo("Asia/Seoul")
PASTED = ([f"미국 12/{d}(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음)" for d in range(14, 19)]
          + [f"미국 12/{d}(현지) 경제지표: 결과 확인 못 함 (나스닥·ForexFactory 일정 모두 응답 없음)" for d in range(14, 19)])


def test_merge_repeated_unconfirmed_lines():
    out = weekreview.merge_unconfirmed(PASTED + ["미국 CPI: 2.9% (12/10 22:30 발표)"])
    assert out == ["미국 12/14~12/18(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음, 5일)",
                   "미국 12/14~12/18(현지) 경제지표: 결과 확인 못 함 (나스닥·ForexFactory 일정 모두 응답 없음, 5일)",
                   "미국 CPI: 2.9% (12/10 22:30 발표)"]
    assert weekreview.merge_unconfirmed(PASTED[:1]) == PASTED[:1]          # 하루뿐이면 그대로


def test_us_holiday():
    assert econcal.us_holiday(date(2026, 12, 25)) == "Christmas Day"
    assert econcal.us_holiday(date(2026, 12, 24)) == "" and econcal.us_holiday(date(2027, 3, 26)) == ""


FF = [{"country": "EUR", "title": "German Ifo", "date": "2026-12-21T04:00:00-05:00", "forecast": "", "previous": ""},   # [임의]
      {"country": "USD", "title": "CB Consumer Confidence", "date": "2026-12-22T10:00:00-05:00", "forecast": "101.6",
       "previous": "103.3"}]                                                                                         # [임의]


def test_next_week_failed_days_skip_holiday_and_ff_covered(monkeypatch):
    def broken(url, day, **k):
        raise ValueError("나스닥 빈 응답 6회 연속 (No record found)")
    monkeypatch.setattr(econcal, "_get", broken)
    monkeypatch.setattr(ffcal, "fetch", lambda: FF)
    items, errs = econcal.collect(date(2026, 12, 21), date(2026, 12, 27), lambda d: d.weekday() < 5)
    failed = sorted(e.split(": ", 1)[1] for e in errs if e.startswith(econcal.DAY_FAILED))
    # 12/21(FF 가 그날을 다룸, 미국 지표 없음)·12/25(크리스마스)는 실패 아님. FF 범위 밖(12/23·12/24)만 실패
    assert "2026-12-21" not in failed and "2026-12-25" not in failed
    assert "2026-12-23" in failed and "2026-12-24" in failed
    assert any("크리스마스" in e or "Christmas" in e for e in errs)


def test_week_review_gaps_skip_holiday_and_earnings():
    now = datetime(2026, 12, 27, 21, 0, tzinfo=KST)
    gaps = releases.schedule_gaps([date(2026, 12, 25), date(2026, 12, 24)], [], {}, datetime(2026, 12, 21, tzinfo=KST), now, set())
    assert [g["display"] for g in gaps] == ["미국 12/24(현지) 경제지표"]

    def get(url, d):
        raise ValueError("응답 없음")
    errors: list[str] = []
    out, _ = releases.earnings_results(datetime(2026, 12, 25, 9, 0, tzinfo=KST), datetime(2026, 12, 27, 21, 0, tzinfo=KST),
                                       errors, get=get, surprise_of=lambda s: [])
    assert not any("12/25" in r["display"] for r in out)                     # 크리스마스는 실적 확인 대상 아님
