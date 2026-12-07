"""발송 전 검증 체크리스트."""
from kyungbun import validate

SNAP = {"as_of": "2026-12-07 07:45 KST", "as_of_ts": 1796597100.0,
        "global_markets": [{"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 45872.46, "change_pct": 6.63},
                           {"symbol": "^GSPC", "name": "S&P500", "price": 7297.07, "change_pct": -0.01}],
        "kr_previous_close": [{"code": "KOSPI", "name": "코스피", "price": 5241.55, "change_pct": -5.01}],
        "last_week": [{"symbol": "^KS11", "name": "코스피", "price": 5241.55, "change_pct": 6.63, "basis": "종가, 1주 전 대비"},
                      {"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 45880.91, "change_pct": -19.6,
                       "basis": "실시간, 7일 전 대비"}],
        "news": [], "expert_views": []}


def test_numbers_must_match_snapshot():
    ok = "• 비트코인 45,872.46 🔺+6.63%\n• 코스피 5,241.55 🔽-5.01%"
    assert validate.check_numbers(ok, SNAP) == []
    bad = validate.check_numbers("• 비트코인 45,880.99 🔺+6.63%\n• S&P500 7,297.07 🔺+0.85%", SNAP)
    assert any("45,880.99" in f for f in bad) and any("+0.85%" in f for f in bad)


def test_week_vs_day_snapshot_mismatch():
    assert any("비트코인" in f for f in validate.check_week_vs_day(SNAP))


def test_dates_and_cleanliness():
    assert validate.check_dates("📅 12/10(목) 04:00 FOMC", 2026) == []
    assert validate.check_dates("📅 12/11(목) FOMC", 2026, 12) == ["날짜/요일 불일치: 12/11(목) → 실제 금요일"]
    assert validate.check_dates("1/4(월) 신년", 2026, 12) == []          # 연초는 다음 해로 봄
    assert validate.check_cleanliness("🔥 특징주\n• 근거 있는 종목 없음으로 생략")


def test_old_news_flagged():
    snap = {**SNAP, "news": [{"title": "옛날 기사", "published_ts": SNAP["as_of_ts"] - 50 * 3600}]}
    assert validate.check_news_age(snap) and validate.check_news_age(SNAP) == []


def test_short_name_not_confused():
    snap = {"global_markets": [{"symbol": "GC=F", "name": "금", "price": 3796.8, "change_pct": 0.36}]}
    text = "• 12/11(금) 코스트코 실적 (예상 EPS $4.88)\n• 미국 FOMC 금리 결정 (예상 4.25%)\n• 금 3,796.80 🔺+0.36%"
    assert validate.check_numbers(text, snap) == []
    assert validate.check_numbers("• 금 3,700.00 🔺+0.36%", snap)
