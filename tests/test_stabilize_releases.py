"""안정화 D: 발표 결과는 구조화된 값으로, 어느 경로로 채웠든 같은 검사 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from kyungbun import releases

KST = ZoneInfo("Asia/Seoul")
START, NOW = datetime(2026, 12, 23, 16, 0, tzinfo=KST), datetime(2026, 12, 24, 7, 45, tzinfo=KST)
CLAIMS = releases.CLAIMS


def _rel(name, *vals):
    disp = releases.NAMES[name]
    k = datetime(2026, 12, 23, 22, 30, tzinfo=KST)
    rows = [{"actual": a, "consensus": c, "previous": p} for _, a, c, p in vals]
    return {"name": name, "title": releases.title(disp, k), "results": releases.structured(name, disp, k, rows, [v[0] for v in vals], "x")}


def _ff(title, prev, fc=""):
    return {"country": "USD", "title": title, "date": "2026-12-23T08:30:00-05:00", "forecast": fc, "previous": prev}


def test_claims_mixed_with_continuing():
    # 181K · 예상 190K · 이전 1671K [실제: 사용자 전달 12/24 아침 발송본]
    got = releases.result_warnings([_rel(CLAIMS, ("", "181K", "190K", "1671K"))], [], START, NOW)
    assert len(got) == 1 and "3배" in got[0] and "이전치" in got[0]
    assert releases.result_warnings([_rel(CLAIMS, ("", "181K", "190K", "199K"))], [], START, NOW) == []     # 199K [임의]


@pytest.mark.parametrize("name,ff_title,val", [                      # 지표 종류 전체 (값 [임의])
    (CLAIMS, "Unemployment Claims", "181K"), ("미국 비농업 고용", "Non-Farm Employment Change", "119K"),
    ("미국 GDP", "Final GDP q/q", "3.8%")])
def test_previous_taken_as_actual_is_flagged_for_every_indicator(name, ff_title, val):
    got = releases.result_warnings([_rel(name, ("", val, "", "")),], [_ff(ff_title, val)], START, NOW)
    assert any("이전치와 똑같음" in g for g in got), got


@pytest.mark.parametrize("ff_title,name", [("Core PCE Price Index m/m", "미국 근원 PCE 물가"), ("Unemployment Claims", CLAIMS),
                                           ("CPI m/m", "미국 소비자물가지수(CPI)"), ("Final GDP q/q", "미국 GDP"),
                                           ("Non-Farm Employment Change", "미국 비농업 고용")])
def test_missing_core_result_is_flagged(ff_title, name):
    # 12/23 22:30 근원 PCE 결과가 통째로 빠짐 [실제: 사용자 전달 12/24 아침]
    got = releases.result_warnings([], [_ff(ff_title, "0.2%")], START, NOW)
    assert any("핵심 지표 결과 없음" in g and name in g for g in got), got
    gone = [{"name": name, "unconfirmed": True, "title": name}]
    assert any("핵심 지표 결과 없음" in g for g in releases.result_warnings(gone, [_ff(ff_title, "0.2%")], START, NOW))


def test_two_values_need_labels():
    got = releases.result_warnings([_rel("미국 소비자물가지수(CPI)", ("", "-0.1%", "", ""), ("", "3.7%", "", ""))], [], START, NOW)
    assert any("라벨" in g for g in got)               # '-0.1% · 3.7%' [실제: 12/11 아침 초안]
    x = _rel(CLAIMS, ("", "181K", "190K", ""))["results"][0]
    assert set(x) == {"indicator", "period", "label", "actual", "consensus", "previous", "released_at", "source"}
    assert x["period"] == "12월 19일 주간" and x["released_at"].startswith("2026-12-23T22:30")
