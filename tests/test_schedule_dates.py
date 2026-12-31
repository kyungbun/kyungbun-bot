"""일정·날짜 (2027-01-01 정비 [H]). 날짜·일정 이름은 [실제: 사용자 전달 초안·달력], 숫자 표시는 줄마다."""
from datetime import date, datetime
from types import SimpleNamespace

from kyungbun import collect, validate, writer
from kyungbun.basis import KST, is_trading_day
from kyungbun.sources import econcal

MINUTES = {"kst": datetime(2026, 12, 31, 4, 0, tzinfo=KST), "kst_date": date(2026, 12, 31), "name": "미국 FOMC 의사록 공개", "flag": "🇺🇸",
           "text": "04:00 🇺🇸 미국 FOMC 의사록 공개", "priority": 1, "rows": []}                              # [실제: 12/30]


def _settings():
    return SimpleNamespace(raw={}, tz=KST, extra_holidays=[], naver_client_id="", us={})


def _events(monkeypatch, items, today, next_day, hour, closing):
    monkeypatch.setattr(collect, "_calendar_items", lambda *a, **k: ([dict(i) for i in items], []))
    return collect.morning_events(_settings(), [], today, False, next_day=next_day, now=datetime(today.year, today.month, today.day, hour, 0, tzinfo=KST), closing=closing)


def test_overnight_item_is_dated(monkeypatch):
    ev = _events(monkeypatch, [MINUTES], date(2026, 12, 30), date(2026, 12, 31), 8, False)
    assert ev["tomorrow_events"] == ["내일(목) 04:00 🇺🇸 미국 FOMC 의사록 공개"]
    ev = _events(monkeypatch, [MINUTES], date(2026, 12, 30), date(2026, 12, 31), 15, True)
    assert ev["tomorrow_events"] == ["12/31(목) 04:00 🇺🇸 미국 FOMC 의사록 공개"]
    for k in ("morning", "closing"):
        assert writer.tomorrow_point("미국 FOMC 의사록 공개 확인", {"kind": k, **ev})


def test_quad_witching_in_closing_preview():
    day = date(2026, 12, 18)                                                                            # 12월 셋째 금요일 [실제: 달력]
    got = collect.tonight_us(econcal.us_quad_witching(day, day), datetime(2026, 12, 18, 15, 40, tzinfo=KST))
    assert got == [f"12/18(금) 23:30 🇺🇸 {econcal.US_QUAD.removeprefix('미국 ')}"]
    text = writer.TemplateWriter().write({"kind": "closing", "as_of": "2026-12-18 16:00 KST", "weekday": "금", "tonight_us": got}, "flat")
    assert "네 마녀의 날" in text


def test_year_edges():
    assert econcal.year_edge(date(2026, 12, 30), is_trading_day) == econcal.YEAR_LAST                    # 12/31 연말 휴장
    assert econcal.year_edge(date(2027, 1, 4), is_trading_day) == econcal.YEAR_FIRST                     # 1/1 휴장, 1/4 월요일
    assert not econcal.year_edge(date(2026, 12, 29), is_trading_day) and not econcal.year_edge(date(2027, 1, 5), is_trading_day)
    got = econcal.year_edges(date(2026, 12, 21), date(2027, 1, 8), is_trading_day)
    assert [(i["kst_date"].isoformat(), i["text"]) for i in got] == [("2026-12-30", "🇰🇷 국내 증시 올해 마지막 거래일(폐장일)"), ("2027-01-04", "🇰🇷 국내 증시 새해 첫 거래일")]


def test_year_edge_sentences():
    say = lambda d, k: collect.trading_context(d, [], k)["trading_days_say"]["sentence"]                  # noqa: E731
    assert say(date(2026, 12, 30), "morning") == "오늘 12/30(수)은 올해 마지막 거래일(폐장일)입니다."
    assert say(date(2026, 12, 30), "closing") == "올해 국내 증시는 오늘로 거래를 마칩니다(폐장일)."
    assert "12/30(수)은 올해 마지막 거래일(폐장일)입니다." in say(date(2026, 12, 29), "morning")
    assert "1/4(월)은 새해 첫 거래일입니다." in say(date(2027, 1, 4), "morning")
    assert say(date(2026, 12, 24), "morning") == "오늘 12/24(목)이 이번 주 마지막 거래일입니다."           # 폐장일이 아닌 주는 그대로
    for d, k in ((date(2026, 12, 30), "morning"), (date(2027, 1, 4), "morning"), (date(2026, 12, 29), "morning")):
        snap = {"kind": k, "as_of": f"{d} 07:45 KST", **collect.trading_context(d, [], k)}
        assert validate.check_trading_days(f"제목\n인사\n\n📅 일정\n• {say(d, k)}", snap) == []


def test_less_than_sign_removed_everywhere():
    assert econcal._clean("&lt;1.50%") == "1.50%" and econcal._clean("<1.25%") == "1.25%"                # [실제: 12/15 ForexFactory 일본은행]
    assert econcal._clean("-0.3%") == "-0.3%"


def test_changed_previous_is_reported():
    row = lambda p: {"text": f"09:00 🇰🇷 한국 수출 (이전 {p})", "rows": [{"event": "Exports", "consensus": "100.2%", "previous": p, "actual": ""}]}     # noqa: E731
    got = collect.changed_previous([row("93.9%")], [("12/15 아침", [row("100.2%")])])                    # [실제: 12/15 07:45·17시, docs/verification_log.md 12/16]
    assert len(got) == 1 and "100.2% → 지금 93.9%" in got[0] and "원본 행" in got[0]
    assert collect.changed_previous([row("93.9%")], [("12/15 아침", [row("93.9%")])]) == []
