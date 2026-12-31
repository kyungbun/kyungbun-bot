"""하루 상태 파일: 아침 전일 종가를 하루 종일 같은 기준으로."""
from datetime import date

from kyungbun import state


def test_prev_close_saved_and_reused():
    day = date(2026, 12, 7)
    state.update(day, prev_close={"KOSPI": 5241.55})
    rows = [{"code": "KOSPI", "name": "코스피", "price": 5223.94, "change": -10.0, "change_pct": -0.19}]
    warnings = state.apply_prev_close(rows, state.load(day)["prev_close"])
    assert rows[0]["change"] == -17.61 and rows[0]["change_pct"] == -0.34 and rows[0]["prev_close"] == 5241.55
    assert warnings and "코스피" in warnings[0]


def test_prev_close_from_indexes():
    assert state.prev_close_from_indexes([{"code": "KOSDAQ", "price": 700.0, "change": -7.27}]) == {"KOSDAQ": 707.27}


def test_flow_check_four_investors():
    from kyungbun.sources import naver
    # 12/7 실제와 비슷한 형태: 3주체 모두 순매도 → 나머지(기타법인 등)가 크게 순매수
    f = {"개인(억원)": -6.0, "외국인(억원)": -5881.0, "기관(억원)": -3036.0}
    c = naver.check_flows(f)
    assert c["ok"] and c["estimated"] and c["note"] == "기타법인 등 8,923억 순매수(추정)"
    assert f["기타법인 등(억원, 추정)"] == 8923
    # 4주체 값이 따로 있으면 합이 0 근처인지 검사
    bad = naver.check_flows({"개인(억원)": 100.0, "외국인(억원)": -50.0, "기관(억원)": -40.0, "기타법인(억원)": 500.0})
    assert not bad["ok"] and "4주체" in bad["warning"]
    good = naver.check_flows({"개인(억원)": 100.0, "외국인(억원)": -50.0, "기관(억원)": -40.0, "기타법인(억원)": -10.0})
    assert good["ok"] and good["note"] is None


def test_ten_year_in_bp(monkeypatch):
    from kyungbun import writer
    from kyungbun.sources import yahoo
    monkeypatch.setattr(yahoo, "quote", lambda s: {"price": 4.15, "prev_close": 4.10, "change": 0.05,
                                                   "change_pct": 1.22, "market_time": None})
    rows, _ = yahoo.quotes([("^TNX", "미국 10년물 금리")])
    assert rows[0]["change_bp"] == 5.0 and rows[0]["change_pct"] is None
    assert writer._fmt_row(rows[0]) == "4.15%"                      # 기준 날짜를 모르면 변동폭을 쓰지 않음 (2027-01-01 [G]3)
    assert writer._fmt_row({**rows[0], "base_date": "2026-12-24"}) == "4.15% (🔺+5.0bp · 12/24(목) 미국 종가 대비)"


def test_internal_phrases_and_empty_sections_removed():
    from kyungbun import writer
    text = ("🔔 12/7(월) 경분이 마감시황\n😌 차분한 하루였습니다.\n\n📊 지수 마감 (12/7 종가 기준)\n• 코스피 5,223.94 🔽-0.34%\n\n"
            "🔥 오늘의 특징주\n• 근거 있는 종목 없음으로 생략\n\n🗣 전문가 코멘트\n\n💬 경분이 해석: 숨 고르기입니다.\n\n"
            + writer.DISCLAIMER)
    out = writer.finalize(text)
    assert "특징주" not in out and "전문가 코멘트" not in out and "생략" not in out
    assert "📊 지수 마감" in out and out.startswith("🔔") and "경분이 해석" in out and out.endswith(writer.DISCLAIMER)


def test_one_line_info_section_kept():
    from kyungbun import writer
    out = writer.finalize("🔔 제목\n\n🏛 코스피 기타법인 등 8,923억 순매수(추정)\n\n📅 오늘 일정 (12/7 기준)\n\n끝 인사입니다.")
    assert "8,923억" in out and "오늘 일정" not in out


def test_prev_close_before_and_after_open():
    rows = [{"code": "KOSPI", "price": 5241.55, "change": -276.4, "traded_at": "2026-12-04T15:30:00+09:00"}]
    assert state.prev_close_from_indexes(rows, date(2026, 12, 7)) == {"KOSPI": 5241.55}     # 아침: 금요일 종가 그대로
    rows = [{"code": "KOSPI", "price": 5223.94, "change": -17.61, "traded_at": "2026-12-07T16:44:23+09:00"}]
    assert state.prev_close_from_indexes(rows, date(2026, 12, 7)) == {"KOSPI": 5241.55}     # 장중·장후: 지금가-등락폭
