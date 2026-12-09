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
    ok = "💱 원자재\n• 비트코인 45,872.46 🔺+6.63%\n🇰🇷 국내 지수\n• 코스피 5,241.55 🔽-5.01%"
    assert validate.check_numbers(ok, SNAP) == []
    bad = validate.check_numbers("• 비트코인 45,880.99 🔺+6.63%\n• S&P500 7,297.07 🔺+0.85%", SNAP)
    assert any("45,880.99" in f for f in bad) and any("+0.85%" in f for f in bad)


def test_one_to_one_daily_vs_weekly():
    """비트코인 일간이 다른 값인데 코스피 '주간' +6.63%와 숫자가 같아서 통과되던 버그."""
    snap = {**SNAP, "global_markets": [{"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 45872.46, "change_pct": 1.20}]}
    fails = validate.check_numbers("💱 원자재\n• 비트코인 45,872.46 🔺+6.63%", snap)
    assert fails == ["숫자 불일치: 비트코인(일간) +6.63% ≠ 데이터 +1.20%"]
    # 주간 섹션에서는 주간 값으로 비교
    assert validate.check_numbers("📊 지난주 성적표\n• 코스피 5,241.55 🔺+6.63%", SNAP) == []
    assert validate.check_numbers("📊 지난주 성적표\n• 코스피 5,241.55 🔽-5.01%", SNAP)   # 일간 값을 주간에 쓰면 실패


def test_arrow_sign():
    assert validate.check_numbers("🇰🇷 국내\n• 코스피 5,241.55 🔽5.01%", SNAP) == []         # 🔽 = 음수
    assert validate.check_numbers("🇰🇷 국내\n• 코스피 5,241.55 🔻-5.01%", SNAP) == []
    assert "부호 오류" in validate.check_numbers("🇰🇷 국내\n• 코스피 5,241.55 🔽+5.01%", SNAP)[0]
    assert validate.check_numbers("🇰🇷 국내\n• 코스피 5,241.55 🔺5.01%", SNAP)                # 🔺 = 양수 → 불일치


def test_stock_line_not_compared_to_index():
    snap = {**SNAP, "rankings": {"KOSPI 하락률 상위": [{"name": "삼성전자", "price": 186800.0, "change_pct": -1.06}]}}
    text = "🏢 대형주 흐름\n• 삼성전자 🔽-1.06% (코스피 하락 주도)\n🔥 특징주\n• 예시전자 🔺+12.30% 코스피 이전 상장 기대"
    assert validate.check_numbers(text, snap) == []
    assert validate.check_numbers("🏢 대형주\n• 삼성전자 🔽-2.06%", snap)                         # 종목끼리는 1:1 대조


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


QUOTE = ('한지영 키움증권 연구원은 "외국인 수급이 돌아오면 5,300선 회복도 가능하다"며 '
         '"다음 주 FOMC 결과에 따라 변동성이 커질 수 있다"고 말했다.')
EXP = {"expert_views": [{"firm": "키움증권", "name": "한지영", "quote": QUOTE, "source": "한국경제"}]}


def test_expert_line_matches_original():
    ok = "🎙 전문가 시각\n• 키움증권 한지영: 외국인 수급이 돌아오면 5,300선 회복 가능, 다음 주 FOMC 결과에 따라 변동성 우려 (한국경제)"
    assert validate.check_experts(ok, EXP) == []


def test_expert_line_changed_meaning_fails():
    f = validate.check_experts("• 키움증권 한지영: 5,400선 회복 전망 (한국경제)", EXP)
    assert any("원문에 없는 숫자 5400" in x for x in f)
    assert any("조건·가능성 표현이 빠짐" in x for x in f)
    assert any("시간 표현(다음 주)이 빠짐" in x for x in f)        # '다음 주'만 지우는 처리 금지
    f = validate.check_experts("• 키움증권 한지영: 코스피 하락 지속 가능성, 다음 주 FOMC 주목 (한국경제)", EXP)
    assert any("방향이 원문과 다름" in x for x in f)
    assert validate.check_experts("• 삼성증권 김예시: 관망 (매일경제)", EXP) == ["전문가 대조: 삼성증권 김예시 - 수집된 기사에 없는 사람"]


def test_time_words_per_slot():
    text = "🔔 마감시황\n출근길 무거운 마음 내려놓으세요.\n• 12/8(화) 🇺🇸 실적 (저녁, 미국 장 시작 전)"
    assert validate.check_time_words(text, "closing") == ["시간대에 맞지 않는 표현: '출근길' (오후 16:00, 장 마감 후 발송분)"]
    assert validate.check_time_words(text.replace("출근길 ", ""), "morning") == []    # • 일정 줄의 '저녁'은 제외


def test_block_basis_rejects_live_value_in_close_block():
    snap = {"global_markets": [{"symbol": "^VIX", "name": "VIX", "price": 20.0, "change_pct": 1.0, "basis": "실시간"},
                               {"symbol": "^GSPC", "name": "S&P500", "price": 6000.0, "change_pct": -1.0,
                                "basis": "미국 종가"}]}
    bad = "🇺🇸 지난 금요일(12/4) 미국장 (12/4(금) 미국 종가 기준)\n• S&P500 🔻 -1.00%\n• VIX 🔺 +1.00%"
    ok = "🇺🇸 미국장 (12/4(금) 미국 종가 기준)\n• S&P500 🔻 -1.00%\n\n⏱ 실시간 (12/7 07:40 기준)\n• VIX 🔺 +1.00%"
    assert any("시점 섞임" in f and "VIX" in f for f in validate.check_block_basis(bad, snap))
    assert validate.check_block_basis(ok, snap) == []


def test_expert_judge_used_instead_of_words():
    text = "• 키움증권 한지영: 외국인 수급이 돌아오면 5,300선 회복 가능, 다음 주 FOMC 결과에 따라 변동성 우려 (한국경제)"
    seen = []

    def judge(pairs):
        seen.extend(pairs)
        return {"한지영": {"same": False, "reason": "원문은 하락 우려 축소, 요약은 하락 전망"}}
    f = validate.check_experts(text, EXP, judge)
    assert seen and seen[0]["quote"] and seen[0]["summary"].startswith("외국인")
    assert any("Claude 판정" in x for x in f)

    def broken(pairs):
        raise TimeoutError
    f = validate.check_experts(text, EXP, broken)
    assert any("단어 규칙으로" in x for x in f) and not any("뜻이 원문과 다름" in x for x in f)


def test_claude_judge_parses_and_caches():
    from types import SimpleNamespace
    from kyungbun.writer import ClaudeWriter
    calls = []

    def create(**kw):
        calls.append(kw)
        txt = '결과:\n{"results": [{"i": 0, "same": false, "reason": "방향 반대"}]}'
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=txt)], stop_reason="end_turn")
    w = ClaudeWriter.__new__(ClaudeWriter)
    w.model, w.effort = "m", "medium"
    w.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    pairs = [{"name": "한지영", "quote": "하락 우려 축소", "summary": "하락 전망"}]
    assert w.judge_experts(pairs) == {"한지영": {"same": False, "reason": "방향 반대"}}
    assert w.judge_experts(pairs)["한지영"]["same"] is False and len(calls) == 1      # 캐시


def test_forecast_values_have_no_arrows():
    from kyungbun.writer import normalize_arrows
    line = "• 12/10(목) 22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 -0.1%·3.7%, 이전 0.4%·3.7%)"
    assert normalize_arrows(line) == line
    assert normalize_arrows("• CPI (예상 🔽-0.1%, 이전 🔺+0.4%)") == "• CPI (예상 -0.1%, 이전 +0.4%)"
    assert normalize_arrows("• 코스피 5,000 -1.20% (예상 -0.1%)") == "• 코스피 5,000 🔽-1.20% (예상 -0.1%)"
    assert validate.check_forecast_arrows("• CPI (예상 🔽-0.1%)")
    assert validate.check_forecast_arrows(line) == []


def test_old_fed_chair_name_warns_and_calendar_uses_title():
    # 12/10 아침: 일정에 '파월 의장 기자회견'으로 나감 [실제: 텔레그램 #5c9ee3f6], 현재 의장 = 케빈 워시 [실제: 사용자 확인]
    from kyungbun import validate
    from kyungbun.sources import econcal
    snap = {"people": {"fed_chair": "케빈 워시"}}
    assert validate.person_warnings("• 04:30 🇺🇸 파월 의장 기자회견", snap)
    assert validate.person_warnings("• 04:30 🇺🇸 연준 의장 기자회견", snap) == []
    names = {pat: name for c, pat, name in econcal.KEY_EVENTS if c == "United States"}
    assert names[r"^FOMC Press Conference$"] == "연준 의장 기자회견"
    import re
    speaks = next(n for p, n in names.items() if re.search(p, "Fed Chair Warsh Speaks"))
    assert speaks == "연준 의장 발언" and re.search(next(p for p, n in names.items() if n == speaks), "Powell Speaks")
