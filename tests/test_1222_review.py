"""12/22 브리핑 검토 반영 (모의 테스트).
값 표시: [실제: 출처] = 사용자가 전달한 12/22 실제 발송본 값·달력, [임의] = 테스트용으로 정한 값."""
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from kyungbun import phrases, closingctx, collect, regen, remarks, repeat, validate
from kyungbun.market_calendar import previous_trading_day
from kyungbun.sources import experts, yahoo
from kyungbun.writer import TemplateWriter, futures_line
from tests.test_morning_events import fake_items, item
from tests.test_bot_flow import make_settings

KST = ZoneInfo("Asia/Seoul")
TUE = date(2026, 12, 22)                                     # 화요일 [실제: 달력]


# ---------- [1] 장중 연속 흐름 일수 = 마감과 같은 방식 (오늘 포함) ----------
def _history(days, value):
    """전 거래일 days 일 동안 외국인 같은 방향 (금액 [임의])."""
    prev = {}
    d = TUE
    for _ in range(days):
        d = previous_trading_day(d)
        prev[d] = {"KOSPI": {"외국인(억원)": value, "기관(억원)": 1, "개인(억원)": -1}}
    # 그 앞은 반대 방향인 하루 [임의]: 기록이 비면 일수를 확정할 수 없어 쓰지 않으므로 (안정화 사례 4)
    prev[previous_trading_day(d)] = {"KOSPI": {"외국인(억원)": -value, "기관(억원)": 1, "개인(억원)": -1}}
    return lambda day: prev.get(day)


def test_intraday_run_counts_beyond_10_days_like_closing():
    # [실제: 사용자 전달] 12/22 장중 '11일 연속', 같은 날 마감 '12일 연속' → 전 거래일 11일 + 오늘 = 12
    load = _history(11, -1000)                                  # [임의] 금액
    today = {"KOSPI": {"외국인(억원)": -500, "기관(억원)": 300, "개인(억원)": 200}}     # [임의]
    runs = closingctx.flow_runs(TUE, today, load=load)
    f = next(r for r in runs if r["actor"] == "외국인")
    assert f["days"] == 12
    closing = {"KOSPI": {"외국인(억원)": -800, "기관(억원)": 500, "개인(억원)": 300}}   # [임의]
    st = next(s for s in closingctx.flow_streaks(TUE, closing, load=load) if s["actor"] == "외국인")
    assert st["days"] == f["days"]


def test_intraday_short_run_unchanged_and_turn_kept():
    # [실제: 사용자 전달] 코스닥 기타법인 3일은 장중·마감 같음 → 짧은 기록은 그대로
    runs = closingctx.flow_runs(TUE, {"KOSPI": {"외국인(억원)": -5, "기관(억원)": 1, "개인(억원)": 1}},
                                load=_history(2, -10))                     # [임의]
    assert next(r for r in runs if r["actor"] == "외국인")["days"] == 3
    turns = closingctx.flow_turns(TUE, {"KOSPI": {"외국인(억원)": 700, "기관(억원)": 1, "개인(억원)": -1}},
                                  load=_history(12, -10))                  # [임의]
    t = next(t for t in turns if t["actor"] == "외국인")
    assert t["days"] == 12 and "연속 순매도 뒤 오늘 장중" in t["text"]      # 전환 표기 방식 유지


# ---------- [2] '전일' → 실제 날짜 ----------
def test_fx_vs_always_names_date(monkeypatch):
    monkeypatch.setattr(yahoo, "seoul_fx_close", lambda d: 1330.0)        # [임의]
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1332.0}]   # [임의]
    collect.apply_seoul_fx(rows, TUE, "early", datetime(2026, 12, 22, 10, 0, tzinfo=KST), make_settings(), [])
    assert rows[0]["vs"] == "12/21(월) 서울 종가 대비"
    assert validate.check_basis_dates("• 원/달러 1,332.00원 🔺+0.15% (전일 서울 종가 대비)")
    assert not validate.check_basis_dates("• 원/달러 1,332.00원 🔺+0.15% (12/21(월) 서울 종가 대비)")


def test_closing_futures_vs_names_date_on_weekday(monkeypatch):
    tue_16 = datetime(2026, 12, 22, 16, 0, tzinfo=KST)
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {
        "price": 1.0, "base": 1.0, "change": 0.0, "change_pct": 0.0, "price_ts": tue_16.timestamp() - 60,  # [임의]
        "base_ts": datetime(2026, 12, 22, 6, 0, tzinfo=KST).timestamp()})       # 12/21(월) 뉴욕 16:00 [실제: 달력]
    out = collect.apply_futures_since_close([{"symbol": "NQ=F", "name": "나스닥100 선물"}], tue_16, KST, [],
                                            since_close=True)
    assert out[0]["vs"] == "12/21(월) 미국 정규장 마감 대비"
    assert validate.check_basis_dates("(전일 미국 정규장 마감 대비)")


def test_regen_relabels_old_snapshot_basis():
    snap = {"kind": "closing", "fx": [{"symbol": "KRW=X", "vs": "전일 서울 종가 대비", "base_date": "2026-12-21"}],
            "us_futures": [{"symbol": "NQ=F", "vs": "전일 미국 정규장 마감 대비"}]}
    regen._upgrade_1222(snap, make_settings(), datetime(2026, 12, 22, 16, 0, tzinfo=KST), None)
    assert snap["fx"][0]["vs"] == "12/21(월) 서울 종가 대비"
    assert snap["us_futures"][0]["vs"] == "12/21(월) 미국 정규장 마감 대비"


# ---------- [3] 아침 '전일 국내 지수'는 미국장 바로 뒤 ----------
def test_morning_previous_kr_block_right_after_us():
    snap = {"kind": "morning", "as_of": "2026-12-22 07:45 KST",
            "us_session": {"label": "간밤"}, "kr_previous_session": {"label": "12/21(월)"},
            "global_markets": [{"name": "S&P500", "symbol": "^GSPC", "price": 6800.0, "change_pct": 0.1},   # [임의]
                               {"name": "금", "symbol": "GC=F", "price": 3634.6, "change_pct": 0.2, "basis": "실시간"},
                               {"name": "EWY", "symbol": "EWY", "price": 125.0, "change_pct": 1.0, "section": "kr_open"}],
            "kr_previous_close": [{"name": "코스피", "price": 5290.34, "change_pct": -1.0}]}                 # [임의]
    text = TemplateWriter().write(snap, "flat")
    i_us, i_kr = text.index("미국장"), text.index("12/21(월) 국내 지수")
    assert i_us < i_kr < text.index("💱") < text.index("국장 출발 신호")
    assert text.count("국내 지수") == 1
    assert "• 금 3,634.60달러 " in text                                      # [5] 소수 둘째 자리, 12/23 [7] 달러


# ---------- [4] 이번 주 남은 경제지표 ----------
def test_this_week_indicators_in_morning_and_closing(monkeypatch):
    items = [item(date(2026, 12, 23), (22, 30), "22:30 🇺🇸 미국 근원 PCE 물가지수", 1),     # [실제: 12/22 주 달력]
             item(date(2026, 12, 24), (22, 30), "22:30 🇺🇸 미국 신규 실업수당 청구건수", 2),  # [실제: 사용자 전달]
             {**item(date(2026, 12, 24), None, "🇺🇸 나이키(NKE) 실적 발표", 2), "earnings": {"symbol": "NKE"}}]  # [임의]
    item_list = {"v": items}

    def calendar_items(settings, errors, start, end, status=None):
        return [i for i in item_list["v"] if start <= i["kst_date"] <= end], []
    monkeypatch.setattr(collect, "_calendar_items", calendar_items)
    for closing, tomorrow in ((False, None), (True, date(2026, 12, 23))):
        item_list["v"] = [dict(i) for i in items]
        ev = collect.morning_events(make_settings(), [], TUE, False, next_day=tomorrow, closing=closing)
        assert any("실업수당" in u and u.startswith("12/24(목) 22:30") for u in ev["upcoming_key"]), ev["upcoming_key"]
        assert not any("실적" in u for u in ev["upcoming_key"])
    snap = {"kind": "morning", "upcoming_key": ["12/24(목) 22:30 🇺🇸 미국 신규 실업수당 청구건수 (D-2)"]}
    assert validate.check_upcoming_kept("⏳ 다가오는 주요 일정\n• 12/23(수) 근원 PCE", snap)
    assert not validate.check_upcoming_kept("⏳ 다가오는 주요 일정\n• 12/24(목) 22:30 🇺🇸 미국 신규 실업수당 청구건수 (D-2)", snap)


def test_regen_restores_week_indicators_from_monday_snapshot(tmp_path):
    week = [{"date": "2026-12-24", "items": ["22:30 🇺🇸 미국 신규 실업수당 청구건수", "🇺🇸 나이키(NKE) 실적 발표"]}]  # [실제 형식]
    (tmp_path / "2026-12-21_0745_morning.json").write_text(json.dumps({"kind": "morning", "this_week_events": week}))
    snap = {"kind": "closing", "upcoming_key": []}
    regen._restore_week_econ(snap, make_settings(), TUE, tmp_path, "closing")
    assert snap["upcoming_key"] == ["12/24(목) 22:30 🇺🇸 미국 신규 실업수당 청구건수 (D-2)"]


# ---------- [5] 소수 둘째 자리 ----------
def test_two_decimals_for_futures_and_gold():
    rows = [{"symbol": "NQ=F", "name": "나스닥100 선물", "price": 28003.0, "change_pct": 0.1},   # [실제: 사용자 전달 28,003]
            {"symbol": "ES=F", "name": "S&P500 선물", "price": 7406.75, "change_pct": 0.1}]      # [실제: 사용자 전달]
    assert "나스닥100 선물 28,003.00 " in futures_line(rows)
    snap = {"global_markets": [{"name": "금", "price": 3634.6}] + rows}
    bad = validate.check_price_decimals("• 금 3,634.6 🔺+0.20%\n• 나스닥100 선물 28,003 🔺+0.10%", snap)
    assert len(bad) == 2
    assert not validate.check_price_decimals("• 금 3,634.60 🔺+0.20%\n• 코스피 3거래일 연속", snap)


# ---------- [6] 헤드라인: 지수 등락 먼저 ----------
def test_headline_index_before_flow():
    snap = {"kind": "early", "kr_indexes": [{"name": "코스피", "change_pct": -1.53}],     # [실제: 사용자 전달 -1.53%]
            "flow_turns": [{"actor": "기관", "text": "x"}]}
    assert validate.check_headline_index("⏰ 제목\n🔽 기관이 순매수로 돌아섰습니다.", snap)
    assert validate.check_headline_index("⏰ 제목\n🔽 기관이 순매수로 돌아선 가운데 코스피는 -1.53%입니다.", snap)
    assert not validate.check_headline_index("⏰ 제목\n🔽 코스피가 -1.53% 밀린 가운데 기관이 순매수로 돌아섰습니다.", snap)


# ---------- [7] 내부 라벨 ----------
def test_internal_label_leak():
    assert phrases.fails("• 아침 체크포인트 반도체: 삼성전자 🔽-2.10%")        # [실제: 사용자 전달 형식]
    assert not phrases.fails("• 반도체: 삼성전자 🔽-2.10%")


# ---------- [8] 전문가 출처 도메인 ----------
def test_unknown_press_dropped():
    assert experts.press_name("https://www.ziksir.com/a/1") == "ziksir.com"      # [실제: 사용자 전달 도메인]
    data = {"items": [{"title": "증시", "description": "한지영 키움증권 연구원은 반등을 예상했다",            # [임의]
                       "originallink": "https://www.ziksir.com/a/1", "link": "https://n.news.naver.com/1",
                       "pubDate": "Tue, 22 Dec 2026 07:00:00 +0900"},
                      {"title": "증시", "description": "한지영 키움증권 연구원은 반등을 예상했다",
                       "originallink": "https://www.hankyung.com/a/1", "link": "https://n.news.naver.com/2",
                       "pubDate": "Tue, 22 Dec 2026 07:00:00 +0900"}]}
    rows = experts.parse_items(data)
    assert [r["source"] for r in rows] == ["한국경제"]
    keep, dropped = experts.drop_unknown_press([{"name": "a", "firm": "b", "source": "ziksir.com"},
                                                {"name": "c", "firm": "d", "source": "한국경제"}])
    assert [k["source"] for k in keep] == ["한국경제"] and dropped
    assert phrases.fails("• 키움증권 한지영: 반등 예상 (ziksir.com)")


# ---------- [9] 체크포인트·한마디 되풀이 ----------
def test_trading_days_said_once_per_day(tmp_path):
    drafts = {"a": {"status": "published", "kind": "morning", "created_at": "2026-12-22T07:45:00+09:00",
                    "text": "☀️ 제목\n인사\n\n👀 오늘 체크포인트\n• 이번 주 남은 거래일 2일, 성탄절 휴장\n\n💬 경분이 한마디: 차분한 하루."}}
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    pts = repeat.sent_today_points("midday", datetime(2026, 12, 22, 12, 30, tzinfo=KST), p)
    assert pts and pts[0]["trading_days"]
    text = "🕧 제목\n인사\n\n👀 오후 체크포인트\n• 이번 주 남은 거래일 2일입니다\n\n💬 경분이 한마디: 오늘은 숫자만."
    fails, _ = repeat.cross_repeat(text, {"sent_today_points": pts})
    assert fails and "거래일" in fails[0]
    assert not repeat.cross_repeat(text, {"sent_today_points": []})[0]


def test_checkpoint_repeats_expert_section_warns():
    text = ("🔔 제목\n인사\n\n🎙 전문가 시각\n• 키움증권 한지영: 반도체 업황 회복 속도가 내년 실적 방향을 정한다\n\n"
            "👀 내일 체크포인트\n• 반도체 업황 회복 속도가 내년 실적 방향을 정한다는 점")                       # [임의]
    _, warns = repeat.cross_repeat(text, {})
    assert warns and "전문가·일정" in warns[0]


# ---------- [10] 밸류에이션 숫자 ----------
def test_valuation_out_of_range_warns():
    assert experts.valuation_problems("코스피 12개월 선행 PER 3.5배")        # [실제: 사용자 전달]
    assert not experts.valuation_problems("코스피 12개월 선행 PER 10.5배")   # [임의]
    w = validate.valuation_warnings("• 키움증권 한지영: 선행 PER 3.5배로 저평가", {})
    assert w and "PER 3.5배" in w[0]


# ---------- [11] 오전 강세 종목 +3% ----------
def test_morning_gainers_min_pct():
    bad = "🔥 오전 강세 종목\n• 현대차 🔺+0.48% - 신차 공개 (한국경제)"              # [실제: 사용자 전달 +0.48%]
    assert validate.check_mover_threshold(bad)
    assert not validate.check_mover_threshold("🔥 오전 강세 종목\n• 한화오션 🔺+5.20% - 수주 (한국경제)")   # [임의]


# ---------- [12] 한마디 권유 패턴 ----------
def test_remark_advice_variants():
    for s in ("오늘은 반도체 흐름을 먼저 보는 편이 좋겠습니다.", "먼저 보는 게 좋겠습니다.",
              "확인해 보는 것이 좋겠습니다.", "업종 흐름을 볼 만합니다."):                            # [임의] 변형
        assert any("권유" in p for p in remarks.tone_problems(s, [])), s
    assert not remarks.tone_problems("외국인 매도가 12거래일째 이어졌습니다.", [])
