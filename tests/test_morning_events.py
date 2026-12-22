"""화~금 아침: 오늘·내일 일정 + 주요 이벤트 D-N (모의 테스트: 일정 값은 모두 [임의])."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

KST = ZoneInfo("Asia/Seoul")


def item(d, hm, text, pri):
    kst = datetime(d.year, d.month, d.day, *hm, tzinfo=KST) if hm else None
    return {"kst": kst, "kst_date": d, "text": text, "priority": pri}


def fake_items(monkeypatch, manual=None):
    # [임의] 화요일 12/8 기준 일정
    items = [item(date(2026, 12, 8), (22, 30), "22:30 🇺🇸 미국 신규 실업수당 청구건수", 2),
             item(date(2026, 12, 9), (10, 30), "10:30 🇨🇳 중국 소비자물가지수(CPI)", 1),
             item(date(2026, 12, 9), None, "🇺🇸 오라클(ORCL) 실적 발표", 3),
             item(date(2026, 12, 10), (4, 0), "04:00 🇺🇸 미국 FOMC 금리 결정", 1),
             item(date(2026, 12, 10), (22, 30), "22:30 🇺🇸 미국 소비자물가지수(CPI)", 1),
             item(date(2026, 12, 11), (22, 30), "22:30 🇺🇸 미국 생산자물가지수(PPI)", 2)]
    seen = {}

    def calendar_items(settings, errors, start, end, status=None):
        seen["range"] = (start, end)
        return [i for i in items if start <= i["kst_date"] <= end], manual or []
    monkeypatch.setattr(collect, "_calendar_items", calendar_items)
    return seen


def test_tuesday_today_tomorrow_and_dday(monkeypatch):
    seen = fake_items(monkeypatch, [{"date": "2026-12-09", "items": ["🇰🇷 직접 등록: 금통위 의사록"]}])
    ev = collect.morning_events(make_settings(), [], date(2026, 12, 8), False)
    assert seen["range"] == (date(2026, 12, 8), date(2026, 12, 14))
    assert ev["today_events"] == ["22:30 🇺🇸 미국 신규 실업수당 청구건수"]
    assert ev["tomorrow_label"] == "12/9(수)"
    assert ev["tomorrow_events"] == ["🇰🇷 직접 등록: 금통위 의사록", "10:30 🇨🇳 중국 소비자물가지수(CPI)",
                                     "🇺🇸 오라클(ORCL) 실적 발표"]
    assert ev["upcoming_key"] == ["12/10(목) 04:00 🇺🇸 미국 FOMC 금리 결정 (D-2)",
                                  "12/10(목) 22:30 🇺🇸 미국 소비자물가지수(CPI) (D-2)",
                                  "12/11(금) 22:30 🇺🇸 미국 생산자물가지수(PPI) (D-3)"]   # 12/22 [4]: 이번 주 남은 지표(중요도 2)도 포함
    snap = {"kind": "morning", "as_of": "2026-12-08 07:45 KST", **ev}
    text = TemplateWriter().write(snap, "flat")
    print("\n" + text)
    assert "📅 오늘 일정\n• 22:30" in text and "📅 내일 일정 (12/9(수))" in text
    assert "D-1" not in text
    assert "⏳ 다가오는 주요 일정\n• 12/10(목) 04:00 🇺🇸 미국 FOMC 금리 결정 (D-2)" in text


def test_monday_keeps_week_list(monkeypatch):
    fake_items(monkeypatch)
    ev = collect.morning_events(make_settings(), [], date(2026, 12, 7), True)
    assert [d["date"] for d in ev["this_week_events"]][:1] == ["2026-12-08"]
    assert ev["tomorrow_events"] == [] and ev["upcoming_key"] == []


def test_closing_uses_next_trading_day(monkeypatch):
    """마감시황 '내일 일정' = 다음 거래일: 금요일 12/11 → 월요일 12/14. 일정은 [임의]."""
    from kyungbun.market_calendar import next_trading_day
    assert next_trading_day(date(2026, 12, 11)) == date(2026, 12, 14)
    assert next_trading_day(date(2026, 12, 24)) == date(2026, 12, 28)     # 성탄절(금) 휴장 → 월요일
    assert next_trading_day(date(2026, 12, 8)) == date(2026, 12, 9)
    items = [item(date(2026, 12, 12), (22, 30), "토요일 일정", 2),
             item(date(2026, 12, 14), (10, 0), "10:00 🇨🇳 중국 산업생산", 2),
             item(date(2026, 12, 16), (4, 0), "04:00 🇺🇸 미국 FOMC 금리 결정", 1)]
    monkeypatch.setattr(collect, "_calendar_items",
                        lambda s, e, start, end, status=None: ([i for i in items if start <= i["kst_date"] <= end], []))
    ev = collect.morning_events(make_settings(), [], date(2026, 12, 11), False, next_day=date(2026, 12, 14))
    assert ev["tomorrow_label"] == "12/14(월)"
    assert ev["tomorrow_events"] == ["10:00 🇨🇳 중국 산업생산"]
    assert ev["upcoming_key"] == ["12/16(수) 04:00 🇺🇸 미국 FOMC 금리 결정 (D-5)"]
    snap = {"kind": "closing", "as_of": "2026-12-11 16:00 KST", **ev, "tomorrow_title": "다음 거래일(12/14(월)) 일정"}
    assert "📅 다음 거래일(12/14(월)) 일정\n• 10:00 🇨🇳 중국 산업생산" in TemplateWriter().write(snap, "flat")


def test_friday_morning_shows_monday(monkeypatch):
    """금요일 아침 '내일 일정' → 다음 거래일(월요일). 일정 [임의]."""
    items = [item(date(2026, 12, 12), (22, 30), "토요일 일정", 2),
             item(date(2026, 12, 14), (10, 0), "10:00 🇨🇳 중국 산업생산", 2)]
    monkeypatch.setattr(collect, "_calendar_items",
                        lambda s, e, start, end, status=None: ([i for i in items if start <= i["kst_date"] <= end], []))
    ev = collect.morning_events(make_settings(), [], date(2026, 12, 11), False, next_day=date(2026, 12, 14))
    assert ev["tomorrow_label"] == "12/14(월)" and ev["tomorrow_events"] == ["10:00 🇨🇳 중국 산업생산"]
