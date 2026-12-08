"""P1-4 마감시황 (2026-12-08 요청). 값 표시: [실제: 출처] / [임의]."""
from datetime import date

from kyungbun import closingctx as cc, sentlog, validate

DAY = date(2026, 12, 8)
# [실제: 12/8 16:00 마감시황 발송본, 사용자 전달] 코스피 기관 +3,073억, 기타법인 +9,143억 / 12/7 기타법인 +8,918억
FLOWS_1208 = {"KOSPI": {"기관(억원)": 3073.0, "기타법인(억원)": 9143.0}}
FLOWS_1207 = {"KOSPI": {"기관(억원)": 1000.0, "기타법인(억원)": 8918.0}}     # 기관 1,000 [임의]


def test_flow_lead_is_other_not_institution():
    lead = cc.flow_lead(FLOWS_1208)["KOSPI"]
    assert lead["lead"] == "기타법인" and lead["amount"] == 9143.0
    assert lead["text"] == "코스피 순매수 1위 기타법인 +9,143억 (2위 기관 +3,073억, 3.0배)"


def test_estimated_other_from_three_actors():
    f = {"KOSPI": {"개인(억원)": -5000.0, "외국인(억원)": -2000.0, "기관(억원)": 3000.0}}     # [임의]
    assert cc.flow_lead(f)["KOSPI"]["lead"] == "기타법인"                    # 추정 +4,000 > 기관 3,000


def test_other_streak_two_days():
    st = cc.other_streak(DAY, FLOWS_1208, load=lambda d: FLOWS_1207 if d == date(2026, 12, 7) else None)
    assert st["KOSPI"]["days"] == 2
    assert st["KOSPI"]["text"] == "코스피 기타법인 2거래일 연속 큰 순매수 (12/07 +8,918억, 12/08 +9,143억)"
    assert cc.other_streak(DAY, FLOWS_1208, load=lambda d: None) == {}         # 하루만이면 표시 안 함


def test_theme_outcome_groups_and_formats():
    mentions = {"LG에너지솔루션": {"pct": 4.47, "slot": "10:00"}, "삼성SDI": {"pct": 3.0, "slot": "12:30"},  # 삼성SDI [임의]
                "한미반도체": {"pct": 3.4, "slot": "10:00"}}                                            # [임의]
    closes = {"LG에너지솔루션": 7.95, "삼성SDI": 5.1, "한미반도체": None}         # LG엔솔 [실제: 발송본] / 삼성SDI [임의] / 한미 없음
    out = cc.theme_outcome(mentions, closes)
    assert out["lines"] == ["2차전지: LG에너지솔루션 10:00 +4.47% → 마감 +7.95% · 삼성SDI 12:30 +3.00% → 마감 +5.10%"]


def test_morning_vs_close_and_alert_outcome():
    mv = cc.morning_vs_close([{"symbol": "EWY", "change_pct": -2.65}, {"symbol": "^SOX", "change_pct": -3.96}],
                             [{"code": "KOSPI", "change_pct": 2.0}], {"삼성전자": None, "SK하이닉스": 2.92})
    # EWY·SOX·코스피·SK하이닉스 [실제: 12/8 발송본, 사용자 전달], 삼성전자 [실제 값 없음] → 뺌
    assert mv["text"] == "아침 신호 EWY -2.65% · 필라델피아 반도체 -3.96% → 마감 코스피 +2.00%, SK하이닉스 +2.92%"
    hist = [{"code": "KOSDAQ", "type": "index", "change_pct": p, "time": t}
            for t, p in (("09:08", -2.41), ("14:03", 2.16), ("15:23", 3.03))]          # [실제: 12/8 속보]
    out = cc.alert_outcome(hist, [{"code": "KOSDAQ", "change_pct": 3.15}])             # [실제: 마감 발송본]
    assert out[0]["text"] == "코스닥 속보(-2.41% → +3.03%)는 +3.15%로 마감"


def test_intraday_path_line():
    ranges = {"KOSDAQ": {"prev_close": 707.27, "low": 690.22, "high": 729.55}}   # [실제: 네이버 integration 12/8]
    ex = {"KOSDAQ": {"low": {"pct": -2.41, "time": "09:08"}}}                     # [실제: 09:08 속보 값]
    slots = {"KOSDAQ": {"10:00": None, "12:30": None}}                           # [실제 값 없음]
    out = cc.intraday_path(DAY, [{"code": "KOSDAQ", "change_pct": 3.15}], ranges, ex, slots)
    assert out["KOSDAQ"]["text"] == "코스닥: 마감 +3.15% (장중 저점 -2.41%(09:08), 장중 고점 +3.15%)"


CLOSING_SNAP = {"kind": "closing", "as_of": "2026-12-08 16:00 KST",
                "flow_lead": cc.flow_lead(FLOWS_1208),
                "kr_indexes": [{"code": "KOSDAQ", "name": "코스닥", "price": 729.55, "change_pct": 3.15}],  # [실제]
                "rankings": {"KOSPI 시가총액 상위": [{"name": "LG에너지솔루션", "change_pct": 7.95}]},       # [실제]
                "already_sent": {"stocks": {"LG에너지솔루션": {"pct": 7.6, "kind": "midday"}}}}       # 7.6 [임의]


def test_flow_lead_validation():
    bad = "🔔 12/8(화) 경분이 마감시황\n😺📈 기관 매수가 지수를 받친 하루였습니다.\n"
    assert any("수급 해석 오류" in f for f in validate.check_flow_lead(bad, CLOSING_SNAP))
    ok = "🔔 12/8(화) 경분이 마감시황\n😺📈 기타법인이 9천억 넘게 사들이며 지수를 끌어올렸고, 기관도 매수에 가담했습니다.\n"
    assert validate.check_flow_lead(ok, CLOSING_SNAP) == []


def test_theme_section_exempt_from_repeat_and_numbers():
    text = ("🧩 오늘 테마의 결말\n• 2차전지: LG에너지솔루션 10:00 +4.47% → 마감 +7.95%\n\n"
            "🚨 코스닥 속보(-2.41% → +3.03%)는 +3.15%로 마감\n")
    assert sentlog.check(text, CLOSING_SNAP)[0] == []                 # 테마의 결말: 같은 종목·등락률 예외
    assert validate.check_numbers(text, CLOSING_SNAP) == []            # 시점이 다른 값을 잇는 줄은 대조 안 함
    same = "🔥 오늘의 특징주\n• LG에너지솔루션 🔺+7.95% - 수주 공시 (연합뉴스)\n"
    assert sentlog.check(same, CLOSING_SNAP)[0]                         # 다른 섹션은 그대로 검사


def test_no_press_source_on_market_facts():
    text = ("🏢 대형주 흐름\n• SK하이닉스 🔺+2.92% (한국경제)\n• 삼성전자 보합 (12/8 종가 기준)\n"
            "🌅 아침 신호 EWY -2.65% → 마감 코스피 +2.00% (연합뉴스)\n"
            "🔥 오늘의 특징주\n• 에코프로 🔺+4.00% - 유럽 수주 (머니투데이)\n")                       # [임의] 제외 표시 값
    fails = validate.check_fact_sources(text)
    assert len(fails) == 2 and "SK하이닉스" in fails[0] and "아침 신호" in fails[1]


REAL_OPENING = ("🔔 12/8(화) 경분이 마감시황\n😺📈 코스피가 장 초반 약세를 딛고 2% 올라 5,300선을 되찾았고, 코스닥은 3%대 상승했습니다. "
                "외국인이 대규모로 팔았지만 기관 매수가 지수를 받친 하루였습니다.\n")   # [실제: 12/8 16:00 마감시황 발송본]
REAL_FLOWS = {"KOSPI": {"개인(억원)": -2168.0, "외국인(억원)": -10048.0, "기관(억원)": 3073.0}}  # [실제: 같은 발송본]


def test_real_closing_opening_flagged_once():
    snap = {"kind": "closing", "flow_lead": cc.flow_lead(REAL_FLOWS)}
    fails = validate.check_flow_lead(REAL_OPENING, snap)
    assert len(fails) == 1 and "'기관' 중심" in fails[0]                        # '외국인이 팔았지만'은 오탐 아님
    fixed = REAL_OPENING.replace("기관 매수가 지수를 받친", "기타법인(9,143억)과 기관 매수가 지수를 끌어올린")  # 사용자 수정 요청 문장
    assert validate.check_flow_lead(fixed, snap) == []
