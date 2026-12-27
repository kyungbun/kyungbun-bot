"""안정화 4단계: 오류 종류(docs/error_catalog.md)마다 그날 실제 값으로 그 종류 전체를 막는지 (모의 테스트).
값 표시: [실제: 출처] / [임의]. 종류마다 여러 항목·섹션·브리핑에 같은 오류를 넣어 봄."""
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from kyungbun import audit, basis, invariants, postcheck, quickedit, streaks, validate, writer

ROOT = Path(__file__).resolve().parent.parent
CATALOG = (ROOT / "docs" / "error_catalog.md").read_text(encoding="utf-8")
CLOSES = {("^GSPC", date(2026, 12, 23)): 7378.44, ("^GSPC", date(2026, 12, 22)): 7318.07, ("^GSPC", date(2026, 12, 21)): 7349.16,   # [실제: 12/24 야후 일봉]
          ("EWY", date(2026, 12, 23)): 127.34, ("EWY", date(2026, 12, 22)): 124.61}                                              # [실제: 같음]


def close(sym, day):
    return CLOSES.get((sym, day))


def run(text, cls, snap=None, **kw):
    return [f for f in invariants.check(text, {"kind": "morning", "as_of": "2026-12-24 07:45 KST", **(snap or {})}, **kw) if f.cls == cls]


def fixed(text, found):
    cmds = invariants.commands(text, found)
    new, _, errs = quickedit.apply(text, cmds)
    assert new and not errs
    return new


def no_command(text, found):
    """문장 검사는 답장 명령을 만들지 않음 (사용자 지시 2026-12-25)."""
    return invariants.commands(text, found) == ""


def us_row(price=7378.44, base=7349.16, name="S&P500", sym="^GSPC", **kw):
    ts = datetime(2026, 12, 23, 16, 0, tzinfo=basis.ET).timestamp()
    return {"name": name, "symbol": sym, "price": price, "prev_close": base, "change_pct": (price / base - 1) * 100,
            "basis": "미국 종가", "market_time": ts, **kw}


# ---------- A ----------
@pytest.mark.parametrize("key,kind", [("global_markets", "morning"), ("us_indexes", "us_close")])
def test_A_stale_base_fails_with_fix_command(key, kind):
    # [실제: 12/24 아침 발송본 S&P500 7,378.44 +0.40% (12/21 대비), 맞는 값 +0.82%]
    snap = {key: [us_row()], "kind": kind}
    text = "☀️ 제목\n차분한 하루입니다.\n\n🇺🇸 미국 증시\n• S&P500 7,378.44 🔺+0.40%"
    got = run(text, "A", snap, closes=close)
    assert got and got[0].level == "fail" and "🔺+0.82%" in fixed(text, got)
    assert not run(text.replace("+0.40", "+0.82"), "A", snap, closes=close)
    assert invariants.snapshot_findings({**snap, "as_of": "2026-12-24 07:45 KST"}, close)          # 저장된 값 자체도


def test_A_wrong_base_date_and_label():
    r = us_row(base_date="2026-12-21")
    text = "☀️ 제목\n인사입니다.\n\n🇺🇸 미국 증시\n• S&P500 7,378.44 🔺+0.40%"
    assert any("기준 날짜" in f.why for f in run(text, "A", {"global_markets": [r]}, closes=close))
    fx = {"name": "원/달러 환율", "symbol": "KRW=X", "price": 1309.5, "prev_close": 1312.3, "change_pct": -0.2134, "base_date": "2026-12-23"}  # [임의]
    line = "• 원/달러 1,309.50원 🔽-0.21% (12/22(화) 서울 종가 대비)"
    text = f"☀️ 제목\n인사입니다.\n\n💱 환율\n{line}"
    got = run(text, "A", {"fx": [fx]})
    assert len(got) == 1 and "기준 표기" in got[0].why and "12/23(수)" in got[0].why and got[0].level == "fail" and no_command(text, got)
    assert not run(text.replace("12/22(화)", "12/23(수)"), "A", {"fx": [fx]})


# ---------- B ----------
@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_B_morning_value_recomputed_everywhere(kind):
    # [실제: 12/24 10:00·12:30·마감이 아침의 EWY -0.05% 를 그대로 씀, 맞는 값 +2.19%]
    text = "🔔 제목\n인사입니다.\n\n🌅 아침 신호 대비\n• 아침 EWY 🔽-0.05% → 코스피는 상승"
    got = run(text, "B", {"kind": kind, "as_of": "2026-12-24 12:30 KST"}, closes=close)
    assert [f.level for f in got] == ["fail"] and "+2.19%" in got[0].why and no_command(text, got)      # 저장된 값이 틀린 경우의 명령은 test_data_checks
    assert not run(text.replace("🔽-0.05", "🔺+2.19"), "B", {"kind": kind, "as_of": "2026-12-24 12:30 KST"}, closes=close)


# ---------- C ----------
FLOWS = {"KOSPI": {"외국인(억원)": -4240, "기관(억원)": 3000, "개인(억원)": 1000, "기타법인(억원)": 240}}                           # [임의] (합계 0)
PREV = {"KOSPI": {"외국인": {"days": 10, "side": "순매도", "total": -111559, "ended": "flip"}}}                                     # [임의]


def _flow_text(tail):
    return f"🔔 제목\n인사입니다.\n\n💰 코스피 수급\n• 외국인 -4,240억 {tail}"


def test_C_streak_and_total_continue_from_yesterday():
    snap = {"kind": "closing", "as_of": "2026-12-22 16:00 KST", "investor_flows": FLOWS, "flow_records_prev": PREV}
    good = "(11일 연속 순매도 · 누적 -11조 5,799억)"
    assert not run(_flow_text(good), "C", snap)
    for bad in ("(12일 연속 순매도 · 누적 -11조 5,799억)", "(11일 연속 순매도 · 누적 -11조 1,559억)"):     # 11일/12일 [실제: 12/22]
        got = run(_flow_text(bad), "C", snap)
        assert got and got[0].level == "fail" and no_command(_flow_text(bad), got)
    # 장중 글도 같은 규칙
    live = {"kind": "midday", "as_of": "2026-12-22 12:30 KST", "investor_flows_intraday": FLOWS, "flow_records_prev": PREV}
    assert run(_flow_text("(12일 연속 순매도 흐름)"), "C", live) and not run(_flow_text("(11일 연속 순매도 흐름)"), "C", live)


def test_C_market_sum_zero_and_amount():
    bad = {"KOSPI": {**FLOWS["KOSPI"], "개인(억원)": 2000}}
    assert any("합계" in f.why for f in run("🔔 제목\n인사", "C", {"kind": "closing", "investor_flows": bad}))
    got = run(_flow_text("").replace("4,240", "4,420"), "C", {"kind": "closing", "investor_flows": FLOWS})
    assert got and "데이터와 다름" in got[0].why


def test_C_same_function_live_and_close():
    # 외국인 12/7~12/10 [실제: 서버 마감 수급, 요약 기록]
    hist = {date(2026, 12, 10): -4628, date(2026, 12, 9): -9219, date(2026, 12, 8): -10048, date(2026, 12, 7): -5863}
    load = lambda d: {"KOSPI": {"외국인(억원)": hist[d]}} if d in hist else {"KOSPI": {"외국인(억원)": 10}}          # noqa: E731
    r = streaks.closing_record(date(2026, 12, 10), load(date(2026, 12, 10)), load)["KOSPI"]["외국인"]
    assert (r["days"], r["total"]) == (4, -29758)                     # 누적 -2조 9,758억
    assert streaks.expected(r, -100) == (5, -29858)


# ---------- D ----------
def test_D_result_values_and_missing_key():
    text = "☀️ 제목\n인사입니다.\n\n📢 간밤 발표 결과\n• 미국 신규 실업수당 청구: 181K (예상 190K · 이전 1671K)"         # [실제: 12/24 아침 발송본]
    assert any("3배" in f.why for f in run(text, "D"))
    assert not run(text.replace("1671K", "185K"), "D")                # 185K [임의]
    sched = [(datetime(2026, 12, 23, 22, 30, tzinfo=basis.KST), "22:30 🇺🇸 미국 근원 PCE 물가")]                       # [실제: 12/23 일정]
    assert any("핵심 지표" in f.why for f in run(text, "D", scheduled=sched))


# ---------- E ----------
@pytest.mark.parametrize("line,ok", [
    ("• 00:00 🇺🇸 미국 소비자신뢰지수 (예상 101.6, 이전 103.3)", False),        # [실제: 12/23 아침 발송본 '오늘 일정']
    ("• 07:45 🇯🇵 일본 지표", False), ("• 22:30 🇺🇸 미국 신규 실업수당 청구건수", True),
    ("• 12/24(목) 00:00 🇺🇸 미국 소비자신뢰지수", True), ("• 12/22(화) 22:30 🇺🇸 미국 GDP", False)])
def test_E_past_event_in_any_upcoming_section(line, ok):
    snap = {"as_of": "2026-12-23 07:45 KST"}
    for head in ("📅 오늘 일정", "⏳ 다가오는 주요 일정", "📅 이번 주 남은 일정"):
        text = f"☀️ 제목\n인사입니다.\n\n{head}\n{line}\n• 한국은행 자료"
        got = [f for f in run(text, "E", snap) if "지난 일정" in f.why]
        assert (not got) == ok, (head, line)
        if got:
            # '이번 주' 섹션의 줄에 날짜가 없으면 며칠 자인지 몰라 ⚠️ (실제 발송본 12/21 아침의 맞는 일정이 ❌ 였음)
            assert got[0].level == ("warn" if "이번 주" in head and "(" not in line[:9] else "fail") and no_command(text, got)
        # 같은 항목이 저장된 일정에 있으면 데이터 검사가 막고, 그 줄을 지우는 명령을 냄 (일정이 섹션 날짜 없이 저장된 꼴)
        data = [f for f in run(text, "E", {**snap, "today_events": [line[2:]]}) if f.id == "data.past_event"]
        assert bool(data) == (not ok)
        if data:
            assert line not in fixed(text, data)


def test_E_weekday_and_dday():
    snap = {"as_of": "2026-12-23 07:45 KST"}
    text = "☀️ 제목\n인사입니다.\n\n⏳ 다가오는 주요 일정\n• 12/25(목) 🇺🇸 뉴욕증시 휴장 (D-3)"                    # 12/25(금)·D-2 가 맞음 [실제: 달력]
    got = run(text, "E", snap)
    assert len(got) == 2 and all(f.level == "fail" for f in got) and "12/25(금)" in got[0].why and "D-2" in got[1].why and no_command(text, got)
    assert not run(text.replace("12/25(목)", "12/25(금)").replace("D-3", "D-2"), "E", snap)


# ---------- F·G·H·I : 자세한 것은 test_stabilize_phrases.py ----------
def test_FGHI_reach_invariants():
    from kyungbun import ledger
    before = [{"kind": "morning", "time": "07:45", "entries": ledger.entries("☀️ 제목\n이번 주 남은 거래일은 2일입니다.")}]    # [실제: 12/22 하루 3번]
    text = ("🔔 제목\n이번 주 거래일이 이제 이틀 남았습니다. 첫째입니다. 둘째입니다.\n\n📰 재료\n"
            "• 수급을 살펴볼 필요가 있습니다\n• 등록된 주요 일정 없음 대신 아래 휴장 일정 확인\n• 원/달러 1,309.50 🔽-0.21%\n• 기관이 +12,983억 순매수")
    got = invariants.check(text, {"kind": "midday", "as_of": "2026-12-22 12:30 KST"}, ledger_before=before)
    assert {"F", "G", "H", "I"} <= {f.cls for f in got}
    assert any("두 문장" in f.why for f in got)
    assert {"phrase.fx_unit", "phrase.jo"} <= {f.id for f in got} and no_command(text, got)


# ---------- J ----------
def test_J_valuation_expert_direction_and_weak_reason():
    snap = {"kind": "midday", "as_of": "2026-12-22 12:30 KST", "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5100.0, "change_pct": 1.2}]}  # [임의]
    got = run("🍱 제목\n인사입니다.\n\n📰 재료\n• 코스피 PER 3.5배로 저평가 (한국경제)\n\n🎙 전문가 시각\n• 키움증권 한지영: 지수 하락 압력이 큽니다 (이데일리)",   # PER 3.5배 [실제: 12/22]
              "J", snap)
    assert [(f.level, "PER 3.5배" in f.why) for f in got] == [("warn", True), ("warn", False)]        # 문장 해석이라 둘 다 ⚠️ (12/24 배포본과 같음)
    assert not run("🍱 제목\n인사입니다.\n\n📰 재료\n• 코스피 PER 10.2배 (한국경제)", "J", snap)
    # 현대차 +0.48% 를 강세 종목으로 [실제: 12/22 12:30] → 자리표시자 작성기가 +3% 미만을 뺌
    from kyungbun import slots
    s = {"kind": "midday", "news": [{"title": "신차 공개", "source": "한국경제"}],
         "rankings": {"상승": [{"name": "현대차", "change_pct": 0.48}, {"name": "가나전자", "change_pct": 4.1}]}}                       # 가나전자 [임의]
    raw = {"headline": "차분합니다", "remark": "차분합니다", "strong": [{"name": n, "reason": "신차 공개", "news": 0} for n in ("현대차", "가나전자")]}
    assert [r["name"] for r in slots.resolve(raw, s, {})[0]["strong"]] == ["가나전자"]


# ---------- K ----------
def test_K_stale_quote_any_live_row():
    old = datetime(2026, 12, 24, 13, 55, tzinfo=basis.KST).timestamp()                          # [실제: 12/24 16:00 마감에 13:55 시세]
    for key, kind in (("us_futures", "closing"), ("fx", "closing"), ("kr_indexes", "midday"), ("us_futures", "us_pre")):
        snap = {"kind": kind, "as_of": "2026-12-24 16:00 KST", key: [{"name": "가", "symbol": "NQ=F", "price": 1.0, "market_time": old}]}
        text = f"🔔 제목\n인사\n\n🌙 시세\n• 가 {writer._fmt_row(snap[key][0])}"
        assert [f.id for f in run(text, "K", snap)] == ["data.stale"], key
        assert not run("🔔 제목\n인사", "K", snap)                                                # 글에 없는 값은 발송을 막지 않고 audit 의 '저장된 값'에만
        assert any(f.id == "data.stale" for f in invariants.snapshot_findings(snap))
        snap[key][0]["market_time"] = old + 110 * 60
        assert not run(text, "K", snap), key


def test_K_no_auto_cancel_anywhere():
    src = (ROOT / "kyungbun" / "bot.py").read_text(encoding="utf-8")
    body = src[src.index("async def on_deadline"):src.index("    # ---------- 버튼 / 답장")]
    assert "CANCELLED" not in body and "EXPIRED" not in body          # 10:00 초안 #0e837be3 10:30 자동 취소 [실제: 12/24]


# ---------- 명령은 확실할 때만 ----------
def test_no_command_when_unsure():
    text = "☀️ 제목\n인사입니다.\n\n📅 오늘\n• 미국 신규 실업수당 청구: 181K (이전 1671K)\n• 기사에서 상승 마감 확인"
    got = invariants.check(text, {"kind": "morning", "as_of": "2026-12-24 07:45 KST"})
    assert got and not invariants.commands(text, got)


def test_preview_message_shows_failures_first_and_commands():
    from kyungbun.bot import BriefingBot
    from kyungbun.review import Draft
    text = "☀️ 제목\n인사입니다.\n\n💱 환율\n• 원/달러 1,309.50 🔽-0.21%"
    d = Draft(id="x", kind="morning", text=text, mood="flat", created_at="", deadline="")
    d.checks, d.warnings = ["원/달러 단위"], ["오래된 시세"]
    info, fixes = BriefingBot._fix_lines(d, {"kind": "morning", "as_of": "2026-12-24 07:45 KST"})
    assert "❌ 원/달러 단위" in info[1] and fixes == "" and "복사" not in "".join(info)                  # 문장 검사: 명령 없음
    # 저장된 값이 틀린 줄(데이터 검사)만 명령: 이틀 전 종가 대비 등락률이 남은 S&P500 [실제: 12/24 아침]
    d.text = "☀️ 제목\n인사입니다.\n\n🇺🇸 미국 증시\n• S&P500 7,378.44 🔺+0.40%"
    row = us_row(base=7318.07, change_pct=0.40, base_date="2026-12-22")
    info, fixes = BriefingBot._fix_lines(d, {"kind": "morning", "as_of": "2026-12-24 07:45 KST", "global_markets": [row]})
    assert "복사" in info[-1] and quickedit.is_command(fixes) and "7,378.44 🔺+0.82%" in quickedit.apply(d.text, fixes)[0]


def test_validate_uses_invariants_for_every_kind():
    text = "☀️ 제목\n인사입니다.\n\n📅 오늘 일정\n• 12/25(목) 휴장"
    for kind in ("morning", "early", "midday", "closing", "weekly", "us_close", "us_pre", "us_weekly"):
        assert any("요일이 틀림" in c for c in validate.check(text, {"kind": kind, "as_of": "2026-12-23 07:45 KST"})), kind


# ---------- audit ----------
def _server(tmp_path, pct="+0.40"):
    (tmp_path / "snapshots").mkdir(parents=True)
    fx = json.loads((ROOT / "tests" / "fixtures" / "snapshot_morning.json").read_text(encoding="utf-8"))
    for day, price, base, ts in (("2026-12-23", 7318.07, 7349.16, 22), ("2026-12-24", 7378.44, 7349.16, 23)):      # [실제: 12/24 야후 일봉]
        r = us_row(price, base, market_time=datetime(2026, 12, ts, 16, tzinfo=basis.ET).timestamp())
        if day == "2026-12-23":
            r["base_date"] = "2026-12-21"             # 7,349.16 은 12/21 종가 [실제: 같음] (날짜 없는 줄은 '기준 날짜 모름')
        s = {**fx, "as_of": f"{day} 07:45 KST", "global_markets": [r], "kr_previous_close": []}
        (tmp_path / "snapshots" / f"{day}_0745_morning.json").write_text(json.dumps(s), encoding="utf-8")
    d = {"id": "a", "kind": "morning", "status": "published", "created_at": "2026-12-24T07:45:00+09:00", "checks": [],
         "text": f"☀️ 제목\n인사입니다.\n\n🇺🇸 미국 증시\n• S&P500 7,378.44 🔺{pct}%",
         "snapshot_path": str(tmp_path / "snapshots" / "2026-12-24_0745_morning.json")}
    (tmp_path / "drafts.json").write_text(json.dumps({"a": d}), encoding="utf-8")
    return tmp_path


def test_audit_counts_before_and_after(tmp_path):
    from kyungbun.config import load_settings
    data = _server(tmp_path)
    before = {p: p.read_bytes() for p in data.rglob("*") if p.is_file()}
    res = audit.run(load_settings(), data_dir=data)
    assert audit.totals(res, "drafts")["A"] == 1 and audit.totals(res, "snapshots")["A"] == 1 and not res["errors"]
    text = audit.report(res)
    assert "A 기준일·기준가: 1 / 1 →" in text and "7,378.44" in text
    assert {p: p.read_bytes() for p in data.rglob("*") if p.is_file()} == before                      # 읽기만


def test_audit_first_line_counts_blocked_published(tmp_path):
    """요약 첫 줄 = 발송본 수·❌ 뜬 글·오탐 의심. 다시 계산해 틀렸다고 확인된 ❌ 는 의심이 아님. 발송본이 없으면 확인 못 함."""
    from kyungbun.config import load_settings
    first = lambda d: audit.report(audit.run(load_settings(), data_dir=d)).splitlines()                 # noqa: E731

    def server(sub, pct):                                      # 제목을 실제 글과 같게 (다른 제목이면 L '글에 없음'도 의심으로 셈)
        data = _server(tmp_path / sub, pct)
        f = data / "drafts.json"
        f.write_text(f.read_text(encoding="utf-8").replace(json.dumps("🇺🇸 미국 증시")[1:-1], json.dumps("🇺🇸 간밤 미국장")[1:-1]), encoding="utf-8")
        return data
    wrong = first(server("a", "+0.40"))                                                             # +0.40% (맞는 값 +0.82%)
    assert wrong[0].startswith("[발송본 오탐] 발송본 1개 중 ❌ 뜬 글 1개, 오탐 의심 0건") and any(x.startswith("[audit]") for x in wrong[1:6])
    assert wrong[1].startswith("[문장 검사]")                                                     # 바로 아래에 ⚠️ 문장 검사 요약
    data = server("b", "+0.82")
    assert first(data)[0].startswith("[발송본 오탐] 발송본 1개 중 ❌ 뜬 글 0개, 오탐 의심 0건")
    d = json.loads((data / "drafts.json").read_text(encoding="utf-8"))
    d["a"]["text"] += "\n• 수급을 살펴볼 필요가 있습니다"                                                 # 다시 계산으로 확인되지 않는 ❌ [임의]
    (data / "drafts.json").write_text(json.dumps(d), encoding="utf-8")
    got = first(data)
    assert "❌ 뜬 글 1개, 오탐 의심 1건" in got[0] and "살펴볼 필요가" in got[1] and "2026-12-24 morning" in got[1]
    d["a"]["status"] = "pending"
    (data / "drafts.json").write_text(json.dumps(d), encoding="utf-8")
    assert first(data)[0] == "[발송본 오탐] 발송본 0개 → 확인 못 함"


# ---------- ⚠️ → ❌ 승격 집계 (발송본·건수 모두 [임의]) ----------
WARN_LINE = "• 남은 거래일은 이틀입니다"                   # text.day_scope ⚠️
DAYS7 = ("2026-12-28", "2026-12-29", "2026-12-30", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07")      # 12/28 부터 7거래일 (12/31·1/1 휴장, 주말) [실제: 달력]


def _published(tmp_path, *sent):
    """sent = (날짜, 종류, 나간 글에 더할 줄, 초안에만 있던 줄). 스냅샷 없이 글만 있는 발송본."""
    from kyungbun.config import load_settings
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "snapshots").mkdir(exist_ok=True)
    out = {}
    for n, (day, kind, line, draft) in enumerate(sent):
        text = "🔔 제목\n인사입니다.\n\n📰 재료\n• 반도체 강세" + (f"\n{line}" if line else "")
        out[str(n)] = {"id": str(n), "kind": kind, "status": "published", "created_at": f"{day}T10:00:00+09:00", "checks": [], "text": text,
                       "original": text + (f"\n{draft}" if draft else ""), "snapshot_path": ""}
    (tmp_path / "drafts.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return audit.run(load_settings(), data_dir=tmp_path)


def _scope(res):
    return audit.watch_counts(res)["text.day_scope"]


def test_watch_seven_day_boundary(tmp_path):
    """거래일 수는 발송본이 있는 국내 거래일만: 6일이면 관찰 중, 7일이면 판단. 걸렸고 의심 0건이어야 '올려도 됨'."""
    fixed_once = [(d, "early", "", WARN_LINE if d == DAYS7[0] else "") for d in DAYS7]                # 첫날 초안에서 걸리고 사람이 고침
    six = audit.report(_published(tmp_path / "a", *fixed_once[:6]))
    assert "(거래일 6/7)" in six and "❌로 올려도 됨" not in six and "관찰 중 (7거래일 전)" in six
    res = _published(tmp_path / "b", *fixed_once)
    assert _scope(res) == {"warn": 1, "suspect": 0, "days": 7}
    lines = audit.report(res).splitlines()
    assert lines[0].startswith("[발송본 오탐]") and lines[1].startswith("[문장 검사]")
    ready = next(x for x in lines if x.startswith("❌로 올려도 됨"))
    assert "text.day_scope" in ready and "승격은 관리자 승인 때만" in "".join(lines)
    quiet = next(x for x in lines if "한 번도 안 걸림 → 판단 못 함" in x)
    assert "text.valuation" in quiet and "text.valuation" not in ready                                   # 안 걸린 검사는 승격 목록이 아님


def test_watch_suspect_is_not_ready(tmp_path):
    """나간 글에 그대로 남은 경고는 의심 → 승격 목록에 없음. 초안과 나간 글의 같은 문장은 한 번만 셈."""
    res = _published(tmp_path, *[(d, "early", WARN_LINE if d == DAYS7[2] else "", "") for d in DAYS7])
    assert _scope(res) == {"warn": 1, "suspect": 1, "days": 7} and "❌로 올려도 됨" not in audit.report(res)


def test_watch_calendar(tmp_path):
    """발송본 없는 날은 건너뛰고(다음 날로), 휴장일·주말 발송본은 날짜로 세지 않되 경고는 셈, 관찰 시작 전 발송본은 아예 안 셈."""
    from kyungbun.checks import SINCE
    before = [("2026-12-24", "early", WARN_LINE, ""), ("2026-12-25", "us_close", WARN_LINE, ""), ("2026-12-27", "weekly", WARN_LINE, "")]
    assert SINCE == "2026-12-28" and _scope(_published(tmp_path / "a", *before)) == {"warn": 0, "suspect": 0, "days": 0}
    some = [("2026-12-28", "early", "", ""), ("2026-12-30", "early", "", ""), ("2026-12-31", "us_close", "", WARN_LINE), ("2027-01-02", "us_weekly", WARN_LINE, "")]
    assert _scope(_published(tmp_path / "b", *before, *some)) == {"warn": 2, "suspect": 1, "days": 2}
    # 적용되지 않는 종류의 발송본만 있던 날은 그 검사의 날짜가 아님 (전문가 방향은 10:00·12:30 만)
    got = audit.watch_counts(_published(tmp_path / "c", ("2026-12-28", "morning", "", ""), ("2026-12-29", "early", "", "")))
    assert got["text.expert_direction"]["days"] == 1 and got["text.day_scope"]["days"] == 2


def test_watch_holiday_christmas_is_not_a_trading_day(tmp_path, monkeypatch):
    """관찰 시작일이 더 일렀다면: 12/25(금) 성탄절 휴장 [실제: 달력] 발송본은 거래일로 세지 않음."""
    from dataclasses import replace
    from kyungbun import checks
    monkeypatch.setitem(checks.CHECKS, "text.day_scope", replace(checks.CHECKS["text.day_scope"], since="2026-12-23"))
    res = _published(tmp_path, ("2026-12-23", "early", "", ""), ("2026-12-24", "early", "", ""), ("2026-12-25", "us_close", "", WARN_LINE))
    assert _scope(res) == {"warn": 1, "suspect": 0, "days": 2}


def test_watch_keeps_last_seven_days(tmp_path):
    """8번째 날이 오면 첫날의 의심은 창에서 빠짐."""
    eight = [*DAYS7, "2027-01-08"]
    res = _published(tmp_path, *[(d, "early", WARN_LINE if d == eight[0] else "", WARN_LINE if d == eight[3] else "") for d in eight])
    assert _scope(res) == {"warn": 1, "suspect": 0, "days": 7}


def test_watch_never_changes_levels(tmp_path):
    from kyungbun import checks
    before = dict(checks.CHECKS)
    res = _published(tmp_path, *[(d, "early", "", WARN_LINE) for d in DAYS7])
    assert "❌로 올려도 됨" in audit.report(res)
    assert checks.CHECKS == before and checks.CHECKS["text.day_scope"].level == "warn"
    assert "[문장 검사] 발송본 0개 → 확인 못 함" in audit.report(_published(tmp_path / "none"))


def test_audit_budget_reports_what_was_not_checked(tmp_path):
    from kyungbun.config import load_settings
    ticks = iter(range(0, 10_000, 100))
    res = audit.run(load_settings(), data_dir=_server(tmp_path), budget=50, clock=lambda: next(ticks))
    assert any("못 함" in s for s in res["skipped"]) and "확인 못 함" in audit.report(res)


def test_audit_worse_only_same_items():
    old = {"items": {"2026-12-22 closing": {"C": 1}, "2026-12-23 morning": {}}, "errors": 0}
    new = {"items": {"2026-12-22 closing": {"C": 1}, "2026-12-23 morning": {"E": 1}, "2026-12-24 morning": {"A": 5}}, "errors": 0,
           "cases": {"E": ["2026-12-23 morning: ❌ 지난 일정"]}}
    assert len(audit.worse(old, new)) == 1 and "E 일정" in audit.worse(old, new)[0]
    assert audit.worse(None, new) == [] and audit.worse(new, old) == []


def _rec(by, ids=None, errors=0, items=None):
    ids = ids or ["data.pct", "phrase.jo", "text.day_scope"]
    return {"items": items if items is not None else {k: {} for k in by}, "by_check": by, "ids": ids, "errors": errors, "cases": {}}


def test_audit_worse_compares_same_check_only():
    """건수 [임의]. 같은 검사의 증가·검사 오류 증가는 멈춤 / 새 검사·없어진 검사는 멈추지 않고 알림."""
    item = "2026-12-24 morning"
    old = _rec({item: {"phrase.jo": 1}})
    assert "phrase.jo" in audit.worse(old, _rec({item: {"phrase.jo": 2}}))[0]
    assert audit.worse(old, _rec({item: {"phrase.jo": 1}}, errors=1)) == ["검사 자체 오류: 0건 → 1건"]
    new = _rec({item: {"phrase.jo": 1, "text.day_scope.wide": 4}}, ids=["phrase.jo", "data.pct", "text.day_scope.wide"])
    assert audit.worse(old, new) == []
    assert audit.changed(old, new) == ["새 검사 4건(비교 안 함): text.day_scope.wide 4", "없어진 검사: text.day_scope"]
    assert audit.worse(old, _rec({"2026-12-25 us_close": {"phrase.jo": 9}})) == []                        # 앞 기록에 없는 항목


def test_audit_worse_with_old_format_record():
    """12/24 배포본이 남긴 기록(종류별 합)과: 그때 있던 검사만 담은 items 로 비교."""
    item = "2026-12-24 morning"
    old = {"items": {item: {"A": 1}}, "errors": 0}
    assert audit.worse(old, _rec({item: {"data.pct": 1, "data.undated": 3}}, items={item: {"A": 1}})) == []
    assert audit.worse(old, _rec({item: {"data.pct": 2}}, items={item: {"A": 2}}))
    assert "data.undated 3" in audit.changed(old, _rec({item: {"data.undated": 3}}, items={item: {}}))[0]


def test_audit_level_change_alone_is_not_worse(tmp_path, monkeypatch):
    """❌→⚠️ 로 등급만 바꾸면 건수가 같아 배포가 멈추지 않음."""
    from dataclasses import replace
    from kyungbun import checks
    from kyungbun.config import load_settings
    data = _server(tmp_path)
    a = audit.compact(audit.run(load_settings(), data_dir=data))
    for i in ("data.pct", "data.base_date", "text.base"):
        monkeypatch.setitem(checks.CHECKS, i, replace(checks.CHECKS[i], level="warn"))
    b = audit.compact(audit.run(load_settings(), data_dir=data))
    assert audit.worse(a, b) == [] and a["by_check"] == b["by_check"] and set(a["items"]) == {"2026-12-23 morning", "2026-12-24 morning"}


def test_audit_items_hold_only_checks_of_deployed_code(tmp_path, monkeypatch):
    """items(옛 게이트가 봄)에는 12/24 배포본에 있던 검사만: 새 검사는 by_check 와 요약 '새 검사 n건'에만."""
    from kyungbun.checks import CHECKS
    from kyungbun.config import load_settings
    data = _server(tmp_path)
    for p in (data / "snapshots").glob("*.json"):                       # 기준 날짜 없는 미국 줄 → 새 검사 data.undated
        s = json.loads(p.read_text(encoding="utf-8"))
        s["global_markets"].append({"symbol": "NVDA", "name": "엔비디아", "price": 180.0, "change_pct": 1.0, "basis": "미국 종가"})        # [임의]
        p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    res = audit.run(load_settings(), data_dir=data)
    got = audit.compact(res)
    new = {i for b in got["by_check"].values() for i in b if CHECKS[i].origin != "main"}
    assert any(i.startswith("data.undated") for i in new) and "새 검사 " in audit.report(res)
    for item, box in got["items"].items():
        assert sum(box.values()) <= sum(got["by_check"][item].values()) - sum(n for i, n in got["by_check"][item].items() if i.startswith("data.undated"))


def test_audit_whitelisted_and_planned():
    assert postcheck.parse("audit --since 2026-12-07")[0] and postcheck.parse("audit --json /tmp/x")[0] is None
    items = [i for i in postcheck.load_plan() if str(i["cmd"]).startswith("audit")]
    assert items and items[0].get("every_deploy") and "audit" in postcheck.WHITELIST


# ---------- 문서와 맞는지 ----------
def test_catalog_counts_and_tests_exist():
    table = dict(re.findall(r"^\| ([A-Z]) [^|]*\| (\d+) \|", CATALOG, re.M))
    parts = {m[1]: m[2] for m in re.finditer(r"^## ([A-Z])\. (.*?)(?=^## |\Z)", CATALOG, re.M | re.S)}
    assert set(table) == set(parts) == set(audit.CLASSES)
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests").glob("test_stabilize_*.py"))
    for k, body in parts.items():
        rows = re.findall(r"^- (\d{2}/\d{2}) · ([0-9a-f]{7}) · \S", body, re.M)
        assert len(rows) == int(table[k]), k
        assert "근본 원인:" in body and "왜 다시 났나:" in body and "이번 수정:" in body, k
        assert re.search(rf"def test_[A-Z]*{k}[A-Z]*_", src), k


# ---------- 배포 게이트가 실제 audit 결과로 C·D·E 악화를 잡는가 ----------
def _gate_data(folder, *snaps):
    from kyungbun.config import load_settings
    (folder / "snapshots").mkdir(parents=True)
    for s in snaps:
        (folder / "snapshots" / f"{s['as_of'][:10]}_{s['as_of'][11:16].replace(':', '')}_{s['kind']}.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    (folder / "drafts.json").write_text("{}", encoding="utf-8")
    res = audit.run(load_settings(), data_dir=folder)
    assert not res["errors"], res["errors"]
    return audit.compact(res)


@pytest.mark.parametrize("cls,flip", [("C", True), ("C", False), ("D", None), ("E", None)])
def test_gate_sees_worse_in_real_audit_run(tmp_path, cls, flip):
    """C 11일/12일 [실제: 텔레그램 초안, 12/22], D 181K·1671K [실제: 같음, 12/24], E 지난 일정(시각 [임의]).
    12/24 배포본이 남긴 옛 형식 기록(종류별 합)과 비교해도, 새 형식끼리 비교해도 늘어난 것을 봄. 정상 데이터의 items 는 0건."""
    from tests import test_data_checks as td
    from tests.test_stabilize_cases import _hist, bare
    if cls == "C":
        good = td._runs("closing", _hist(flip_before=flip))             # False = 연속이 기록 시작일(12/7)부터 이어짐
        bad = td._off_by_one(good)
    elif cls == "D":
        good, bad = (bare("us_close", releases=[td._claims(p)]) for p in ("189K", "1671K"))                            # 189K [임의]
    else:
        good, bad = (bare("us_pre", "2026-12-23", tonight_events=[f"{t} 🇺🇸 미국 소비자신뢰지수"]) for t in ("23:59", "00:30"))
        bad["tonight_events"] = ["22:00 🇺🇸 미국 소비자신뢰지수"]
    a, b = _gate_data(tmp_path / "a", good), _gate_data(tmp_path / "b", bad)
    item = next(iter(a["items"]))
    assert cls not in a["items"][item] and b["items"][item][cls] >= 1, (a["items"], b["items"])
    old = {"items": a["items"], "errors": 0}
    assert any(x.startswith(cls) for x in audit.worse(old, b)) and any(x.startswith(cls) for x in audit.worse(a, b))
    assert audit.worse(old, a) == [] and audit.worse(b, b) == []


@pytest.mark.parametrize("flip", [True, False])
@pytest.mark.parametrize("extra", ["morning", "us_close"])
def test_gate_sees_closing_runs_with_other_snapshots(tmp_path, extra, flip):
    """수급이 없는 아침·미국 마감 스냅샷이 같은 날 있어도 마감 11일/12일 [실제: 텔레그램 초안, 12/22 장중]을 셈 (금액 [임의]).
    12/24 배포본은 이 자료에서 0건 → items 에는 안 넣고 요약에 따로 적음."""
    from kyungbun.config import load_settings
    from tests import test_data_checks as td
    from tests.test_stabilize_cases import _hist, bare
    good = td._runs("closing", _hist(flip_before=flip))
    a, b = (_gate_data(tmp_path / n, s, bare(extra, "2026-12-22")) for n, s in (("a", good), ("b", td._off_by_one(good))))
    item = "2026-12-22 closing"
    assert "data.run_days" not in a["by_check"][item] and b["by_check"][item]["data.run_days"] == 4
    assert any("data.run_days" in x for x in audit.worse(a, b)) and "C" not in b["items"][item]
    assert audit.worse({"items": a["items"], "errors": 0}, b) == []
    assert "새로 보이게 된 C 4건" in audit.report(audit.run(load_settings(), data_dir=tmp_path / "b"))


def test_one_broken_item_does_not_stop_audit(tmp_path, monkeypatch):
    """저장된 값·발송본 검사에서 한 건이 예외를 내도 나머지는 세고 '검사 오류'로 남음 (자료 [임의])."""
    from kyungbun.config import load_settings
    from tests.test_stabilize_cases import bare
    _gate_data(tmp_path / "a", bare("morning", "2026-12-23"), bare("us_close", "2026-12-24"))
    draft = {"id": "1", "kind": "morning", "status": "published", "created_at": "2026-12-23T07:45:00+09:00", "text": "제목", "original": "제목",
             "snapshot_path": "2026-12-23_0745_morning.json"}
    (tmp_path / "a" / "drafts.json").write_text(json.dumps({"1": draft}, ensure_ascii=False), encoding="utf-8")
    real = invariants.snapshot_findings

    def broken(snap, *a, **k):
        if snap["kind"] == "morning":
            raise KeyError("side")
        return real(snap, *a, **k)
    monkeypatch.setattr(invariants, "snapshot_findings", broken)
    monkeypatch.setattr(audit, "_sent_findings", lambda *a: 1 / 0)
    res = audit.run(load_settings(), data_dir=tmp_path / "a")
    assert [x.split(": ")[0] for x in res["errors"]] == ["2026-12-23 morning 저장된 값", "2026-12-23 morning 발송본", "2026-12-23 morning 재현"]
    assert "2026-12-24 us_close" in res["snapshots"] and "2026-12-24 us_close" in res["by_check"] and "■ 검사 오류 3건" in audit.report(res)


PCE_LINE = "22:30 🇺🇸 미국 근원 PCE 물가 (예상 0.2%, 이전 0.3%)"                 # 일정 줄 꼴, 값 [임의]


@pytest.mark.parametrize("prior,now,want", [
    (("us_close", "2026-12-23", {"tonight_events": [PCE_LINE]}), ("us_pre", "2026-12-23"), 0),                       # 12/24 배포본은 프리뷰를 보지 않았음
    (("us_close", "2026-12-23", {"this_week_events": [{"date": "2026-12-23", "weekday": "수", "items": [PCE_LINE]}]}), ("us_close", "2026-12-24"), 0),
    (("closing", "2026-12-23", {"tonight_us": ["12/23(수) " + PCE_LINE]}), ("morning", "2026-12-24"), 0),
    (("closing", "2026-12-23", {"tonight_events": [PCE_LINE + " · 미국 GDP (예상 3.2%, 이전 3.8%)"]}), ("morning", "2026-12-24"), 1),       # 한 줄 두 지표도 한 건
    (("closing", "2026-12-23", {"tonight_events": [PCE_LINE]}), ("morning", "2026-12-24"), 1),
], ids=["us_pre", "us_close_week", "morning_tonight_us", "morning_two", "morning_same"])
def test_gate_counts_missing_release_like_before(tmp_path, prior, now, want):
    """넓어진 누락 검사가 배포 비교 건수(items)를 늘리지 않음. want = 12/24 배포본(203e630)을 같은 자료에 돌린 건수 (모의 자료).
    검사 자체는 그대로 걸림(by_check)."""
    from tests.test_stabilize_cases import bare
    kind, day, extra = prior
    got = _gate_data(tmp_path / "a", bare(kind, day, **extra), bare(*now, releases=[]))
    item = f"{now[1]} {now[0]}"
    assert got["items"][item].get("D", 0) == want and got["by_check"][item]["data.release_missing"] >= 1, got
    assert audit.worse({"items": {item: {"D": want} if want else {}}, "errors": 0}, got) == []


@pytest.mark.parametrize("where", ["us_macro", "us_stock_quotes", "us_indexes"])
def test_gate_counts_base_date_like_before(tmp_path, where):
    """기준 날짜가 틀린 줄: 12/24 배포본은 '미국 종가' 줄만 봤음 → 실시간 유가와 기사 속 종목은 items 에 안 셈. 가격·날짜 [임의]."""
    from tests.test_stabilize_cases import bare
    ts = datetime(2026, 12, 24, 6, 40, tzinfo=basis.KST).timestamp()
    row = {"symbol": "CL=F" if where == "us_macro" else "NVDA", "name": "WTI 유가" if where == "us_macro" else "엔비디아", "price": 102.0, "prev_close": 100.0,
           "change_pct": 2.0, "base_date": "2026-12-15", "market_time": ts, "basis": "실시간" if where == "us_macro" else "미국 종가"}
    got = _gate_data(tmp_path / "a", bare("us_close", "2026-12-24", **{where: {"엔비디아": row} if where == "us_stock_quotes" else [row]}))
    item = "2026-12-24 us_close"
    assert got["by_check"][item]["data.base_date"] == 1 and got["items"][item].get("A", 0) == (where == "us_indexes"), got


def test_replay_of_closing_without_streak_side(tmp_path):
    """12/8~12/9 마감 스냅샷의 기타법인 기록에는 방향이 없음 [실제: 서버 DM 12/27, 12/9 마감 재현 KeyError 'side'. 그때 코드의 저장 꼴].
    오늘 금액 부호로 정하고, 금액도 없으면 일수를 쓰지 않음. 금액 [임의]."""
    from kyungbun.config import load_settings
    from tests.test_stabilize_cases import bare
    from kyungbun import regen, writer
    flow = {"외국인(억원)": -3000, "기관(억원)": 1000, "개인(억원)": 500, "기타법인(억원)": 1500}
    rec = {"days": 3, "amounts": [["2026-12-09", 1500], ["2026-12-08", 1200], ["2026-12-07", 1300]], "total": 4000, "text": "코스피 기타법인 3거래일 연속"}
    snap = bare("closing", "2026-12-09", intraday_path={}, investor_flows={"KOSPI": flow}, other_streak={"KOSPI": rec, "KOSDAQ": rec})
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "2026-12-09_1600_closing.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    got = regen.replay(load_settings(), date(2026, 12, 9), "closing", tmp_path / "snapshots")[0]
    assert got["other_streak"]["KOSPI"]["side"] == "순매수" and "KOSDAQ" not in got["other_streak"]
    assert "기타법인 +1,500억 (3일 연속 순매수 · 누적 +4,000억)" in writer.TemplateWriter().write(got, "flat")


# ---------- 지난 일정: 날짜가 윗줄에 있을 때 ----------
WEEK = "📅 이번 주 주요 일정"
@pytest.mark.parametrize("head,lines,bad", [
    (WEEK, ["• 12/25(금)", "- 03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)"], False),       # 문장 [실제: 12/21 아침 발송본, 서버 DM 12/27], 날짜 줄의 꼴 [임의]
    (WEEK, ["• 12/23(수)", "- 00:00 🇺🇸 미국 소비자신뢰지수 (예상 101.6, 이전 103.3)"], False),        # 같음
    (WEEK, ["- 03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)"], False),                        # 날짜를 끝내 모름 → 확정 안 함
    (WEEK, ["• 12/20(일)", "- 22:30 🇺🇸 미국 지표"], True),                                         # 날짜 줄이 이미 지난 날 [임의]
    (WEEK, ["• 12/25(금)", "- 03:00 🇺🇸 조기 폐장", "• 12/21(월) 00:00 🇺🇸 미국 지표"], True),         # 자기 날짜가 있으면 그 날짜 [임의]
    ("📅 오늘 일정", ["• 00:00 🇺🇸 미국 소비자신뢰지수"], True),                                      # 사례 5 [실제: 텔레그램 초안, 12/23]
    ("📅 오늘 일정", ["• 12/25(금) 🇰🇷 휴장", "• 00:00 🇺🇸 미국 소비자신뢰지수"], True),                # 날짜만 있는 줄이 아니면 이어받지 않음 [임의]
])
def test_E_date_on_line_above(head, lines, bad):
    text = "☀️ 제목\n인사\n\n" + "\n".join([head, *lines])
    got = [f for f in invariants.check(text, {"kind": "morning", "as_of": "2026-12-21 07:45 KST"}) if f.id.startswith("text.past")]
    assert any(f.level == "fail" for f in got) == bad
    if not bad and len(lines) == 2:                                                              # 날짜 줄이 있으면 아무 말도 안 함
        assert not got
