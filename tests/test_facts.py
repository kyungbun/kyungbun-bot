"""한마디 사실 후보 (2027-01-01 정비 [B], kyungbun/facts.py). 모의 테스트: 스냅샷 숫자는 모두 [임의], 다른 출처면 줄에 표시."""
import copy
import json

import pytest

from kyungbun import facts, invariants, quickedit, remarks, slots, validate
from kyungbun.writer import SYSTEM_PROMPT, ClaudeWriter, TemplateWriter, slot_system


def idx(kospi, kosdaq, base="2026-12-15"):
    return [{"code": "KOSPI", "name": "코스피", "price": 5000.0, "change_pct": kospi, "base_date": base},
            {"code": "KOSDAQ", "name": "코스닥", "price": 900.0, "change_pct": kosdaq, "base_date": base}]


def flows(f1, i1, p1, f2, i2, p2):
    k = ("외국인(억원)", "기관(억원)", "개인(억원)")
    return {"KOSPI": dict(zip(k, (f1, i1, p1))), "KOSDAQ": dict(zip(k, (f2, i2, p2)))}


def closing(**kw):
    return {"kind": "closing", "as_of": "2026-12-16 16:00 KST", "weekday": "수", "kr_indexes": idx(1.2, -0.5),
            "investor_flows": flows(-3000, 2000, 700, 400, -300, -120), "recent_sent_remarks": [], **kw}


def types(s):
    return [f.type for f in facts.candidates(s)]


# ---------- 1) 만들 때 검증 ----------
def test_different_base_never_compared():
    """기준 종가 날짜가 다르면 (또는 미국 종가 vs 실시간이면) 후보를 만들지 않음."""
    s = closing(investor_flows={})
    assert "split" in types(s)
    s["kr_indexes"][1]["base_date"] = "2026-12-14"
    assert types(s) == []
    m = {"kind": "morning", "as_of": "2026-12-16 07:45 KST", "global_markets": [
        {"symbol": "EWY", "name": "한국 ETF(EWY)", "change_pct": 1.9, "basis": "미국 종가"},
        {"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": -0.4, "basis": "실시간"}]}
    assert facts.candidates(m) == []                                    # EWY 하루 등락 vs 선물 마감 뒤 등락


def test_direction_is_computed_from_sign():
    f = facts.candidates(closing(investor_flows={}))[0]
    assert f.relation == "opposite" and "반대" in f.text
    same = facts.candidates(closing(investor_flows={}, kr_indexes=idx(1.2, 0.5)))[0]
    assert same.type == "ratio" and same.nums == ("+1.20%", "+0.50%", "2.4배") and "반대" not in same.text


def test_index_character_labels():
    rows = [{"symbol": s, "name": n, "change_pct": p, "basis": "미국 종가", "base_date": "2026-12-24"}
            for s, n, p in (("^GSPC", "S&P500", -0.3), ("^IXIC", "나스닥", -0.2), ("^DJI", "다우", -0.25), ("^RUT", "러셀2000(중소형주)", -0.35), ("^SOX", "필라델피아 반도체", 1.2))]
    fs = facts.candidates({"kind": "us_close", "as_of": "2026-12-29 07:18 KST", "us_indexes": rows})
    assert not any("중소형주" in f.text for f in fs)                     # [실제: 12/29 S&P500 도 러셀2000 도 하락] → 대형주·중소형주 '달랐다' 후보 없음
    sox = next(f for f in fs if "필라델피아" in f.text)
    assert "업종 지수인 필라델피아 반도체" in sox.text and "대형주 지수인 S&P500" in sox.text


def test_other_corp_always_labeled():
    fs = facts.candidates(closing(investor_flows=flows(-3000, 1000, 1000, 100, 100, 100)))        # 추정 +1,000 / -300
    other = next(f for f in fs if f.who[0].startswith("기타법인"))
    assert other.who[0] == "기타법인(추정)" and "기타법인(추정)" in other.text
    assert any("추정" in p for p in facts.problems(other.text.replace("(추정)", ""), other))


def test_streak_pair_only_same_days():
    run = lambda a, d, s: {"code": "KOSPI", "actor": a, "days": d, "side": s, "ended": "flip", "amounts": []}       # noqa: E731
    s = closing(investor_flows={}, kr_indexes=[], flow_streaks=[run("외국인", 9, "순매도"), run("기관", 4, "순매수")])   # 9·4거래일 [실제: 12/17 마감]
    assert "streak_same" not in types(s)
    s["flow_streaks"][1]["days"] = 9
    assert "streak_same" in types(s)


# ---------- 2) 거르기 ----------
def test_filters():
    s = closing()
    fs = facts.candidates(s)
    split = next(f for f in fs if f.type == "split")
    left, why = facts.select(s, f"• {split.text}")
    assert split.type not in [f.type for f in left] and any("본문" in w for w in why)
    left, _ = facts.select(s, "", ["코스피와 코스닥의 방향이 반대였습니다."])
    assert "split" not in [f.type for f in left]
    left, _ = facts.select({**s, "previous_sent": {"remark": "나스닥과 다우의 방향이 반대입니다."}}, "", [])
    assert "split" not in [f.type for f in left]                        # 전날 같은 시간대: 주체가 달라도 같은 유형이면 뺌
    assert facts.select(s, "", ["거래대금이 늘었습니다."])[0]


def test_replay_looks_only_at_earlier_posts(tmp_path, monkeypatch):
    f = tmp_path / "drafts.json"
    f.write_text(json.dumps({str(i): {"kind": "early", "status": "published", "created_at": f"2026-12-{d}T10:01:00+09:00", "text": f"🐱 경분이 한마디: {d}일 글입니다."}
                             for i, d in enumerate((15, 16, 17))}), encoding="utf-8")
    monkeypatch.undo()
    monkeypatch.setattr(remarks, "FILE", tmp_path / "r.json")
    assert remarks.sent_recent(5, f, before="2026-12-16T16:00") == ["15일 글입니다.", "16일 글입니다."]


# ---------- 3)·4) AI 는 고르고 옮기기만 ----------
def writer_with(*answers):
    w = ClaudeWriter.__new__(ClaudeWriter)
    w.prompts, left = [], list(answers)

    def ask(prompt, purpose="", system=None):
        w.prompts.append((prompt, system))
        return json.dumps(left.pop(0) if len(left) > 1 else left[0], ensure_ascii=False)
    w._ask = ask
    return w


def answer(rem):
    return {"headline": "차분한 하루입니다.", "features": [], "checkpoints": [], "remark": rem}


def test_ai_picks_an_id():
    s = closing(investor_flows={})
    good = {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})은 오늘 반대 방향이었습니다."}
    w = writer_with(answer(good))
    text = w.write(s, "flat")
    assert "[한마디 사실 후보]" in w.prompts[0][0] and "{c1.1} = +1.20%" in w.prompts[0][0]
    assert remarks.extract(text) == "코스피(🔺+1.20%)와 코스닥(🔽-0.50%)은 오늘 반대 방향이었습니다." and len(w.prompts) == 1
    assert s["remark_fact"]["type"] == "split" and not s["remark_fact"]["by_code"] and validate.check_remark_fact(text, s) == []


@pytest.mark.parametrize("bad", [
    "오늘은 조용했습니다.",                                                                # id 없음 (문장만)
    {"id": "c9", "text": "코스피와 코스닥이 반대였습니다."},                                 # 없는 후보
    {"id": "c1", "text": "코스피({kospi.pct})와 코스닥은 반대 방향이었고 {day.today} 도 같았습니다."},   # 다른 값
    {"id": "c1", "text": "코스피({c1.1})만 올랐습니다."},                                   # 주체 빠짐
    {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})은 방향이 같습니다."},              # 방향 틀림
    {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})의 차이는 대형주 때문입니다."},      # 인과
    {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})은 비교하기 어렵습니다."},          # 메타 문장
    {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})은 반대입니다(기준 시점은 서로 다름)."},   # 규칙 문구
    {"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})을 함께 보는 편이 정확합니다."},     # 권유
])
def test_two_failures_fall_back_to_code_sentence(bad):
    s = closing(investor_flows={})
    want = facts.candidates(s)[0].text
    w = writer_with(answer(bad))
    text = w.write(s, "flat")
    assert len(w.prompts) == 2 and "한마디:" in w.prompts[1][0]                              # 재작성 1회
    assert remarks.extract(text).replace("🔺", "").replace("🔽", "") == want and s["remark_fact"]["by_code"]
    assert any("한마디" in n for n in s["slot_notes"]) and validate.check_remark_fact(text, s) == []


def test_no_candidates_no_question():
    s = closing(investor_flows={}, kr_indexes=[])
    w = writer_with(answer("아무 말"))
    text = w.write(s, "flat")
    assert "[한마디 사실 후보]" not in w.prompts[0][0] and '"remark"' not in w.prompts[0][0] and len(w.prompts) == 1
    assert remarks.extract(text) in remarks.POOL["flat"] and s["remark_fact"] is None


def test_edited_remark():
    """답장으로 숫자를 틀리게 고치면 ❌, 아예 다른 문장으로 바꾸면 대조하지 않음."""
    s = closing(investor_flows={})
    t = TemplateWriter().write(s, "flat")
    assert validate.check_remark_fact(t, s) == []
    assert validate.check_remark_fact(t.replace("1.20%로", "1.20%로").replace("코스피는 🔺+1.20%", "코스피는 🔺+1.90%"), s)
    assert validate.check_remark_fact(t.replace(remarks.extract(t), "거래대금이 어제보다 줄었습니다."), s) == []


def test_wrong_stored_value_gives_remark_command():
    """저장된 등락률이 틀렸으면 거기서 계산한 한마디도 ❌, 명령을 적용하면 다시 계산한 문장."""
    from tests.test_data_checks import _two_futures
    snap, rows = _two_futures("us_pre")
    rows[0]["change_pct"] += 1
    rows[1]["change_pct"] += 1                                          # +1.38% / +0.32% → 배수 문장 [임의]
    s = copy.deepcopy(snap)
    t = TemplateWriter().write(s, "flat")
    found = [f for f in validate.find(t, s) if f.id == "data.remark"]
    assert found and found[0].command
    new, _, errs = quickedit.apply(t, invariants.commands(t, validate.find(t, s)))
    assert not errs and not [f for f in validate.find(new, s) if f.id == "data.remark"] and validate.check_remark_fact(new, s) == []


# ---------- 5) 규칙 9 에 예시 구절 없음 ----------
def test_rule9_has_no_quoted_examples():
    from kyungbun.writer import RULES
    body = RULES[9].split(":'", 1)[1]
    assert "'" not in body and '"' not in body
    for t in (SYSTEM_PROMPT, slot_system("closing"), slot_system("us_pre")):
        assert RULES[9][:60] in t
    assert "한마디 사실 후보" in slots.SPEC["early"]["remark"]


@pytest.mark.parametrize("kind", ["early", "midday", "closing"])
def test_every_code_sentence_passes_its_own_checks(kind):
    run = lambda a, d, s: {"code": "KOSPI", "actor": a, "days": d, "side": s, "ended": "flip", "amounts": []}       # noqa: E731
    s = closing(kind=kind, flow_streaks=[run("외국인", 9, "순매도"), run("기관", 9, "순매수")],
                flow_turns=[{"code": "KOSDAQ", "actor": "개인", "days": 5, "prev_side": "순매수", "side": "순매도", "amount": -120}],
                intraday_path={c: {"low": {"pct": -1.0, "time": "13:31"}, "high": {"pct": 1.0, "time": t}, "text": ""} for c, t in (("KOSPI", "09:10"), ("KOSDAQ", "10:20"))},   # 13:31 [실제: 12/15 마감]
                rankings={"KOSPI 시가총액 상위": [{"name": f"종목{i}", "change_pct": i - 3} for i in range(10)]},
                morning_vs_close={"sox": 1.9, "semis": {"삼성전자": -0.8, "SK하이닉스": -1.1}},
                week_wrap={"base_date": "2026-12-11", "lines": ["x"], "indexes": [{"name": "코스피", "pct": 1.1}, {"name": "코스닥", "pct": 0.4}],
                           "flows": [{"name": "코스피", "외국인": -10200, "기관": 8300, "개인": 1900}]})
    fs = facts.candidates(s)
    assert {"week_pct", "week_sum", "same_time", "split", "count", "two_markets", "streak_same", "streak", "turn", "sector_us_kr"} == {f.type for f in fs}
    for f in fs:
        assert facts.problems(f.text, f) == [] and remarks.tone_problems(f.text, []) == [], f.text
        assert remarks.frames(f.text), f"틀을 못 알아봄 → 반복을 못 막음: {f.text}"
        assert not validate.FLOW_RESTATE.search(f.text) and not validate.SIMPLE_DIFF.search(f.text), f.text
