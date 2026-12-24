"""데이터 검사(checks 의 group=data): 저장된 값끼리만 판정하고, 글에서는 코드가 만든 조각이 글자 그대로 있는지만 본다. 모의 테스트.
글은 모두 TemplateWriter 로 만든다 (테스트가 문장을 직접 쓰지 않음). 값 표시: [실제: 텔레그램 초안, 날짜] / [임의].
사례 1·2·3·4·11·12 가 문장 검사 없이도 막히는지, 명령대로 고친 글이 다시 막히지 않는지, 사람이 고쳐 쓴 글은 ⚠️ 이고 명령이 없는지."""
import copy
import json
from datetime import date, datetime, timedelta

import pytest

from kyungbun import basis, collect, invariants, quickedit, slots, validate, writer
from kyungbun.checks import CHECKS
from kyungbun.writer import TemplateWriter
from tests.test_stabilize_cases import (D1222, KOSPI, MON, PCE_EVENT, SAT, US4, _flow, _fut, _hist, _monday, at, bare, carried_text,  # noqa: F401
                                        morning23, morning24, server, snap_close, us_row)


@pytest.fixture(autouse=True)
def data_only(monkeypatch):
    """문장 검사를 모두 끔 → 남는 ❌ 는 데이터 검사만의 것."""
    for name in dir(invariants):
        if name.startswith("text_"):
            monkeypatch.setattr(invariants, name, lambda *a, **k: [])


def write(snap):
    return TemplateWriter().write(snap, "flat")


def data(text, snap):
    """데이터 검사 결과 (테스트 자료에 시세 시각이 없다는 알림 data.no_ts 는 뺌)."""
    return [f for f in validate.find(text, snap) if f.id.startswith("data.") and f.id != "data.no_ts"]


def ids(text, snap, level="fail"):
    return {f.id for f in data(text, snap) if f.level == level}


def fix(text, snap):
    """명령을 그대로 적용. 적용 뒤 데이터 검사 0건, validate.check 전체에 새 ❌ 없음."""
    before = set(validate.check(text, snap))
    cmds = invariants.commands(text, validate.find(text, snap))
    new, _, errs = quickedit.apply(text, cmds)
    assert new and not errs, (cmds, errs)
    assert not data(new, snap), [f.why for f in data(new, snap)]
    left = set(validate.check(new, snap))
    assert not left - before, left - before
    return new


# ---------- 사례 1: 미국 등락률 기준일 ----------
PLACES = {"morning": lambda r: {"global_markets": [r]}, "us_close": lambda r: {"us_indexes": [r]}, "us_pre": lambda r: {"us_macro": [r]},
          "us_close/macro": lambda r: {"us_macro": [r]}, "weekly": lambda r: {"us_last_session": {"indexes": [r], "session_date": "12/23(수)"}}}
MARK = lambda v: ("🔺" if v > 0 else "🔽") + f"{v:+.2f}%"                                               # noqa: E731


@pytest.mark.parametrize("stored", ["기준 날짜 12/21", "등락률만 옛 값"])
@pytest.mark.parametrize("x,place", [pytest.param(x, p, id=f"{x[0]}-{p}") for x in US4 for p in PLACES if p != "us_pre" or x[0] == "^VIX"])       # us_pre 에 실리는 것은 VIX 뿐
def test_case01_stored_us_change(x, place, stored, monkeypatch):
    """값 [실제: 텔레그램 초안, 12/24 아침]: S&P500 +0.40→+0.82, 필라델피아 반도체 -2.91→+1.75, EWY -0.05→+2.19, VIX -7.76→-9.63."""
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", snap_close)
    r = us_row(*x)
    if stored == "기준 날짜 12/21":
        r.update(base_date="2026-12-21", vs="12/21(월) 종가 대비")
    else:
        r.update(base_date="2026-12-22", prev_close=x[3], vs="12/22(화) 종가 대비")
    snap = bare(place.split("/")[0], weekday="목", us_session={"label": "12/23(수)", "date": "12/23(수)"}, **PLACES[place](r))
    text = write(snap)
    assert MARK(x[4]) in text, text
    want = "data.base_date" if stored == "기준 날짜 12/21" else "data.pct"
    assert ids(text, snap) == {want}
    assert any(c.startswith(("[A]",)) for c in validate.check(text, snap))
    new = fix(text, snap)
    assert MARK(x[5]) in new and MARK(x[4]) not in new and "12/21(월) 종가" not in new
    # 맞는 값은 조용함
    good = {**r, "prev_close": x[3], "base_date": "2026-12-22", "change_pct": (x[2] / x[3] - 1) * 100, "vs": "12/22(화) 종가 대비"}
    snap = {**snap, **PLACES[place](good)}
    assert not data(write(snap), snap)


def test_case01_unknown_close_blocks_without_command(monkeypatch):
    """기준 날짜가 틀렸는데 맞는 날 종가를 모르면 ❌ 만."""
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", lambda *a: None)
    snap = bare("morning", weekday="목", global_markets=[us_row(*US4[0], base_date="2026-12-21")])
    text = write(snap)
    assert ids(text, snap) == {"data.base_date"} and invariants.commands(text, validate.find(text, snap)) == ""


def test_case01_reworded_row_only_warns(monkeypatch):
    """사람이 줄을 고쳐 쓴 글: ⚠️, 명령 없음. 이름도 없으면 발송 전에는 조용하고 저장된 값 검사(audit)에만."""
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", snap_close)
    snap = bare("morning", weekday="목", global_markets=[us_row(*US4[0], base_date="2026-12-21")])
    text = write(snap).replace("S&P500 7,378.44 🔺+0.40%", "S&P500 지수는 7,378 부근에서 강보합")
    got = data(text, snap)
    assert [(f.id, f.level, f.command) for f in got] == [("data.base_date.reworded", "warn", "")] and "직접 확인" in got[0].why
    assert not data("☀️ 제목\n인사입니다.", snap)
    assert {"data.base_date"} <= {f.id for f in invariants.snapshot_findings(snap, snap_close)}


def test_vs_label_only():
    """등락률은 맞고 기준 문구 날짜만 틀림: 문구를 실제 기준 날짜로 (값 [임의])."""
    fx = {"name": "원/달러 환율", "symbol": "KRW=X", "price": 1309.5, "prev_close": 1312.3, "change_pct": (1309.5 / 1312.3 - 1) * 100, "base_date": "2026-12-23",
          "vs": "12/22(화) 서울 종가 대비"}
    snap = bare("midday", weekday="목", fx=[fx])
    text = write(snap)
    assert "12/22(화) 서울 종가 대비" in text and "data.vs" in ids(text, snap)
    assert "12/23(수) 서울 종가 대비" in fix(text, snap)


# ---------- 사례 2: 발표 결과 ----------
def _claims(prev="1671K", actual="181K"):
    from kyungbun import releases
    r = {"name": releases.CLAIMS, "title": releases.CLAIMS, "kst": at("2026-12-23", "22:30").isoformat(),
         "results": [{"indicator": releases.CLAIMS, "label": "", "actual": actual, "consensus": "190K", "previous": prev}]}
    return {**r, "lines": [f"{releases.CLAIMS} {actual} · 예상 190K · 이전 {prev}"]}


@pytest.mark.parametrize("kind,key", [("morning", None), ("us_close", None), ("us_pre", None)])
def test_case02_result_size(kind, key):
    """181K · 예상 190K · 이전 1671K [실제: 텔레그램 초안, 12/24 아침] → 막힘, 명령은 없음(맞는 값을 모름). 185K [임의]는 통과."""
    snap = bare(kind, weekday="목", releases=[_claims()])
    text = write(snap)
    assert "1671K" in text and ids(text, snap) == {"data.release_size"}
    assert invariants.commands(text, validate.find(text, snap)) == ""
    ok = bare(kind, weekday="목", releases=[_claims("185K")])
    assert not data(write(ok), ok)


def test_case02_payroll_swing_is_not_level():
    """크게 변하는 지표(비농업 고용)의 3배 차이는 막지 않음 (값 [임의])."""
    r = {"name": "미국 비농업 고용", "title": "미국 11월 비농업 고용", "results": [{"indicator": "미국 비농업 고용", "label": "", "actual": "50K", "consensus": "60K", "previous": "200K"}],
         "lines": ["미국 11월 비농업 고용 50K · 예상 60K · 이전 200K"]}
    snap = bare("morning", weekday="목", releases=[r])
    assert not data(write(snap), snap)


def test_case02_core_pce_missing(server):
    """앞 브리핑 일정에 있던 근원 PCE [실제: 텔레그램 초안, 12/24 아침에 결과 누락] → ❌. 사람이 줄을 더하면 ⚠️."""
    server("2026-12-23", "morning", today_events=[PCE_EVENT])
    snap = bare("morning", weekday="목", releases=[_claims("185K")])
    text = write(snap)
    assert ids(text, snap) == {"data.release_missing"}
    added = text.replace("📢 발표 결과", "📢 발표 결과\n• 미국 11월 근원 PCE 물가: 전년비 3.4%")          # 3.4 [실제: BEA 발표 보도, 12/23]
    assert added != text and ids(added, snap) == set() and ids(added, snap, "warn") == {"data.release_missing.reworded"}


# ---------- 사례 3: 옮겨 온 아침 값 ----------
@pytest.mark.parametrize("kind,shown", [("early", ("-2.91%",)), ("midday", ("-0.05%",)), ("closing", ("-0.05%", "-2.91%"))])
def test_case03_carried_values(kind, shown, server):
    """10:00·12:30·마감이 옮긴 EWY -0.05%·필라델피아 반도체 -2.91% [실제: 텔레그램 초안, 12/24] → 막히고 +2.19%·+1.75% 로 고쳐짐."""
    morning24(server)
    morning23(server)
    text, snap = carried_text(kind, -0.05, -2.91)
    assert all(v in text for v in shown) and ids(text, snap) == {"data.morning"}
    new = fix(text, snap)
    assert not any(v in new for v in shown) and all({"-0.05%": "+2.19%", "-2.91%": "+1.75%"}[v] in new for v in shown)
    good, ok = carried_text(kind, 2.19, 1.75)
    assert not data(good, ok)
    human = text.replace("🔽-2.91%", "약세").replace("🔽-0.05%", "보합").replace("-0.05%", "보합")
    assert human != text and ids(human, snap) == set() and not invariants.commands(human, validate.find(human, snap))
    assert ids(human, snap, "warn") == {"data.morning.reworded"}


def test_case03_unknown_right_value(server):
    """12/22 종가를 모르면 맞는 값을 몰라 ❌ 만."""
    morning24(server)
    text, snap = carried_text("midday", -0.05, -2.91)
    assert ids(text, snap) == {"data.morning_unknown"} and invariants.commands(text, validate.find(text, snap)) == ""


# ---------- 사례 4: 연속 일수 ----------
def _runs(kind, load, gap_ok=True):
    """실제 수집 함수로 만든 수급 자료 (맞는 값 12일)."""
    from kyungbun import closingctx as cc
    from kyungbun import streaks
    prev, flow = date(2026, 12, 21), _flow()
    snap = bare(kind, "2026-12-22", weekday="화", kr_indexes=KOSPI, flow_records_prev=streaks.closing_record(prev, load(prev), load))
    if kind == "closing":
        s, o = cc.flow_streaks(D1222, flow, load=load), cc.other_streak(D1222, flow, load=load)
        snap.update(investor_flows=flow, flow_streaks=s, other_streak=o, flow_blocks=cc.flow_blocks(flow, streaks=s, other=o))
    else:
        r = cc.flow_runs(D1222, flow, load=load)
        snap.update(investor_flows_intraday=flow, flow_runs=r, flow_turns=[], flow_blocks=cc.flow_blocks(flow, live=True, turns=[], runs=r))
    return snap


def _off_by_one(snap):
    """저장된 일수를 11일로 (장중에 틀리게 나갔던 값 [실제: 텔레그램 초안, 12/22 10:00·12:30])."""
    s = json.loads(json.dumps(snap, ensure_ascii=False).replace("12일 연속", "11일 연속").replace("12거래일 연속", "11거래일 연속"))
    for r in [*(s.get("flow_runs") or []), *(s.get("flow_streaks") or []), *(s.get("other_streak") or {}).values()]:
        r["days"] = 11
    return s


@pytest.mark.parametrize("flip", [False, True], ids=["기록 시작부터", "12/4 반대 방향"])
@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case04_stored_days(kind, flip):
    good = _runs(kind, _hist(flip_before=flip))
    text = write(good)
    assert text.count("12일 연속") >= 2 and not data(text, good)                                       # 외국인·기타법인
    snap = _off_by_one(good)
    text = write(snap)
    found = [f for f in data(text, snap) if f.level == "fail"]
    assert {f.id for f in found} == {"data.run_days"} and all(any(a in f.why for f in found) for a in ("외국인", "기타법인"))
    new = fix(text, snap)
    assert "11일 연속" not in new and new.count("12일 연속") >= 2


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case04_ai_headline_by_placeholder(kind):
    """AI 칸에 자리표시자로 넣은 일수도 데이터 검사로: slots.resolve 가 남긴 slot_uses."""
    snap = _off_by_one(_runs(kind, _hist(flip_before=True)))
    table, _ = slots.facts(snap)
    key = next((k for k, v in table.items() if k.endswith(".days") and v == "11거래일"), None)
    if key is None:
        pytest.fail(f"일수 자리표시자가 없음: {sorted(table)}")
    said = f"외국인이 {{{key}}} 연속 순매도입니다"                                                       # 문장 [임의]
    filled, why = slots.fill(said, table)
    assert not why and "11거래일" in filled
    snap["slot_uses"] = [{"text": filled, "keys": [key]}]
    text = write(snap) + f"\n\n🐱 경분이 한마디: {filled}."
    hit = [f for f in data(text, snap) if "AI 문장" in f.why]
    assert [f.id for f in hit] == ["data.run_days"] and hit[0].level == "fail"
    assert "12거래일 연속 순매도입니다" in fix(text, snap)
    other = text.replace(filled, "외국인이 열흘 넘게 팔고 있습니다")                                       # 사람이 고쳐 쓴 문장 [임의]
    assert not [f for f in data(other, snap) if "AI 문장" in f.why]


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_case04_gap_in_records(kind):
    """중간 12/15 기록이 없는데 저장된 줄에 일수가 있으면 (기록 규칙이 바뀌기 전 스냅샷) ❌, 맞는 일수를 몰라 명령 없음."""
    from kyungbun import streaks
    snap, load, prev = _off_by_one(_runs(kind, _hist(flip_before=True))), _hist(gap=date(2026, 12, 15)), date(2026, 12, 21)
    snap["flow_records_prev"] = streaks.closing_record(prev, load(prev), load)
    text = write(snap)
    assert "11일 연속" in text and ids(text, snap) == {"data.run_unknown"} and invariants.commands(text, validate.find(text, snap)) == ""


def test_run_records_absent_in_old_snapshot():
    """전날 기록을 저장하지 않던 때의 스냅샷(키 없음)은 '모름'으로 막지 않고, 전날 기록이 비었으면(재현 등) 막음."""
    snap = _runs("midday", _hist(flip_before=True))
    old = {k: v for k, v in snap.items() if k != "flow_records_prev"}
    assert not data(write(old), old)


# ---------- 사례 11·12: 시세 시각 ----------
@pytest.mark.parametrize("kind,key", [("closing", "us_futures"), ("us_pre", "us_futures"), ("morning", "global_markets"), ("early", "fx"), ("midday", "fx"),
                                      ("closing", "fx"), ("us_close", "us_macro"), ("us_pre", "us_macro")])
def test_case11_stale_row(kind, key):
    """작성 2시간 5분 전 시세(16:00 글에 13:55 [실제: 텔레그램 초안, 12/24 마감]) → 실리는 모든 종류에서 막힘, 10분 전 [임의]은 통과."""
    day = "2026-12-23"
    now = datetime.strptime(bare(kind, day)["as_of"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=basis.KST)
    sym, name = {"fx": ("KRW=X", "원/달러 환율"), "us_macro": ("CL=F", "WTI 유가")}.get(key, ("NQ=F", "나스닥100 선물"))
    for mins, bad in ((125, True), (10, False)):
        ts = (now - timedelta(minutes=mins)).timestamp()
        row = {"symbol": sym, "name": name, "price": 1309.5, "prev_close": 1300.0, "change_pct": (1309.5 / 1300 - 1) * 100, "basis": "실시간",      # [임의]
               "base_date": "2026-12-22", "price_ts": ts, "market_time": ts}
        if key == "global_markets":
            row["section"] = "kr_open"
        snap = bare(kind, day, weekday="수", **{key: [row]})
        text = write(snap)
        assert name in text, text
        assert ("data.stale" in ids(text, snap)) == bad, (mins, [f.why for f in data(text, snap)])
        if bad:
            assert not [f for f in data(text, snap) if f.command]


def test_case12_monday_title(monkeypatch):
    """'선물 12/21 07:45' [실제: 텔레그램 초안, 12/21 아침], 실제 시세 12/19(토) 06:59 → 제목을 고치는 명령까지."""
    snap = _monday(monkeypatch)
    assert not data(write(snap), snap)
    right = snap["basis"]["kr_open"]
    snap["basis"]["kr_open"] = right.split(" · 선물 ")[0] + " · 선물 12/21 07:45"
    text = write(snap)
    assert "선물 12/21 07:45" in text and ids(text, snap) == {"data.quote_time"}
    new = fix(text, snap)
    assert right in new and "12/21 07:45)" not in next(ln for ln in new.splitlines() if "국장 출발 신호" in ln)


def test_quote_time_in_closing_futures():
    """'… 대비 · 16:00 시세'라고 적었는데 시세는 15:50 (값 [임의])."""
    row = _fut(at("2026-12-24", "15:50"), vs="12/23(수) 미국 정규장 마감 대비 · 16:00 시세", basis="실시간")
    row.update(prev_close=26400.0, change_pct=(26500 / 26400 - 1) * 100)
    snap = bare("closing", weekday="목", us_futures=[row], kr_indexes=KOSPI)
    text = write(snap)
    assert "16:00 시세" in text and "data.quote_time" in ids(text, snap) and "15:50 시세" in fix(text, snap)


# ---------- 지난 일정 ----------
@pytest.mark.parametrize("kind,key,item,bad", [
    ("morning", "today_events", "00:00 🇺🇸 미국 소비자신뢰지수 (예상 101.6, 이전 103.3)", True),        # [실제: 텔레그램 초안, 12/23 아침]
    ("morning", "today_events", "22:30 🇺🇸 미국 근원 PCE 물가", False), ("us_pre", "tonight_events", "22:30 🇺🇸 미국 GDP", True),      # [임의]
    ("us_pre", "tonight_events", "04:00 🇺🇸 FOMC", False)])                                          # 새벽 시각은 다음 날 [임의]
def test_past_event(kind, key, item, bad):
    snap = bare(kind, "2026-12-23", weekday="수", **{key: [item, "23:30 🇺🇸 미국 지표"]})
    text = write(snap)
    assert item in text and ("data.past_event" in ids(text, snap)) == bad
    if bad:
        assert item not in fix(text, snap)


def test_past_event_in_joined_line():
    """마감의 '오늘 밤' 일정은 한 줄에 이어 적음: 지난 것만 빼고 나머지는 남김 ([임의])."""
    past, later = "12/24(목) 15:00 🇺🇸 지난 지표", "12/24(목) 22:30 🇺🇸 앞으로 지표"
    snap = bare("closing", weekday="목", kr_indexes=KOSPI, tonight_us=[past, later])
    text = write(snap)
    assert past in text and ids(text, snap) == {"data.past_event"}
    new = fix(text, snap)
    assert past not in new and later in new


# ---------- 공통 ----------
def test_corrected_snapshot_is_a_copy(server):
    """고친 글을 대조할 때만 쓰는 사본: 저장된 스냅샷은 그대로."""
    morning24(server)
    morning23(server)
    text, snap = carried_text("midday", -0.05, -2.91)
    before = copy.deepcopy(snap)
    new = fix(text, snap)
    assert snap == before and validate._corrected(text, snap) is snap
    assert validate._corrected(new, snap)["since_morning"]["signal"]["ewy"] == 2.19


def test_slot_uses_are_recorded():
    """AI 칸이 쓴 자리표시자 이름이 채운 문장과 함께 남음 → snap['slot_uses'] (값 [임의])."""
    snap = _runs("midday", _hist(flip_before=True))
    table, _ = slots.facts(snap)
    key = next(k for k, v in table.items() if k.endswith(".days"))
    got, fails = slots.resolve({"headline": "수급이 갈렸습니다", "remark": f"외국인이 {{{key}}} 연속 순매도입니다"}, snap, table)
    assert not fails and any(u["keys"] == [key] and table[key] in u["text"] for u in got["uses"])


def test_every_case_is_stopped_by_data_checks():
    """사용자 지시 2026-12-25: 사례 1·2·3·4·11·12 는 데이터 검사로 막힘 (등록부에서 모두 ❌)."""
    for i in ("data.base_date", "data.pct", "data.release_size", "data.release_missing", "data.morning", "data.run_days", "data.stale", "data.quote_time"):
        assert CHECKS[i].group == "data" and CHECKS[i].level == "fail"
