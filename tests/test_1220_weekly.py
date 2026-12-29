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
    # 12/25(크리스마스)는 실패 아님. 12/29 [J]1: 12/21(FF 가 그날을 다루지만 미국 지표 0건)도 나스닥 실패면 '확인 못 함'
    # [실제: 12/29 07:18 미국장 마감 - 나스닥 ReadTimeout 을 '지표 없음'으로 봄 → 사용자 지시로 실패 처리]
    assert "2026-12-25" not in failed
    assert "2026-12-21" in failed and "2026-12-23" in failed and "2026-12-24" in failed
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


# ---------- 휴장일 자동 일정 (12/20 요청) ----------
def _holiday_items(monkeypatch, start, end):
    def broken(url, day, **k):
        raise ValueError("나스닥 빈 응답 6회 연속 (No record found)")
    monkeypatch.setattr(econcal, "_get", broken)
    monkeypatch.setattr(ffcal, "fetch", lambda: FF)
    from kyungbun.market_calendar import is_trading_day
    items, _ = econcal.collect(start, end, is_trading_day)
    return items


def test_market_holidays_christmas_week(monkeypatch):
    from kyungbun import collect
    items = _holiday_items(monkeypatch, date(2026, 12, 21), date(2026, 12, 27))
    hol = [(i["kst_date"].isoformat(), i["text"]) for i in items if i.get("market_holiday")]
    assert sorted(hol) == [("2026-12-25", "03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)"),
                   ("2026-12-25", "🇰🇷 국내 증시 휴장 (성탄절)"),
                   ("2026-12-25", "🇺🇸 미국 증시 휴장 (크리스마스)")]
    grouped = econcal.group(econcal.top(items, 14))
    assert {"date": "2026-12-25", "weekday": "금",
            "items": ["03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)",
                      "🇰🇷 국내 증시 휴장 (성탄절)", "🇺🇸 미국 증시 휴장 (크리스마스)"]} in grouped     # 시각 있는 것 먼저
    releases.label_calendar(items, FF)                     # 다른 일정 처리에 넣어도 오류 없음
    collect.calendar_warnings(items)
    # 12/24 마감시황 '오늘 밤 미국장'에 조기 폐장 한 줄
    assert collect.tonight_us(items, datetime(2026, 12, 24, 16, 0, tzinfo=KST)) == ["12/25(금) 03:00 🇺🇸 뉴욕증시 조기 폐장 (뉴욕 13:00)"]   # [실제: 사용자 전달 12/24 요청 형식]


def test_market_holidays_year_end_and_dst(monkeypatch):
    items = _holiday_items(monkeypatch, date(2026, 12, 28), date(2027, 1, 3))
    hol = [(i["kst_date"].isoformat(), i["text"]) for i in items if i.get("market_holiday")]
    assert ("2026-12-31", "🇰🇷 국내 증시 휴장 (연말 휴장)") in hol
    assert ("2027-01-01", "🇰🇷 국내 증시 휴장 (신정)") in hol
    assert ("2027-01-01", "🇺🇸 미국 증시 휴장 (새해 첫날)") in hol
    summer = econcal.market_holidays(date(2027, 7, 4), date(2027, 7, 6), lambda d: True)
    assert [i["text"] for i in summer] == ["🇺🇸 미국 증시 휴장 (독립기념일 대체 휴일)"]     # 2027-07-05(월)
    july3 = econcal.market_holidays(date(2026, 7, 3), date(2026, 7, 4), lambda d: True)
    assert all("조기 폐장" not in i["text"] for i in july3)       # 2026-07-03 은 독립기념일 대체 휴장 → 조기 폐장 아님


def test_us_channel_tonight_skips_holiday_items():
    from kyungbun import us_collect
    k = datetime(2026, 12, 25, 3, 0, tzinfo=KST)
    items = [{"kst": k, "kst_date": k.date(), "flag": "🇺🇸", "text": "03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)",
              "market_holiday": True}]
    assert us_collect.tonight_items(items, datetime(2026, 12, 24, 22, 45, tzinfo=KST)) == []
