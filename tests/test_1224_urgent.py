"""12/24 아침 긴급 버그 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, flash, releases, validate
from tests.test_1223_evening import FF, NOW, OFFICIAL, ARTICLES, REL, make_settings

KST = ZoneInfo("Asia/Seoul")
US_DAY = date(2026, 12, 23)
# 야후 ^GSPC 1개월 일봉 [실제: 12/24 07:5x 작업 환경 조회 - 12/18 7,301.33 · 12/21 7,349.16 · 12/23 7,378.44, 12/22 없음]
GSPC_BARS = {date(2026, 12, 18): (7301.33, 7301.33), date(2026, 12, 21): (7349.16, 7349.16),
             date(2026, 12, 23): (7378.44, 7378.44)}
PREV_1222 = 7318.07                                  # [실제: 사용자 전달 12/22 종가]


def _row():
    return {"symbol": "^GSPC", "name": "S&P500", "basis": "미국 종가", "price": 7378.44, "change_pct": 0.40}


# ---------- [1] 미국 종가 기준일 ----------
def test_previous_us_trading_day():
    assert collect.previous_us_trading_day(date(2026, 12, 23)) == date(2026, 12, 22)
    assert collect.previous_us_trading_day(date(2026, 12, 28)) == date(2026, 12, 24)     # 12/25 휴장 [실제: NYSE 달력]


def test_pin_skips_gap_and_uses_snapshot_close():
    r = _row()
    collect.pin_us_close([r], US_DAY, [], bars_of=lambda s: GSPC_BARS, prev_close_of=lambda s, d: PREV_1222)
    assert round(r["change_pct"], 2) == 0.82 and r["prev_close_date"] == "2026-12-22"        # [실제: 사용자 전달 +0.82%]


def test_pin_gap_without_snapshot_marks_unverified():
    r, errs = _row(), []
    collect.pin_us_close([r], US_DAY, errs, bars_of=lambda s: GSPC_BARS, prev_close_of=lambda s, d: None)
    assert r["change_pct"] is None and r["prev_unverified"] and "12/22 종가 없음" in errs[0]   # 안정화 A: 기준을 모르면 등락률을 내보내지 않음 (전엔 +0.40% 그대로) - 고정하지 않음
    assert validate.check_us_close_base("• S&P500 7,378.44 🔺+0.40%", {"global_markets": [r]}, prev_of=lambda s, d: None)


def test_pin_normal_days_unchanged():
    bars = {**GSPC_BARS, date(2026, 12, 22): (PREV_1222, PREV_1222)}
    r = _row()
    collect.pin_us_close([r], US_DAY, [], bars_of=lambda s: bars, prev_close_of=lambda s, d: 1 / 0)
    assert round(r["change_pct"], 2) == 0.82


def test_us_close_base_warning():
    r = dict(_row(), pinned_to="2026-12-23")
    snap = {"global_markets": [r]}
    got = validate.check_us_close_base("• S&P500 7,378.44 🔺+0.40%", snap, prev_of=lambda s, d: PREV_1222)
    assert got and "+0.82%" in got[0] and "12/22" in got[0]
    assert not validate.check_us_close_base("• S&P500 7,378.44 🔺+0.82%", snap, prev_of=lambda s, d: PREV_1222)
    assert not validate.check_us_close_base("• S&P500 7,378.44 🔺+0.85%", snap, prev_of=lambda s, d: PREV_1222)   # 0.03%p 차이


# ---------- [2] 발표 결과 ----------
DOL_TEXT = ("In the week ending December 19, the advance figure for seasonally adjusted initial claims was 181,000, "
            "a decrease of 9,000 from the previous week's level. The previous week's level was unrevised at 190,000. "
            "The advance number for seasonally adjusted insured unemployment during the week ending December 12 was 1,690,000. "
            "The previous week's level was revised down by 4,000 from 1,675,000 to 1,671,000.")   # 문장 형식 [실제: 노동부 정례 문구], 숫자 [임의]


def test_dol_revision_of_continuing_claims_not_used():
    assert flash.dol_revised_previous(DOL_TEXT) is None
    assert flash.dol_revised_previous(DOL_TEXT.replace("was unrevised at 190,000",
                                                       "was revised up by 2,000 from 190,000 to 192,000")) == 192000


def test_value_warnings():
    rows = [{"actual": "181K", "consensus": "190K", "previous": "1671K"}]                 # [실제: 사용자 전달 12/24 아침]
    got = releases.value_warnings("미국 신규 실업수당 청구건수", rows, [{"previous": "181K"}])
    assert any("3배" in w for w in got) and any("이전치와 똑같음" in w for w in got)
    assert not releases.value_warnings("x", [{"actual": "0.2%", "previous": "0.3%"}], [{"previous": "0.3%"}])


def _ok_empty(url, day):
    return []                                         # 나스닥 응답은 왔지만 그 지표 없음 [임의]


def _collect(articles, get):
    return releases.collect(make_settings(), NOW, [], get=get, ff_fetch=lambda: FF, start=REL.replace(hour=14),
                            reactions_on=False, articles_of=lambda items: articles, texts_of=lambda qs: [])


def test_missing_key_indicator_marked_unconfirmed():
    rels, warns = _collect([], _ok_empty)
    titles = {r["title"] for r in rels if r.get("unconfirmed")}
    assert "미국 11월 근원 PCE 물가" in titles                                            # [실제: 12/23 22:30 ForexFactory 일정]
    assert any("나스닥 일정에 그 지표 없음" in w for w in warns)
    body = "\n".join(releases.section_lines(rels))
    assert "결과 확인 못 함" in body and "나스닥" not in body


def test_missing_key_indicator_filled_from_official():
    rels, _ = _collect(OFFICIAL + ARTICLES, _ok_empty)
    lines = {r["title"]: r["lines"][0] for r in rels if not r.get("unconfirmed") and not r.get("earnings")}
    assert lines["미국 11월 근원 PCE 물가"] == "미국 11월 근원 PCE 물가: 전년비 3.4% · 전월비 0.2%(예상 0.2%)"
