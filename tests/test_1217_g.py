"""12/17 [0]·[G] 피드백 (모의 테스트). 값 출처는 줄마다 [실제]/[임의]."""
from datetime import date

from kyungbun import closingctx as cc
from kyungbun import remarks


# [0] [F]6 수급과 지수 방향 인과 단정 → 이제 검증 실패
def test_flow_cause_caught():
    s1 = "오전 상승은 기관 순매수 +2,087억이 받친 모습입니다."                       # [실제: 12/17 10:00 한마디]
    s2 = "외국인 순매도와 기타법인 순매수의 차이가 지수 방향을 갈랐습니다."           # [실제: 12/16 12:30 한마디]
    for s in (s1, s2):
        assert any(p.startswith("수급 인과 단정") for p in remarks.tone_problems(s, []))
    # 함께 나타난 사실만 적은 문장 [임의] 은 통과
    assert remarks.tone_problems("코스피가 오르는 동안 기관은 2,087억 순매수했습니다.", []) == []
    assert remarks.tone_problems("외국인은 9거래일째 순매도입니다.", []) == []


# [G]5 기간이 다른 누적을 '같은 기간'으로
def test_same_period_mismatch():
    s = "외국인은 9거래일 연속 순매도였고, 같은 기간 기관은 4거래일 연속 순매수였습니다."   # 9·4거래일·'같은 기간' [실제: 12/17 마감], 나머지 [임의]
    assert any(p.startswith("기간 혼동") for p in remarks.tone_problems(s, []))
    ok = "외국인과 기관이 같은 기간 5거래일 연속 반대 방향이었습니다."                         # [임의]
    assert not any(p.startswith("기간 혼동") for p in remarks.tone_problems(ok, []))


# [G]6 기타법인 연속 기록: 금액 기준(5,000억) 없이 방향만
OTHER = {date(2026, 12, 7): 8918, date(2026, 12, 8): 9143, date(2026, 12, 9): 9492,   # [실제: 12/8·12/9·12/14 마감 발송본]
         date(2026, 12, 10): 9000, date(2026, 12, 11): 8900, date(2026, 12, 14): 8898,  # [임의] (합계는 12/15 [E] 테스트와 같음)
         date(2026, 12, 15): 8900, date(2026, 12, 16): 3000,                            # [임의]
         date(2026, 12, 17): 216}                                                       # [실제: 12/17 마감, 사용자 전달]


def _f(v):
    return {"KOSPI": {"개인(억원)": -1000.0, "외국인(억원)": -2000.0, "기관(억원)": 3000.0 - v,   # 3주체 [임의]
                      "기타법인 등(억원, 추정)": v}}


def test_other_streak_continues_with_small_amount():
    load = lambda d: _f(OTHER[d]) if d in OTHER else None                                   # noqa: E731
    out = cc.other_streak(date(2026, 12, 17), _f(216), load=load)["KOSPI"]
    assert out["days"] == 9                                 # 12/16 8거래일 [실제] → 12/17 9거래일
    assert out["text"].startswith("코스피 기타법인(추정) 9거래일 연속 순매수")
    assert "12/17 +216억" in out["text"]
    flip = cc.other_streak(date(2026, 12, 17), _f(-216), load=load)                          # 반대 방향이면 끊김 [임의]
    assert flip == {}
