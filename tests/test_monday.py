"""월요일(주말·휴일 뒤) 아침 브리핑: '간밤' 대신 '지난 금요일', 지난주 성적표, 이번 주 일정."""
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kyungbun import collect, events
from kyungbun.market_calendar import previous_trading_day
from kyungbun.sources import naver, news, yahoo
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
FRI_CLOSE_TS = 1796418000   # 2026-12-04(금) 16:00 뉴욕
MON_CLOSE_TS = 1796677200   # 2026-12-07(월) 16:00 뉴욕


def test_previous_trading_day_and_labels():
    assert previous_trading_day(date(2026, 12, 7)) == date(2026, 12, 4)      # 월 -> 금
    assert previous_trading_day(date(2026, 12, 8)) == date(2026, 12, 7)      # 화 -> 월
    assert previous_trading_day(date(2027, 1, 4)) == date(2026, 12, 30)      # 연말 휴장·신정 건너뜀
    assert collect.session_label(date(2026, 12, 4), date(2026, 12, 7), "간밤") == "지난 금요일(12/4)"
    assert collect.session_label(date(2026, 12, 7), date(2026, 12, 8), "간밤") == "간밤"


def _fake_sources(monkeypatch, us_ts, tmp_path):
    monkeypatch.setattr(yahoo, "quotes", lambda syms: ([{"symbol": s, "name": n, "price": 100.0, "change_pct": -1.5,
                                                          "market_time": us_ts} for s, n in syms], []))
    monkeypatch.setattr(yahoo, "weekly", lambda syms, **kw: ([{"symbol": s, "name": n, "price": 100.0, "change_pct": 2.0,
                                                          **({"basis": "실시간, 7일 전 대비"} if s in yahoo.ALWAYS_OPEN
                                                             else {"date": "2026-12-04", "basis": "종가, 1주 전 대비"})}
                                                         for s, n in syms], []))
    monkeypatch.setattr(naver, "index_basic", lambda code: {"code": code, "name": code, "price": 5000.0, "change_pct": -5.0})
    monkeypatch.setattr(news, "collect", lambda *a, **k: ([], []))
    f = tmp_path / "events.yaml"
    events.add(date(2026, 12, 10), "04:00 FOMC", f)
    events.add(date(2026, 12, 15), "다음 주 일정", f)
    monkeypatch.setattr(events, "on", lambda d: [])
    original_between = events.between
    monkeypatch.setattr(events, "between", lambda s, e: original_between(s, e, f))


def test_monday_morning_snapshot_and_template(monkeypatch, tmp_path):
    from tests.test_bot_flow import make_settings
    _fake_sources(monkeypatch, FRI_CLOSE_TS, tmp_path)
    snap = collect.build_snapshot("morning", make_settings(), datetime(2026, 12, 7, 7, 40, tzinfo=KST))
    assert snap["us_session"] == {"date": "12/4(금)", "label": "지난 금요일(12/4)"}
    assert snap["kr_previous_session"]["label"] == "지난 금요일(12/4)"
    # 월요일 아침: 지난주 성적표는 빼고(일요일 주간 브리핑으로) 지난주 코스피 한 줄만
    assert snap["week_start"] and "last_week" not in snap and "last_week_live" not in snap
    assert [r["symbol"] for r in snap["last_week_kr"]] == ["^KS11", "^KQ11"]
    assert snap["last_week_kr"][0]["basis"] == "12/4(금) 종가, 1주 전 대비"
    assert snap["this_week_events"] == [{"date": "2026-12-10", "weekday": "목",
                                         "items": ["04:00 FOMC", "🇰🇷 국내 선물·옵션 동시만기일"]}]

    text = TemplateWriter().write(snap, "down")
    assert "간밤" not in text and "전일" not in text
    assert "☀️ 12/7(월) 경분이 아침 브리핑" in text
    assert "새로운 한 주가 시작됐습니다. 지난 금요일(12/4) 미국 증시는 약세로 마감했습니다." in text
    assert "(12/4)) " not in text and "(12/4(금))" not in text
    assert "🇺🇸 지난 금요일(12/4) 미국장 (12/4(금) 미국 종가 기준)" in text
    assert "🇰🇷 지난 금요일(12/4) 국내 지수 (12/4(금) 종가 기준)" in text
    assert "📊 지난주 코스피 100.00 🔺+2.00% · 코스닥 100.00 🔺+2.00% (1주 전 대비)" in text and "지난주 성적표" not in text and "주간 환율" not in text
    assert "12/10(목) 04:00 FOMC" in text and "다음 주 일정" not in text
    from kyungbun import validate
    assert validate.check_numbers(text, snap) == []                  # 지난주 한 줄은 주간 값과 비교

    from kyungbun import slots
    p, table = slots.prompt(snap, "down", [])
    assert "지난 금요일(12/4)" in table["day.us"] and "{day.us}" in p
    assert "'간밤'·'전일'·'전날'·'어제'라는 말 대신" in slots.SLOT_RULES


def test_tuesday_morning_is_overnight(monkeypatch, tmp_path):
    from tests.test_bot_flow import make_settings
    _fake_sources(monkeypatch, MON_CLOSE_TS, tmp_path)
    snap = collect.build_snapshot("morning", make_settings(), datetime(2026, 12, 8, 7, 40, tzinfo=KST))
    assert snap["us_session"]["label"] == "간밤" and snap["kr_previous_session"]["label"] == "전일"
    assert not snap["week_start"] and "last_week" not in snap
    text = TemplateWriter().write(snap, "up")
    assert "🇺🇸 간밤 미국장 (12/7(월) 미국 종가 기준)" in text and "지난주 성적표" not in text and "새로운 한 주" not in text


def test_arrows_and_live_section(monkeypatch, tmp_path):
    from tests.test_bot_flow import make_settings
    _fake_sources(monkeypatch, FRI_CLOSE_TS, tmp_path)
    snap = collect.build_snapshot("morning", make_settings(), datetime(2026, 12, 7, 7, 45, tzinfo=KST))
    text = TemplateWriter().write(snap, "down")
    assert "🔻" not in text and "🔽-1.50%" in text
    assert "💱 환율·원자재 (12/7 07:45 기준)" in text
    close_part = text.split("💱")[0]
    assert "원/달러" not in close_part and "S&P500 100.00" in close_part     # 종가와 실시간을 섞지 않음


def test_always_open_never_in_close_block():
    from datetime import datetime
    snap = {"basis": {}}
    rows = [{"symbol": "^KS11", "name": "코스피", "date": "2026-12-04", "basis": "종가, 1주 전 대비"},
            {"symbol": "BTC-USD", "name": "비트코인(달러)", "date": "2026-12-06", "basis": "종가, 1주 전 대비"}]
    collect._split_weekly(snap, rows, datetime(2026, 12, 7, 7, 40))
    assert [r["symbol"] for r in snap["last_week"]] == ["^KS11"]
    assert snap["basis"]["last_week"] == "12/4(금) 종가, 1주 전 대비"
    assert snap["last_week_live"][0]["name"] == "비트코인(달러) · 12/6(일) 기준"   # 12/14 [C] 괄호 겹침 없앰
