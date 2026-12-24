"""안정화 16개 사례 (12/21~12/24 텔레그램 초안·발송본) 회귀 테스트. 모의 테스트: 네트워크·서버 값 없음.
값 표시: [실제: 텔레그램 초안, 날짜] = 사용자가 전달한 원문 값 / [임의] = 테스트용으로 만든 값.
사례 번호 → 테스트
검토에서 더한 것: 사례 3 test_case03_price_between_name_and_percent, test_case03_other_name_or_arrow_stops / 사례 14 test_case14_day_scope_false_positives,
    test_case14_run_count_is_not_week_count / 사례 10 test_case10_comparison_multiple_is_not_value / 오탐 test_ok_lines_in_every_kind,
    test_unit_ranges, test_two_indicators_in_one_line, test_event_time_is_not_quote_time, test_L_reworded_row_is_not_missing
사례 1: test_case01_us_base, test_case01_wrong_text_fails_right_text_passes, test_case01_no_base_no_percent, test_case01_vix_live_row,
    test_case01_commodity_after_roll, test_case01_undated_fails_in_every_kind, test_case01_morning_stock_quotes_pinned,
    test_case01_weekly_and_us_macro_builders, test_rate_unit_without_bp, test_rate_unit_phrase
사례 2: test_case02_claims_swapped_text, test_case02_normal_values_pass, test_case02_suspect_rule, test_case02_swapped_never_reaches_body_nasdaq_path,
    test_case02_swapped_never_reaches_body_backup_path, test_case02_revised_previous_confirmed_by_official,
    test_case02_official_value_replaces_doubted, test_case02_three_times_rule_has_no_exception, test_case02_core_pce_missing,
    test_case02_schedule_window, test_case02_indicator_names_are_exact
사례 3: test_case03_morning_values, test_case03_any_sentence_shape, test_case03_unknown_base_is_not_reused, test_case03_followup_without_base,
    test_case03_dividend_adjusted_value_kept, test_case03_regen_drops_unknown_base
사례 4: test_case04_run_days, test_case04_missing_day_hides_count, test_case04_lost_first_day_is_not_a_start, test_case04_all_history_lost,
    test_case04_long_gap, test_case04_regen_without_yesterday_drops_old_days, test_case04_intraday_snapshot_has_yesterday_record
사례 5: test_case05_released_event, test_case05_dollar_unit, test_case05_dollar_unit_normal
사례 6: test_case06_trading_days_once, test_case06_every_generated_sentence_is_recognized
사례 7: test_case07_advice
사례 8: test_case08_internal
사례 9: test_case09_signal_text, test_case09_signal_builder
사례 10: test_case10_index_per, test_case10_stock_is_warning_only, test_case10_collection_drops_statement, test_case10_one_range_table
사례 11: test_case11_stale_quote, test_case11_closing_futures_built_from_sources, test_case11_market_breaks_pass,
    test_case11_break_does_not_excuse_korean_index_and_unknown_time_warns
사례 12: test_case12_monday_futures_time, test_case12_monday_commodities_marked, test_case12_text_time_must_be_quote_time
사례 13: test_case13_fx_unit, test_case13_fx_unit_template
사례 14: test_case14_trading_day_scope, test_case14_data_still_checked, test_case14_ai_cannot_write_day_count, test_case14_holiday_name,
    test_case14_weekly_snapshot_has_closures
사례 15: test_L_case15_us_pre_sections, test_L_case15_reason_search_failure_is_not_silent, test_L_case15_collection_failures,
    test_L_case15_next_night_calendar_failure, test_L_case15_dollar_index_only_missing, test_L_table_matches_writer, test_L_every_kind,
    test_L_missing_row_every_kind, test_L_row_false_positives, test_L_data_lost_after_collection, test_L_said_calendar_failure_is_not_silent
사례 16: test_case16_no_auto_cancel, test_case16_off_window_publish
정상 글 오탐 없음(8종): test_normal_draft_has_no_new_fail
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from kyungbun import basis, collect, invariants, phrases, quickedit, validate, writer
from kyungbun.writer import TemplateWriter

KST, ET = basis.KST, basis.ET
FIX = Path(__file__).resolve().parent / "fixtures"
KINDS = ("morning", "early", "midday", "closing", "weekly", "us_close", "us_pre", "us_weekly")
KR_DAY = ("morning", "early", "midday", "closing")
HM = {"morning": "07:45", "early": "10:00", "midday": "12:30", "closing": "16:00", "weekly": "21:00", "us_close": "06:30",
      "us_pre": "22:45", "us_weekly": "09:00"}


def at(day: str, hm: str) -> datetime:
    return datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=KST)


def bare(kind: str, day: str = "2026-12-24", **kw) -> dict:
    return {"kind": kind, "as_of": f"{day} {HM[kind]} KST", **kw}


def cls_fails(text: str, snap: dict, cls: str) -> list[str]:
    """실제 발송 전 검사(validate.check)의 ❌ 가운데 그 종류."""
    return [f for f in validate.check(text, snap) if f.startswith(f"[{cls}]")]


def cls_hits(text: str, snap: dict, cls: str) -> list[str]:
    """❌ 또는 ⚠️ 가운데 그 종류 (문장 검사: 새로 넣거나 넓힌 것은 ⚠️, 사용자 지시 2026-12-25)."""
    return cls_fails(text, snap, cls) + [w for w in validate.warnings(text, snap) if w.startswith(f"[{cls}]")]


def shown(text: str, snap: dict) -> list[str]:
    """검수 요청에 뜨는 ❌ 와 ⚠️ 전부."""
    return validate.check(text, snap) + validate.warnings(text, snap)


def no_command(text: str, snap: dict) -> bool:
    """문장 검사는 답장 명령을 만들지 않음."""
    return invariants.commands(text, validate.find(text, snap)) == ""


def fix(text: str, snap: dict) -> str:
    """검수 요청에 붙는 명령을 그대로 적용한 글."""
    cmds = invariants.commands(text, validate.find(text, snap))
    new, _, errs = quickedit.apply(text, cmds)
    assert new and not errs, (cmds, errs)
    return new


# ---------- 사례 7: 권유 어미 ----------
ADVICE = ("두 숫자를 나란히 놓고 보는 편이 좋겠습니다",          # [실제: 텔레그램 초안, 12/22 아침 한마디]
          "시초가 흐름을 차분히 살펴볼 필요가 있습니다",          # [실제: 텔레그램 초안, 12/23 아침 헤드라인]
          "살펴볼 만합니다")                                      # [실제: 텔레그램 초안, 12/23 아침 체크포인트]


def _places(s: str) -> list[str]:
    return [f"☀️ 제목\n인사입니다.\n\n🐱 경분이 한마디: {s}.", f"☀️ 제목\n{s}.\n\n📊 국내 지수\n• 줄",
            f"☀️ 제목\n인사입니다.\n\n✅ 오늘의 체크포인트\n• 반도체: {s}"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("said", ADVICE)
def test_case07_advice(kind, said):
    why = phrases.rules()["advice"].why
    for text in _places(said):
        assert any(why in f for f in validate.check(text, bare(kind))), text
    for text in _places("두 숫자의 방향이 갈렸습니다"):              # 고친 글 [임의]
        assert not any(why in f for f in validate.check(text, bare(kind)))


# ---------- 사례 8: 내부 문구 ----------
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("line,rules", [
    ("아침 체크포인트 반도체: 삼성전자 🔺+1.10%", ("label_leak",)),                    # 앞 문구 [실제: 텔레그램 초안, 12/22 10:00], 종목 값 [임의]
    ("등록된 주요 일정 없음 대신 아래 휴장 일정 확인", ("instruction",)),              # [실제: 텔레그램 초안, 12/24 마감]
    ("NHN +5%대 - 마감 분석 기사에서 상승 마감 확인", ("article_meta", "rough_pct"))])  # [실제: 텔레그램 초안, 12/24 마감]
def test_case08_internal(kind, line, rules):
    got = validate.check(f"🔔 제목\n인사입니다.\n\n🔥 특징주\n• {line}", bare(kind))
    for r in rules:
        assert any(phrases.rules()[r].why in f for f in got), (r, got)
    good = validate.check("🔔 제목\n인사입니다.\n\n🔥 특징주\n• NHN 🔺+5.12% - 신작 기대 (한국경제)", bare(kind))    # 고친 글 [임의]
    assert not any(phrases.rules()[r].why in f for r in ("label_leak", "instruction", "article_meta", "rough_pct") for f in good)


# ---------- 사례 9: 신호 두 번 ----------
@pytest.mark.parametrize("kind", KINDS)
def test_case09_signal_text(kind):
    why = phrases.rules()["signal_dup"].why
    bad = "🍱 제목\n인사입니다.\n\n🔄 아침 이후 달라진 점\n• EWY 🔽-2.20%(하락 신호) → 하락 신호와 달리 코스피 🔺+0.21%"   # [실제: 텔레그램 초안, 12/21·12/23 12:30]
    assert any(why in f for f in validate.check(bad, bare(kind)))


@pytest.mark.parametrize("ewy,kospi,want", [(-2.20, 0.21, "코스피는 오히려 +0.21%"),      # -2.20·+0.21 [실제: 텔레그램 초안, 12/23 12:30]
                                            (1.50, 0.80, "코스피도 +0.80%"), (-1.50, -0.80, "코스피도 -0.80%"),      # [임의]
                                            (0.10, 0.80, "코스피 +0.80%")])                                         # [임의]
def test_case09_signal_builder(ewy, kospi, want):
    m = {"global_markets": [{"symbol": "EWY", "name": "한국 ETF(EWY)", "change_pct": ewy}]}
    s = collect.morning_signal(m, {"kr_indexes": [{"code": "KOSPI", "change_pct": kospi}]})
    assert s["text"] == f"아침 EWY {ewy:+.2f}% → {want}"
    assert not phrases.check(f"• {s['text']}", ("signal_dup",))


# ---------- 사례 13: 원/달러 단위 ----------
@pytest.mark.parametrize("kind", KINDS)
def test_case13_fx_unit(kind):
    why = phrases.rules()["fx_unit"].why
    text = "🍱 제목\n인사입니다.\n\n💱 환율\n• 원/달러 1,336.45 🔽"                 # [실제: 텔레그램 초안, 12/21 12:30]
    assert any(why in f for f in validate.check(text, bare(kind)))
    assert no_command(text, bare(kind))
    new = text.replace("1,336.45", "1,336.45원")
    assert not any(why in f for f in validate.check(new, bare(kind)))


@pytest.mark.parametrize("kind", KR_DAY)
def test_case13_fx_unit_template(kind):
    snap = json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))         # 값 [임의] (fixture)
    text = TemplateWriter().write(snap, "flat")
    lines = [ln for ln in text.splitlines() if re.search(r"원/달러[^\n]*\d,\d{3}\.\d{2}", ln)]
    assert lines and all(re.search(r"\d\.\d{2}원", ln) for ln in lines)


# ---------- 사례 1: 미국 등락률 기준일 ----------
D21, D22, D23 = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)
US4 = [  # (심볼, 이름, 12/23 종가, 12/22 종가, 틀린 등락률, 맞는 등락률) [실제: 텔레그램 초안, 12/24 아침]
    ("^GSPC", "S&P500", 7378.44, 7318.07, 0.40, 0.82), ("^SOX", "필라델피아 반도체", 9831.26, 9662.63, -2.91, 1.75),
    ("EWY", "한국 ETF(EWY)", 127.34, 124.61, -0.05, 2.19), ("^VIX", "VIX(공포지수)", 15.68, 17.35, -7.76, -9.63)]
IDS4 = [x[0] for x in US4]
TS23 = datetime(2026, 12, 23, 16, 0, tzinfo=ET).timestamp()
PREV4 = {(x[0], D22): x[3] for x in US4}


def snap_close(sym, day, folder=None):
    """앞선 스냅샷에서 찾은 12/22 종가 [실제: 텔레그램 초안, 12/24]."""
    return PREV4.get((sym, day))


def no_close(sym, day, folder=None):
    return None


def us_row(sym, name, price, prev, bad, good, **kw):
    return {"symbol": sym, "name": name, "price": price, "change_pct": bad, "prev_close": round(price / (1 + bad / 100), 2),
            "market_time": TS23, "basis": "미국 종가", **kw}


def bars_gap(x):
    """12/22 가 빠진 일봉: 12/21 종가는 틀린 등락률에서 되짚은 값 [임의 계산]."""
    return {D21: (x[2] / (1 + x[4] / 100),) * 2, D23: (x[2],) * 2}


@pytest.mark.parametrize("x", US4, ids=IDS4)
def test_case01_us_base(x):
    r = us_row(*x)
    collect.pin_us_close([r], D23, [], bars_of=lambda s: bars_gap(x), prev_close_of=snap_close)
    assert round(r["change_pct"], 2) == x[5] and r["base_date"] == "2026-12-22"


@pytest.mark.parametrize("x", US4, ids=IDS4)
def test_case01_wrong_text_fails_right_text_passes(x, monkeypatch):
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", snap_close)
    snap = bare("morning", global_markets=[us_row(*x)])
    mark = lambda v: ("🔺" if v > 0 else "🔽") + f"{v:+.2f}%"                                        # noqa: E731
    unit = "달러" if x[0] == "EWY" else ""
    text = f"☀️ 제목\n인사입니다.\n\n🇺🇸 미국장\n• {x[1]} {x[2]:,.2f}{unit} {mark(x[4])}"
    assert cls_fails(text, snap, "A")
    assert not cls_fails(text.replace(mark(x[4]), mark(x[5])), snap, "A") and mark(x[5]) in fix(text, snap)


def _template(rows, **kw):
    return TemplateWriter().write({**bare("morning"), "weekday": "목", "global_markets": rows, **kw}, "flat")


@pytest.mark.parametrize("bars", [{}, None], ids=["빈 일봉", "일봉 오류"])
def test_case01_no_base_no_percent(bars):
    """그날 일봉도 앞선 종가도 없으면 (전에는 야후 등락률을 그대로 냄) 등락을 비움. 금리는 bp 를 비움."""
    def bars_of(s):
        if bars is None:
            raise RuntimeError("429")
        return bars
    rows, errs = [us_row(*x) for x in US4] + [{"symbol": "^TNX", "name": "미국 10년물 금리", "price": 4.21, "prev_close": 4.18,       # [임의]
                                               "change_bp": 3.0, "change_pct": None, "market_time": TS23, "basis": "미국 종가"}], []
    collect.pin_us_close(rows, D23, errs, bars_of=bars_of, prev_close_of=no_close)
    assert all(r["change_pct"] is None and r["prev_close"] is None for r in rows) and rows[-1]["change_bp"] is None
    assert len([e for e in errs if "등락률을 쓰지 않음" in e]) == len(rows)
    text = _template(rows[:4])
    assert "7,378.44" in text and "%" not in text
    text = _template(rows)                                                             # 금리 줄: 수준은 '%' 로, 변화는 빼고 (수정 2)
    assert "4.21%" in text and "bp" not in text and "()" not in text
    assert not cls_fails(text, bare("morning", global_markets=rows), "A")


RATE_AT = {"morning": lambda rows: {"global_markets": rows, "us_session": {"label": "12/23(수)", "date": "12/23(수)"}},
           "weekly": lambda rows: {"us_last_session": {"indexes": rows}}, "us_close": lambda rows: {"us_macro": rows},
           "us_pre": lambda rows: {"us_macro": rows}, "us_weekly": lambda rows: {"us_week_macro": rows}}


@pytest.mark.parametrize("sym,name", [("^TNX", "미국 10년물 금리"), ("^TYX", "미국 30년물 금리")])
@pytest.mark.parametrize("kind", RATE_AT)
def test_rate_unit_without_bp(kind, sym, name):
    """기준 날짜를 몰라 bp 를 비운 금리 줄도 '4.21%' (값 [임의]). 틀린 값·'%' 없는 글은 실패."""
    row = {"symbol": sym, "name": name, "price": 4.21, "prev_close": None, "change": None, "change_bp": None, "change_pct": None, "basis": "미국 종가"}
    snap = bare(kind, **RATE_AT[kind]([row]))
    text = TemplateWriter().write(snap, "flat")
    assert f"• {name} 4.21%\n" in text and "bp" not in text
    assert validate.check(text, snap) == []
    assert any("숫자 불일치" in f for f in validate.check(text.replace("4.21%", "4.12%"), snap))
    assert any(phrases.rules()["rate_unit"].why in f for f in shown(text.replace("4.21%", "4.21"), snap))
    assert not any(phrases.rules()["rate_unit"].why in f for f in shown(text, snap))


@pytest.mark.parametrize("line,bad", [("미국 10년물 금리 4.21로 마감", True), ("미국 10년물 금리 4 🔺", True), ("미국 10년물 금리 4.21% (🔺+3.0bp)", False),
                                      ("미국 10년물 금리 3.0bp 상승", False), ("10년물 금리 3주 만에 최고", False), ("기준금리 0.25%p 인하", False),
                                      ("금리 3연속 동결", False), ("미국 10년물 금리 4.10~4.21% 사이", False), ("10년물 금리 12/23 기준", False)])      # [임의]
def test_rate_unit_phrase(line, bad):
    assert bool(phrases.check(f"• {line}", ("rate_unit",))) == bad


@pytest.mark.parametrize("prev_of,want", [(snap_close, -9.63), (no_close, None)])
def test_case01_vix_live_row(prev_of, want):
    """VIX 시세 날짜가 S&P500 과 달라 '실시간'으로 갈라진 경우 (뉴욕 18시 이후 시각도 같은 규칙)."""
    for hour in (17, 19):
        r = us_row(*US4[3], basis="실시간")
        r["market_time"] = datetime(2026, 12, 23, hour, 0, tzinfo=ET).timestamp()
        basis.rebase_live([r], basis.LIVE_DAILY, lambda s: {D23: (15.68, 15.68)}, prev_close_of=prev_of)
        assert (r["change_pct"] if want is None else round(r["change_pct"], 2)) == want
    bad = us_row(*US4[3], basis="실시간")
    text = "☀️ 제목\n인사입니다.\n\n🇺🇸 미국장\n• VIX(공포지수) 15.68 🔽-7.76%"
    got = [f for f in invariants.check(text, bare("morning", global_markets=[bad])) if f.cls == "A" and f.level == "fail"]
    assert got and "기준 날짜 모름" in got[0].why


def test_case01_commodity_after_roll():
    """선물 원자재: 뉴욕 18시 뒤엔 일봉에 새 거래일이 있을 때만 기준일이 정해지고, 모르면 비움 (값 [임의])."""
    def row():
        return {"symbol": "CL=F", "name": "WTI 유가", "price": 81.0, "prev_close": 84.0, "change_pct": -3.57, "basis": "실시간",
                "market_time": datetime(2026, 12, 22, 19, 0, tzinfo=ET).timestamp(), "vs": "12/21(월) 마감, 전 거래일 대비"}
    a, b = row(), row()
    basis.rebase_live([a], basis.LIVE_DAILY, lambda s: {D21: (84.0, 84.0), D22: (80.0, 80.0), D23: (81.0, 81.0)})
    assert a["base_date"] == "2026-12-22" and round(a["change_pct"], 2) == 1.25
    notes = basis.rebase_live([b], basis.LIVE_DAILY, lambda s: {D21: (84.0, 84.0), D22: (81.0, 81.0)})
    assert b["change_pct"] is None and "vs" not in b and "기준 거래일 모름" in notes[0]


@pytest.mark.parametrize("kind,key", [("us_close", "us_indexes"), ("weekly", "us_last_session"), ("us_pre", "us_macro"),
                                      ("morning", "us_stock_quotes"), ("morning", "global_markets"), ("us_close", "us_sectors")])
def test_case01_undated_fails_in_every_kind(kind, key):
    """기준 날짜 없는 미국 등락률은 어느 종류에서나 실패, 날짜가 맞으면 통과. 12/24 전 스냅샷은 경고만."""
    r = ({"symbol": "DX-Y.NYB", "name": "달러인덱스", "price": 98.1, "change_pct": 0.3, "prev_close": 97.8, "market_time": TS23,      # [임의]
          "basis": "실시간"} if key == "us_macro" else us_row("NVDA", "엔비디아", 180.0, 0, 2.0, 0))                                  # [임의]
    box = {"us_last_session": {"indexes": [r]}}.get(key) or ({"엔비디아": r} if key == "us_stock_quotes" else [r])
    snap = bare(kind, **{key: box})
    text = "🔔 제목\n인사입니다."
    assert any("기준 날짜 모름" in f for f in cls_fails(text, snap, "A"))
    old = {**snap, "as_of": f"2026-12-22 {HM[kind]} KST"}
    assert not any("기준 날짜 모름" in f for f in cls_fails(text, old, "A"))
    assert any(f.level == "warn" and "기준 날짜 모름" in f.why for f in invariants.snapshot_findings(old))
    r["base_date"] = "2026-12-22"
    assert not any("기준 날짜" in f for f in cls_fails(text, snap, "A"))


def test_case01_morning_stock_quotes_pinned():
    """아침 기사 속 미국 종목도 같은 고정을 거침 (전에는 야후 등락률 그대로). 값 [임의]."""
    def rows():
        return [us_row("NVDA", "엔비디아", 180.0, 0, 5.0, 0)]
    s = {"date": "12/23(수)"}
    got = collect._us_stock_quotes(rows(), D23, s, [], bars_of=lambda x: {D22: (176.0, 176.0), D23: (180.0, 180.0)}, prev_close_of=no_close)
    assert round(got["엔비디아"]["change_pct"], 2) == 2.27 and got["엔비디아"]["base_date"] == "2026-12-22"
    got = collect._us_stock_quotes(rows(), D23, s, [], bars_of=lambda x: {}, prev_close_of=no_close)
    assert got["엔비디아"]["change_pct"] is None
    from kyungbun import slots
    assert "엔비디아" not in slots.stocks({"us_stock_quotes": got})


def test_case01_weekly_and_us_macro_builders(monkeypatch):
    """weekly 금요일 미국장·us_pre 금리·달러 수집도 기준을 모르면 비움 (일봉·앞선 스냅샷 없음)."""
    from kyungbun import us_collect
    from kyungbun.sources import cnn, yahoo
    monkeypatch.setattr(yahoo, "quotes", lambda syms: ([{"symbol": s, "name": n, "price": 100.0, "change_pct": 1.0, "prev_close": 99.0,    # [임의]
                                                          "market_time": TS23} for s, n in syms], []))
    monkeypatch.setattr(yahoo, "daily_bars", lambda s: {})
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", no_close)
    monkeypatch.setattr(cnn, "fear_greed", lambda: None)
    us = collect._us_last_session([])
    assert us["indexes"] and all(r.get("change_pct") is None and r.get("change_bp") is None for r in us["indexes"])
    assert us["sectors"] == [] and us["bigtech"] == []
    rows = us_collect.live_rows(us_collect.PRE_MACRO, at("2026-12-24", "22:45"), [])
    assert rows and all(r["change_pct"] is None for r in rows)


# ---------- 사례 3: 10:00·12:30·마감이 옮긴 아침 값 ----------
@pytest.fixture
def server(tmp_path, monkeypatch):
    """서버 data 폴더 흉내: put(날짜, 종류, 스냅샷)."""
    from kyungbun import regen
    folder = tmp_path / "snapshots"
    folder.mkdir()
    monkeypatch.setattr(collect, "DATA_DIR", tmp_path)
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)

    def put(day, kind, **kw):
        s = bare(kind, day, **kw)
        (folder / f"{day}_{HM[kind].replace(':', '')}_{kind}.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
        return s
    put.folder = folder
    return put


MORN3 = [x for x in US4 if x[0] in ("EWY", "^SOX")]          # -0.05 / -2.91 [실제: 텔레그램 초안, 12/24], 맞는 값 +2.19 / +1.75
KOSPI = [{"code": "KOSPI", "name": "코스피", "price": 5200.0, "change_pct": 0.6}]                                       # [임의]


def morning24(server, **kw):
    return server("2026-12-24", "morning", global_markets=[us_row(*x, **kw) for x in MORN3])


def morning23(server):
    """12/23 아침 스냅샷 = 12/22 종가 124.61·9,662.63 [실제: 텔레그램 초안, 12/24]."""
    ts = datetime(2026, 12, 22, 16, 0, tzinfo=ET).timestamp()
    server("2026-12-23", "morning", global_markets=[{"symbol": x[0], "name": x[1], "price": x[3], "market_time": ts, "basis": "미국 종가"} for x in MORN3])


def carried_text(kind: str, ewy, sox) -> tuple[str, dict]:
    """아침 값이 들어가는 줄을 실제 코드로 만든 글 (문장을 테스트가 직접 쓰지 않음)."""
    from kyungbun import closingctx
    rows = [{"symbol": "EWY", "name": "한국 ETF(EWY)", "change_pct": ewy}, {"symbol": "^SOX", "name": "필라델피아 반도체", "change_pct": sox}]
    snap = bare(kind, weekday="목", kr_indexes=KOSPI)
    if kind == "early":
        stocks = [{"name": n, "price": 1.0, "change_pct": p} for n, p in (("삼성전자", 0.72), ("SK하이닉스", 0.17))]              # [임의]
        if sox is not None:
            snap.update(watch_stocks=stocks, morning_followup={"semis": {"sox_change_pct": sox, "session_label": basis.OVERNIGHT,
                                                                         "stocks": ["삼성전자", "SK하이닉스"], "failed": []}})
    elif kind == "midday":
        snap["since_morning"] = {"fx": {"text": "원/달러 아침 1,312.29원 → 지금 1,309.50원 (-2.79원)"},                              # [임의]
                                 "signal": collect.morning_signal({"global_markets": rows}, snap)}
    else:
        snap["morning_vs_close"] = closingctx.morning_vs_close(rows, KOSPI, {"삼성전자": 0.72, "SK하이닉스": 0.17})
    return TemplateWriter().write(snap, "flat"), snap


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case03_morning_values(kind, server):
    morning24(server)
    morning23(server)
    text, snap = carried_text(kind, -0.05, -2.91)
    shown = {"early": ("-2.91%",), "midday": ("-0.05%",), "closing": ("-0.05%", "-2.91%")}[kind]
    assert all(v in text for v in shown)
    assert len(cls_fails(text, snap, "B")) == len(shown)
    new = fix(text, snap)
    assert not any(v in new for v in shown) and not cls_fails(new, snap, "B")
    assert all({"-0.05%": "+2.19%", "-2.91%": "+1.75%"}[v] in new for v in shown)
    good, _ = carried_text(kind, 2.19, 1.75)
    assert not cls_fails(good, snap, "B")


@pytest.mark.parametrize("line,bad", [
    ("• 삼성전자는 필라델피아 반도체 지수 🔽-2.91%와 다르게 움직였습니다", True), ("• 필반 -2.91% 뒤 반도체주 보합", True),
    ("• 한국 ETF(EWY) 127.34달러 🔽-0.05%", True), ("• EWY보다 삼성전자 🔽-1.50% 약세", False),                                 # -1.50 [임의]
    ("• 필라델피아 반도체 · 삼성전자 🔽-1.50%", False)])
def test_case03_any_sentence_shape(line, bad, server):
    morning24(server)
    morning23(server)
    for kind in ("early", "midday", "closing"):
        text = f"🔔 제목\n인사입니다.\n\n📰 재료\n{line}"
        assert bool(cls_hits(text, bare(kind), "B")) == bad and no_command(text, bare(kind))


SOX, EWYP = "필라델피아 반도체 9,831.26 🔽-2.91%", "127.34달러"       # 9,831.26·-2.91·127.34·-0.05 [실제: 텔레그램 초안, 12/24]


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
@pytest.mark.parametrize("line", [SOX, f"간밤 {SOX}에 삼성전자 약세", "필라델피아 반도체지수(9,831.26, -2.91%)", f"EWY({EWYP}, 🔽-0.05%)", f"EWY {EWYP} 🔽-0.05%",
                                  "필라델피아 반도체지수는 9,831.26포인트로 🔽-2.91%", f"EWY({EWYP}, 12/22 종가 대비 🔽-0.05%)", f"EWY {EWYP} · 🔽-0.05%",
                                  "필라델피아 반도체 9,831.26(-294.60, -2.91%)", "EWY, 🔽-0.05%"])                                     # 문장 틀·-294.60 [임의]
def test_case03_price_between_name_and_percent(kind, line, server):
    """이름과 등락률 사이의 가격(쉼표 포함)·괄호·단위·기준 문구를 건너뜀. 고친 값(+1.75%·+2.19%)은 통과. 명령은 없음."""
    morning24(server)
    morning23(server)
    text = f"🔔 제목\n인사입니다.\n\n📰 재료\n• {line}"
    assert cls_hits(text, bare(kind), "B") and no_command(text, bare(kind))
    new = text.replace("🔽-2.91%", "🔺+1.75%").replace("-2.91%", "+1.75%").replace("🔽-0.05%", "🔺+2.19%")
    assert new != text and not cls_hits(new, bare(kind), "B")


@pytest.mark.parametrize("line", ["EWY보다 삼성전자 🔽-1.50%", "EWY 127.34달러, 삼성전자 🔽-1.50%", "필라델피아 반도체 9,831.26, 마이크론 🔺+3.10%",       # -1.50·+3.10·+4.10 [임의]
                                  "필라델피아 반도체 9,831.26 · 코스피 🔽-1.50%", "EWY 127.34달러 → 코스피 🔽-1.50%", "EWY는 이번 주 +4.10%"])
def test_case03_other_name_or_arrow_stops(line, server):
    morning24(server)
    morning23(server)
    for kind in ("early", "midday", "closing"):
        assert not cls_fails(f"🔔 제목\n인사입니다.\n\n📰 재료\n• {line}", bare(kind), "B")


def test_case03_unknown_base_is_not_reused(server):
    """12/22 종가를 어디서도 못 찾으면 값을 비우고(줄이 사라짐), 글에 숫자가 있으면 실패."""
    morning24(server)
    m, notes = collect.load_morning(date(2026, 12, 24), None, server.folder)
    vals = {r["symbol"]: r["change_pct"] for r in m["global_markets"]}
    assert vals == {"EWY": None, "^SOX": None} and len(notes) == 2 and "쓰지 않음" in notes[0]
    assert collect.morning_signal(m, {"kr_indexes": KOSPI}) is None
    for kind in ("early", "midday", "closing"):
        text, snap = carried_text(kind, None, None)
        assert "-0.05" not in text and "-2.91" not in text and not cls_fails(text, snap, "B")
        bad, snap = carried_text(kind, -0.05, -2.91)
        assert any("기준 확인 못 함" in f for f in cls_fails(bad, snap, "B"))


def test_case03_followup_without_base(server, monkeypatch):
    """10:00 재료 수집: 반도체 등락률을 모르면 반도체 줄 자료를 만들지 않고 관리자에게만 알림."""
    from kyungbun.sources import yahoo
    monkeypatch.setattr(yahoo, "daily_bars", lambda s: {})
    monkeypatch.setattr(collect, "morning_text_today", lambda *a, **k: "")
    morning24(server)
    got = collect.morning_followup(date(2026, 12, 24), None, [], quote=lambda c: {"price": 1.0, "change_pct": 1.0})
    assert "semis" not in got and any("필라델피아 반도체" in n for n in got["review_notes"])


def test_case03_dividend_adjusted_value_kept(server):
    """분배락: 기준 날짜가 맞는 줄은 종가끼리 계산한 값과 달라도 그대로 (등락률 +3.10 은 [임의])."""
    morning23(server)
    server("2026-12-24", "morning", global_markets=[us_row(*x, base_date="2026-12-22") | {"change_pct": 3.10} for x in MORN3])
    m, notes = collect.load_morning(date(2026, 12, 24), None, server.folder)
    assert [r["change_pct"] for r in m["global_markets"]] == [3.10, 3.10] and notes == []
    for kind in ("early", "midday", "closing"):
        text, snap = carried_text(kind, 3.10, 3.10)
        assert not cls_fails(text, snap, "B")


@pytest.mark.parametrize("known", [False, True], ids=["12/22 종가 없음", "12/22 종가 있음"])
@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case03_regen_drops_unknown_base(kind, known, server):
    """재현(오늘 스냅샷은 채널에 보낼 수 있음): 저장된 옛 값을 다시 계산하거나, 기준을 모르면 지움."""
    from kyungbun import regen
    from tests.test_us_channel import make_settings
    morning24(server)
    if known:
        morning23(server)
    _, old = carried_text(kind, -0.05, -2.91)                                         # [실제: 텔레그램 초안, 12/24]
    old["intraday_path"] = {}                                                         # 마감 재료는 이미 있는 스냅샷
    server("2026-12-24", kind, **{k: v for k, v in old.items() if k not in ("kind", "as_of")})
    snap, _ = regen.replay(make_settings(), date(2026, 12, 24), kind, server.folder)
    text = TemplateWriter().write(snap, "flat")
    assert "-0.05%" not in text and "-2.91%" not in text and not cls_fails(text, snap, "B")
    noted = [m for m in snap.get("missing_values") or [] if "직전 거래일 종가를 확인 못 함" in m]
    want = {"early": ("+1.75%",), "midday": ("+2.19%",), "closing": ("+2.19%", "+1.75%")}[kind]
    assert (all(v in text for v in want) and not noted) if known else (not any(v in text for v in want) and len(noted) == 1)


# ---------- 사례 2: 발표 결과 ----------
CLAIMS_BAD = ("• 미국 신규 실업수당 청구건수 181K · 예상 190K · 이전 1671K",                         # [실제: 텔레그램 초안, 12/24 아침]
              "• 미국 신규 실업수당 청구건수(12월 19일 주간) 181K(예상 190K, 이전 1671K)")           # 같은 값, 괄호 형식 [임의]
REL_AT = at("2026-12-23", "22:30")
FF_WEEK = json.loads((FIX / "ff_thisweek_20261223.json").read_text(encoding="utf-8"))               # [실제: ForexFactory, 12/23 조회] 실업수당 이전 181K


def _rel_text(kind, *lines):
    return "🔔 제목\n인사입니다.\n\n" + ("📢 오늘 발표" if kind == "us_pre" else "📢 발표 결과") + "\n" + "\n".join(lines)


@pytest.mark.parametrize("kind", ["morning", "us_close", "us_pre"])
@pytest.mark.parametrize("line", CLAIMS_BAD)
def test_case02_claims_swapped_text(kind, line):
    assert any("3배" in f for f in cls_hits(_rel_text(kind, line), bare(kind), "D"))
    good = line.replace("1671K", "185K")                                                            # 185K [임의]
    assert not cls_hits(_rel_text(kind, good), bare(kind), "D")


@pytest.mark.parametrize("line", ["• 미국 11월 비농업 고용 50K · 예상 60K · 이전 200K", "• 미국 11월 CPI: 전월비 0.1%(예상 0.4%)",       # [임의]
                                  "• 미국 11월 실업률 4.1% · 예상 4.1% · 이전 4.1%", "• FOMC 기준금리 3.50~3.75% 동결"])                    # [임의]
def test_case02_normal_values_pass(line):
    assert not cls_fails(_rel_text("morning", line), bare("morning"), "D")


@pytest.mark.parametrize("name,row,prev,bad", [
    ("미국 신규 실업수당 청구건수", ("181K", "190K", "1671K"), "181K", True),                       # [실제: 텔레그램 초안, 12/24]
    ("미국 신규 실업수당 청구건수", ("181K", "190K", "184K"), "181K", True),                        # 이전치를 실제치로 잡음, 184K [임의]
    ("미국 신규 실업수당 청구건수", ("185K", "190K", "181K"), "181K", False),                       # 185K [임의]
    ("미국 신규 실업수당 청구건수", ("181K", "190K", "181K"), "181K", False),                       # 세 값이 같은 주 [임의]
    ("미국 비농업 고용", ("50K", "60K", "200K"), "200K", False), ("미국 소비자물가지수(CPI)", ("0.1%", "0.2%", "0.4%"), "0.4%", False),    # [임의]
    ("한국은행 기준금리 결정", ("2.50%", "2.50%", "2.50%"), "2.50%", False)])                       # 동결 [임의]
def test_case02_suspect_rule(name, row, prev, bad):
    from kyungbun import releases
    rows = [dict(zip(("actual", "consensus", "previous"), row))]
    assert bool(releases.suspect(name, rows, [{"previous": prev}])) == bad


def _econ_row(actual, consensus, previous):
    return {"gmt": "08:30", "country": "United States", "eventName": "Initial Jobless Claims", "actual": actual, "consensus": consensus,
            "previous": previous}


def test_case02_swapped_never_reaches_body_nasdaq_path():
    """나스닥이 181K·190K·1671K 를 주면 (일정의 이전치 181K) 본문은 '결과 확인 못 함', 원래 값은 관리자 경고에만."""
    from kyungbun import releases
    from kyungbun.sources import econcal
    from tests.test_us_channel import make_settings

    def get(url, day):
        return [_econ_row("181K", "190K", "1671K")] if url == econcal.ECON_URL and day == econcal.econ_query_day(date(2026, 12, 23)) else []
    rels, warns = releases.collect(make_settings(), at("2026-12-24", "07:45"), [], get=get, ff_fetch=lambda: FF_WEEK,
                                   start=at("2026-12-23", "16:00"), reactions_on=False, articles_of=lambda i: [], texts_of=lambda q: [])
    r = next(r for r in rels if r["name"] == releases.CLAIMS)
    body = "\n".join(releases.section_lines(rels))
    assert r["unconfirmed"] and "1671K" not in body and "181K" not in body
    assert any("값 의심" in w and "1671K" in w for w in warns)


def test_case02_swapped_never_reaches_body_backup_path():
    """자동 속보 발송값에서 가져온 같은 값도: 전에는 이전치만 일정 값으로 바꿔 '181K · 이전 181K' 가 됐음."""
    from kyungbun import releases
    name = releases.CLAIMS
    st = {"days": {"2026-12-23": {"events": {REL_AT.isoformat(): {"first": "sent", "sent_rows": [
        {"name": name, "rows": [{"label": "", "actual": "181K", "consensus": "190K", "previous": "1671K"}]}]}}}}}
    it = {"name": name, "kst": REL_AT, "rows": [{"actual": "", "consensus": "190K", "previous": "181K"}]}
    got, why = releases.backup_fill(it, name, REL_AT, [], at("2026-12-24", "07:45"), st=st, articles_of=lambda i: [])
    assert got is None and "값 의심" in why


CORE_PCE = "미국 근원 PCE 물가"
# 이전치가 수정됐고 실제치가 우연히 일정의 이전치(실업수당 181K·근원 PCE 전월비 0.3% [실제: ForexFactory, 12/23 조회])와 같은 주. 나머지 값·기사 [임의]
CLAIMS_NAME = "미국 신규 실업수당 청구건수"
REVISED = {"claims": (CLAIMS_NAME, [("Initial Jobless Claims", "181K", "190K", "184K")]),
           "pce": (CORE_PCE, [("Core PCE Price Index", "0.3%", "0.2%", "0.4%"), ("Core PCE Price Index", "3.4%", "3.3%", "3.2%")])}


def _official(key, claims="181K", mom="0.3%"):
    if key == "claims":
        return {"source": "미국 노동부", "official": True, "indicator": CLAIMS_NAME, "values": {"": claims}, "revised_previous": {"": "184K"},
                "published_ts": REL_AT.timestamp(), "title": "DOL"}
    return {"source": "BEA", "official": True, "indicator": CORE_PCE, "values": {"전월비": mom, "전년비": "3.4%"}, "revised_previous": {"전월비": "0.4%"},
            "published_ts": REL_AT.timestamp(), "title": "BEA"}


def _press(src, key, claims="18만1000건", mom="0.3%"):
    t = (f"미국 신규 실업수당 청구건수 {claims}" if key == "claims" else f"미국 11월 근원 PCE 전년 대비 3.4% 상승…근원 PCE 전월 대비 {mom} 올라")
    return {"source": src, "title": t, "summary": "", "published_ts": REL_AT.timestamp() + 600}


def _recheck(key, path, arts):
    """(본문 줄 또는 None, 관리자 경고) - 나스닥 경로 / 자동 속보 발송값 경로."""
    from kyungbun import releases
    from kyungbun.sources import econcal, ffcal
    from tests.test_us_channel import make_settings
    name, rows = REVISED[key]
    if path == "nasdaq":
        def get(url, day):
            if url != econcal.ECON_URL or day != econcal.econ_query_day(date(2026, 12, 23)):
                return []
            return [dict(_econ_row(a, c, p), eventName=e) for e, a, c, p in rows]
        rels, warns = releases.collect(make_settings(), at("2026-12-24", "07:45"), [], get=get, ff_fetch=lambda: FF_WEEK, start=at("2026-12-23", "16:00"),
                                       reactions_on=False, articles_of=lambda i: arts, texts_of=lambda q: [], state={})
        r = next(r for r in rels if r["name"] == name)
        return (None if r.get("unconfirmed") else r["lines"][0]), " ".join(warns)
    labels = [""] if key == "claims" else ["전월비", "전년비"]
    st = {"days": {"2026-12-23": {"events": {REL_AT.isoformat(): {"first": "sent", "sent_rows": [
        {"name": name, "rows": [{"label": lab, "actual": a, "consensus": c, "previous": p} for lab, (_, a, c, p) in zip(labels, rows)]}]}}}}}
    it = next(i for i in econcal.parse_econ(ffcal.to_nasdaq_rows(FF_WEEK, date(2026, 12, 23)),
                                            econcal.econ_query_day(date(2026, 12, 23))) if i["name"] == name)
    got, why = releases.backup_fill(it, releases.TARGETS[name], REL_AT, FF_WEEK, at("2026-12-24", "07:45"), st=st, articles_of=lambda i: arts)
    return (got["lines"][0] if got else None), why


@pytest.mark.parametrize("path", ["nasdaq", "flash"])
@pytest.mark.parametrize("key", ["claims", "pce"])
def test_case02_revised_previous_confirmed_by_official(key, path):
    line, why = _recheck(key, path, [_official(key), _press("뉴시스", key)])
    assert line and ("181K" in line and "184K" in line if key == "claims" else "전월비 0.3%" in line and "전년비 3.4%" in line), (line, why)
    assert "값 의심" in why and "일정의 이전치와 같은데" in why                                      # 의심 이유는 관리자에게
    for arts in ([_press("뉴시스", key), _press("연합뉴스", key)],                                   # 공식 출처 없음, 기사만 2곳
                 [_official(key)], [],                                                              # 공식 출처뿐 / 아무것도 없음
                 [_official(key, "185K", "0.2%")]):                                                  # 공식 값이 다름, 기사 없음
        line, why = _recheck(key, path, arts)
        assert line is None and "값 의심" in why, (line, why)


@pytest.mark.parametrize("path", ["nasdaq", "flash"])
@pytest.mark.parametrize("key", ["claims", "pce"])
def test_case02_official_value_replaces_doubted(key, path):
    line, why = _recheck(key, path, [_official(key, "185K", "0.2%"), _press("뉴시스", key, "18만5000건", "0.2%")])
    assert line and ("185K" in line and "181K" not in line if key == "claims" else "전월비 0.2%" in line and "0.3%" not in line), (line, why)
    assert ("181K" if key == "claims" else "0.3%") in why


def test_case02_three_times_rule_has_no_exception():
    from kyungbun import releases
    rows = [{"actual": "181K", "consensus": "190K", "previous": "1671K"}]                            # [실제: 텔레그램 초안, 12/24]
    assert "3배" in releases.suspect(CLAIMS_NAME, rows, [{"previous": "181K"}], [True])


PCE_EVENT = "22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)"                                    # [실제: ForexFactory, 12/23 조회]


@pytest.mark.parametrize("kind,before,day0,key", [("morning", "closing", "2026-12-23", "tonight_us"), ("morning", "morning", "2026-12-23", "today_events"),
                                                   ("us_close", "us_pre", "2026-12-23", "tonight_events"),
                                                   ("us_pre", "us_close", "2026-12-24", "tonight_events")])
def test_case02_core_pce_missing(kind, before, day0, key, server):
    """앞 브리핑 일정에 있던 근원 PCE 가 결과에 없으면 실패. ForexFactory·나스닥이 모두 비어도(스냅샷만으로) 잡음."""
    ev = PCE_EVENT.replace("22:30", f"{int(day0[5:7])}/{int(day0[8:])}({'수' if day0.endswith('23') else '목'}) 22:30") if key == "tonight_us" else PCE_EVENT
    server(day0, before, **{key: [ev]})
    snap = bare(kind)
    only_pce = "• 미국 11월 PCE 물가: 전년비 2.8% · 전월비 0.2%"                                     # [임의]
    assert any("근원 PCE" in f for f in cls_fails(_rel_text(kind, only_pce), snap, "D"))
    assert any("근원 PCE" in f for f in cls_fails("🔔 제목\n인사입니다.", snap, "D"))                  # 섹션이 통째로 없어도
    for ok in ("• 미국 11월 근원 PCE 물가: 결과 확인 못 함 (발표치 출처 2곳 확인 안 됨)",
               "• 미국 11월 근원 PCE 물가: 전년비 3.4% · 전월비 0.2%(예상 0.2%)"):                     # [실제: BEA 발표 보도, 12/23]
        assert not cls_fails(_rel_text(kind, only_pce, ok), snap, "D")


def test_case02_schedule_window(server):
    """이미 앞 브리핑이 다룬 발표(12:30 전 중국 CPI·전날 미국 지표)는 아침에 다시 요구하지 않고, 주말을 건너도 잡음."""
    from kyungbun import releases
    server("2026-12-23", "morning", today_events=["10:30 🇨🇳 중국 소비자물가지수", PCE_EVENT])
    server("2026-12-23", "closing", tonight_us=["12/23(수) 22:30 🇺🇸 GDP (예상 4.3%, 이전 4.3%)", "23:00 🇺🇸 비농업 고용"])     # 23:00 은 앞 항목 날짜 [임의]
    snap = bare("morning")
    assert [(f"{t:%d %H:%M}", n) for t, n in releases.scheduled(validate._earlier_snapshots(snap), snap)] == [
        ("23 22:30", "미국 GDP"), ("23 22:30", "미국 근원 PCE 물가"), ("23 23:00", "미국 비농업 고용")]
    fri = {"kind": "closing", "as_of": "2026-12-18 16:00 KST", "tonight_us": ["12/18(금) 22:30 🇺🇸 비농업 고용"]}                # [임의]
    assert releases.scheduled([fri], bare("morning", "2026-12-21"))
    for kind in ("early", "midday", "closing", "weekly", "us_weekly"):
        assert releases.scheduled([fri], bare(kind, "2026-12-21")) == []


def test_case02_indicator_names_are_exact():
    from kyungbun import releases
    assert releases.indicators_in("• 미국 11월 PCE 물가: 전년비 2.8%") == {"미국 PCE 물가"}
    assert releases.indicators_in("미국 11월 CPI 2.7%, 근원 CPI 3.0%") == {"미국 소비자물가지수(CPI)", "미국 근원 소비자물가지수(CPI)"}
    assert releases.indicators_in("중국 11월 CPI: 전년비 0.6%") == {"중국 소비자물가지수"}
    assert releases.indicators_in("• 미국 신규 실업수당 청구건수(12월 19일 주간) 181K") == {releases.CLAIMS}


# ---------- 사례 11: 오래된 시세 ----------
def _fut(ts, vs="12/23(수) 미국 정규장 마감 대비", **kw):
    return {"symbol": "NQ=F", "name": "나스닥100 선물", "price": 26500.0, "prev_close": 26400.0, "change_pct": 0.38, "vs": vs,           # [임의]
            "price_ts": ts.timestamp(), "base_date": "2026-12-23", **kw}


@pytest.mark.parametrize("kind,key,extra", [("closing", "us_futures", {}), ("us_pre", "us_futures", {}), ("us_pre", "us_premarket", {"us_premarket_top": ["나스닥100 선물"]}),
                                            ("us_close", "us_macro", {}), ("midday", "fx", {}), ("morning", "global_markets", {})])
def test_case11_stale_quote(kind, key, extra):
    """시세가 2시간 5분 늦음(16:00 글에 13:55 시세 [실제: 텔레그램 초안, 12/24 마감]) → 모든 종류에서 실패. 10분 차이 [임의]는 통과."""
    day = "2026-12-23" if kind == "us_pre" else "2026-12-24"
    now = datetime.strptime(bare(kind, day)["as_of"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    if kind == "morning":                      # 07:45(뉴욕 17시대 휴식)는 2시간까지 정상 → 정확히 2시간 5분은 넘음
        extra = {"basis": {"live": "x"}}
    for mins, bad in ((125, True), (10, False)):
        row = _fut(now - timedelta(minutes=mins), basis="실시간")
        snap = bare(kind, day, **{key: [row]}, **extra)
        text = f"🔔 제목\n인사입니다.\n\n🌙 시세\n• 나스닥100 선물 {writer._fmt_row(row)}"                 # 글에 실린 값만 막음 (코드가 쓰는 줄)
        assert any("오래된 시세" in f for f in cls_fails(text, snap, "K")) == bad, (kind, mins)
        assert not cls_hits("🔔 제목\n인사입니다.", snap, "K")


@pytest.mark.parametrize("bar_hm,quote_hm,bad", [("13:55", "13:55", True), ("13:55", "15:50", False), ("15:50", "13:55", False)])     # 13:55 [실제: 텔레그램 초안, 12/24], 15:50 [임의]
def test_case11_closing_futures_built_from_sources(bar_hm, quote_hm, bad, monkeypatch):
    from kyungbun.sources import yahoo
    now = at("2026-12-24", "16:00")
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {"price": 100.0, "base": 99.0, "change": 1.0, "change_pct": 1.01,     # [임의]
                                                                  "base_ts": at("2026-12-24", "06:00").timestamp(),
                                                                  "price_ts": at("2026-12-24", bar_hm).timestamp()})
    rows = collect.apply_futures_since_close([{"symbol": "NQ=F", "name": "나스닥100 선물", "price": 101.0,
                                               "market_time": at("2026-12-24", quote_hm).timestamp()}], now, KST, [], since_close=True)
    snap = bare("closing", weekday="목", us_futures=rows, kr_indexes=KOSPI)
    text = TemplateWriter().write(snap, "flat")
    assert "나스닥100 선물" in text and bool(cls_fails(text, snap, "K")) == bad


@pytest.mark.parametrize("kind,now,ts,ok", [
    ("morning", "2026-12-23 07:45", "2026-12-23 06:59", True),        # 화~금 아침: 뉴욕 17시대 휴식
    ("us_close", "2026-12-25 06:30", "2026-12-25 03:45", True),       # 12/24 조기 폐장일 원자재 마지막 시세 [임의]
    ("morning", "2026-12-28 07:45", "2026-12-25 03:45", True),        # 성탄절·주말 뒤 월요일
    ("closing", "2026-12-21 16:00", "2026-12-21 13:55", False), ("us_pre", "2026-12-21 22:45", "2026-12-21 20:00", False)])      # [임의]
def test_case11_market_breaks_pass(kind, now, ts, ok):
    row = {"symbol": "CL=F", "name": "WTI 유가", "price": 80.0, "basis": "실시간", "market_time": at(*ts.split()).timestamp()}     # [임의]
    snap = {"kind": kind, "as_of": now + " KST", "us_macro" if kind.startswith("us") else "global_markets": [row]}
    assert (not invariants.stale_wrongs(snap, basis.as_of_dt(snap))) == ok


def test_case11_break_does_not_excuse_korean_index_and_unknown_time_warns():
    """뉴욕 휴장일이어도 국내 지수 시세는 오래되면 실패. 시세 시각이 없으면 경고."""
    r = {"code": "KOSPI", "name": "코스피", "price": 5200.0, "traded_at": "2027-01-19T10:00:00+09:00"}                           # [임의]
    snap = {"kind": "midday", "as_of": "2027-01-19 12:30 KST", "kr_indexes": [r]}      # 뉴욕 1/18(월) 마틴 루서 킹 데이 [실제: 달력]
    levels = lambda x: [f.level for f in invariants.snapshot_findings(x) if f.cls == "K"]                                       # noqa: E731
    assert levels(snap) == ["fail"]
    r["traded_at"] = "2027-01-19"
    assert levels(snap) == ["warn"]
    assert levels(bare("weekly", "2026-12-20", us_futures=[_fut(at("2026-12-19", "06:59"))])) == []


# ---------- 사례 12: 월요일 선물·원자재 시각 ----------
SAT = at("2026-12-19", "06:59")                       # 휴장 전 마지막 시세 [실제: 텔레그램 초안, 12/21]
MON = at("2026-12-21", "07:45")                       # 틀리게 적혔던 시각 [실제: 텔레그램 초안, 12/21]


def _monday(monkeypatch):
    from kyungbun.sources import yahoo
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {"price": 26500.0, "base": 26400.0, "change": 100.0, "change_pct": 0.38,     # [임의]
                                                                  "base_ts": at("2026-12-19", "06:00").timestamp(), "price_ts": SAT.timestamp()})
    rows = [{"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 125.38, "change_pct": 0.5, "basis": "미국 종가", "base_date": "2026-12-17",
             "pinned_to": "2026-12-18"}, {"symbol": "NQ=F", "name": "나스닥100 선물"}]                                                       # [임의]
    rows += [{"symbol": s, "name": n, "price": p, "change_pct": 0.4, "basis": "실시간", "base_date": "2026-12-17", "vs": v,
              "market_time": SAT.timestamp()} for s, n, p, v in (("CL=F", "WTI 유가", 84.52, "12/18(금) 마감, 전 거래일 대비"), ("GC=F", "금", 3615.80, None))]
    rows = collect.apply_futures_since_close(rows, MON, KST, [])
    collect.mark_halted(rows, MON, KST)
    for r in rows:
        if r["symbol"] in ("EWY", "NQ=F"):
            r["section"] = "kr_open"
    b = {"live": collect._hm(MON), "kr_open": collect.kr_open_basis("12/18(금)", MON, rows)}
    collect.kr_open_line_vs(rows)
    return bare("morning", "2026-12-21", weekday="월", global_markets=rows, basis=b)


def test_case12_monday_futures_time(monkeypatch):
    snap = _monday(monkeypatch)
    text = TemplateWriter().write(snap, "flat")
    title = next(ln for ln in text.splitlines() if "국장 출발 신호" in ln)
    assert "휴장 전 마지막 시세 12/19(토) 06:59" in title and "12/21 07:45" not in title
    fut = lambda t: [f for f in shown(t, snap) if "선물 시각" in f]                            # noqa: E731
    assert not fut(text)
    bad = text.replace("선물 휴장 전 마지막 시세 12/19(토) 06:59", "선물 12/21 07:45")          # [실제: 텔레그램 초안, 12/21]
    assert bad != text and any("12/21 07:45" in f and "12/19 06:59" in f for f in fut(bad))
    assert fut(text.replace("선물 휴장 전 마지막 시세 12/19(토) 06:59", "선물 12/21 06:59"))      # 시각은 같고 날짜만 틀림 [임의]


def test_case12_monday_commodities_marked(monkeypatch):
    """제목은 수집 시각(12/21 07:45 기준)이라도 WTI·금 줄에 멈춘 시세 시각이 있음."""
    snap = _monday(monkeypatch)
    text = TemplateWriter().write(snap, "flat")
    for name in ("WTI 유가", "금 3,615.80"):
        assert "휴장 전 마지막 시세 12/19(토) 06:59" in next(ln for ln in text.splitlines() if ln.startswith(f"• {name}"))
    assert "(휴장 전 마지막 시세 12/19(토) 06:59, 전 거래일 대비)" in text and not cls_fails(text, snap, "K")
    tue = [{"symbol": "CL=F", "price": 80.0, "market_time": at("2026-12-22", "06:59").timestamp()}]      # 평일 아침 [임의]
    collect.mark_halted(tue, at("2026-12-22", "07:45"), KST)
    assert "vs" not in tue[0]


@pytest.mark.parametrize("kind", ["closing", "us_pre", "morning"])
def test_case12_text_time_must_be_quote_time(kind):
    snap = bare(kind, "2026-12-23", **{"global_markets" if kind == "morning" else "us_futures": [_fut(at("2026-12-23", "15:50"))]})      # [임의]
    line = "🔔 제목\n인사입니다.\n\n🌙 미리보기\n• 나스닥100 선물 26,500.00 🔺+0.38% ({} 시세)"
    fut = lambda t: [f for f in shown(t, snap) if "선물 시각" in f]                            # noqa: E731
    assert not fut(line.format("15:50")) and fut(line.format("16:00"))


# ---------- 사례 4: 장중 연속 일수 ----------
D1222 = date(2026, 12, 22)
RUN_DAYS = [date(2026, 12, d) for d in (7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21)]        # 12/22 앞의 11거래일 [실제: 달력, 서버 기록 시작 12/7]


def _flow(sign=1, amt=1000):
    """외국인 순매도·기타법인 순매수가 이어지는 하루 (금액 [임의], 네 주체 합계 0)."""
    return {"KOSPI": {"외국인(억원)": -amt * sign, "기관(억원)": 300 * sign, "개인(억원)": 200 * sign, "기타법인 등(억원, 추정)": (amt - 500) * sign}}


def _hist(gap=None, flip_before=False):
    h = {d: _flow() for d in RUN_DAYS if d != gap}
    if flip_before:
        h[date(2026, 12, 4)] = _flow(-1)
    return h.get


def _run_snap(kind, load, notes=None):
    from kyungbun import closingctx as cc
    from kyungbun import streaks
    prev = date(2026, 12, 21)
    snap = bare(kind, "2026-12-22", flow_records_prev=streaks.closing_record(prev, load(prev), load))
    if kind == "closing":
        snap["investor_flows"] = _flow()
        snap["flow_blocks"] = cc.flow_blocks(_flow(), streaks=cc.flow_streaks(D1222, _flow(), load=load, notes=notes),
                                             other=cc.other_streak(D1222, _flow(), load=load, notes=notes))
    else:
        snap["investor_flows_intraday"] = _flow()
        snap["flow_blocks"] = cc.flow_blocks(_flow(), live=True, turns=cc.flow_turns(D1222, _flow(), load=load, notes=notes),
                                             runs=cc.flow_runs(D1222, _flow(), load=load, notes=notes))
    return snap, "🔔 제목\n인사입니다.\n\n" + "\n".join(cc.flow_block_text(snap["flow_blocks"]))


@pytest.mark.parametrize("flip_before", [False, True], ids=["기록 시작부터", "12/4 반대 방향"])
@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
@pytest.mark.parametrize("actor", ["외국인", "기타법인(추정)"])
def test_case04_run_days(actor, kind, flip_before):
    """장중·마감 모두 12일 [실제: 텔레그램 초안, 12/22 마감], 장중에 틀리게 나갔던 11일 [실제: 텔레그램 초안, 12/22 10:00·12:30]은 실패."""
    snap, text = _run_snap(kind, _hist(flip_before=flip_before))
    line = next(ln for ln in text.splitlines() if ln.startswith(f"• {actor}"))
    assert "(12일 연속" in line and not cls_fails(text, snap, "C")
    bad = text.replace(line, line.replace("12일 연속", "11일 연속"))
    assert any("11일 → 12일" in f for f in (cls_fails if flip_before else cls_hits)(bad, snap, "C"))
    assert validate.check(bad, snap) and no_command(bad, snap)                        # 사람이 바꿔 쓴 글: 명령 없음 (저장된 일수가 틀린 경우는 test_data_checks)


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case04_missing_day_hides_count(kind):
    """중간 12/15 마감 기록이 없으면 일수는 최소값일 뿐 → 괄호 없이, 검수 메모에 날짜. 글에 일수를 쓰면 실패."""
    notes = []
    snap, text = _run_snap(kind, _hist(gap=date(2026, 12, 15)), notes)
    assert "일 연속" not in text and any("12/15 마감 수급 기록 없음" in n and "외국인" in n for n in notes)
    line = next(ln for ln in text.splitlines() if ln.startswith("• 외국인"))
    bad = text.replace(line, line + " (5일 연속 순매도 흐름)")
    assert any("연속 일수 확인 못 함" in f for f in cls_hits(bad, snap, "C")) and not cls_hits(text, snap, "C")


def _no_days(kind, load, gap):
    """일수가 글에 없고, 메모에 빠진 날이 있고, 글에 '11일 연속'[실제: 텔레그램 초안, 12/22 10:00·12:30]을 쓰면 실패."""
    notes = []
    snap, text = _run_snap(kind, load, notes)
    assert "일 연속" not in text and not cls_fails(text, snap, "C")
    for actor in ("외국인", "기타법인"):
        assert any(f"{gap} 마감 수급 기록 없음" in n and actor in n for n in notes), notes
    return snap, text


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
@pytest.mark.parametrize("actor", ["외국인", "기타법인(추정)"])
def test_case04_lost_first_day_is_not_a_start(actor, kind):
    """12/7 기록 하나만 없으면 12/8~12/22 = 11일로 세어짐 → 시작이 아니라 빠진 날."""
    snap, text = _no_days(kind, _hist(gap=date(2026, 12, 7)), "12/7")
    line = next(ln for ln in text.splitlines() if ln.startswith(f"• {actor}"))
    side = "순매도" if actor == "외국인" else "순매수"
    bad = text.replace(line, f"{line} (11일 연속 {side} 흐름)")
    assert any("연속 일수 확인 못 함" in f and "12/07" in f for f in cls_hits(bad, snap, "C"))


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
@pytest.mark.parametrize("left,gap", [([date(2026, 12, 21)], "12/18"), ([], "12/21")], ids=["전날만 있음", "하나도 없음"])
def test_case04_all_history_lost(left, gap, kind):
    _no_days(kind, {d: _flow() for d in left}.get, gap)


def test_case04_long_gap():
    """11거래일이 비고 그 앞에 기록이 있어도 빠진 것 (날짜·금액 [임의])."""
    from kyungbun import streaks
    today, days = date(2026, 12, 30), []
    d = today
    for _ in range(14):
        d = basis.previous_trading_day(d)
        days.append(d)
    have = {x: _flow() for x in (days[0], days[12], days[13])}
    r = streaks.records(today, _flow(), have.get, include_today=True)[0]
    assert (r["days"], r["ended"], r["gap"]) == (2, "missing", days[1].isoformat())
    assert streaks.records(date(2026, 12, 8), _flow(), {date(2026, 12, 7): _flow()}.get, include_today=True)[0]["ended"] == "start"


@pytest.mark.parametrize("kind", ["early", "midday"])
def test_case04_regen_without_yesterday_drops_old_days(kind, server, monkeypatch):
    """재현: 전 거래일 마감 수급이 없으면 스냅샷에 저장된 옛 '11일 연속'[실제: 텔레그램 초안, 12/22]도 쓰지 않음."""
    from kyungbun import regen, state
    from tests.test_us_channel import make_settings
    monkeypatch.setattr(state, "load", lambda *a, **k: {})
    title = "💰 코스피 수급"
    old = {"KOSPI": {"title": title, "lines": ["• 외국인 -1,000억 (11일 연속 순매도 흐름)"]}}
    server("2026-12-22", kind, investor_flows_intraday=_flow(), flow_blocks=old, flow_turns=[],
           flow_runs=[{"code": "KOSPI", "actor": "외국인", "days": 11, "side": "순매도", "ended": "start", "text": "옛 문장"}])
    snap, _ = regen.replay(make_settings(), D1222, kind, server.folder)
    text = TemplateWriter().write(snap, "flat")
    assert "• 외국인 -1,000억" in text and "일 연속" not in text
    assert any("전 거래일 마감 수급" in m and "일수는 쓰지 않음" in m for m in snap["missing_values"])
    assert any("12/21 마감 수급 기록 없음" in n for n in snap["review_notes"])


@pytest.mark.parametrize("kind", ["early", "midday"])
def test_case04_intraday_snapshot_has_yesterday_record(kind, monkeypatch, tmp_path):
    from kyungbun import state
    from tests.test_bot_flow import make_settings
    from tests.test_roles import _patch_intraday
    _patch_intraday(monkeypatch, tmp_path)
    monkeypatch.setattr(collect, "_flows", lambda errors: {"KOSPI": {**_flow()["KOSPI"], "date": "20261222"}})
    rec = {"KOSPI": {"외국인": {"days": 11, "side": "순매도", "total": -11000, "ended": "flip", "gap": None}}}      # 금액 [임의]
    state.update(date(2026, 12, 21), flow_records=rec)
    snap = collect.build_snapshot(kind, make_settings(), at("2026-12-22", HM[kind]))
    assert snap["flow_records_prev"] == rec


# ---------- 사례 14: 거래일 범위·휴장 이름, 사례 5: 이미 발표된 일정 ----------
SCOPE_BAD = "두 지표 결과가 국내 장에 반영될 수 있는 거래일은 24일 하루입니다."                   # [실제: 텔레그램 초안, 12/21 아침 한마디]


@pytest.mark.parametrize("kind", KINDS)
def test_case14_trading_day_scope(kind):
    hit = lambda s: any("거래일 수에 기간이 없음" in f for f in shown(f"🔔 제목\n인사입니다.\n\n🐱 경분이 한마디: {s}", bare(kind, "2026-12-21")))    # noqa: E731
    assert hit(SCOPE_BAD) and hit("성탄절 전까지 하루뿐인 거래일입니다.") and hit("남은 거래일이 이틀입니다.")                # 뒤 둘 [임의]
    for ok in ("이번 주 남은 거래일은 24일 하루입니다.", "외국인이 12거래일 만에 순매수로 돌아섰습니다.", "기관이 5거래일 연속 순매도입니다.",      # [임의]
               "다음 거래일은 12/28(월)입니다.", "12/21~12/24 거래일은 4일입니다.", "직전 거래일 24일 종가와 비교한 값입니다.", "휴장 뒤 첫 거래일은 28일입니다."):
        assert not hit(ok), ok


@pytest.mark.parametrize("kind", KINDS)
def test_case14_day_scope_false_positives(kind):
    """'거래일 기준 N일 만에·연속·째'(지난 기간)와 '거래일이라 29일에'(날짜)는 남은 거래일 수가 아님 (문장 [임의])."""
    hit = lambda s: any("거래일 수에 기간이 없음" in f for f in shown(f"🔔 제목\n인사입니다.\n\n🐱 경분이 한마디: {s}", bare(kind, "2026-12-21")))    # noqa: E731
    for ok in ("거래일 기준 3일 만에 반등했습니다.", "거래일 기준 사흘 만에 반등했습니다.", "거래일 기준으로 5일 연속 올랐습니다.", "거래일 기준 닷새째 상승입니다.",
               "거래일로 따지면 사흘 만의 반등입니다.", "배당기준일을 앞둔 거래일이라 29일에 수급이 몰릴 수 있습니다.", "거래일인데 29일에 만기가 있습니다."):
        assert not hit(ok), ok
    for bad in (SCOPE_BAD, "남은 거래일은 이틀입니다.", "남은 거래일은 24일까지 이틀입니다.", "거래일 기준 3일 남았습니다.", "거래일은 12/24뿐입니다."):
        assert hit(bad), bad


def test_case14_run_count_is_not_week_count():
    snap = bare("closing", "2026-12-21", **collect.trading_context(date(2026, 12, 21), (), "closing"))
    assert not validate.check_trading_days("이번 주 코스피가 거래일 기준 2일 만에 반등했습니다.", snap)                    # [임의]
    assert validate.check_trading_days("이번 주 남은 거래일은 2일입니다.", snap)                                          # 실제는 3일 [실제: 달력]


def test_case14_data_still_checked():
    ctx = collect.trading_context(date(2026, 12, 21), (), "closing")
    snap = bare("closing", "2026-12-21", **ctx)
    assert validate.check_trading_days("이번 주 남은 거래일은 24일 하루입니다.", snap)              # 범위는 있지만 실제는 3일 [실제: 달력]
    assert not validate.check_trading_days("이번 주 남은 거래일은 3일입니다.", snap)


def test_case14_ai_cannot_write_day_count():
    from kyungbun import slots
    got, why = slots.fill("반영될 수 있는 거래일은 하루입니다", {})
    assert got == "" and "거래일" in why
    say = "이번 주 남은 거래일은 1일(12/24(목))입니다."
    assert slots.fill("{tradingdays}", {"tradingdays": say}) == (say, "")
    assert slots.fill("외국인이 {turn1.days} 만에 돌아섰습니다", {"turn1.days": "12거래일"})[0]


@pytest.mark.parametrize("kind,day", [("closing", "2026-12-21"), ("morning", "2026-12-21"), ("weekly", "2026-12-20")])
def test_case14_holiday_name(kind, day):
    """12/25 는 성탄절 휴장 [실제: 달력]. '연말 휴장' [실제: 텔레그램 초안, 12/21 마감 한마디]."""
    snap = bare(kind, day, kr_market_closures=collect.trading_context(date.fromisoformat(day))["kr_market_closures"])
    hit = lambda s: any("휴장 이름" in f for f in validate.check(f"🔔 제목\n인사입니다.\n\n🐱 경분이 한마디: {s}", snap))       # noqa: E731
    assert hit("12/25 연말 휴장을 앞두고 있습니다.") and hit("25일 연말 휴장을 앞두고 있습니다.")
    assert not hit("12/25(금) 성탄절 휴장을 앞두고 있습니다.")


def test_case05_released_event(server):
    """00:00 소비자신뢰지수 [실제: 텔레그램 초안, 12/23 아침] → 오늘 일정에서 빠지고, 글에 남으면 실패."""
    ev, later = "00:00 🇺🇸 미국 소비자신뢰지수 (예상 101.6, 이전 103.3)", "22:30 🇺🇸 미국 근원 PCE 물가"
    snap = bare("morning", "2026-12-23", weekday="수", today_events=[ev, later])
    before = TemplateWriter().write(snap, "flat")
    assert any("이미 발표된 지표" in f for f in validate.check(before, snap)) and cls_fails(before, snap, "E")
    collect.split_released_today(snap, at("2026-12-23", "07:45"))
    text = TemplateWriter().write(snap, "flat")
    assert "소비자신뢰지수" not in text and later in text and snap["released_before_brief"][0]["name"] == "미국 소비자신뢰지수"
    assert not cls_fails(text, snap, "E")


def test_case14_weekly_snapshot_has_closures(monkeypatch):
    from kyungbun import weekreview
    from kyungbun.sources import econcal, ffcal, news, yahoo
    from tests.test_bot_flow import make_settings
    monkeypatch.setattr(econcal, "_get", lambda url, day: [])
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    monkeypatch.setattr(collect, "_us_last_session", lambda errs: {"indexes": [], "session_date": "12/18(금)"})
    monkeypatch.setattr(yahoo, "weekly", lambda syms: ([], []))
    monkeypatch.setattr(news, "collect", lambda *a, **k: ([], []))
    monkeypatch.setattr(weekreview, "build", lambda *a, **k: {})
    snap = collect.build_snapshot("weekly", make_settings(), at("2026-12-20", "21:00"))
    assert {"date": "2026-12-25", "name": "성탄절", "text": "12/25(금) 성탄절 휴장"} in snap["kr_market_closures"]
    assert "trading_days_say" not in snap


# ---------- 사례 6: 거래일 사실 반복 ----------
SAME_FACT = ("이번 주 남은 거래일은 2일입니다.",                                                    # [실제: 텔레그램 초안, 12/22]
             "이번 주 남은 거래일은 이틀입니다.", "오늘이 이번 주 마지막 거래일입니다.", "이번 주 국내 증시는 오늘로 거래를 마칩니다.")     # [임의] 다른 말


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
@pytest.mark.parametrize("said", SAME_FACT)
def test_case06_trading_days_once(kind, said, tmp_path):
    from kyungbun import repeat
    sent = {"a": {"kind": "morning", "status": "published", "created_at": "2026-12-22T07:45:00+09:00",
                  "text": "☀️ 제목\n인사입니다.\n\n👀 오늘 체크포인트\n• 이번 주 남은 거래일 2일"}}                  # [실제: 텔레그램 초안, 12/22 아침]
    (tmp_path / "drafts.json").write_text(json.dumps(sent), encoding="utf-8")
    snap = bare(kind, "2026-12-22", sent_today_points=repeat.sent_today_points(kind, at("2026-12-22", HM[kind]), tmp_path / "drafts.json"))
    text = f"🔔 제목\n코스피는 올랐습니다.\n\n👀 체크포인트\n• {said}\n• 환율 흐름\n\n🐱 경분이 한마디: 수급이 갈렸습니다. {said}"
    new, dropped = repeat.drop_sent_today_repeats(text, snap)
    if repeat.TRADING_DAYS.search(said):
        assert any("거래일 수를 또 씀" in f for f in validate.check(text, snap))
        assert said not in new and dropped == [said, said] and "환율 흐름" in new
    else:                                                                    # 넓힌 말(WEEK_END): ⚠️ 만, 문장을 지우지 않음
        assert any("거래일 이야기를 또 씀" in w for w in validate.warnings(text, snap))
        assert new == text and dropped == []
        new = text.replace(said, "")
    assert not any("거래일 수를 또 씀" in f or "거래일 이야기를 또 씀" in f for f in shown(new, snap))


def test_case06_every_generated_sentence_is_recognized():
    from kyungbun import ledger, repeat
    made = {collect.trading_days_sentence(d, w, []) for d in ([], ["12/24(목)"], ["12/23(수)", "12/24(목)"]) for w in (True, False) if d or not w}
    assert len(made) == 5 and all(repeat.is_trading_days_fact(s) and "이번 주 거래일 수" in ledger.facts(s) for s in made)
    for s in ("외국인이 12거래일 연속 순매도입니다.", "코스피가 0.30% 오른 채 거래를 마쳤습니다.", "이번 주 코스피는 1.20% 올랐습니다."):          # [임의]
        assert not repeat.is_trading_days_fact(s)


# ---------- 사례 5: 달러 단위 ----------
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("said,right", [("WTI 유가 84.52", "WTI 유가 84.52달러"), ("금 3,615.80", "금 3,615.80달러")])        # [실제: 텔레그램 초안, 12/23 아침]
def test_case05_dollar_unit(kind, said, right):
    why = phrases.rules()["usd_unit"].why                       # usd_unit_plain(⚠️)의 사유도 이 말로 시작
    for body in (f"💱 원자재\n• {said} 🔺+0.40%", f"💱 원자재\n• {said}", f"📰 재료\n• {said}로 마감", f"🐱 경분이 한마디: {said}."):         # +0.40 [임의]
        text = f"☀️ 제목\n인사입니다.\n\n{body}"
        assert any(why in f for f in (validate.check if "🔺" in body else shown)(text, bare(kind))), body
        assert no_command(text, bare(kind))
        assert not any(why in f for f in shown(text.replace(said, right), bare(kind)))


@pytest.mark.parametrize("ok", ["금 3,615.80달러 🔺+0.40%", "금 2.10% 상승", "은 1.25%p 차이", "금 3거래일 연속 상승", "비트코인(달러) 65,000.12 🔺+1.00%",
                                "지난 유가 80달러 아래", "외국인 순매수 대금 12.50조"])                                                       # [임의]
def test_case05_dollar_unit_normal(ok):
    assert not phrases.check(f"• {ok}", ("usd_unit", "usd_unit_plain"))


# ---------- 사례 10: 지수 밸류에이션 ----------
PER_BAD = "코스피 12개월 선행 PER은 3.5배"                                                          # [실제: 텔레그램 초안, 12/22 12:30 전문가]


@pytest.mark.parametrize("kind", ["midday", "morning", "closing", "weekly", "us_close"])
def test_case10_index_per(kind):
    for body in (f"🎙 전문가 시각\n• 키움증권 한지영: {PER_BAD}로 낮습니다 (이데일리)", f"📰 재료\n• {PER_BAD} (한국경제)", f"🐱 경분이 한마디: {PER_BAD}입니다."):
        text = f"🍱 제목\n인사입니다.\n\n{body}"
        assert any("PER 3.5배" in f for f in cls_hits(text, bare(kind), "J")) and no_command(text, bare(kind))
        assert not cls_hits(text.replace("3.5배", "10.2배"), bare(kind), "J")                        # 10.2 [임의]


@pytest.mark.parametrize("said,level", [("현대차 PER 3.5배", "warn"), ("코스피 대형주인 현대차의 PER 3.5배", "warn"), ("은행주 PER 4.2배", "warn"),     # [임의]
                                        ("현대차 PER 6배, 코스피는 이번주 PER 3.5배", "warn"), ("PBR 0.2배까지 내려온 코스피", "warn"),
                                        ("엔비디아 PER 55배", None), ("코스피 PBR 0.9배", None)])
def test_case10_stock_is_warning_only(said, level):
    got = [f.level for f in invariants.check(f"🍱 제목\n인사입니다.\n\n📰 재료\n• {said} (한국경제)", bare("midday")) if f.cls == "J"]
    assert got == ([level] if level else [])


@pytest.mark.parametrize("said,bad", [                                                                          # PER_BAD 말고는 [임의]
    ("코스피 PER이 과거 평균보다 1.2배 높다", False), ("코스피 PER은 10년 평균 대비 0.8배", False), ("코스피 PER이 과거 평균의 1.2배", False),
    ("코스피 PER은 평균 수준의 1.2배", False), ("코스피 PER이 미국 증시의 0.5배에 그친다", False), ("코스피 PER은 신흥국에 비해 약 1.3배", False),
    ("코스피 PER이 1.2배 높아졌다", False), ("코스피 PER은 낮고 거래대금은 3배 늘었다", False), ("코스피 PER 12배로 과거 평균의 1.2배", False),
    (PER_BAD, True), ("코스피 PER은 평균 3.5배", True), ("코스피 PER은 역대 최저 수준의 3.5배", True), ("코스피 PER은 과거 평균보다 낮은 3.5배", True),
    ("코스피 PER은 평균의 0.4배인 3.5배", True), ("코스피 PER 3.5배, 거래대금은 2배", True)])
def test_case10_comparison_multiple_is_not_value(said, bad):
    from kyungbun.sources import experts
    assert bool(cls_hits(f"🍱 제목\n인사입니다.\n\n📰 재료\n• {said} (한국경제)", bare("midday"), "J")) == bad
    item = {"title": said, "description": "한지영 키움증권 연구원은 저평가라고 말했다", "originallink": "https://www.hankyung.com/a",       # [임의]
            "link": "https://www.hankyung.com/a", "pubDate": "Tue, 22 Dec 2026 09:00:00 +0900"}
    assert (experts.parse_items({"items": [item]}) == []) == bad


def test_case10_collection_drops_statement():
    from kyungbun.sources import experts
    item = lambda t: {"title": t, "description": "한지영 키움증권 연구원은 저평가라고 말했다", "originallink": "https://www.hankyung.com/a",    # noqa: E731 [임의]
                      "link": "https://www.hankyung.com/a", "pubDate": "Tue, 22 Dec 2026 09:00:00 +0900"}
    assert experts.parse_items({"items": [item(PER_BAD)]}) == []
    assert len(experts.parse_items({"items": [item("코스피 12개월 선행 PER은 10.2배")]})) == 1          # [임의]
    kept = experts.parse_items({"items": [item("현대차 PER 3.5배")]})                                  # [임의]
    assert kept and kept[0]["valuation_warnings"]


def test_case10_one_range_table():
    src = "".join(p.read_text(encoding="utf-8") for p in Path(invariants.__file__).parent.rglob("*.py"))
    assert src.count("VALUATION_RANGE = ") == 1 and "SANE" not in src


# ---------- 사례 16: 자동 취소 없음, 시간대 밖 /run 발송 ----------
def test_case16_no_auto_cancel(tmp_path, monkeypatch):
    """[실제: 텔레그램, 12/24 10:00 초안 #0e837be3 가 10:30 자동 취소] → 마감 함수를 직접 불러도 검수 대기 그대로, 두 번 눌러 발송."""
    import asyncio
    from datetime import time
    from types import SimpleNamespace
    from kyungbun.config import BriefingSchedule
    from kyungbun.review import PENDING, PUBLISHED
    from tests.test_1224_review import _bot, _btn
    from tests.test_bot_flow import FakeBot, FakeJobQueue
    b, fbot = _bot(tmp_path, monkeypatch, at("2026-12-24", "10:01")), FakeBot()
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    asyncio.run(b.produce("early", fbot, FakeJobQueue()))
    d = b.store.pending()[0]
    b._now = lambda: at("2026-12-24", "10:42")                                       # 마감 지난 뒤 [임의]
    asyncio.run(b.on_deadline(SimpleNamespace(job=SimpleNamespace(data=d.id), bot=fbot)))
    assert b.store.get(d.id).status == PENDING
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PENDING
    _btn(b, fbot, f"okl:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED


@pytest.mark.parametrize("source", ["", "live", "2026-12-24"])
@pytest.mark.parametrize("kind", ["early", "closing", "us_pre"])
def test_case16_off_window_publish(kind, source, tmp_path, monkeypatch):
    """12/24 10:36 /run early [실제: 텔레그램, 12/24] (다른 종류의 시각 [임의]): 빠진 값이 있는 오늘 스냅샷도 채널까지 발송."""
    import asyncio
    from dataclasses import replace
    from datetime import time
    from kyungbun import bot as botmod
    from kyungbun.config import BriefingSchedule
    from kyungbun.review import PUBLISHED
    from tests.test_1224_review import _bot, _btn
    from tests.test_bot_flow import FakeBot, FakeJobQueue
    now = at("2026-12-24", {"early": "10:36", "closing": "18:10", "us_pre": "23:50"}[kind])
    b, fbot = _bot(tmp_path, monkeypatch, now), FakeBot()
    b.s = replace(b.s, channel_us="@us_test")                                        # [임의]
    b.s.briefings[kind] = BriefingSchedule(time(9, 0), time(9, 10), False)
    old = lambda: {"kind": kind, "as_of": f"2026-12-24 {HM[kind]} KST", "reproduction": True, "replay_of": f"2026-12-24_{kind}.json",    # noqa: E731
                   "missing_values": ["전 거래일 마감 수급"]}
    def save(snap, test=False):                                                      # 실제처럼 저장해야 검수 요청이 스냅샷을 읽음
        (tmp_path / "s.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        return tmp_path / "s.json"
    monkeypatch.setattr(botmod, "save_snapshot", save)
    monkeypatch.setattr(botmod.regen, "replay", lambda s, day, k, folder: (old(), tmp_path / "x.json"))
    asyncio.run(b.produce(kind, fbot, FakeJobQueue(), manual=True, source=source))
    d = b.store.pending()[0]
    admin = "\n".join(m.text for m in fbot.sent)
    assert d.off_window and not d.test and "테스트 모드" not in admin and "실제 값 없음" not in d.text
    if source != "live":
        assert "발송 가능" in fbot.sent[0].text and "그날 기록에 없는 값 (본문에 쓰지 않음): 전 거래일 마감 수급" in admin
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    if b.store.get(d.id).status != PUBLISHED:
        _btn(b, fbot, f"okl:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED
    channel = "@us_test" if kind == "us_pre" else b.s.channel_kr
    assert [m for m in fbot.sent if m.chat_id == channel and getattr(m, "text", None) == d.text]


# ---------- 사례 15·L: 있어야 할 내용이 조용히 빠짐 ----------
def _cut(text: str, head: str) -> str:
    """제목이 head 인 블록(다음 빈 줄까지)을 지운 글."""
    blocks = re.split(r"\n\s*\n", text)
    kept = [b for b in blocks if not re.search(head, b.strip().splitlines()[0] if b.strip() else "")]
    assert len(kept) < len(blocks), head
    return "\n\n".join(kept)


def _section(kind, key):
    from kyungbun import coverage
    return next(s for s in coverage.TABLE[kind] if s.key == key)


PRE_FIVE = {"movers": ("us_premarket_movers", []), "macro": ("us_macro", []), "since_closing": ("futures_since_closing", []),
            "kr_link": ("kr_link", None), "next_night": ("next_night_events", [])}


@pytest.mark.parametrize("key", PRE_FIVE)
def test_L_case15_us_pre_sections(key):
    """엔비디아 -5.13% [실제: 텔레그램 초안, 12/22], 나머지 값 [임의]."""
    from tests.test_1223_review import _pre_snap
    snap = _pre_snap()
    text = TemplateWriter().write(snap, "flat")
    sec = _section("us_pre", key)
    assert snap["coverage"][key]["state"] == "ok" and validate.check(text, snap) == []
    assert any(f"글에 없음: {sec.label}" in f for f in cls_hits(_cut(text, sec.head), snap, "L"))
    name, empty = PRE_FIVE[key]
    for state, bad in (("fail", True), ("none", False)):                             # 수집 실패 / 해당 없음
        gone = {**snap, name: empty, "coverage": {**snap["coverage"], key: {"state": state, "why": "[임의]"}}}
        got = cls_fails(TemplateWriter().write(gone, "flat"), gone, "L")
        assert any(sec.label in f for f in got) if bad else not got
    unknown = {**snap, name: empty, "coverage": {}, "coverage_rows": {}}                                   # 상태 기록이 없는 예전 스냅샷 → 경고만
    text = TemplateWriter().write(unknown, "flat")
    assert not cls_fails(text, unknown, "L") and any("확인 못 함" in w and sec.label in w for w in validate.warnings(text, unknown))


def _pre_build(**deps):
    from kyungbun import us_collect
    from tests import test_1223_review as t
    from tests.test_us_channel import _k, make_settings, quotes, quotes_at
    base = dict(t.DEPS, premarket=t.premarket, news=lambda: [], quotes_macro=quotes, closing_snapshot=t.CLOSING,
                quotes=quotes_at(_k(2026, 12, 18, 22, 35)), stock_of=t.stock_of, kr_bars_of=t.kr_bars_of, next_night=["12/21(월) 22:30 🇺🇸 미국 PCE"])
    return us_collect.build("us_pre", make_settings(), t.NOW_PRE, {**base, **deps})


def test_L_case15_reason_search_failure_is_not_silent():
    def broken(name):
        raise TimeoutError("응답 없음")
    snap = _pre_build(mover_search=broken)
    got = cls_fails(TemplateWriter().write(snap, "flat"), snap, "L")
    assert len(got) == 1 and "엔비디아 -5.13% 이유 기사 검색 실패" in got[0]
    snap = _pre_build(mover_search=lambda name: [])                                   # 검색은 됐고 기사가 없음 → 숫자만, 관리자 메모
    assert not cls_fails(TemplateWriter().write(snap, "flat"), snap, "L")
    assert any("이유 기사 못 찾음: 엔비디아 -5.13%" in n for n in snap["review_notes"])


@pytest.mark.parametrize("deps,key", [({"premarket": lambda s, d: None}, "movers"), ({"quotes_macro": lambda syms: ([], ["429"])}, "macro"),
                                      ({"closing_snapshot": None}, "since_closing"), ({"stock_of": lambda code: None, "kr_bars_of": lambda s: {}}, "kr_link")])
def test_L_case15_collection_failures(deps, key):
    snap = _pre_build(**deps)
    assert snap["coverage"][key]["state"] == "fail", snap["coverage"]
    label = _section("us_pre", key).label
    assert any(label in f for f in cls_fails(TemplateWriter().write(snap, "flat"), snap, "L"))


def test_L_case15_next_night_calendar_failure(monkeypatch):
    """일정 출처가 모두 실패하면 '내일 밤 일정' 0건이 아니라 실패로 남음."""
    from kyungbun import us_collect
    from tests.test_us_channel import make_settings
    extra = {}

    def items(settings, errors, start, end, st):
        st["failed"] = True
        return [], []
    us_collect._tonight(make_settings(), at("2026-12-22", "22:45"), [], calendar_items=items, retry=lambda d: None, extra=extra)
    assert extra == {"next_night": [], "next_failed": True}


def _full(kind):
    """표의 섹션과 줄이 모두 있는 스냅샷 (값 모두 [임의]). 줄 목록은 수집이 쓰는 상수."""
    from kyungbun import us_collect as uc
    from kyungbun.sources import yahoo

    def row(name, sym, **k):
        rate = {"change_bp": 1.0, "change_pct": None} if sym in yahoo.RATE_SYMBOLS else {"change_pct": 1.0}
        return {"name": name, "symbol": sym, "price": 100.0, "prev_close": 99.01, **rate, **k}
    rows = lambda want, **k: [row(n, s, **k) for s, n in want]                                       # noqa: E731
    kr = [{"name": n, "code": c, "price": 100.0, "change_pct": 1.0} for c, n in (("KOSPI", "코스피"), ("KOSDAQ", "코스닥"))]
    four = [row(n, n) for n in ("기술", "금융", "헬스케어", "에너지")]
    week = [{"date": "2026-12-28", "weekday": "월", "items": ["22:30 🇺🇸 미국 지표"]}]
    flows = {"KOSPI": {"title": "💰 코스피 수급", "lines": ["• 외국인 +100억"]}}
    kr_day = {"kr_indexes": kr, "flow_blocks": flows, "fx": rows([yahoo.FX_SYMBOL])}
    world = [row(n, s, **({"section": "kr_open", "basis": "미국 종가"} if s in ("EWY", "ES=F", "NQ=F") else
                          {"basis": "미국 종가" if s.startswith("^") else "실시간"})) for s, n in yahoo.MORNING_SYMBOLS]
    live = [x for x in yahoo.WEEKLY_SYMBOLS if x[0] in yahoo.ALWAYS_OPEN]
    return bare(kind, **{
        "morning": {"us_session": {"label": "12/23(수)", "date": "12/23(수)"}, "kr_previous_close": kr, "global_markets": world},
        "early": kr_day, "midday": {**kr_day, "since_morning": {"fx": {"text": "원/달러 아침 99.00원 → 지금 100.00원 (+1.00원)"}}},
        "closing": {**kr_day, "morning_vs_close": {"text": "아침 신호 EWY +1.00% → 마감 코스피 +1.00%"}, "us_futures": rows(yahoo.FUTURES)},
        "weekly": {"us_last_session": {"indexes": rows(yahoo.US_INDEX_SYMBOLS)}, "next_week_events": week, "last_week_live": rows(live),
                   "last_week": rows([x for x in yahoo.WEEKLY_SYMBOLS if x not in live])},
        "us_close": {"us_session": {"label": "12/23(수)", "date": "12/23(수)"}, "us_indexes": rows(uc.US_INDEXES), "us_watch": [row("엔비디아", "NVDA")],
                     "us_watch_top": ["엔비디아"], "us_sectors": four, "us_macro": rows(uc.US_MACRO)},
        "us_pre": {"us_futures": rows(yahoo.FUTURES),
                   "futures_since_closing": [{"then_pct": 0.5, "now_pct": 1.0, "text": "나스닥100 선물 16:00 +0.50% → 22:35 +1.00%"}],
                   "us_premarket": [row("엔비디아", "NVDA")], "us_premarket_top": ["엔비디아"], "us_premarket_movers": [row("엔비디아", "NVDA")],
                   "us_macro": rows(uc.PRE_MACRO), "kr_link": {"text": "반도체: 프리마켓 엔비디아 +1.00% / 오늘 국내 삼성전자 +1.00%"},
                   "tonight_events": ["23:00 🇺🇸 미국 지표"], "next_night_events": ["12/25(금) 22:30 🇺🇸 미국 지표"]},
        "us_weekly": {"us_week": {"label": "미국 12/14~12/18 주간"}, "us_week_indexes": rows(uc.US_INDEXES), "us_week_sectors": four,
                      "us_week_macro": rows(uc.WEEK_MACRO), "next_week_events": week},
    }[kind])


@pytest.mark.parametrize("kind", KINDS)
def test_L_table_matches_writer(kind):
    """표의 제목 정규식 = writer 가 실제로 쓰는 제목. 섹션이 다 있으면 L 은 아무 말도 하지 않음."""
    from kyungbun import coverage
    snap = _full(kind)
    text = TemplateWriter().write(snap, "flat")
    for s in coverage.TABLE[kind]:
        assert s.have(snap), s.key
        assert any(re.search(s.head, ln) for ln in text.splitlines()[1:]), (s.key, text)
    assert coverage.problems(snap, text) == []


@pytest.mark.parametrize("kind", KINDS)
def test_L_every_kind(kind):
    from kyungbun import coverage
    snap = _full(kind)
    text = TemplateWriter().write(snap, "flat")
    for s in coverage.TABLE[kind]:
        cut = "\n".join(ln for i, ln in enumerate(text.splitlines()) if i == 0 or not re.search(s.head, ln))
        assert any(f"글에 없음: {s.label}" in f for f in cls_hits(cut, snap, "L")), s.key


def _strip(snap, sym, **new):
    """어느 자료에 있든 그 심볼(코드) 줄을 뺀 스냅샷. new 가 있으면 빼는 대신 그 값으로 바꿈."""
    def walk(x):
        if isinstance(x, list):
            return [walk({**r, **new}) if new and _sym(r) == sym else walk(r) for r in x if new or _sym(r) != sym]
        return {k: walk(v) for k, v in x.items()} if isinstance(x, dict) else x
    _sym = lambda r: (r.get("symbol") or r.get("code")) if isinstance(r, dict) else None                # noqa: E731
    return walk(snap)


def _wanted(kind):
    from kyungbun import coverage
    return [(sym, name) for t in coverage.rows_for(kind) for sym, name in t.want]


@pytest.mark.parametrize("kind", KINDS)
def test_L_missing_row_every_kind(kind):
    """목록의 줄 하나하나: 못 받음 / 가격 없음 / 글에서만 지움 → 그 이름으로 실패."""
    from kyungbun import coverage
    full = _full(kind)
    coverage.record(full)
    text = TemplateWriter().write(full, "flat")
    assert coverage.problems(full, text) == [] and _wanted(kind)
    for sym, name in _wanted(kind):
        for new in ({}, {"price": None}):
            snap = _strip(_full(kind), sym, **new)
            coverage.record(snap)
            got = cls_fails(TemplateWriter().write(snap, "flat"), snap, "L")
            assert any("수집 실패로" in f and name in f for f in got) or (kind in ("early", "midday") and any("원/달러" in f for f in got)), (name, got)
        cut = text.replace(f"{name} 100.00", "")
        assert cut != text and any("글에 없음" in f and (name in f or "원/달러" in f) for f in cls_hits(cut, full, "L")), name


def test_L_row_false_positives():
    """등락률만 빈 줄 / 미국 휴장 / 줄 기록이 없는 예전 스냅샷 → 실패 아님."""
    from kyungbun import coverage
    for kind in KINDS:
        for sym, _ in _wanted(kind):
            snap = _strip(_full(kind), sym, change_pct=None, change_bp=None)
            coverage.record(snap)
            assert not cls_fails(TemplateWriter().write(snap, "flat"), snap, "L"), (kind, sym)
            old = _strip(_full(kind), sym)                                             # coverage_rows 없음
            fails = cls_fails(TemplateWriter().write(old, "flat"), old, "L")
            assert not fails, (kind, sym, fails)
    for sym in ("NQ=F", "ES=F"):
        snap = _strip(_full("us_pre"), sym)
        coverage.record(snap, {"futures": (coverage.NONE, "미국 휴장")})
        assert not cls_fails(TemplateWriter().write(snap, "flat"), snap, "L")


@pytest.mark.parametrize("gone,name", [("DX-Y.NYB", "달러인덱스"), ("^TNX", "미국 10년물 금리")])
def test_L_case15_dollar_index_only_missing(gone, name):
    from tests.test_us_channel import quotes
    snap = _pre_build(quotes_macro=lambda syms: quotes([x for x in syms if x[0] != gone]))
    assert snap["coverage"]["macro"]["state"] == "ok"
    got = cls_fails(TemplateWriter().write(snap, "flat"), snap, "L")
    assert len(got) == 1 and f"빠진 줄: {name}" in got[0]


@pytest.mark.parametrize("kind", KINDS)
def test_L_data_lost_after_collection(kind):
    """수집 때 있던 자료가 뒤에 지워지면(재현이 값을 지움 등) 실패."""
    from kyungbun import coverage
    snap = _full(kind)
    coverage.record(snap)
    sym, name = _wanted(kind)[-1]
    lost = _strip(snap, sym)
    assert any("없어짐" in f for f in cls_fails(TemplateWriter().write(lost, "flat"), lost, "L"))
    for key in ("us_macro", "us_week_macro", "flow_blocks", "global_markets", "last_week"):
        if key in snap:
            lost = {**snap, key: []}
            assert any("없어짐" in f for f in cls_fails(TemplateWriter().write(lost, "flat"), lost, "L")), key


@pytest.mark.parametrize("kind", ["us_pre", "weekly", "us_weekly"])
def test_L_said_calendar_failure_is_not_silent(kind):
    """일정 실패를 본문이 밝히면(12/14 요청) 경고만."""
    key = "tonight" if kind == "us_pre" else "next_week"
    snap = bare(kind, coverage={key: {"state": "fail", "why": "[임의]"}})
    text = "📅 제목\n인사입니다.\n\n📅 일정\n• 일정을 불러오지 못했습니다"
    assert not cls_fails(text, snap, "L") and cls_fails(text.replace("불러오지 못했습니다", "[임의]"), snap, "L")


# ---------- 정상 글 오탐 없음 ----------
@pytest.mark.parametrize("kind", KINDS)
def test_normal_draft_has_no_new_fail(kind):
    """fixture(국내 5종)·가짜 출처(미국 3종)로 만든 정상 초안에 이번에 넣거나 올린 검사(A~L)의 ❌ 가 없음."""
    if kind == "us_pre":
        snap = _pre_build()
    elif kind in ("us_close", "us_weekly"):
        from kyungbun import us_collect
        from tests.test_us_channel import DEPS, _k, make_settings
        from tests.test_us_stage2 import WDEPS
        now, deps = (_k(2026, 12, 18, 6, 30), DEPS) if kind == "us_close" else (_k(2026, 12, 19, 10, 0), WDEPS)
        snap = us_collect.build(kind, make_settings(), now, deps)
    else:
        snap = json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))
    text = TemplateWriter().write(snap, "flat")
    assert validate.check(text, snap) == []


# ---------- 새로 넓힌 검사의 오탐 (문장 모두 [임의]) ----------
OK_LINES = ("거래일 기준 3일 만에 반등했습니다.", "코스피 PER이 과거 평균보다 1.2배 높다", "EWY보다 삼성전자 🔽-1.50%", "금 3,615.80~3,620.10달러",
            "WTI 유가 84.52에서 85.10달러로", "은 3.50온스", "10년물 금리 3.5년 만에 최고", "10년물 금리 4.10→4.21%", "원/달러 1,330.10~1,336.45원",
            "22:30 PCE 발표를 앞두고 나스닥100 선물 보합")
NEW_CHECKS = ("거래일 수에 기간이 없음", "[A]", "[B]", "[C]", "[D]", "[E]", "[J]", "[K]", "[L]", "선물 시각", "달러 단위 빠짐", "'원' 단위 없음", "금리 값에 '%' 없음")


@pytest.mark.parametrize("kind", KINDS)
def test_ok_lines_in_every_kind(kind):
    from kyungbun import coverage
    snap = _full(kind)
    coverage.record(snap)
    text = TemplateWriter().write(snap, "flat")
    before = set(validate.check(text, snap))
    for ok in OK_LINES:
        new = [f for f in validate.check(f"{text}\n\n📰 재료\n• {ok}", snap) if f not in before and any(w in f for w in NEW_CHECKS)]
        assert not new, (ok, new)


@pytest.mark.parametrize("line,bad", [("금 3,615.80~3,620.10달러", False), ("WTI 유가 84.52 (달러)", False), ("금 12.50톤", False), ("원/달러 1,330.10 → 1,336.45원", False),
                                      ("10년물 금리 4.10에서 4.21%로", False), ("WTI 유가 84.52에서 85.10으로", True), ("10년물 금리 4.10에서 4.21로", True),
                                      ("원/달러 1,330.10~1,336.45", True)])
def test_unit_ranges(line, bad):
    assert bool(phrases.check(f"• {line}", ("usd_unit", "usd_unit_plain", "rate_unit", "fx_unit", "fx_unit.wide"))) == bad


@pytest.mark.parametrize("line,bad", [
    ("미국 신규 실업수당 청구건수 181K(예상 190K, 이전 185K), 계속 1,671K(예상 1,660K, 이전 1,650K)", False), ("미국 챌린저 감원 71K · 예상 80K · 이전 250K", False),
    ("미국 민간고용 50K · 예상 60K · 이전 200K", False), ("미국 신규 실업수당 청구건수 181K · 이전 185K(수정 184K) · 예상 190K", False),
    ("미국 신규 실업수당 청구건수 181K(예상 190K, 이전 185K), 계속 1,671K(예상 1,660K, 이전 185K)", True),
    ("미국 신규 실업수당 181K · 이전 185K(수정 1,671K) · 예상 1,671K", True)])
def test_two_indicators_in_one_line(line, bad):
    text = _rel_text("morning", f"• {line}")                                          # 고용처럼 크게 변하는 지표의 3배 차이는 12/24 배포본에서도 ⚠️
    assert any("3배" in f for f in (cls_hits if bad else cls_fails)(text, bare("morning"), "D")) == bad


@pytest.mark.parametrize("line,bad", [("22:30 PCE 발표를 앞두고 나스닥100 선물 보합", False), ("나스닥100 선물 보합 (15:50 시세), 22:30에 미국 PCE 물가 발표", False),
                                      ("나스닥100 선물 16:00 시세, PCE 발표 앞두고 보합", True), ("16:00 나스닥100 선물 보합, PCE 발표 대기", True)])
def test_event_time_is_not_quote_time(line, bad):
    snap = bare("closing", "2026-12-23", us_futures=[_fut(at("2026-12-23", "15:50"))])
    assert bool([w for w in shown(f"🔔 제목\n\n🌙 미리보기\n• {line}", snap) if "선물 시각" in w]) == bad


def test_L_reworded_row_is_not_missing():
    """사람이 줄을 고쳐 써도 이름 뒤에 가격이 있으면 빠진 줄이 아님. 가격까지 지우면 실패."""
    from kyungbun import coverage
    snap = _full("midday")
    coverage.record(snap)
    text = TemplateWriter().write(snap, "flat")
    assert "코스피 100.00" in text
    for ok in ("코스피: 100.00", "코스피 지수는 100.00", "코스피(KOSPI) 100.00"):
        assert not cls_hits(text.replace("코스피 100.00", ok), snap, "L"), ok
    assert cls_hits(text.replace("코스피 100.00", "코스피"), snap, "L")
