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
    assert len(got) == 1 and "기준 표기" in got[0].why and "(12/23(수) 서울 종가 대비)" in fixed(text, got)


# ---------- B ----------
@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_B_morning_value_recomputed_everywhere(kind):
    # [실제: 12/24 10:00·12:30·마감이 아침의 EWY -0.05% 를 그대로 씀, 맞는 값 +2.19%]
    text = "🔔 제목\n인사입니다.\n\n🌅 아침 신호 대비\n• 아침 EWY 🔽-0.05% → 코스피는 상승"
    got = run(text, "B", {"kind": kind, "as_of": "2026-12-24 12:30 KST"}, closes=close)
    assert len(got) == 1 and "EWY 🔺+2.19%" in fixed(text, got)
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
        assert got and got[0].level == "fail" and good in fixed(_flow_text(bad), got)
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
            assert line not in fixed(text, got)


def test_E_weekday_and_dday():
    snap = {"as_of": "2026-12-23 07:45 KST"}
    text = "☀️ 제목\n인사입니다.\n\n⏳ 다가오는 주요 일정\n• 12/25(목) 🇺🇸 뉴욕증시 휴장 (D-3)"                    # 12/25(금)·D-2 가 맞음 [실제: 달력]
    got = run(text, "E", snap)
    assert len(got) == 2 and "12/25(금) 🇺🇸 뉴욕증시 휴장 (D-2)" in fixed(text, got)


# ---------- F·G·H·I : 자세한 것은 test_stabilize_phrases.py ----------
def test_FGHI_reach_invariants():
    from kyungbun import ledger
    before = [{"kind": "morning", "time": "07:45", "entries": ledger.entries("☀️ 제목\n이번 주 남은 거래일은 2일입니다.")}]    # [실제: 12/22 하루 3번]
    text = ("🔔 제목\n이번 주 거래일이 이제 이틀 남았습니다. 첫째입니다. 둘째입니다.\n\n📰 재료\n"
            "• 수급을 살펴볼 필요가 있습니다\n• 등록된 주요 일정 없음 대신 아래 휴장 일정 확인\n• 원/달러 1,309.50 🔽-0.21%\n• 기관이 +12,983억 순매수")
    got = invariants.check(text, {"kind": "midday", "as_of": "2026-12-22 12:30 KST"}, ledger_before=before)
    assert {"F", "G", "H", "I"} <= {f.cls for f in got}
    assert any("두 문장" in f.why for f in got)
    new = fixed(text, got)
    assert "1,309.50원" in new and "+1조 2,983억" in new


# ---------- J ----------
def test_J_valuation_expert_direction_and_weak_reason():
    snap = {"kind": "midday", "as_of": "2026-12-22 12:30 KST", "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5100.0, "change_pct": 1.2}]}  # [임의]
    got = run("🍱 제목\n인사입니다.\n\n📰 재료\n• 코스피 PER 3.5배로 저평가 (한국경제)\n\n🎙 전문가 시각\n• 키움증권 한지영: 지수 하락 압력이 큽니다 (이데일리)",   # PER 3.5배 [실제: 12/22]
              "J", snap)
    assert [(f.level, "PER 3.5배" in f.why) for f in got] == [("fail", True), ("warn", False)]        # 지수 배수는 실패, 방향이 반대인 전문가 줄은 경고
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
        assert run("🔔 제목\n인사", "K", snap), key
        snap[key][0]["market_time"] = old + 110 * 60
        assert not run("🔔 제목\n인사", "K", snap), key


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
    assert "❌ 원/달러 단위" in info[1] and "복사" in info[-1]
    assert quickedit.is_command(fixes) and "1,309.50원" in quickedit.apply(text, fixes)[0]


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
    assert wrong[0].startswith("[발송본 오탐] 발송본 1개 중 ❌ 뜬 글 1개, 오탐 의심 0건") and wrong[1].startswith("[audit]")
    data = server("b", "+0.82")
    assert first(data)[0].startswith("[발송본 오탐] 발송본 1개 중 ❌ 뜬 글 0개, 오탐 의심 0건")
    d = json.loads((data / "drafts.json").read_text(encoding="utf-8"))
    d["a"]["text"] += "\n• 남은 거래일은 이틀입니다"                                                      # 다시 계산으로 확인되지 않는 ❌ [임의]
    (data / "drafts.json").write_text(json.dumps(d), encoding="utf-8")
    got = first(data)
    assert "❌ 뜬 글 1개, 오탐 의심 1건" in got[0] and "남은 거래일은 이틀" in got[1] and "2026-12-24 morning" in got[1]
    d["a"]["status"] = "pending"
    (data / "drafts.json").write_text(json.dumps(d), encoding="utf-8")
    assert first(data)[0] == "[발송본 오탐] 발송본 0개 → 확인 못 함"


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
