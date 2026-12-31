"""말투(고양이 말투 제거)와 '경분이 한마디' 반복 방지 테스트."""
import json
import random
from pathlib import Path

from kyungbun import remarks
from kyungbun.writer import ClaudeWriter, TemplateWriter

FIX = Path(__file__).parent / "fixtures"


def snap(kind):
    return json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))


def test_template_has_no_cat_speech_and_has_remark():
    for kind in ("morning", "early", "midday", "closing", "weekly"):
        for mood in ("up", "down", "flat"):
            text = TemplateWriter().write(snap(kind), mood)
            assert "다옹" not in text and "츄르" not in text
            assert remarks.MARK in text


def test_template_remarks_do_not_repeat():
    s = {**snap("closing"), "kr_indexes": []}                       # 사실 후보가 없을 때만 문장 모음 (2027-01-01 [B])
    seen = [remarks.extract(TemplateWriter().write(s, "down")) for _ in range(len(remarks.POOL["down"]))]
    assert len(set(seen)) == len(remarks.POOL["down"])          # 모음을 다 쓸 때까지 겹치지 않음
    assert all(s in remarks.POOL["down"] for s in seen)


def test_pick_falls_back_to_oldest_when_all_used():
    for line in remarks.POOL["up"]:
        remarks.add(line)
    assert remarks.pick("up", random.Random(1)) == remarks.POOL["up"][0]


def test_extract_and_recent():
    text = "본문\n\n🐱 경분이 한마디: 흔들리는 날도 지나갑니다.\n오늘도 고생 많으셨습니다.\n\n⚠️ 정보 제공 목적이며 투자 권유가 아닙니다."
    assert remarks.extract(text) == "흔들리는 날도 지나갑니다. 오늘도 고생 많으셨습니다."
    assert remarks.extract("한마디 없음") == ""
    remarks.add("A"); remarks.add("B"); remarks.add("A")
    assert remarks.recent() == ["B", "A"]


def test_prompt_rules_and_recent_remarks():
    from kyungbun import slots
    p, _ = slots.prompt(snap("closing"), "down", ["어제 쓴 한마디입니다."])
    assert "- 어제 쓴 한마디입니다." in p and "대표 대사" not in p and "다옹" not in p
    from kyungbun.writer import SYSTEM_PROMPT
    assert "고양이 말투" in SYSTEM_PROMPT and "같은 끝맺음" in SYSTEM_PROMPT and "사실 후보" in SYSTEM_PROMPT
    # 12/13 규칙 9: 원칙만 (감정 짐작·권유 금지, 분위기별 감정 공식 없음), 예시 구절 없음
    assert "감정·마음·기분을 짐작" in SYSTEM_PROMPT and "감정 공식을 따르지 않는다" in SYSTEM_PROMPT
    for old in ("위로와 격려", "쉬어가는 것도 괜찮다", "세워 둔 원칙", "버티면 지나간다", "여러분의 성공 투자를 응원합니다"):
        assert old not in SYSTEM_PROMPT


def test_claude_writer_sends_and_stores_recent(monkeypatch):
    remarks.add("지난번 한마디입니다.")
    w = ClaudeWriter.__new__(ClaudeWriter)
    sent = {}

    def fake_ask(prompt, purpose="", system=None):
        sent["prompt"] = prompt
        return ('{"headline": "코스피가 내렸습니다.", "remark": {"id": "c3", '
                '"text": "지난 거래일에는 코스피({c3.1})와 코스닥({c3.2})이 반대 방향으로 움직였습니다."}}')

    w._ask = fake_ask
    w.write(snap("morning"), "down")
    assert "지난번 한마디입니다." in sent["prompt"]
    assert remarks.recent()[-1] == "지난 거래일에는 코스피(🔽-0.42%)와 코스닥(🔺+0.15%)이 반대 방향으로 움직였습니다."


def test_alert_text_is_plain():
    from kyungbun import alerts
    st = alerts.load_state("2026-12-07", Path(remarks.FILE).parent / "s.json")
    msgs = alerts.evaluate(st, [{"code": "KOSPI", "price": 5000.0, "change_pct": -2.4}],
                           {"price": 1400.0, "change": 12.0}, {"index_move_pct": 2, "fx_move_won": 10, "max_per_day": 3}, "10:00")
    assert msgs and all("다옹" not in m for m in msgs) and "하락하고 있습니다" in msgs[0]
