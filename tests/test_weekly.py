"""일요일 주간 브리핑과 일정 관리(/event) 테스트."""
import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from kyungbun import bot as botmod
from kyungbun import events
from kyungbun.mood import pick_mood
from kyungbun.sources import yahoo
from kyungbun.writer import DISCLAIMER, TemplateWriter, build_user_prompt

FIX = Path(__file__).parent / "fixtures"


def weekly_snap():
    return json.loads((FIX / "snapshot_weekly.json").read_text(encoding="utf-8"))


# ---------- 일정 파일 ----------
def test_parse_date_variants():
    today = date(2026, 12, 6)
    assert events.parse_date("2026-12-10", today) == date(2026, 12, 10)
    assert events.parse_date("12-10", today) == date(2026, 12, 10)
    assert events.parse_date("12/10", today) == date(2026, 12, 10)
    assert events.parse_date("1210", today) == date(2026, 12, 10)
    assert events.parse_date("1-5", today) == date(2027, 1, 5)     # 지난 날짜면 내년
    with pytest.raises(ValueError):
        events.parse_date("다음주", today)


def test_add_between_remove(tmp_path):
    f = tmp_path / "events.yaml"
    events.add(date(2026, 12, 10), "04:00 FOMC", f)
    events.add(date(2026, 12, 10), "실적 발표", f)
    events.add(date(2026, 12, 20), "범위 밖", f)
    week = events.between(date(2026, 12, 7), date(2026, 12, 13), f)
    assert week == [{"date": "2026-12-10", "weekday": "목", "items": ["04:00 FOMC", "실적 발표"]}]
    assert events.remove(date(2026, 12, 10), 1, f) == "04:00 FOMC"
    assert events.on(date(2026, 12, 10), f) == ["실적 발표"]
    with pytest.raises(IndexError):
        events.remove(date(2026, 12, 10), 5, f)
    assert f.read_text(encoding="utf-8").startswith("# 주요 일정")  # 안내 주석 유지


def test_next_week_range():
    assert events.next_week_range(date(2026, 12, 6)) == (date(2026, 12, 7), date(2026, 12, 13))   # 일요일
    assert events.next_week_range(date(2026, 12, 7)) == (date(2026, 12, 14), date(2026, 12, 20))  # 월요일


# ---------- 주간 등락 ----------
def test_yahoo_weekly_parse():
    data = {"chart": {"result": [{"indicators": {"quote": [{"close": [100, 101, None, 102, 103, 104, 110]}]}}]}}
    r = yahoo.parse_weekly(data, bars=5)
    # 빈 값(None)은 건너뛰므로 남은 종가 [100,101,102,103,104,110] 에서 5거래일 전 = 100
    assert r["week_ago"] == 100 and round(r["change_pct"], 2) == 10.0
    with pytest.raises(ValueError):
        yahoo.parse_weekly({"chart": {"result": [{"indicators": {"quote": [{"close": [1, 2]}]}}]}})


# ---------- 작성 ----------
def test_weekly_mood_and_template():
    s = weekly_snap()
    assert pick_mood(s) == "up"                       # 코스피 주간 +1.8%
    text = TemplateWriter().write(s, "up")
    assert "지난주 국내 증시는 오름세로 한 주를 마쳤습니다." in text and "다옹" not in text
    assert "지난주 성적표" in text and "12/8(화) 22:30 미국 11월 CPI 발표" in text
    assert "12/10(목) 04:00 미국 FOMC" in text and text.endswith(DISCLAIMER)


def test_weekly_template_without_events():
    s = weekly_snap()
    s["next_week_events"] = []
    assert "확인된 주요 일정이 없습니다" in TemplateWriter().write(s, "flat")


def test_weekly_prompt_forbids_inventing_events():
    p = build_user_prompt(weekly_snap(), "up")
    assert "지어내지 않는다" in p and "next_week_events" in p and "FOMC" in p


# ---------- 봇: 일요일에만 자동 실행 ----------
@pytest.mark.parametrize("weekday_date,should_run", [(datetime(2026, 12, 6, 21, 0), True),    # 일요일
                                                      (datetime(2026, 12, 7, 21, 0), False)])  # 월요일
def test_weekly_runs_only_on_sunday(monkeypatch, tmp_path, weekday_date, should_run):
    from tests.test_bot_flow import FakeBot, FakeJobQueue, make_settings
    from kyungbun.review import DraftStore

    s = make_settings()
    b = botmod.BriefingBot(s)
    b.store = DraftStore(tmp_path / "d.json")
    b.writer = TemplateWriter()
    monkeypatch.setattr(b, "_now", lambda: weekday_date.replace(tzinfo=s.tz))
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, st, now: weekly_snap())
    monkeypatch.setattr(botmod, "save_snapshot", lambda snap: tmp_path / "w.json")
    fbot = FakeBot()
    asyncio.run(b.produce("weekly", fbot, FakeJobQueue()))
    assert bool(b.store.pending()) == should_run


def test_event_commands(monkeypatch, tmp_path):
    from tests.test_bot_flow import ADMIN, FakeBot, make_settings

    f = tmp_path / "events.yaml"
    monkeypatch.setattr(events, "EVENTS_FILE", f)
    for fn in (events.load, events.save, events.on, events.between, events.add, events.remove):
        if fn.__defaults__:
            fn.__defaults__ = tuple(f if isinstance(d, Path) else d for d in fn.__defaults__)
    b = botmod.BriefingBot(make_settings())
    monkeypatch.setattr(b, "_now", lambda: datetime(2026, 12, 6, 20, 0, tzinfo=b.s.tz))
    fbot = FakeBot()
    msg = SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t))
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), message=msg)

    asyncio.run(b.cmd_event(upd, SimpleNamespace(args=["12-10", "04:00", "FOMC", "금리", "결정"])))
    assert "12/10(목)" in fbot.sent[-1].text and events.on(date(2026, 12, 10), f) == ["04:00 FOMC 금리 결정"]

    asyncio.run(b.cmd_events(upd, SimpleNamespace(args=[])))
    assert "1. 04:00 FOMC 금리 결정" in fbot.sent[-1].text

    asyncio.run(b.cmd_delevent(upd, SimpleNamespace(args=["12-10", "1"])))
    assert "삭제" in fbot.sent[-1].text and events.on(date(2026, 12, 10), f) == []

    stranger = SimpleNamespace(effective_user=SimpleNamespace(id=999), message=msg)
    n = len(fbot.sent)
    asyncio.run(b.cmd_event(stranger, SimpleNamespace(args=["12-10", "해킹"])))
    assert len(fbot.sent) == n and events.on(date(2026, 12, 10), f) == []


# ---------- 금요일 미국장 ----------
def test_cnn_fear_greed_parse():
    from kyungbun.sources import cnn
    r = cnn.parse_fear_greed({"fear_and_greed": {"score": 39.8285, "rating": "fear", "previous_close": 47.114,
                                                 "previous_1_week": 29.457, "timestamp": "2026-12-04T23:59:54+00:00"}})
    assert r["score"] == 39.8 and r["rating_kr"] == "공포" and r["previous_1_week"] == 29.5
    with pytest.raises(ValueError):
        cnn.parse_fear_greed({"fear_and_greed": {"score": None}})


def test_weekly_template_us_section():
    text = TemplateWriter().write(weekly_snap(), "up")
    assert "🇺🇸 금요일 미국장 (12/4(금) 미국 종가 기준)" in text
    assert "공포·탐욕 지수 39.8 (공포) · 전일 47.1 · 1주 전 29.5" in text
    up = text.split("🔥 오른 업종")[1].split("🧊 내린 업종")[0]
    down = text.split("🧊 내린 업종")[1].split("🏢 빅테크")[0]
    assert "기술(XLK)" in up and "에너지(XLE)" not in up
    assert down.strip().startswith("• 에너지(XLE)") and "유틸리티(XLU)" in down
    assert "엔비디아 🔺+2.30%" in text and text.index("🇺🇸") < text.index("📊 지난주 성적표") < text.index("📅")
    assert len(text) <= 3800


def test_weekly_template_without_us_data():
    s = weekly_snap()
    s["us_last_session"] = {"indexes": [], "sectors": [], "bigtech": [], "fear_greed": None}
    text = TemplateWriter().write(s, "flat")
    assert "금요일 미국장" not in text and "공포·탐욕" not in text and "지난주 성적표" in text


def test_us_last_session_collect(monkeypatch):
    from kyungbun import collect
    from kyungbun.sources import cnn
    calls = {}

    def fake_quotes(symbols):
        calls[symbols[0][0]] = True
        return [{"symbol": s, "name": n, "price": 1.0, "change_pct": i - 3.0, "market_time": 1796418000}
                for i, (s, n) in enumerate(symbols)], []

    monkeypatch.setattr(yahoo, "quotes", fake_quotes)
    monkeypatch.setattr(cnn, "fear_greed", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    errors = []
    us = collect._us_last_session(errors)
    assert us["session_date"] == "12/4(금)"                       # 뉴욕 시간 기준 금요일
    assert us["sectors"][0]["symbol"] == "XLRE"                  # 등락률 높은 순 정렬
    assert us["fear_greed"] is None and any("fear" in e for e in errors)  # 한 곳 실패해도 계속
