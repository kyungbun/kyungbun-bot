"""12/13 [2]: 여러 줄 지표(같은 지표 행 2개 이상) G1 대기 20분, 한 줄 지표 6분, 모든 줄 통과 시 바로 발송.
값은 모두 [임의] (G1 판정 구조만 봄)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from kyungbun import flash

KST = ZoneInfo("Asia/Seoul")
K = datetime(2026, 12, 10, 22, 30, tzinfo=KST)                    # [임의 시각]
C = flash.DEFAULTS


def _row(actual, label=""):
    return {"actual": actual, "consensus": "0.2%", "previous": "0.3%", "label": label}


def _g(name, rows, sources):
    item = {"name": name, "kst": K, "rows": rows}
    return {"item": item, "rows": rows, "sources": sources, "labels_ok": True}


def test_wait_for():
    cpi = {"name": "미국 소비자물가지수(CPI)", "rows": [{}, {}]}
    claims = {"name": flash.CLAIMS, "rows": [{}, {}]}               # 계속 청구는 보조 줄 → 한 줄 취급
    one = {"name": "미국 실업률", "rows": [{}]}
    assert flash.wait_for([cpi], C) == 20
    assert flash.wait_for([claims], C) == 6
    assert flash.wait_for([one], C) == 6
    assert flash.wait_for([one, cpi], C) == 20                     # 같은 시각 묶음에 여러 줄 지표가 있으면 20분


def test_gates_pending_until_20_for_multi_row():
    rows = [_row("3.7%", "전년비"), _row("0.2%", "전월비")]
    g = _g("미국 근원 소비자물가지수(CPI)", rows, [["뉴스핌"], []])     # 전월비 두 번째 출처 아직 없음
    for m, want in ((6, True), (19, True), (20, False)):
        _, pending = flash.gates([g], "", C, K + timedelta(minutes=m))
        assert pending is want, m
    g1 = _g("미국 실업률", [_row("4.4%")], [[]])
    _, pending = flash.gates([g1], "", C, K + timedelta(minutes=6))
    assert pending is False                                          # 한 줄 지표는 6분에 검수 요청


def test_all_rows_pass_no_wait():
    rows = [_row("3.7%", "전년비"), _row("0.2%", "전월비")]
    g = _g("미국 근원 소비자물가지수(CPI)", rows, [["뉴스핌"], ["연합뉴스"]])
    res, pending = flash.gates([g], "", C, K + timedelta(minutes=2))
    assert dict((n, ok) for n, ok, _ in res)["G1"] and not pending
