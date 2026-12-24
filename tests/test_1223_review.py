"""12/22 밤~12/23 브리핑 검토 반영 (모의 테스트).
값 표시: [실제: 출처] = 사용자가 전달한 12/22·12/23 실제 발송본 값·달력, [임의] = 테스트용으로 정한 값."""
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import phrases, collect, newsclean, regen, remarks, repeat, us_collect, uspre_extra as ux, validate
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings as kr_settings
from tests.test_morning_events import item
from tests.test_us_channel import DEPS, _k, make_settings, quotes, quotes_at

KST = ZoneInfo("Asia/Seoul")
NOW_PRE = _k(2026, 12, 18, 22, 45)                     # 금 22:45 = 뉴욕 08:45 [실제: 달력]


def premarket(sym, et_day):
    return {"NVDA": {"price": 170.77, "prev_close": 180.0, "change": -9.23, "change_pct": -5.13},   # [실제: 사용자 전달 -5.13%] 가격 [임의]
            "AAPL": {"price": 252.5, "prev_close": 250.0, "change": 2.5, "change_pct": 1.0}}.get(sym)  # [임의]


NEWS = [{"title": "엔비디아, 중국 수출 규제 우려에 약세 - 한국경제", "source": "한국경제",              # [임의]
         "published_ts": _k(2026, 12, 18, 22, 0).timestamp(), "link": "x"}]
CLOSING = {"as_of": "2026-12-18 16:00 KST",                                                         # [임의]
           "us_futures": [{"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": -0.64, "prev_close": 25600.0 * 0.99}]}


def stock_of(code):                                    # 국내 종가 [임의]
    return {"005930": {"price": 70000.0, "change_pct": -1.2, "traded_at": "2026-12-18T16:00:00+09:00"},
            "000660": {"price": 300000.0, "change_pct": -2.1, "traded_at": "2026-12-18T16:00:00+09:00"}}.get(code)


def kr_bars_of(sym):                                   # 12/23 [1]: KRX 일봉 (위 등락률과 같게 맞춘 값) [임의]
    return {"005930.KS": {date(2026, 12, 17): (70850.0, 70850.0), date(2026, 12, 18): (70000.0, 70000.0)},
            "000660.KS": {date(2026, 12, 17): (300000 / 0.979, 300000 / 0.979), date(2026, 12, 18): (300000.0, 300000.0)}}[sym]


def _pre_snap(news=NEWS):
    deps = dict(DEPS, premarket=premarket, news=lambda: news, quotes_macro=quotes, closing_snapshot=CLOSING,
                quotes=quotes_at(_k(2026, 12, 18, 22, 35)), stock_of=stock_of, kr_bars_of=kr_bars_of, next_night=["12/21(월) 22:30 🇺🇸 미국 PCE"])
    return us_collect.build("us_pre", make_settings(), NOW_PRE, deps)


# ---------- [1]~[5] 미국 프리뷰 보강 ----------
def test_us_pre_enriched_sections_pass_validation():
    snap = _pre_snap()
    assert [m["name"] for m in snap["us_premarket_movers"]] == ["엔비디아"]             # ±3% 이상만
    assert snap["us_premarket_movers"][0]["source"] == "한국경제"
    assert [r["name"] for r in snap["us_macro"]] == ["미국 10년물 금리", "달러인덱스"]
    # 12/23 [4]: 지금 쪽 시각은 수집 시각(22:45)이 아니라 시세 시각 (quotes_at 의 22:35 [임의])
    assert snap["futures_since_closing"][0]["text"] == "나스닥100 선물 16:00 -0.64% → 22:35 +1.01%"
    assert snap["kr_link"]["sector"] == "반도체" and [k["name"] for k in snap["kr_link"]["kr"]] == ["삼성전자", "SK하이닉스"]
    text = TemplateWriter().write(snap, "flat")
    for head in ("🔄 국내 마감 때 대비", "📰 프리마켓 재료", "💵 금리·달러", "🇰🇷 오늘 국내 장과 연결", "📅 내일 밤 일정"):
        assert head in text, head
    assert "• 엔비디아 🔽-5.13% - 엔비디아, 중국 수출 규제 우려에 약세 (한국경제)" in text
    assert validate.check(text, snap) == []


def test_mover_without_article_numbers_only():
    snap = _pre_snap(news=[])
    assert snap["us_premarket_movers"][0]["reason"] is None
    text = TemplateWriter().write(snap, "flat")
    assert "• 엔비디아 🔽-5.13%\n" in text
    bad = text.replace("• 엔비디아 🔽-5.13%\n", "• 엔비디아 🔽-5.13% - 실적 우려 때문\n")
    assert any("지어냄" in f for f in validate.check_us_pre_movers(bad, snap))
    missing = text.replace("• 엔비디아 🔽-5.13%\n", "")
    assert any("빠짐" in f for f in validate.check_us_pre_movers(missing, snap))


def test_since_closing_skips_different_base():
    fut = [{"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": -1.41, "prev_close": 100.0}]   # [실제: 사용자 예시 -1.41%]
    then = {"as_of": "2026-12-23 16:00 KST", "us_futures": [{"symbol": "NQ=F", "change_pct": -0.64, "prev_close": 100.0}]}
    assert ux.since_closing(fut, then, _k(2026, 12, 23, 22, 45))[0]["text"] == "나스닥100 선물 16:00 -0.64% → 22:45 -1.41%"
    then["us_futures"][0]["prev_close"] = 99.0
    assert ux.since_closing(fut, then, _k(2026, 12, 23, 22, 45)) == []


def test_kr_link_needs_today_close():
    rows = [{"symbol": "NVDA", "name": "엔비디아", "change_pct": -5.13}]
    assert ux.kr_link(rows, date(2026, 12, 19), stock_of) is None          # 시세 날짜가 오늘이 아님
    assert ux.kr_link(rows, date(2026, 12, 18), stock_of, kr_open=False) is None


def test_next_night_items():
    items = [item(date(2026, 12, 24), (22, 30), "22:30 🇺🇸 미국 신규 실업수당 청구건수", 2),   # [실제: 12/24 일정]
             item(date(2026, 12, 23), (22, 30), "22:30 🇺🇸 미국 근원 PCE 물가", 1)]
    for i in items:
        i["flag"] = "🇺🇸"
    got = us_collect.next_night_items(items, _k(2026, 12, 23, 22, 45))
    assert got == ["12/24(목) 22:30 🇺🇸 미국 신규 실업수당 청구건수"]


# ---------- [6] 아침 전에 발표된 지표 ----------
def test_released_before_brief_moved():
    snap = {"kind": "morning", "as_of": "2026-12-23 07:45 KST",
            "today_events": ["00:00 🇺🇸 미국 소비자신뢰지수 (예상 101.6, 이전 103.3)",          # [실제: 사용자 전달 12/23 아침]
                             "22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)"]}
    moved = collect.split_released_today(snap, datetime(2026, 12, 23, 7, 45, tzinfo=KST))
    assert [m["name"] for m in moved] == ["미국 소비자신뢰지수"]
    assert snap["today_events"] == ["22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)"]
    bad = "📅 오늘 일정\n• 00:00 🇺🇸 미국 소비자신뢰지수"
    assert validate.check_released_in_today(bad, snap)
    assert not validate.check_released_in_today("📅 오늘 일정\n• 22:30 🇺🇸 미국 근원 PCE 물가", snap)


# ---------- [7] 원자재 달러 ----------
def test_commodity_dollar_unit():
    snap = {"global_markets": [{"symbol": "CL=F", "name": "WTI 유가", "price": 84.52, "change_pct": 0.1, "basis": "실시간"},
                               {"symbol": "GC=F", "name": "금", "price": 3615.8, "change_pct": 0.1, "basis": "실시간"}]}
    assert len(phrases.fails("• WTI 유가 84.52 🔺+0.10%\n• 금 3,615.80 🔺+0.10%")) == 2   # [실제: 사용자 전달]
    assert not phrases.fails("• WTI 유가 84.52달러 🔺+0.10%\n• 금 3,615.80달러 🔺+0.10%")
    text = TemplateWriter().write({"kind": "morning", "as_of": "2026-12-23 07:45 KST", **snap}, "flat")
    assert "WTI 유가 84.52달러" in text and "금 3,615.80달러" in text


# ---------- [8] S&P 신용평가사 ----------
def test_sp_agency():
    assert validate.check_sp_agency("S&P가 한국 신용등급을 AA로 유지했습니다")                      # [임의]
    assert not validate.check_sp_agency("S&P500 🔺+0.40% · S&P글로벌(신용평가사)은 신용등급 유지")


# ---------- [9] 헤드라인·체크포인트 말투 ----------
def test_tone_on_headline_and_checkpoints():
    text = ("☀️ 제목\n😺 반도체 흐름을 살펴볼 필요가 있습니다.\n\n👀 오늘 체크포인트\n• 환율 흐름을 살펴볼 만합니다\n\n"
            "🐱 경분이 한마디: 숫자가 말해 줍니다.")                                                  # [임의] 형식 [실제: 사용자 전달 표현]
    got = phrases.fails(text)                                       # 안정화 G: 섹션 구분 없이 모든 줄
    assert any("필요가 있" in g for g in got) and any("살펴볼 만" in g for g in got)
    assert remarks.tone_problems("수급을 살펴볼 필요가 있습니다.", [])


# ---------- [10] 체크포인트 이벤트 날짜 ----------
def test_checkpoint_event_needs_schedule():
    text = "☀️ 제목\n인사\n\n👀 오늘 체크포인트\n• 배당락 이후 자금 흐름"                          # [실제: 사용자 전달]
    assert validate.check_checkpoint_events(text, {"today_events": [], "upcoming_key": []})
    assert not validate.check_checkpoint_events(text, {"upcoming_key": ["12/30(수) 🇰🇷 배당락 (D-7)"]})   # [임의]


# ---------- [11]~[13] 헤드라인 ----------
def test_headline_rules():
    snap = {"kind": "early", "kr_indexes": [{"name": "코스피", "change_pct": 0.3}],                    # [임의]
            "flow_turns": [{"actor": "외국인", "days": 12, "text": "코스피 외국인: 12거래일 연속 순매도 뒤 오늘 장중 +1,649억 순매수로 전환"}]}
    assert any("긴 연속 기록" in f for f in validate.check_headline_rules("⏰ 제목\n😺 코스피가 +0.30% 올랐습니다.", snap))
    ok = "⏰ 제목\n😺 코스피가 +0.30% 오른 가운데 외국인이 12거래일 만에 순매수로 돌아섰습니다."           # [실제: 사용자 전달 12일]
    assert not validate.check_headline_rules(ok, snap)
    three = "🔔 제목\n😺 코스피 +0.30%. 외국인 매도. 기관 매수."
    assert any("문장" in f for f in validate.check_headline_rules(three, {"kind": "closing"}))
    small = "🔔 제목\n😺 코스피 +0.30%, 코스닥 기타법인 +104억 순매수입니다."                           # [실제: 사용자 전달 +104억]
    assert any("작은 수급" in f for f in validate.check_headline_rules(small, {"kind": "closing"}))
    assert validate.check_basis_dates("코스피가 전일 종가 대비 -1.53%")
    tmpl = TemplateWriter().write({**snap, "kind": "early", "as_of": "2026-12-23 10:00 KST",
                                   "flow_turns": [dict(snap["flow_turns"][0], prev_side="순매도", side="순매수")]}, "flat")
    assert not validate.check_headline_rules(tmpl, snap)


# ---------- [14] 거래일 수 하루 한 번 ----------
def test_trading_days_variants_and_auto_drop():
    snap = {"sent_today_points": [{"kind": "morning", "time": "07:45", "lines": [], "trading_days": True}]}
    for s in ("이번 주 남은 거래일은 이틀입니다.", "남은 거래일(24일) 하루", "이번 주 거래일 3일"):        # [임의] 변형
        assert repeat.TRADING_DAYS.search(s), s
    text = "🕧 제목\n😺 코스피 +0.30%. 이번 주 남은 거래일은 이틀입니다.\n\n👀 오후 체크포인트\n• 이번 주 남은 거래일 2일\n• 환율"
    assert repeat.cross_repeat(text, snap)[0]
    fixed, dropped = repeat.drop_sent_today_repeats(text, snap)
    assert "거래일" not in fixed and len(dropped) == 2 and "• 환율" in fixed


# ---------- [15]~[17] 12:30 ----------
def test_signal_line_and_flow_changes():
    sig = collect.morning_signal({"global_markets": [{"symbol": "EWY", "change_pct": -2.2}]},          # [실제: 사용자 예시]
                                 {"kr_indexes": [{"code": "KOSPI", "change_pct": 0.21}]})
    assert sig["text"] == "아침 EWY -2.20% → 코스피는 오히려 +0.21%"
    assert validate.check_since_morning("🔄 아침 이후 달라진 점\n• 아침 EWY -2.20%(하락 신호) → 하락 신호와 달리 코스피 +0.21%",
                                        {"since_morning": {"signal": sig}})
    early = {"as_of": "2026-12-23 10:00 KST", "investor_flows_intraday": {"KOSPI": {"외국인(억원)": 1649, "기관(억원)": -500,
                                                                                    "개인(억원)": -1100}}}
    now = {"as_of": "2026-12-23 12:30 KST", "investor_flows_intraday": {"KOSPI": {"외국인(억원)": -104, "기관(억원)": -300,
                                                                                  "개인(억원)": 450}}}
    ch = collect.flow_changes_since(early, now)                     # 외국인 [실제: 사용자 예시], 나머지 [임의]
    assert "코스피 외국인 10:00 +1,649억 → 12:30 -104억" in [c["text"] for c in ch]


def test_bond_news_dropped():
    rows, notes = newsclean.drop_bond_news([{"title": "국고 3년 금리 2.6% 하락…채권 강세"},            # [실제: 사용자 전달 주제]
                                            {"title": "국고채 금리 급락에 은행주 약세"},
                                            {"title": "코스피, 외국인 매도에 하락"}])
    assert [r["title"] for r in rows] == ["국고채 금리 급락에 은행주 약세", "코스피, 외국인 매도에 하락"] and notes
    assert validate.check_bond_drivers("📰 오전장을 움직인 재료\n• 국고 3년 금리 하락 (연합뉴스)", {"kind": "midday"})


# ---------- [18] 마감 미국장 미리보기 일정 ----------
def test_tonight_us_same_time_and_forecast():
    items = [dict(item(date(2026, 12, 23), (22, 30), "22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)", 1),
                  name="미국 근원 PCE 물가", flag="🇺🇸"),                                             # [실제: 12/23 16:30 preview]
             dict(item(date(2026, 12, 23), (22, 30), "22:30 🇺🇸 미국 GDP (이전 4.3%)", 2), name="미국 GDP", flag="🇺🇸")]
    got = collect.tonight_us(items, datetime(2026, 12, 23, 16, 0, tzinfo=KST))
    assert got == ["12/23(수) 22:30 🇺🇸 근원 PCE 물가 (예상 0.2%, 이전 0.3%)", "22:30 🇺🇸 GDP (이전 4.3%)"]   # 12/24 [8]


def test_regen_1223_closing_and_us_pre(tmp_path):
    snap = {"kind": "closing", "tonight_us": ["근원 PCE 물가 12/23(수) 22:30"],
            "today_events": ["22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)", "22:30 🇺🇸 미국 GDP (이전 4.3%)"]}
    regen._upgrade_1223(snap, kr_settings(), datetime(2026, 12, 23, 16, 0, tzinfo=KST), tmp_path)
    assert snap["tonight_us"] == ["12/23(수) 22:30 🇺🇸 근원 PCE 물가 (예상 0.2%, 이전 0.3%)", "22:30 🇺🇸 GDP (이전 4.3%)"]
    (tmp_path / "2026-12-22_1600_closing.json").write_text(json.dumps(
        {"kind": "closing", "as_of": "2026-12-22 16:00 KST",
         "us_futures": [{"symbol": "NQ=F", "change_pct": -0.64, "prev_close": 100.0}]}))
    pre = {"kind": "us_pre", "us_futures": [{"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": -1.41, "prev_close": 100.0}],
           "us_premarket": [{"symbol": "NVDA", "name": "엔비디아", "change_pct": -5.13}], "news": []}
    regen._upgrade_1223(pre, kr_settings(), datetime(2026, 12, 22, 23, 30, tzinfo=KST), tmp_path)
    assert pre["us_premarket_movers"][0]["reason"] is None
    assert pre["futures_since_closing"][0]["text"] == "나스닥100 선물 16:00 -0.64% → 23:30 -1.41%"
    assert any("국내 대형주" in m for m in pre["missing_values"])
