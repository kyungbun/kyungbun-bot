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
    assert len(dropped) == 2 and all("관련성" in d for d in dropped)


def test_limit_after_filter():
    views = [{"name": str(i), "quote": "코스피 반등"} for i in range(6)]
    kept, _ = relevance.filter_views(views, SNAP, limit=4)
    assert len(kept) == 4


def test_english_word_boundary():
    assert relevance.why_unrelated({"quote": "PAI 정책"}, ["AI"]) is not None
    assert relevance.why_unrelated({"quote": "AI 투자 확대"}, ["AI"]) is None
