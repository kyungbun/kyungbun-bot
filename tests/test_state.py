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
