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
from kyungbun.writer import DISCLAIMER, TemplateWriter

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
def _chart(dates_closes, tz="America/New_York"):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ts = [int(datetime.fromisoformat(d).replace(hour=16, tzinfo=ZoneInfo(tz)).timestamp()) for d, _ in dates_closes]
    return {"chart": {"result": [{"meta": {"exchangeTimezoneName": tz}, "timestamp": ts,
                                  "indicators": {"quote": [{"close": [c for _, c in dates_closes]}]}}]}}


def test_yahoo_weekly_by_date_not_bars():
    # 11/26(목) 추수감사절 휴장 → 봉 개수로 5개 전은 11/25. 날짜 기준으로는 11/27 대비가 맞음
    data = _chart([("2026-11-24", 90), ("2026-11-25", 95), ("2026-11-27", 100), ("2026-11-30", 101),
                   ("2026-12-01", 102), ("2026-12-02", 103), ("2026-12-03", 104), ("2026-12-04", 110)])
    r = yahoo.parse_weekly(data)
    assert r["week_ago_date"] == "2026-11-27" and r["week_ago"] == 100 and round(r["change_pct"], 2) == 10.0
    assert r["week_high"] == 110 and r["week_low"] == 101          # 기준일(11/27) 다음 날부터의 종가 중
    with pytest.raises(ValueError):
        yahoo.parse_weekly(_chart([("2026-12-03", 1), ("2026-12-04", 2)]))


def test_btc_weekly_uses_same_live_price_and_skips_none():
    from datetime import date
    data = _chart([("2026-11-29", 90000), ("2026-11-30", 91000), ("2026-12-01", 92000), ("2026-12-02", 93000),
                   ("2026-12-03", 94000), ("2026-12-04", 95000), ("2026-12-05", 96000), ("2026-12-06", None)], "UTC")
    r = yahoo.parse_weekly(data, price=99000.0, today=date(2026, 12, 7))
    assert r["price"] == 99000.0 and r["week_ago_date"] == "2026-11-30" and r["week_ago"] == 91000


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


def test_weekly_events_written_by_code_not_ai():
    from kyungbun import slots
    assert not {"events", "calendar"} & set(slots.SPEC["weekly"])                 # 일정 칸이 없음 → AI 가 지어낼 수 없음
    assert "일정·발표 결과·공시 줄은 코드가 따로 쓴다" in slots.SLOT_RULES
    assert "FOMC" in TemplateWriter().write(weekly_snap(), "up")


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
    monkeypatch.setattr(botmod, "save_snapshot", lambda snap, test=False: tmp_path / "w.json")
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
    calls, pcts = {}, {}

    def fake_quotes(symbols):
        calls[symbols[0][0]] = True
        pcts.update({s: i - 3.0 for i, (s, n) in enumerate(symbols)})
        return [{"symbol": s, "name": n, "price": 1.0, "change_pct": i - 3.0, "market_time": 1796418000}
                for i, (s, n) in enumerate(symbols)], []

    monkeypatch.setattr(yahoo, "quotes", fake_quotes)
    # 안정화 사례 1: 날짜 붙은 종가가 없으면 등락률을 비우므로 같은 등락률이 나오는 일봉을 줌 (값 [임의])
    monkeypatch.setattr(yahoo, "daily_bars", lambda s: {date(2026, 12, 4): (1.0, 1.0), date(2026, 12, 3): (1 / (1 + pcts[s] / 100),) * 2})
    monkeypatch.setattr(cnn, "fear_greed", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    errors = []
    us = collect._us_last_session(errors)
    assert us["session_date"] == "12/4(금)"                       # 뉴욕 시간 기준 금요일
    assert us["sectors"][0]["symbol"] == "XLRE"                  # 등락률 높은 순 정렬
    assert us["fear_greed"] is None and any("fear" in e for e in errors)  # 한 곳 실패해도 계속


def test_sunday_scorecard_format():
    s = weekly_snap()
    s["basis"] = {**(s.get("basis") or {}), "last_week": "12/4(금) 종가, 1주 전 대비"}
    s["last_week"] = [{"symbol": "^KS11", "name": "코스피", "price": 5241.55, "change_pct": 6.63, "date": "2026-12-04",
                       "week_high": 5300.12, "week_low": 4950.33},
                      {"symbol": "^GSPC", "name": "S&P500", "price": 7297.07, "change_pct": -0.01, "date": "2026-12-04",
                       "week_high": 7400.0, "week_low": 7250.5}]
    text = TemplateWriter().write(s, "up")
    assert "📊 지난주 성적표 (12/4(금) 종가, 1주 전 대비)" in text
    assert "• 코스피 5,241.55 🔺+6.63% (주간 고점 5,300.12, 저점 4,950.33)" in text
    assert "• 미국: S&P500 7,297.07 🔽-0.01%" in text and "7,400.00" not in text
    from kyungbun import validate
    assert not [f for f in validate.check_numbers(text, s) if "코스피" in f or "S&P" in f]
    from kyungbun import slots
    assert slots.facts(s)[0]["week.kospi.pct"] == "🔺+6.63%"


def test_sunday_us_three_in_one_line():
    s = weekly_snap()
    s["last_week"] = [{"symbol": sym, "name": n, "price": p, "change_pct": c, "date": "2026-12-04", "week_high": 1, "week_low": 1}
                      for sym, n, p, c in (("^KS11", "코스피", 5241.55, 6.63), ("^GSPC", "S&P500", 7297.07, -0.01),
                                           ("^IXIC", "나스닥", 24186.78, 0.24), ("^SOX", "필라델피아 반도체", 9362.48, 1.91))]
    text = TemplateWriter().write(s, "up")
    assert ("• 미국: S&P500 7,297.07 🔽-0.01% · 나스닥 24,186.78 🔺+0.24% · 필라델피아 반도체 9,362.48 🔺+1.91%") in text
    from kyungbun import validate
    assert validate.check_numbers(text, s) == []


# ---------- 마지막 거래일 일봉이 비었을 때 (12/25~12/27) ----------
KS = [("2026-12-16", 5000.0), ("2026-12-17", 5050.0), ("2026-12-18", 5150.48), ("2026-12-21", 5190.0), ("2026-12-22", 5200.0),
      ("2026-12-23", 5223.44)]       # 12/18·12/23 [실제: 야후 일봉 12/27·12/25], 나머지 [임의]


def _kr_week(monkeypatch, bars, naver, day="2026-12-27", errors=None):
    from datetime import date
    from kyungbun import collect
    asked = []

    def close(code, d):
        asked.append((code, d.isoformat()))
        if isinstance(naver, Exception):
            raise naver
        return naver
    monkeypatch.setattr(yahoo, "get_json", lambda *a, **k: _chart(bars, "Asia/Seoul"))
    monkeypatch.setattr(collect, "naver_close_on", close)
    errors = [] if errors is None else errors
    return collect._weekly_rows([("^KS11", "코스피")], date.fromisoformat(day), (), errors)[0], asked


def test_week_close_filled_from_naver(monkeypatch):
    """12/25(금) 성탄절 휴장 → 마지막 거래일은 12/24. 네이버 12/24 종가 5,246.43 [실제: 네이버 12/25]. 등락률·기준일도 12/24 기준으로 다시."""
    r, asked = _kr_week(monkeypatch, [*KS, ("2026-12-24", None)], 5246.43)
    assert asked == [("KOSPI", "2026-12-24")]
    assert (r["price"], r["date"], r["want_date"]) == (5246.43, "2026-12-24", "2026-12-24")
    assert r["week_ago_date"] == "2026-12-18" and abs(r["change_pct"] - (5246.43 / 5150.48 - 1) * 100) < 1e-9 and r["week_high"] == 5246.43


def test_week_close_not_asked_when_present(monkeypatch):
    r, asked = _kr_week(monkeypatch, [*KS, ("2026-12-24", 5246.43)], AssertionError("부르면 안 됨"))
    assert asked == [] and r["date"] == "2026-12-24" and r["price"] == 5246.43


@pytest.mark.parametrize("naver", [None, RuntimeError("응답 없음")], ids=["그날 줄 없음", "요청 실패"])
def test_week_close_unfilled_is_blocked(monkeypatch, naver):
    from kyungbun import invariants
    errors = []
    r, _ = _kr_week(monkeypatch, KS, naver, errors=errors)
    assert r["date"] == "2026-12-23" and r["want_date"] == "2026-12-24" and bool(errors) == bool(naver)
    got = invariants.week_close_findings({"kind": "weekly", "last_week": [r]})
    assert [f.id for f in got] == ["data.week_close"] and got[0].level == "fail"


def test_monday_morning_uses_same_fill(monkeypatch):
    from datetime import date
    from kyungbun import collect
    monkeypatch.setattr(yahoo, "get_json", lambda *a, **k: _chart(KS, "Asia/Seoul"))
    monkeypatch.setattr(collect, "naver_close_on", lambda code, d: {"KOSPI": 5246.43, "KOSDAQ": 737.23}[code])      # [실제: 네이버 12/24 종가]
    got = collect._last_week_kr([], date(2026, 12, 28))
    assert [(r["price"], r["date"]) for r in got] == [(5246.43, "2026-12-24"), (737.23, "2026-12-24")] and "12/24(목) 종가" in got[0]["basis"]
