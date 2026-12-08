"""간밤 미국장 뉴스 점검 (2026-12-09 요청 1~3). 값 표시: [실제: 출처] / [임의]."""
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import sentlog, usnews, validate

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 9, 7, 45, tzinfo=KST)
# [실제: 12/9 07:45 아침 초안, 사용자 전달]
BAD_LINE = "• 테슬라는 합병 무산 소식에 10% 급락했고, 엔비디아도 6% 하락했습니다 (머니투데이)"
TEXT = "☀️ 12/9(수) 경분이 아침 브리핑\n🇺🇸 간밤 미국장 (12/8(화) 미국 종가 기준)\n• 나스닥 23,826.04 🔺+0.84%\n" + BAD_LINE


def test_last_us_close():
    assert usnews.last_us_close(NOW) == datetime(2026, 12, 9, 6, 0, tzinfo=KST)
    mon = datetime(2026, 12, 14, 7, 45, tzinfo=KST)              # 월요일 아침 → 금요일 장 마감(토 06:00)
    assert usnews.last_us_close(mon) == datetime(2026, 12, 12, 6, 0, tzinfo=KST)


def test_filter_news_cutoff_and_prev_links():
    rows = [
        {"title": "테슬라, 스페이스X 합병 논의 종료에 10% 급락", "source": "머니투데이", "link": "a",
         "published_ts": datetime(2026, 12, 8, 7, 10, tzinfo=KST).timestamp()},            # 12/7 미국장 기사 (발행 시각 [임의])
        {"title": "뉴욕증시, 기술주 반등에 나스닥 0.84%↑", "source": "이투데이", "link": "b",
         "published_ts": datetime(2026, 12, 9, 7, 47, tzinfo=KST).timestamp()},            # [실제: 뉴스 검색 12/9]
        {"title": "원달러 환율 1,320원대 출발", "source": "연합뉴스", "link": "c",
         "published_ts": datetime(2026, 12, 8, 23, 0, tzinfo=KST).timestamp()},            # 국내 기사 [임의] → 컷오프 없음
        {"title": "뉴욕증시 FOMC 경계", "source": "한경", "link": "d",
         "published_ts": datetime(2026, 12, 9, 6, 30, tzinfo=KST).timestamp()},            # 전날 아침에 쓴 링크 [임의]
    ]
    keep, notes = usnews.filter_news(rows, NOW, {"d"}, KST)
    assert [r["link"] for r in keep] == ["b", "c"]
    assert keep[0]["us_market"] and not keep[1].get("us_market")
    assert any("12/09 06:00 이전 기사" in n and "머니투데이" in n for n in notes)
    assert any("전날 아침" in n for n in notes)


def test_moves_fail_on_opposite_or_gap_and_warn_without_quote():
    # 실제 등락률 [임의: 작업 환경에서 야후 429 로 12/8 테슬라·엔비디아 시세 조회 못 함]
    q = {"테슬라": {"change_pct": 1.2, "session": "12/8(화)"}, "엔비디아": {"change_pct": 2.0, "session": "12/8(화)"}}
    fails, warns = usnews.check_moves(TEXT, {"kind": "morning", "us_stock_quotes": q})
    assert len(fails) == 2 and "테슬라 본문 -10.00%" in fails[0] and warns == []
    near = TEXT.replace(BAD_LINE, "• 엔비디아가 2.5% 올랐습니다 (이투데이)")
    assert usnews.check_moves(near, {"kind": "morning", "us_stock_quotes": q}) == ([], [])
    gap = TEXT.replace(BAD_LINE, "• 엔비디아가 5.5% 올랐습니다 (이투데이)")               # 같은 방향, 3.5%p 차이
    assert usnews.check_moves(gap, {"kind": "morning", "us_stock_quotes": q})[0]
    fails, warns = usnews.check_moves(TEXT, {"kind": "morning"})
    assert fails == [] and len(warns) == 2


def test_moves_only_us_section():
    q = {"엔비디아": {"change_pct": 2.0}}                                                    # [임의]
    text = "🎙 전문가 시각\n• 키움 한지영: 엔비디아는 올해 30% 올랐다 (이데일리)"           # 미국장 섹션 아님 [임의]
    assert usnews.check_moves(text, {"kind": "morning", "us_stock_quotes": q}) == ([], [])


def test_prev_morning_same_news_sentence(tmp_path):
    prev = "☀️ 12/8(화) 경분이 아침 브리핑\n" + BAD_LINE + "\n• 12/10(목) 04:00 FOMC 금리 결정 (D-2)"
    drafts = {"x": {"kind": "morning", "status": "published", "text": prev, "created_at": "2026-12-08T07:45:00+09:00"}}
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    prev_text = usnews.prev_morning_text(date(2026, 12, 9), p)
    assert prev_text == prev
    assert usnews.check_prev_morning(TEXT, prev_text)
    reworded = TEXT.replace(BAD_LINE, "• 테슬라는 합병 무산 소식에 10% 급락했고 엔비디아도 6% 하락 (머니투데이)")
    assert usnews.check_prev_morning(reworded, prev_text)                                # 조금 바꿔도 같은 문장
    today_ok = TEXT.replace(BAD_LINE, "• 뉴욕증시는 기술주 반등에 나스닥이 0.84% 올랐습니다 (이투데이)") + \
        "\n• 12/10(목) 04:00 FOMC 금리 결정 (D-1)"
    assert usnews.check_prev_morning(today_ok, prev_text) == []                          # 일정 줄은 대상 아님


def test_sentlog_links_by_kind():
    snap = {"news": [{"title": "뉴욕증시 기술주 반등 나스닥 상승", "source": "이투데이", "link": "b"}]}   # [임의]
    sent = sentlog.record(date(2026, 12, 9), "morning", "• 뉴욕증시는 기술주 반등에 나스닥 상승 (이투데이)", snap)
    assert sent["links_by_kind"]["morning"] == ["b"]


def test_validate_check_includes_moves():
    q = {"테슬라": {"change_pct": 1.2}, "엔비디아": {"change_pct": 2.0}}                     # [임의]
    fails = validate.check(TEXT, {"kind": "morning", "as_of": "2026-12-09 07:45 KST", "us_stock_quotes": q})
    assert any("미국 종목 등락률 불일치" in f for f in fails)


# [실제: 텔레그램 12/8 #94a1bc70 승인본] / [실제: 텔레그램 12/9 07:45 초안]
A_1208 = "• 테슬라는 스페이스X와의 합병 논의 무산 소식에 10.36% 급락했고, 엔비디아도 5.72% 내렸습니다 (CBC뉴스)"
B_1209 = "• 테슬라는 합병 무산 소식에 10% 급락했고, 엔비디아도 6% 하락했습니다 (머니투데이)"


def test_real_a_b_same_story():
    assert usnews.same_story(B_1209, A_1208)
    prev = "☀️ 12/8(화) 경분이 아침 브리핑\n🇺🇸 간밤 미국장\n" + A_1208
    today = "☀️ 12/9(수) 경분이 아침 브리핑\n🇺🇸 간밤 미국장\n" + B_1209
    fails = usnews.check_prev_morning(today, prev)
    assert len(fails) == 1 and "같은 기업·같은 사건" in fails[0]


def test_not_same_story():
    # 아래 문장들은 [임의]
    assert not usnews.same_story("• 엔비디아는 실적 기대에 3% 올랐습니다 (이투데이)", A_1208)        # 기업 조합 다름
    assert not usnews.same_story("• 테슬라와 엔비디아가 기술주 반등에 2% 안팎 올랐습니다 (이투데이)", A_1208)  # 사건 다름
    assert not usnews.same_story("• 테슬라와 엔비디아가 나란히 급락했습니다 (이투데이)", A_1208)       # 방향 단어만 겹침
    assert not usnews.same_story("• 뉴욕증시는 FOMC를 앞두고 상승했습니다 (이투데이)", A_1208)          # 기업 없음
