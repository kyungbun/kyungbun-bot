"""초안 자동 수정 (모의 테스트: 스냅샷은 tests/fixtures/snapshot_closing.json 의 [임의] 값, 오류 줄도 표시 없으면 [임의])."""
import copy
import json
from pathlib import Path

import pytest
from tests import real_sentences as rs

from kyungbun import autofix, checks, invariants, validate
from kyungbun.sources.experts import valuation_checks
from kyungbun.writer import TemplateWriter, slot_system

FIX = Path(__file__).parent / "fixtures"
SINCE = {k: {"state": "none"} for k in ("flows", "morning_signals", "us_preview")}


def closing() -> dict:
    s = json.loads((FIX / "snapshot_closing.json").read_text(encoding="utf-8"))
    s["coverage"] = {"since_morning": {"state": "none"}, **{k: {"state": "none"} for k in KEYS}}
    return s


def _keys():
    from kyungbun import coverage
    return [s.key for s in coverage.TABLE["closing"]]


KEYS = _keys()


@pytest.fixture
def base():
    s = closing()
    return s, TemplateWriter().write(s, "up", {"headline": "", "remark": ""})


# 지운 줄 비율(1/4)을 보려고 본문을 실제 길이에 가깝게 [임의]
FILL = [f"• {w} 관련 기사가 나왔습니다 (한국경제)" for w in ("반도체 장비", "조선 수주", "방산 수출", "은행 배당", "화학 재편", "게임 신작", "바이오 임상", "항공 노선")]


def put(text, *rows, head="📰 시장 이슈"):
    return text.replace("\n\n🐱", "\n\n📰 재료\n" + "\n".join(FILL) + "\n\n" + head + "\n" + "\n".join(rows) + "\n\n🐱", 1)


def swap(text, mark, new):
    return "\n".join(new if mark in x else x for x in text.split("\n"))


def test_clean_draft_passes_untouched(base):
    s, t = base
    r = autofix.run(t, s, "up")
    assert (r.text, r.held, r.steps, r.rounds) == (t, [], [], 0)


def test_wrong_number_line_is_restored_from_data(base):
    s, t = base
    row = next(x for x in t.split("\n") if x.startswith("• 코스피 "))
    price = row.split()[2]
    bad = row.replace(price, price[:-1] + ("1" if price[-1] != "1" else "2"))
    r = autofix.run(t.replace(row, bad), s, "up")
    assert r.text == t and not r.held and [x.kind for x in r.steps] == ["command"] and r.first


def test_uncomputable_line_is_dropped_and_neighbour_kept(base):
    s, t = base
    good = "• 외국인 선물 수급의 방향이 내일 시초가에 반영되는 경우가 많습니다"
    r = autofix.run(put(t, "• 반도체 비중을 늘려 보시길 바랍니다", good), s, "up")
    assert "늘려 보시길" not in r.text and not r.held, r.held
    assert [x.old for x in r.steps] == ["• 반도체 비중을 늘려 보시길 바랍니다"] and r.steps[0].kind == "drop"


def test_first_line_and_remark_become_code_sentences(base):
    s, t = base
    lines = t.split("\n")
    lines[1] = "코스피는 내일 더 오를 것으로 예상됩니다."
    r = autofix.run(swap("\n".join(lines), "경분이 한마디", "🐱 경분이 한마디: 오늘은 불안하셨을 것 같습니다."), s, "up")
    assert not r.held, r.held
    assert "예상됩니다" not in r.text and "불안하셨을" not in r.text and "🐱 경분이 한마디: " in r.text and r.text.split("\n")[1]
    assert {x.kind for x in r.steps} == {"code"} and r.snap_changed


def test_too_many_drops_are_held(base):
    s, t = base
    r = autofix.run(put(t, *[f"• {w} 비중을 늘려 보시길 바랍니다" for w in "반도체 자동차 은행 조선 방산 화학".split()]), s, "up")
    assert any("지운 줄이 너무 많음: 6줄" in h for h in r.held)


def test_missing_core_row_or_section_is_held(base):
    s, t = base
    no_row = "\n".join(x for x in t.split("\n") if not x.startswith("• 코스피 "))
    assert any("핵심 섹션 빠짐" in h and "코스피" in h for h in autofix.run(no_row, s, "up").held)
    head = next(x for x in t.split("\n") if x.startswith("📊"))
    assert any("국내 지수" in h for h in autofix.run(t.replace(head, ""), s, "up").held)


def test_edited_text_is_only_checked(base):
    s, t = base
    bad = put(t, "• 반도체 비중을 늘려 보시길 바랍니다")
    r = autofix.run(bad, s, "up", fix=False)
    assert r.text == bad and not r.steps and r.held


def test_no_snapshot_or_crash_is_held(base, monkeypatch):
    s, t = base
    assert autofix.run(t, None).held
    monkeypatch.setattr(autofix, "missing_core", lambda *a: 1 / 0)
    r = autofix.run(t, s, "up")
    assert r.text == t and "ZeroDivisionError" in r.held[0]


def test_judges_are_asked_once(base):
    """자동 수정이 몇 번을 다시 검사해도 AI 판정은 첫 검사에서 한 번만."""
    s, t = base
    calls = []

    def attribution(sents, arts):
        calls.append(list(sents))
        return {i: {"supported": False, "reason": "한 기사에 없음"} for i in range(len(sents))}
    bad = put(t, "• 테슬라와 엔비디아가 합병 무산 여파로 급락했습니다", "• 반도체 비중을 늘려 보시길 바랍니다")
    before = []
    validate.check(bad, copy.deepcopy(s), None, lambda a, b: before.append(a) or {})
    r = autofix.run(bad, s, "up", None, attribution)
    assert len(calls) == len(before) == 1 and r.rounds >= 1 and "합병 무산" not in r.text


def test_right_sentences_would_not_be_removed():
    """[실제] 맞다고 확인된 문장이 보류·삭제로 넘어가지 않음 (문맥·시세 기록이 따로 있어야 하는 둘만 ⚠️)."""
    need = {"• 23:30 🇺🇸 미국 분기 동시 만기일(네 마녀의 날)",
            "• 삼성전자 🔺+2.58% · SK하이닉스 🔺+1.90% (지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%)"}
    hit = {r["text"] for r in rs.load() if r["label"] == "맞음" and r["text"].startswith("•")
           and any(f.level == "fail" or checks.auto(f.id) == checks.HOLD for _, f in rs.findings(r))}
    assert hit <= need


def test_levels():
    assert checks.auto("validate.repeat.check") == checks.PASS and checks.auto("text.valuation") == checks.HOLD
    assert validate.note_holds({"price_warnings": ["코스피 이상치, 가격 유지"]}) == []
    assert validate.note_holds({"price_warnings": ["코스피 두 출처가 다름"]}) and validate.note_holds({"release_warnings": ["CPI 결과 확인 필요"]})
    assert not validate.note_holds({"release_warnings": ["CPI 결과 확인 필요 → 뺌"]})


@pytest.mark.parametrize("kind,text,want", [
    ("closing", "선물 거래는 이제 하루 남았습니다", "day_scope"), ("closing", "외국인은 열하루 연속 순매도했습니다", "text.kor_run"),
    ("closing", "• 국제유가는 84.52로 올랐습니다", "phrase.usd_unit_name"), ("closing", "• 수급을 확인해 두면 좋겠습니다", "phrase.advice_soft")])
def test_new_checks_catch_their_kind(kind, text, want):
    s = {"kind": kind, "as_of": "2026-12-28 16:00 KST"}
    t = f"🔔 제목\n{text if not text.startswith('•') else '인사입니다.'}\n\n👀 내일 체크포인트\n{text if text.startswith('•') else '• 수급을 봅니다'}"
    assert want in {f.id.replace("text.day_scope", "day_scope") for f in invariants.check(t, s) + validate.text_findings(t, s)}


def test_index_multiple_named_in_previous_sentence():
    assert valuation_checks("코스피는 저평가입니다. 12개월 선행 PER은 65배입니다")[0][0] == "쓰임 모름"
    assert not valuation_checks("코스피는 낮습니다. 삼성전자 PER은 65배입니다") and not valuation_checks("코스피는 낮습니다. 선행 PER은 11배입니다")


def test_overnight_word_after_kr_only_holiday():
    """국내만 쉰 다음 날: 코드가 쓰는 미국장 이름도 날짜로 (제목이 '간밤' 금지 검사에 걸려 보류되던 것)."""
    from datetime import date

    from kyungbun import basis
    thu = date(2027, 5, 6)                                                   # [임의] 수요일(5/5) 국내 휴장, 미국은 개장
    assert basis.us_session_label(date(2027, 5, 5), thu, kr_break=True) == "지난 수요일(5/5)"
    assert basis.us_session_label(date(2027, 5, 5), thu) == "간밤"


def test_fx_row_stays_out_of_release_section():
    s = json.loads((FIX / "snapshot_early.json").read_text(encoding="utf-8"))
    s["releases"] = [{"line": "미국 CPI 2.7% · 예상 2.8%"}]
    t = TemplateWriter()._kr(s, "flat", None)
    if "📢" in t:
        assert t.index("원/달러") < t.index("📢")


def test_prompt_has_checklist_and_did_not_grow():
    for kind, limit in (("closing", 2963), ("us_close", 2667)):           # 2027-01-01 바꾸기 전 글자 수에서 +3 까지
        p = slot_system(kind)
        assert "점검하고 고친 글만 낸다" in p and len(p) <= limit + 3


# ---------- 2027-01-01 배포 뒤 autofixcheck DM 에서 나온 것 (문장은 [실제: 그 DM], 스냅샷 값은 표시 없으면 [임의]) ----------
@pytest.mark.parametrize("actor,want", [("기관", "기관이"), ("외국인", "외국인이"), ("개인", "개인이"), ("기타법인(추정)", "기타법인(추정)이")])
def test_actor_particle_everywhere(actor, want):
    from kyungbun import josa
    from kyungbun.writer import turn_sentence
    t = turn_sentence({"actor": actor, "days": 10, "prev_side": "순매수", "side": "순매도"}, "장중 ")
    assert t.startswith(want + " ") and not josa.problems(t)
    assert josa.fix(f"{actor}가 {actor}는 {actor}를 {actor}와 {actor}로 ") == f"{want} {actor}은 {actor}을 {actor}과 {actor}으로 "
    assert josa.problems(f"코스피 속에 {actor}가 10거래일")
    assert josa.fix("기관가치 개인화") == "기관가치 개인화"


def test_right_numbers_are_not_called_wrong():
    s = {"kind": "closing", "kr_indexes": [{"name": "코스닥", "price": 779.11, "change_pct": 2.27}],                # [실제]
         "global_markets": [{"name": "필라델피아 반도체", "price": 9634.80, "change_pct": -1.94}]}                      # [실제]
    for ok in ("• 코스닥은 장중 🔽-0.41%에서 출발해 마감 🔺+2.27%까지 올랐고, 고점은 15:20에 나왔습니다.",
               "필라델피아 반도체 🔽-1.94%로 기술주 중심의 약세였습니다. 원/달러는 1,330.81원입니다."):
        assert not validate.check_numbers(ok, s), ok
    for bad in ("• 코스닥은 장중 🔽-0.41%에서 출발해 마감 🔺+2.72%까지 올랐습니다.", "• 코스닥 779.11 🔺+2.72%",
                "필라델피아 반도체 1,330.81 🔽-1.94%로 약세였습니다."):
        assert validate.check_numbers(bad, s), bad


def test_feature_keeps_the_cause():
    from kyungbun.writer import cause_only, feature_quality
    row = "• 한화솔루션 🔺+19.82% - 중국이 태양광 생산량을 조정한다고 발표하면서 국내 태양광 관련주가 함께 급등했습니다. (매일경제 마켓)"
    assert cause_only(row) == "• 한화솔루션 🔺+19.82% - 중국이 태양광 생산량을 조정한다고 발표 (매일경제 마켓)" and not feature_quality(cause_only(row))
    same = "• 삼성전자 🔺+2.00% - 2조원 규모 공급 계약을 체결했습니다 (한국경제)"                                            # [임의]
    assert cause_only(same) == same


def test_feature_line_is_trimmed_not_dropped(base):
    s, t = base
    row = "• 한화솔루션 🔺+19.82% - 중국이 태양광 생산량을 조정한다고 발표하면서 국내 태양광 관련주가 함께 급등했습니다. (매일경제 마켓)"
    r = autofix.run(put(t, row, head="🔥 오늘의 특징주"), s, "up")
    assert "한화솔루션 🔺+19.82% - 중국이 태양광 생산량을 조정한다고 발표 (매일경제 마켓)" in r.text


def test_particle_is_fixed_in_place(base):
    s, t = base
    r = autofix.run(put(t, "• 미국 10년물 금리는 0.8bp과 비슷하게 움직였습니다"), s, "up")
    assert "0.8bp와 비슷하게" in r.text and [x.why for x in r.steps] == ["조사"]


def test_bad_second_sentence_of_first_line_is_cut(base):
    s, t = base
    lines = t.split("\n")
    lines[1] = "😺📈 코스피가 " + next(x for x in lines if x.startswith("• 코스피 ")).split()[-1] + " 올랐습니다. 내일도 더 오를 것으로 예상됩니다."
    r = autofix.run("\n".join(lines), s, "up")
    assert not r.held and r.text.split("\n")[1] == lines[1].split(" 내일도")[0]


def test_code_first_line_tells_numbers_not_mood(base):
    s, t = base
    s["kind"], s["kr_indexes"] = "midday", [{"name": "코스피", "change_pct": -1.44}, {"name": "코스닥", "change_pct": 1.57}]      # [실제: 12/30 12:30]
    assert autofix._greetings(s, "down")[0] == "😿📉 코스피는 🔽-1.44%, 코스닥은 🔺+1.57%입니다."


def test_group_name_is_not_the_stock():
    import re as _re
    from kyungbun.validate import _name_pattern
    rx = _name_pattern("에코프로") + r"(?!\s?그룹)"
    assert not _re.search(rx, "에코프로그룹주도 함께 상승") and _re.search(rx, "에코프로 급등")


def test_forecast_without_subject():
    from kyungbun import phrases
    hit = lambda t: "forecast_bare" in {h.rule for h in phrases.check(t)}                                              # noqa: E731
    assert hit("내일도 더 오를 것으로 예상됩니다.") and hit("🐱 경분이 한마디: 거래가 줄었습니다. 곧 반등할 가능성이 큽니다.")
    assert not hit("• 키움증권 한지영: 다음 주 반등할 가능성이 큽니다 (한국경제)") and not hit("반도체가 오를 것으로 예상됩니다 (연합뉴스)")
    assert not [r["text"] for r in rs.load() if r["label"] == "맞음" and hit(r["text"])]
