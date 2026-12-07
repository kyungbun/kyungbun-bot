from kyungbun import relevance

SNAP = {"this_week_events": [{"date": "2026-12-10", "weekday": "목",
                              "items": ["04:00 🇺🇸 FOMC 금리 결정", "🇺🇸 어도비 실적 (장 마감 후)", "10:30 🇨🇳 무역수지"]}],
        "us_last_session": {"sectors": [{"name": "필라델피아 반도체", "change_pct": -2.0}]}}


def test_keeps_market_sector_and_event_comments():
    views = [{"firm": "키움증권", "name": "A", "quote": "외국인 매도가 진정되면 반등 가능"},
             {"firm": "삼성증권", "name": "B", "quote": "HBM 수요는 견조하다"},
             {"firm": "NH투자증권", "name": "C", "quote": "어도비 가이던스가 소프트웨어 투자심리를 좌우할 것"},
             {"firm": "KB증권", "name": "D", "quote": "노후 대비는 연금저축 계좌부터 챙기는 게 좋다", "headline": "은퇴 설계 팁"},
             {"firm": "하나증권", "name": "E", "quote": "서울 아파트 매매가는 내년에도 오를 것"}]
    kept, dropped = relevance.filter_views(views, SNAP)
    assert [v["name"] for v in kept] == ["A", "B", "C"]
    assert dropped[0] == "전문가 관련성 필터: 후보 5명 → 통과 3명 (단어 규칙)"
    assert len(dropped) == 3 and all("관련성" in d for d in dropped)


def test_limit_after_filter():
    views = [{"name": str(i), "quote": "코스피 반등"} for i in range(6)]
    kept, _ = relevance.filter_views(views, SNAP, limit=4)
    assert len(kept) == 4


def test_english_word_boundary():
    assert relevance.why_unrelated({"quote": "PAI 정책"}, ["AI"]) is not None
    assert relevance.why_unrelated({"quote": "AI 투자 확대"}, ["AI"]) is None


IPO = {"firm": "흥국증권", "name": "최종경", "headline": "공모주로 몰리는 돈…'IPO 풍선효과'",
       "quote": "코스닥 상장 예정 기업들의 수요예측에 자금이 몰리는 IPO 풍선효과가 이어지고 있다"}


def test_ipo_comment_passes_words_but_claude_drops_it(caplog):
    import logging
    views = [{"firm": "키움증권", "name": "A", "quote": "외국인 매도가 진정되면 코스피 반등 가능"}, IPO]
    kept, _ = relevance.filter_views(views, SNAP)
    assert [v["name"] for v in kept] == ["A", "최종경"]           # 단어 규칙만으로는 '코스닥' 때문에 통과
    seen = {}

    def judge(vs, context):
        seen["context"] = context
        return {i: {"relevant": v["name"] != "최종경", "reason": "공모주 시장 얘기, 오늘 지수와 무관"} for i, v in enumerate(vs)}
    with caplog.at_level(logging.INFO, logger="kyungbun.relevance"):
        kept, audit = relevance.filter_views(views, SNAP, judge=judge)
    assert [v["name"] for v in kept] == ["A"]
    assert audit[0] == "전문가 관련성 필터: 후보 2명 → 통과 1명 (단어 규칙 + Claude 판정)"
    assert any("최종경" in a and "Claude 판정" in a for a in audit)
    assert "FOMC" in seen["context"]
    assert "후보 2명 → 통과 1명" in caplog.text                    # 필터가 실제로 돌았는지 로그로 확인


def test_judge_failure_falls_back_to_words():
    def broken(vs, context):
        raise TimeoutError
    kept, audit = relevance.filter_views([IPO], SNAP, judge=broken)
    assert kept == [IPO] and "Claude 판정 실패: TimeoutError" in audit[0]


def test_morning_collect_actually_runs_filter(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from kyungbun import collect
    from kyungbun.sources import experts
    calls = []
    monkeypatch.setattr(experts, "collect", lambda *a, **k: ([IPO, {"firm": "키움증권", "name": "A", "quote": "코스피 반등"}], []))
    real = relevance.filter_views
    monkeypatch.setattr(relevance, "filter_views", lambda *a, **k: calls.append(1) or real(*a, **k))
    s = SimpleNamespace(naver_client_id="x", naver_client_secret="y", raw={}, anthropic_api_key="", claude_model="m")
    snap = dict(SNAP)
    rows = collect._experts(s, "morning", [], datetime(2026, 12, 7, 7, 40), 16, snap=snap)
    assert calls == [1] and snap["expert_audit"][0].startswith("전문가 관련성 필터: 후보 2명")
    assert collect._experts(s, "midday", [], datetime(2026, 12, 7, 12, 30), 6) and calls == [1]   # 아침만
