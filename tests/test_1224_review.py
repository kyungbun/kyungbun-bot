"""12/24 브리핑 검토 반영 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
import asyncio
from datetime import datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import phrases, bot as botmod
from kyungbun.config import BriefingSchedule
from kyungbun.review import PENDING, PUBLISHED, SUPERSEDED, DraftStore
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import ADMIN, CHANNEL, FakeBot, FakeJobQueue, make_settings, update_for

KST = ZoneInfo("Asia/Seoul")


def _bot(tmp_path, monkeypatch, now):
    monkeypatch.setattr(botmod, "save_snapshot", lambda s, test=False: tmp_path / "s.json")
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, s, now: {"kind": kind, "as_of": now.strftime("%Y-%m-%d %H:%M KST")})
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "drafts.json")
    b.writer = TemplateWriter()
    b._now = lambda: now
    return b


def _btn(b, fbot, data):
    async def answer(text=None, show_alert=False):
        fbot.alerts = getattr(fbot, "alerts", []) + [text]

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=data, answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))


# ---------- [1] 승인 마감 없애기 ----------
def test_late_approval_needs_second_press(tmp_path, monkeypatch):
    """[실제: 12/24 10:00 초안 #0e837be3 가 10:30 자동 취소] → 마감 뒤에도 검수 대기, 승인은 경고 뒤 한 번 더."""
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))      # 시간대 안
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot, jq = FakeBot(), FakeJobQueue()
    asyncio.run(b.produce("early", fbot, jq))
    d = b.store.pending()[0]
    assert not jq.jobs and "마감 없음 (다음 초안이 올 때까지 수정·승인 가능)" in fbot.sent[-2].text
    b._now = lambda: datetime(2026, 12, 24, 10, 42, tzinfo=KST)                       # 마감 지난 뒤 [임의]
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    assert "⚠️ 작성 41분 전 데이터(10:01 기준)" in fbot.sent[-1].text and b.store.get(d.id).status == PENDING
    _btn(b, fbot, f"okl:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED and [m for m in fbot.sent if m.chat_id == CHANNEL]


def test_on_time_approval_sends_directly(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue()))
    d = b.store.pending()[0]
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED


def test_new_draft_supersedes_old(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue()))
    old = b.store.pending()[0]
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="live"))
    new = b.store.pending()[0]
    assert b.store.get(old.id).status == SUPERSEDED and new.id != old.id and len(b.store.pending()) == 1
    assert any(f"#{old.id}" in m.text and "다음 초안" in m.text and "대체됨" in m.text for m in fbot.sent)
    _btn(b, fbot, f"ok:{old.id}:{old.version}")
    assert "대체된 초안" in fbot.alerts[-1] and b.store.get(old.id).status == SUPERSEDED


def test_auto_publish_kind_keeps_job_and_restart(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 16, 1, tzinfo=KST))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), True)
    jq = FakeJobQueue()
    asyncio.run(b.produce("closing", FakeBot(), jq))
    d = b.store.pending()[0]
    assert [j.data for j in jq.jobs] == [d.id]                     # 자동 발송 켠 종류만 마감 job
    b._now = lambda: datetime(2026, 12, 24, 18, 0, tzinfo=KST)     # 마감 지난 뒤 재시작 [임의]
    jq2 = FakeJobQueue()
    asyncio.run(b._post_init(SimpleNamespace(job_queue=jq2, bot=FakeBot())))
    assert jq2.jobs == [] and b.store.get(d.id).status == PENDING  # 취소하지 않음


def test_status_text_has_no_auto_cancel(tmp_path, monkeypatch):
    src = open(botmod.__file__, encoding="utf-8").read()
    assert "지나면 자동 취소" not in src and "d.status = EXPIRED\n                self.store.update(d)\n            else" not in src


# ---------- [2] 시간대 밖 /run ----------
def test_off_window_run_today_snapshot_sendable(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 36, tzinfo=KST))     # [실제: 12/24 10:36 /run early]
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="live"))
    d = b.store.pending()[0]
    assert d.off_window and not d.test
    info = fbot.sent[-2].text
    assert "/run early live" in info and "발송 가능" in info and "🧪 테스트" not in info
    assert fbot.sent[-1].kw["reply_markup"].inline_keyboard[0][0].callback_data.startswith("ok:")


def test_other_day_replay_stays_test(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 36, tzinfo=KST))
    monkeypatch.setattr(botmod.regen, "replay", lambda s, day, kind, folder: (
        {"kind": kind, "as_of": "2026-12-23 10:00 KST", "replay_of": "2026-12-23 10:00"}, tmp_path / "x.json"))
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="2026-12-23"))
    assert b.store.pending()[0].test


# ---------- [3] 아침 값 재사용 때 다시 계산 ----------
import json  # noqa: E402
from datetime import date  # noqa: E402

from kyungbun import basis, collect, invariants, newsclean, regen, validate, writer  # noqa: E402


def _morning_files(folder):
    """12/24 아침 스냅샷(틀린 값)과 12/23 아침 스냅샷(12/22 종가가 찍힌 값).
    12/24 아침 EWY 127.34 -0.05%·반도체 9,831.26 -2.91% [실제: 사용자 전달 12/24 발송본],
    12/22 종가: 맞는 값 +2.19%·+1.75% 에서 거꾸로 셈 [임의 계산: 127.34/1.0219, 9831.26/1.0175]."""
    folder.mkdir(exist_ok=True)
    m24 = {"kind": "morning", "as_of": "2026-12-24 07:45 KST", "global_markets": [
        {"symbol": "EWY", "name": "한국 ETF(EWY)", "basis": "미국 종가", "price": 127.34, "change_pct": -0.05, "pinned_to": "2026-12-23"},
        {"symbol": "^SOX", "name": "필라델피아 반도체", "basis": "미국 종가", "price": 9831.26, "change_pct": -2.91,
         "pinned_to": "2026-12-23"}]}
    m23 = {"kind": "morning", "as_of": "2026-12-23 07:45 KST", "global_markets": [
        {"symbol": "EWY", "basis": "미국 종가", "price": round(127.34 / 1.0219, 2), "pinned_to": "2026-12-22"},
        {"symbol": "^SOX", "basis": "미국 종가", "price": round(9831.26 / 1.0175, 2), "pinned_to": "2026-12-22"}]}
    (folder / "2026-12-24_0745_morning.json").write_text(json.dumps(m24), encoding="utf-8")
    (folder / "2026-12-23_0745_morning.json").write_text(json.dumps(m23), encoding="utf-8")
    return folder


def test_recheck_morning_us_values(tmp_path):
    folder = _morning_files(tmp_path / "snaps")
    m, notes = collect.load_morning(date(2026, 12, 24), make_settings(), folder)
    got = {r["symbol"]: round(r["change_pct"], 2) for r in m["global_markets"]}
    assert got == {"EWY": 2.19, "^SOX": 1.75}
    assert len(notes) == 2 and "-0.05% → 다시 계산 +2.19%" in notes[0]
    sig = collect.morning_signal(m, {"kr_indexes": [{"code": "KOSPI", "change_pct": 0.3}]})    # [임의]
    assert sig["text"] == "아침 EWY +2.19% → 코스피도 +0.30%"


def test_recheck_warns_when_sent_text_differs(tmp_path):
    folder = _morning_files(tmp_path / "snaps")
    m = json.loads((folder / "2026-12-24_0745_morning.json").read_text())
    notes = collect.recheck_morning_us(m, date(2026, 12, 24), folder, sent_text="• 한국 ETF(EWY) 127.34 🔽-0.05%")
    assert "아침 발송본 숫자와 다름" in notes[0]


# ---------- [4] 반도체 줄 중복 ----------
def test_duplicate_semis_line_dropped():
    t = ("📊 국내 지수\n• 코스피 🔺+0.30%\n• 삼성전자 🔺+0.72% · SK하이닉스 🔺+0.17% (간밤 필라델피아 반도체 🔺+1.75%)\n"
         "• 반도체: 삼성전자 🔺+0.72%, SK하이닉스 🔺+0.17%")                                     # [실제: 사용자 전달 12/24 10:00]
    assert writer.drop_dup_stock_lines(t).count("SK하이닉스") == 1


# ---------- [5] 수급 변화 줄 ----------
def test_flow_changes_include_kospi_foreign_same_side():
    early = {"as_of": "2026-12-24 10:00 KST", "investor_flows_intraday": {"KOSPI": {"외국인(억원)": -1002, "기관(억원)": 100,
                                                                                    "개인(억원)": 900}}}
    now = {"as_of": "2026-12-24 12:30 KST", "investor_flows_intraday": {"KOSPI": {"외국인(억원)": -4156, "기관(억원)": 300,
                                                                                  "개인(억원)": 3800}}}
    ch = collect.flow_changes_since(early, now)        # 외국인 [실제: 사용자 예시], 나머지 [임의]
    assert [c["text"] for c in ch] == ["코스피 외국인 10:00 -1,002억 → 12:30 -4,156억"]
    snap = {"since_morning": {"flow_changes": ch}}
    bad = "🔄 아침 이후 달라진 점\n• 원/달러 …\n  · 코스피 외국인 10:00 -1,002억 → 12:30 -4,156억"
    assert any("들여쓴" in f for f in validate.check_flow_changes(bad, snap))
    ok = "🔄 아침 이후 달라진 점\n• 코스피 외국인 10:00 -1,002억 → 12:30 -4,156억"
    assert validate.check_flow_changes(ok, snap) == []


# ---------- [6] 재료에서 신규 상장 ----------
def test_listing_news_not_driver():
    rows = [{"title": "제논, 코스닥 상장 첫날 급등"}, {"title": "외국인 매도에 코스피 약세"}]        # [실제: 사용자 전달 주제]
    newsclean.mark_stock_only(rows)
    assert rows[0].get("stock_only") and not rows[1].get("stock_only")
    assert validate.check_bond_drivers("📰 오전장을 움직인 재료\n• 제논 상장 첫날 급등 (연합뉴스)", {"kind": "midday"})


# ---------- [7] 특징주 품질 ----------
def test_feature_quality():
    assert writer.feature_quality("• 제논 🔺+29.80% - 상장 첫날 공모가 대비 강세, 첫날 거래 활발 (연합뉴스)")   # [임의]
    assert writer.feature_quality("• 삼성바이오로직스 🔺+5%대 - 마감 분석 기사에서 상승 마감 확인 (머니투데이)")   # [실제: 사용자 전달 표현]
    assert writer.feature_line_problem("• 한화생명 🔽-3.10% - 보험주 마감시황에서 하락 폭이 가장 컸음 (뉴스1)") == "이유 반복"
    assert writer.feature_quality("• HMM 🔺+3.20% - 운임 상승 기대 (한국경제)") == []
    t = "🔥 오늘의 특징주\n• 한화생명 🔽-3.10% - 보험주 마감시황에서 하락 폭이 가장 컸음 (뉴스1)\n• HMM 🔺+3.20% - 운임 상승 기대 (한국경제)"
    assert "한화생명" not in writer.drop_bad_features(t)


# ---------- [8] 선물 시세 지연·일정 형식 ----------
def test_futures_uses_newer_quote(monkeypatch):
    from kyungbun.sources import yahoo
    now = datetime(2026, 12, 24, 16, 0, tzinfo=KST)
    bar_ts = datetime(2026, 12, 24, 13, 55, tzinfo=KST).timestamp()             # [실제: 작업 환경 NQ=F 5분봉 마지막 13:55]
    q_ts = datetime(2026, 12, 24, 15, 58, tzinfo=KST).timestamp()               # [임의]
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {"price": 100.0, "base": 99.0, "change": 1.0, "change_pct": 1.01,
                                                                  "base_ts": now.timestamp() - 10 * 3600, "price_ts": bar_ts})
    rows = collect.apply_futures_since_close([{"symbol": "NQ=F", "name": "나스닥100 선물", "price": 101.0, "market_time": q_ts}],
                                             now, KST, [], since_close=True)
    assert rows[0]["price"] == 101.0 and rows[0]["price_ts"] == q_ts and "13:55" not in rows[0]["vs"]


def test_futures_stale_warning():
    snap = {"as_of": "2026-12-24 16:00 KST", "us_futures": [{"symbol": "NQ=F", "name": "나스닥100 선물", "vs": "x",
                                                              "price_ts": datetime(2026, 12, 24, 13, 55, tzinfo=KST).timestamp()}]}
    snap["kind"] = "closing"
    assert "13:55" in invariants.stale_wrongs(snap, basis.as_of_dt(snap))[0].why
    snap["us_futures"][0]["price_ts"] = datetime(2026, 12, 24, 15, 50, tzinfo=KST).timestamp()
    assert invariants.stale_wrongs(snap, basis.as_of_dt(snap)) == []


def test_time_first_schedule():
    assert collect.time_first("뉴욕증시 조기 폐장(뉴욕 13:00) 12/25(금) 03:00") == "12/25(금) 03:00 🇺🇸 뉴욕증시 조기 폐장 (뉴욕 13:00)"
    assert collect.time_first("GDP 22:30 (이전 4.3%)") == "22:30 🇺🇸 GDP (이전 4.3%)"


# ---------- [9] 체크포인트 내부 문구 ----------
def test_trading_days_sentence_and_internal_phrases():
    c = collect.trading_context(date(2026, 12, 24), (), "morning")
    assert c["trading_days_say"]["sentence"] == "오늘 12/24(목)이 이번 주 마지막 거래일입니다."
    assert collect.trading_context(date(2026, 12, 24), (), "closing")["trading_days_say"]["sentence"] == "이번 주 국내 증시는 오늘로 거래를 마칩니다."
    bad = "☀️ 제목\n인사\n\n👀 오늘 체크포인트\n• 등록된 주요 일정 없음 대신 아래 휴장 일정 확인"       # [실제: 사용자 전달 12/24 마감]
    assert phrases.fails(bad)
    bad2 = "☀️ 제목\n인사\n\n👀 오늘 체크포인트\n• 오늘은 이번 주 오늘 포함 남은 거래일 1일 (12/24(목))이며 환율 확인"   # [실제: 12/24 아침]
    assert phrases.fails(bad2)
    ok = "☀️ 제목\n인사\n\n👀 오늘 체크포인트\n• 오늘 12/24(목)이 이번 주 마지막 거래일입니다."
    assert phrases.fails(ok) == []


# ---------- [10] 주간 정리 한마디 ----------
def _week_snap():
    snap = {"kind": "closing", "as_of": "2026-12-24 16:00 KST",
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 4092.4, "change_pct": 0.3}],       # [임의]
            "investor_flows": {"KOSPI": {"외국인(억원)": -1000, "기관(억원)": 300, "개인(억원)": 700}}}       # [임의]
    z = {"KOSPI": {"외국인(억원)": -500, "기관(억원)": 100, "개인(억원)": 400}}                              # [임의]
    past = {date(2026, 12, 21): z, date(2026, 12, 22): z, date(2026, 12, 23): z}
    snap["week_wrap"] = collect.week_wrap(date(2026, 12, 24), snap, (), fetch_close=lambda c, d: 4000.0, load_flows=past.get)
    return snap


def test_week_wrap_numbers():
    assert collect.is_week_last_day(date(2026, 12, 24)) and not collect.is_week_last_day(date(2026, 12, 23))   # 12/25 휴장 [실제]
    ww = _week_snap()["week_wrap"]
    assert ww["base_date"] == "2026-12-18" and ww["indexes"][0]["pct"] == 2.31
    assert ww["flows"][0] == {"code": "KOSPI", "name": "코스피", "외국인": -2500, "기관": 600, "개인": 1900}
    assert collect.week_wrap(date(2026, 12, 24), _week_snap(), (), fetch_close=lambda c, d: 4000.0,
                             load_flows=lambda d: None)["flows"] == []                              # 하루라도 없으면 합계 안 씀


def test_week_wrap_remark_checks():
    snap = _week_snap()
    t = TemplateWriter().write(snap, "flat")
    assert "코스피 이번 주 🔺+2.31%" in t and validate.check(t, snap) == []
    bad = t.replace(t.split("경분이 한마디: ")[1].split("\n")[0], "외국인과 기관의 방향이 갈린 하루였습니다.")    # [실제: 사용자 전달 표현 취지]
    fails, warns = validate.check_remark_week(bad, snap)
    assert fails and warns


# ---------- [11] 네이버 검색 API ----------
def test_naver_usage_count_and_alert(tmp_path):
    from kyungbun import naver_usage
    f = tmp_path / "n.json"
    assert naver_usage.record(3990, f, "2026-12-24") == 3990 and not naver_usage.should_alert("2026-12-24", f)
    naver_usage.record(11, f, "2026-12-24")                                       # 4,001건 [임의]
    assert naver_usage.should_alert("2026-12-24", f) and not naver_usage.should_alert("2026-12-24", f)   # 하루 한 번
    assert "4,001건 / 한도 5,000건" in naver_usage.status_line("2026-12-24", f)


def test_naver_search_after_spec_change(monkeypatch):
    """2027-01-25 뒤 응답(최대 20건, 정확도순)도 그대로 처리: 발행 시각 필터로 최신만 [임의 응답]."""
    from kyungbun.sources import experts
    from kyungbun import naver_usage
    seen = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {"items": [], "total": 0, "start": 1, "display": 20}

    monkeypatch.setattr(experts.requests, "get", lambda url, params, headers, timeout: seen.update(params) or R())
    before = naver_usage.count()
    rows, errs = experts.collect(["증시 전망 연구원"], "ID", "S", datetime(2026, 12, 24, 8, 0, tzinfo=KST).timestamp())
    assert rows == [] and errs == [] and seen == {"query": "증시 전망 연구원", "display": 20}
    assert naver_usage.count() == before + 1
