"""12/16 [F] 피드백 (모의 테스트). 값 출처는 줄마다 [실제]/[임의]."""
import pytest

from kyungbun import aiguard, remarks


# 1) '~는 편이 정확합니다' 권유 어미
def test_pyeoni_advice_caught():
    s = "수급과 지수를 함께 보는 편이 정확합니다."     # '함께 보는 편이 정확합니다' [실제: 12/16 마감 한마디], 앞말 [임의]
    assert any(p.startswith("권유 어미") for p in remarks.tone_problems(s, []))
    assert remarks.tone_problems("외국인은 월초에 매수하는 편입니다.", []) == []          # 서술 '편입니다' [임의] 는 통과


# 2) AI 금지 모드
def test_no_ai_blocks_every_claude_request(monkeypatch):
    from kyungbun.writer import ClaudeWriter
    monkeypatch.setenv("KYUNGBUN_NO_AI", "1")
    monkeypatch.setattr(aiguard, "calls", 0)
    monkeypatch.setattr(aiguard, "skipped", [])
    w = ClaudeWriter("sk-test-dummy", "claude-sonnet-5-5")                                 # 키는 [임의] 더미, 요청 안 나감
    sent = []
    monkeypatch.setattr(w.client.beta.messages, "create", lambda **k: sent.append(k))
    with pytest.raises(aiguard.AIBlocked):
        w.judge_relevance([{"quote": "x", "title": "y"}], "ctx")
    assert sent == [] and aiguard.calls == 0 and aiguard.skipped
    assert aiguard.summary().startswith("[Claude 호출] 0회 (AI 금지 모드)")


def test_expert_relevance_skipped_in_no_ai(monkeypatch):
    from datetime import datetime
    from kyungbun import collect, relevance
    from kyungbun.sources import experts
    monkeypatch.setenv("KYUNGBUN_NO_AI", "1")
    monkeypatch.setattr(aiguard, "skipped", [])
    got = {}
    monkeypatch.setattr(experts, "collect", lambda *a, **k: ([], []))

    def fake_filter(rows, snap, limit, judge):
        got["judge"] = judge
        return rows, []
    monkeypatch.setattr(relevance, "filter_views", fake_filter)

    class S:
        naver_client_id, naver_client_secret, anthropic_api_key, claude_model = "id", "sec", "sk-test-dummy", "m"
        raw = {"experts": {}}
    collect._experts(S(), "morning", [], datetime(2026, 12, 16, 7, 45), 18, snap={})
    assert "judge" in got and got["judge"] is None and any("전문가 관련성" in s for s in aiguard.skipped)


def test_postcheck_env_no_ai(monkeypatch):
    from kyungbun import postcheck
    seen = {}

    class R:
        returncode, stdout, stderr = 0, "ok", ""
    monkeypatch.setattr(postcheck.subprocess, "run", lambda *a, **k: (seen.update(k["env"]), R())[1])
    postcheck.run(["check"])
    assert seen["KYUNGBUN_NO_AI"] == "1" and seen["KYUNGBUN_READONLY"] == "1"


# 7) 본문 중복 의심 좁힘
BODY = "🏛 코스피 기타법인(추정) 6거래일 연속 순매수, 누적 +3조\n📈 장중 흐름\n• 코스피: 마감 +1.20% (장중 저점 -0.80%)"    # [임의]


def test_body_overlap_only_pure_repeat():
    assert remarks.body_overlap("기타법인 6거래일 연속 매수가 이어진 하루였습니다.", BODY)                       # 숫자 다 본문 + 새 사실 없음 [임의]
    assert remarks.body_overlap("코스피와 코스닥이 13:31 같은 시각에 저점을 찍었습니다.", BODY) == []           # 새 시각·관계 ('13:31 동시 저점' [실제: 12/15 마감 관점])
    assert remarks.body_overlap("기타법인 매수가 6거래일째지만 지수는 외국인 매도와 반대로 움직였습니다.", BODY) == []  # 관계 표현
    assert remarks.body_overlap("기타법인 7거래일 연속 매수입니다.", BODY) == []                                 # 본문에 없는 숫자


# 8) 전환 줄 괄호
def test_turn_line_no_korean_days():
    from datetime import date
    from kyungbun import closingctx as cc
    today = {"KOSPI": {"외국인(억원)": 661.0, "기관(억원)": -100.0, "개인(억원)": -500.0}}                  # [실제: 12/10 외국인 +661억], 나머지 [임의]
    prev = {"KOSPI": {"외국인(억원)": -5000.0, "기관(억원)": 100.0, "개인(억원)": 500.0}}                 # [임의]
    t = [x for x in cc.flow_turns(date(2026, 12, 16), today, load=lambda d: prev) if x["actor"] == "외국인"][0]["text"]
    assert "거래일 연속 순매도" in t and "(" not in t.split("연속")[0]
