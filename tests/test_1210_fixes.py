"""12/10 10:00 초안 피드백 3건 + 금지 표현. 값 표시: [실제: 출처] / [임의]."""
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import closingctx, collect, releases, sentlog, validate
from kyungbun.sources import econcal, experts

KST = ZoneInfo("Asia/Seoul")


# ---- 1) '외국인'은 전문가가 아님 ----
def test_investor_words_not_experts():
    assert experts.find_expert("외국인 매수에 대해 키움증권 연구원은") is None or \
        experts.find_expert("외국인 매수에 대해 키움증권 연구원은")["name"] != "외국인"
    assert experts.find_expert("외국인 신한투자 연구원") is None          # 이름 자리에 투자자 주체
    # 옛 기록에 '외국인'이 남아 있어도 수급 줄 때문에 실패하지 않음 (12/10 #d6523057 가짜 실패)
    snap = {"already_sent": {"experts": ["외국인", "한지영"], "expert_firms": {"한지영": "키움증권"}}}
    assert validate.check_repeats("• 외국인 +661억 순매수 (장중 잠정)", snap) == []     # 금액 [실제: 12/10 10:00 초안]
    assert validate.check_repeats("• 키움증권 한지영: 반도체 쏠림 (한국경제)", snap) == \
        ["오늘 이미 소개한 전문가 반복: 키움증권 한지영"]
    # 이름만 나오면(증권사 형식 아님) 전문가 반복이 아님
    assert validate.check_repeats("한지영 님 이야기", snap) == []


def test_sentlog_records_firm():
    snap = {"expert_views": [{"name": "한지영", "firm": "키움증권"}, {"name": "외국인", "firm": "신한투자"}]}
    got = sentlog.experts_in("• 키움증권 한지영: 요약\n• 외국인 +661억", snap)
    assert [v["name"] for v in got] == ["한지영"]


# ---- 2) 연속 기록이 깨지면 첫 문장의 중심 ----
def test_flow_turns_foreign_four_days():
    today = date(2026, 12, 10)
    # 전 거래일 마감 외국인 순매도 4일 [임의 금액], 그 전날 순매수 [임의]
    hist = {date(2026, 12, 9): -3200.0, date(2026, 12, 8): -1500.0, date(2026, 12, 7): -800.0,
            date(2026, 12, 4): -2100.0, date(2026, 12, 3): 900.0}
    load = lambda d: {"KOSPI": {"외국인(억원)": hist.get(d), "기관(억원)": 100.0, "개인(억원)": -100.0}} if d in hist else None
    flows = {"KOSPI": {"외국인(억원)": 661.0, "기관(억원)": 200.0, "개인(억원)": -900.0}}   # 외국인 +661 [실제: 12/10 10:00 초안], 나머지 [임의]
    turns = closingctx.flow_turns(today, flows, load=load)
    foreign = [t for t in turns if t["actor"] == "외국인"]
    assert foreign and foreign[0]["days"] == 4
    assert foreign[0]["text"] == "코스피 외국인: 4거래일 연속 순매도 뒤 오늘 장중 +661억 순매수로 전환"   # 12/16 [F] 괄호 중복 삭제
    # 첫 문장에 없으면 경고
    snap = {"flow_turns": foreign}
    assert validate.check_flow_turn("⏰ 제목\n코스피가 올랐습니다.\n• ...", snap)
    assert validate.check_flow_turn("⏰ 제목\n나흘 연속 팔던 외국인이 장중 순매수로 돌아섰습니다.", snap) == []


def test_flow_turns_needs_two_days():
    load = lambda d: {"KOSPI": {"외국인(억원)": -500.0}} if d == date(2026, 12, 9) else \
        {"KOSPI": {"외국인(억원)": 300.0}}                                            # [임의]
    assert closingctx.flow_turns(date(2026, 12, 10), {"KOSPI": {"외국인(억원)": 661.0}}, load=load) == []


# ---- 3) 실적 결과 ----
# 브로드컴 일정 행 [실제: 나스닥 실적 일정 2026-12-09 조회 - after-hours, 예상 EPS $3.45, 시총 $1,489,563,420,000]
AVGO = {"lastYearRptDt": "12/11/2025", "lastYearEPS": "$1.61", "time": "time-after-hours", "symbol": "AVGO",
        "name": "Broadcom Inc.", "marketCap": "$1,489,563,420,000", "fiscalQuarterEnding": "Oct/2026",
        "epsForecast": "$3.45", "noOfEsts": "11"}


def test_earnings_release_time_and_schedule_drop():
    it = econcal.parse_earnings([AVGO], date(2026, 12, 9))[0]
    k = it["earnings"]["release_kst"]
    assert k == datetime(2026, 12, 10, 6, 5, tzinfo=KST)        # 16:05 ET = 06:05 KST
    assert collect.drop_released([it], datetime(2026, 12, 10, 5, 0, tzinfo=KST)) == [it]     # 발표 전 → 일정
    assert collect.drop_released([it], datetime(2026, 12, 10, 7, 40, tzinfo=KST)) == []      # 발표 뒤 → 결과로


def test_earnings_result_line_from_calendar_and_articles():
    start, now = datetime(2026, 12, 9, 16, 0, tzinfo=KST), datetime(2026, 12, 10, 7, 45, tzinfo=KST)
    # 1) 나스닥 일정에 EPS 실제치가 들어온 경우 (3.62 [임의])
    rows = [dict(AVGO, eps="$3.62", surprise="4.93")]
    out, warns = releases.earnings_results(start, now, [], get=lambda u, d: rows if d == date(2026, 12, 9) else [],
                                           surprise_of=lambda s: [])
    assert out[0]["lines"] == ["브로드컴(AVGO) 실적: EPS 3.62달러 · 예상 3.45달러 → 예상 상회 +4.9%"]   # 12/15 [E] 표기
    assert out[0]["time"] == "12/10 새벽" and not warns
    # 2) 일정·서프라이즈 표에 없음 → 기사 2곳 일치 (3.40 [임의], 언론사 [임의])
    texts = [("한국경제", "브로드컴 4분기 주당순이익(EPS) 3.40달러, 예상치 3.45달러"),
             ("연합뉴스", "브로드컴, EPS 3.40달러로 예상치 3.45달러 밑돌아")]
    out, warns = releases.earnings_results(start, now, [], get=lambda u, d: [AVGO] if d == date(2026, 12, 9) else [],
                                           surprise_of=lambda s: [], texts_of=lambda qs: texts)
    assert out[0]["lines"] == ["브로드컴(AVGO) 실적: EPS 3.40달러 · 예상 3.45달러 → 예상 하회 -1.4%"]
    assert any("기사 2곳 일치" in w for w in warns)
    # 기사 예상치가 2곳 일치하지 않으면 나스닥 예상치와 섞지 않고 실제치만
    texts2 = [("한국경제", "브로드컴 주당순이익 3.91달러, 예상치 3.83달러"), ("연합뉴스", "브로드컴 EPS 3.91달러")]  # [임의: 언론사]
    out, _ = releases.earnings_results(start, now, [], get=lambda u, d: [AVGO] if d == date(2026, 12, 9) else [],
                                       surprise_of=lambda s: [], texts_of=lambda qs: texts2)
    assert out[0]["lines"] == ["브로드컴(AVGO) 실적: EPS 3.91달러"]
    # 3) 아무 데도 없음 → 본문에서 빼고 경고
    out, warns = releases.earnings_results(start, now, [], get=lambda u, d: [AVGO] if d == date(2026, 12, 9) else [],
                                           surprise_of=lambda s: [], texts_of=lambda qs: [])
    assert out[0]["unconfirmed"] and "결과 확인 못 함 (EPS 실제치 없음)" in out[0]["lines"][0] and "EPS 실제치 없음" in warns[0]   # 12/18 [H1]
    # 발표 전 브리핑(12/10 05:00)이면 결과 없음
    out, warns = releases.earnings_results(start, datetime(2026, 12, 10, 5, 0, tzinfo=KST), [],
                                           get=lambda u, d: rows if d == date(2026, 12, 9) else [], surprise_of=lambda s: [])
    assert out == [] and warns == []


def test_earnings_line_passes_release_check():
    rows = [dict(AVGO, eps="$3.62")]                                                    # [임의]
    out, _ = releases.earnings_results(datetime(2026, 12, 9, 16, 0, tzinfo=KST), datetime(2026, 12, 10, 7, 45, tzinfo=KST),
                                       [], get=lambda u, d: rows if d == date(2026, 12, 9) else [], surprise_of=lambda s: [])
    text = "📢 발표 결과\n" + "\n".join(releases.section_lines(out))
    assert releases.check(text, {"releases": out}) == []


# ---- 금지 표현 ----
def test_tone_banned():
    assert validate.check_cleanliness("🐱 경분이 한마디: 오늘은 쉬어 가며 보셔도 괜찮겠습니다.")
