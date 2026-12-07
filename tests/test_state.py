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
