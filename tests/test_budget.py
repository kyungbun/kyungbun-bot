"""12/10 크레딧 잔액 기준점·판정 모델 (값 표시: [실제: 출처] / [임의])."""
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import usage
from kyungbun.writer import ClaudeWriter

KST = ZoneInfo("Asia/Seoul")
BUDGET = {"anchor_usd": 2.33, "anchor_at": "2026-12-10T13:05:00+09:00", "alert_below_usd": 1.0}  # [실제: Anthropic 메일 12/10 13:05]


def _e(ts, usd, purpose="작성 morning", inp=0, out=0):
    return {"ts": ts, "usd": usd, "purpose": purpose, "input": inp, "output": out}


def test_balance_after_anchor_only():
    # 기록 비용 [임의]
    ent = [_e("2026-12-10T07:45:00+09:00", 0.50), _e("2026-12-10T16:00:00+09:00", 0.20),
           _e("2026-12-11T07:45:00+09:00", 0.30)]
    b = usage.balance(BUDGET, datetime(2026, 12, 11, 8, 0, tzinfo=KST), ent)
    assert round(b["spent"], 2) == 0.50 and round(b["balance"], 2) == 1.83      # 기준 이전 0.50 은 빼지 않음
    assert round(b["per_day"], 2) == 0.50 and round(b["days_left"], 1) == 3.7   # (0.70 + 0.30) / 2일
    assert not b["low"] and "추정 잔액: $1.83" in usage.balance_line(b)


def test_low_balance_alert_once_a_day():
    ent = [_e("2026-12-10T14:00:00+09:00", 1.40)]                               # [임의]
    b = usage.balance(BUDGET, datetime(2026, 12, 10, 15, 0, tzinfo=KST), ent)
    assert b["low"] and "⚠️ $1 미만" in usage.balance_line(b)
    assert usage.should_alert(b, date(2026, 12, 10)) is True
    assert usage.should_alert(b, date(2026, 12, 10)) is False                    # 같은 날 두 번 안 함
    assert usage.should_alert(b, date(2026, 12, 11)) is True


def test_judge_projection_reprices_only_judge_calls():
    # 토큰 수 [임의]: 판정 입력 100,000 · 출력 10,000 → Sonnet 5.5 $0.30, Haiku 5.5 $0.015
    ent = [_e("2026-12-10T07:45:00+09:00", 0.40),
           _e("2026-12-10T07:46:00+09:00", 0.30, "전문가 판정", 100_000, 10_000)]
    pj = usage.judge_projection(ent, now=datetime(2026, 12, 10, 20, 0, tzinfo=KST))
    assert pj["days"] == 1 and round(pj["before"], 3) == 0.70 and round(pj["after"], 3) == 0.415


def test_haiku_judge_has_no_server_fallback():
    calls = []

    def create(**kw):
        calls.append(kw)
        txt = '{"results": [{"i": 0, "relevant": true, "reason": "지수 전망"}]}'
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=txt)], stop_reason="end_turn", model=kw["model"])
    w = ClaudeWriter.__new__(ClaudeWriter)
    w.model, w.effort, w.judge_model = "claude-sonnet-5-5", "medium", "claude-haiku-5-5"
    w.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    assert w.judge_relevance([{"firm": "키움증권", "name": "한지영", "quote": "코스피 반등"}], "코스피")[0]["relevant"]
    assert calls[0]["model"] == "claude-haiku-5-5" and "fallbacks" not in calls[0] and "betas" not in calls[0]
