"""작성 직후 본문 다듬기 (2027-01-01 정비 [C], kyungbun/tidy.py). 모의 테스트: 숫자 모두 [임의]."""
import json

from kyungbun import remarks, slots, tidy, validate, writer
from tests.test_facts import answer, closing, writer_with

SNAP = {"kind": "midday", "as_of": "2026-12-29 12:30 KST"}


def test_third_time_is_removed():
    t = ("🕧 제목\n외국인이 -3,000억 순매도입니다.\n\n💰 코스피 수급\n• 외국인 -3,000억\n• 기관 +2,000억\n\n"
         "👀 오후장 체크포인트\n• 외국인 -3,000억 순매도가 오후에도 이어지는지 확인할 부분입니다.\n• 기관 +2,000억 순매수가 오후에 이어지는지 볼 지점입니다.\n\n🐱 경분이 한마디: 조용했습니다.")
    out, notes = tidy.run(t, SNAP)
    assert "• 외국인 -3,000억 순매도가" not in out and "• 외국인 -3,000억\n" in out        # 문장만 지우고 숫자 줄은 그대로
    assert "기관 +2,000억 순매수가" in out and len(notes) == 1                             # 두 번째까지는 둠
    assert any("세 번" in w for w in validate.warnings(t, dict(SNAP))) and not any("세 번 이상" in w for w in validate.warnings(out, dict(SNAP)))


def test_new_fact_in_sentence_is_kept():
    body = "코스피는 +1.20%입니다.\n\n📊 국내 지수\n• 코스피 5,000.00 +1.20%\n• 코스닥 900.00 +0.50%"
    assert tidy.stale("코스피는 +1.20% 올랐습니다.", body, SNAP)
    assert not tidy.stale("코스피(+1.20%)의 상승 폭은 코스닥(+0.50%)의 2.4배입니다.", body, SNAP)


def test_schedule_title_when_all_rows_are_other_days():
    s = {"kind": "us_close", "as_of": "2026-12-29 07:18 KST"}
    head = "제목\n인사\n\n📅 오늘 일정\n"
    assert "📅 다가오는 일정\n• 12/30" in tidy.run(head + "• 12/30(수) 04:00 FOMC 의사록\n\n끝", s)[0]
    assert "📅 오늘 일정" in tidy.run(head + "• 22:30 미국 지표\n• 12/30(수) 04:00 FOMC 의사록\n\n끝", s)[0]


def test_failed_schedule_note_is_kept():
    t = "제목\n인사\n\n📅 일정\n• 일정을 불러오지 못했습니다\n\n끝"
    assert tidy.run(t, SNAP) == (t, [])


def test_bad_headline_twice_becomes_code_greeting():
    s = closing(investor_flows={}, today_events=[], tomorrow_events=[])
    w = writer_with({**answer({"id": "c1", "text": "코스피({c1.1})와 코스닥({c1.2})은 오늘 반대 방향이었습니다."}),
                     "headline": "이후 수급에 따라 달라질 수 있습니다."})
    text = w.write(s, "flat")
    assert "달라질" not in text and len(w.prompts) == 2 and any("전망 꼬리" in n for n in s["slot_notes"])


def test_remark_used_twice_in_body_is_not_a_candidate():
    """헤드라인·지수 줄에 두 번 나온 등락률만 되풀이하는 한마디는 고르지 않음."""
    s = closing(investor_flows={}, intraday_path={"KOSPI": {"text": "코스피: 마감 🔺+1.20%"}, "KOSDAQ": {"text": "코스닥: 마감 🔽-0.50%"}})
    text = writer.TemplateWriter().write(s, "flat")
    assert remarks.extract(text) in remarks.POOL["flat"] and tidy.third_times(text, s) == []


def test_us_kinds_use_the_same_checks():
    t = "🌙 제목\n인사\n\n📅 오늘 밤 일정\n• 지수가 조용히 움직였습니다.\n\n🐱 경분이 한마디: 조용했습니다."
    assert any("일정 섹션" in x for x in validate.check(t, {"kind": "us_pre", "as_of": "2026-12-29 22:30 KST"}))


def test_checkpoint_instruction_names_what_is_needed():
    assert "일정 이름" in slots.SPEC["morning"]["checkpoints"] and json.dumps(slots.LIMIT)
