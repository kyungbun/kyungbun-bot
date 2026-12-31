"""12/15 [E] 피드백 (모의 테스트). 값 출처는 줄마다 [실제]/[임의]."""
from datetime import date

import pytest

from kyungbun import closingctx as cc

# 기타법인(추정) 날짜별 값: 12/07 +8,918 · 12/08 +9,143 · 12/09 +9,492 [실제: 12/8·12/9·12/14 마감 발송본]
# 7거래일 누적 +6조 3,251억, 12/08~12/15 6거래일 누적 +5조 4,333억 [실제: 12/14·12/15 마감 발송본, 사용자 전달]
# → 12/10·12/11·12/14·12/15 네 날의 합 35,698억은 [실제 합계], 나누는 방법은 [임의]
OTHER = {date(2026, 12, 7): 8918, date(2026, 12, 8): 9143, date(2026, 12, 9): 9492,
         date(2026, 12, 10): 9000, date(2026, 12, 11): 8900, date(2026, 12, 14): 8898, date(2026, 12, 15): 8900}


def _f(v):
    return {"KOSPI": {"개인(억원)": -1000.0, "외국인(억원)": -2000.0, "기관(억원)": 3000.0 - v,       # 3주체 [임의]
                      "기타법인 등(억원, 추정)": v}}


def test_other_streak_counts_from_1207():
    assert sum(OTHER.values()) == 63251 and sum(v for d, v in OTHER.items() if d >= date(2026, 12, 8)) == 54333
    load = lambda d: _f(OTHER[d]) if d in OTHER else None                                       # noqa: E731
    out = cc.other_streak(date(2026, 12, 15), _f(OTHER[date(2026, 12, 15)]), load=load)["KOSPI"]
    assert out["days"] == 7 and out["total"] == 63251
    assert out["text"].startswith("코스피 기타법인(추정) 7거래일 연속 순매수, 누적 +6조 3,251억 (12/07 +8,918억 · 12/08 +9,143억")


def test_streak_capped_says_or_more():
    load = lambda d: _f(9000)                                                                   # noqa: E731 [임의] 끝없이 이어짐
    out = cc.other_streak(date(2026, 12, 15), _f(9000), load=load)["KOSPI"]
    assert out["days"] == cc.STREAK_LOOKBACK + 1 and f"{out['days']}거래일 이상 연속" in out["text"]


def test_earnings_forecast_both_sources():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from kyungbun import releases
    KST = ZoneInfo("Asia/Seoul")
    # 나스닥 실적 일정 12/14 ORCL epsForecast $1.56 [실제: 12/15 16:5x 나스닥 조회], 발표 전이라 eps 빈 상태 [임의: 07:45 상황 가정]
    row = {"symbol": "ORCL", "name": "Oracle Corporation", "marketCap": "$500,000,000,000", "time": "time-after-hours",
           "epsForecast": "$1.56", "eps": "", "fiscalQuarterEnding": "Nov/2026"}
    # 기사 2곳 EPS·예상치: 예상 1.89 [실제: 12/15 발표 결과 줄의 예상치, 사용자 전달], EPS 2.04·언론사 [임의]
    texts = [("한국경제", "오라클 주당순이익(EPS) 2.04달러, 예상치 1.89달러"), ("연합뉴스", "오라클 EPS 2.04달러로 예상치 1.89달러 웃돌아")]
    out, warns = releases.earnings_results(datetime(2026, 12, 14, 16, 0, tzinfo=KST), datetime(2026, 12, 15, 7, 45, tzinfo=KST), [],
                                       get=lambda u, d: [row] if str(d) == "2026-12-14" else [],
                                       surprise_of=lambda s: [], texts_of=lambda qs: texts)
    line = out[0]["lines"][0]
    assert "예상 1.89달러(일정 때 예상 1.56달러) → 예상 상회 +7.9%" in line, line                # 2027-01-01 사용자 지시: 둘 다 밝힘
    assert any("1.89달러(기사)" in w and "1.56달러(나스닥 일정)" in w for w in warns), warns      # 두 값이 다른 것은 관리자에게만


NASDAQ_SCHEDULE = r"나스닥\s?(?:실적\s?|경제지표\s?)?일정"
OLD_LINE = "오라클(ORCL) 실적: EPS 2.04달러 · 예상 1.89달러(기사 기준, 나스닥 일정 1.56달러) → 예상 상회 +7.9%"     # 1.89·1.56 [실제: 12/15 결과 줄·나스닥 조회], 2.04 [임의]


@pytest.mark.parametrize("old", [False, True], ids=["새 스냅샷", "옛 스냅샷 재현"])
@pytest.mark.parametrize("kind", ["morning", "us_close", "us_pre", "weekly"])
def test_nasdaq_schedule_never_in_body(kind, old):
    """사용자 지시 2026-12-25: 본문에서 '나스닥 일정 1.56달러'를 뺌. 저장된 옛 줄을 다시 써도 같음."""
    import re
    from kyungbun import phrases, releases
    from kyungbun.writer import TemplateWriter
    e = {"name": "오라클", "symbol": "ORCL", "eps_forecast": "1.89", "eps_forecast_cal": "1.56", "eps_forecast_src": "기사"}
    line = OLD_LINE if old else releases.earnings_line(e, 2.04)[0]
    snap = {"kind": kind, "as_of": "2026-12-15 07:45 KST", "weekday": "화"}
    if kind == "weekly":
        snap["week_review"] = {"releases": [line]}
    else:
        snap["releases"] = [{"name": "오라클 실적", "title": "오라클 실적", "earnings": True, "lines": [line]}]
    text = TemplateWriter().write(snap, "flat")
    want = "예상 1.89달러(기사 기준)" if old else "예상 1.89달러(일정 때 예상 1.56달러)"                  # 2027-01-01: 새 줄은 둘 다, 출처 이름은 없이
    assert f"{want} → 예상 상회 +7.9%" in text
    assert not re.search(NASDAQ_SCHEDULE, text) and not phrases.check(text, ("source_state",))
    assert "1.89달러(기사)" in releases.forecast_gap(e) and "1.56달러(나스닥 일정)" in releases.forecast_gap(e)


def test_nasdaq_schedule_not_in_flash_bodies():
    """실적 속보·지표 속보 본문에도 일정 쪽 예상치가 섞이지 않음. 지표 속보의 '나스닥 일정 실패' 메모는 notes(관리자)에만."""
    import re
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from kyungbun import flash, us_earnings
    from tests.test_1223_evening import FF, NOW, _down
    e = {"name": "오라클", "symbol": "ORCL", "et_day": "2026-12-14", "eps_forecast": "1.89", "eps_forecast_cal": "1.56",
         "eps_forecast_src": "나스닥 실적 서프라이즈"}
    text, _ = us_earnings.render(e, 2.04, "나스닥 실적 서프라이즈", None, datetime(2026, 12, 15, 6, 30, tzinfo=ZoneInfo("Asia/Seoul")))
    assert "예상 1.89달러" in text and not re.search(NASDAQ_SCHEDULE, text)
    notes = []
    items = flash.schedule(NOW, get=_down, ff_fetch=lambda: FF, notes=notes)
    assert re.search(NASDAQ_SCHEDULE, " ".join(notes)) and items and not re.search(NASDAQ_SCHEDULE, str(items))


def test_surprise_spacing_fixed():
    from kyungbun.writer import clean
    assert "예상 상회 +7.9%" in clean("• 오라클 EPS 2.04달러 · 예상 1.89달러 → 예상 상회+7.9%")      # 꼴 [실제: 12/15 초안], 값 [임의]


def test_boj_time_and_inequality():
    from kyungbun.sources import econcal, ffcal
    # 두 출처 원본 [실제: 12/15 16:5x 조회] 나스닥 22:00 ET 1.50%·1.25% / ForexFactory 22:30 ET '<1.50%'·'<1.25%'
    nas = [{"gmt": "22:00", "country": "Japan", "eventName": "BoJ Interest Rate Decision", "consensus": "1.50%", "previous": "1.25%"}]
    ff = [{"title": "BOJ Policy Rate", "country": "JPY", "date": "2026-12-17T22:30:00-05:00", "forecast": "<1.50%", "previous": "<1.25%"}]
    q = econcal.econ_query_day(date(2026, 12, 17))
    ff_items = econcal.parse_econ(ffcal.to_nasdaq_rows(ff, date(2026, 12, 17)), q)
    assert ff_items[0]["text"] == "12:30 🇯🇵 일본은행 금리 결정 (예상 1.50%, 이전 1.25%)"          # 부등호 없음
    items = econcal.parse_econ(nas, q)
    msgs = econcal.cross_check_times(items, ff_items)
    assert items[0]["text"] == "12:00 🇯🇵 일본은행 금리 결정 (예상 1.50%, 이전 1.25%) (시각 변동 가능)"
    assert "나스닥 12:00 / ForexFactory 12:30" in msgs[0]
    same = econcal.parse_econ(nas, q)
    assert econcal.cross_check_times(same, econcal.parse_econ(nas, q)) == [] and "변동" not in same[0]["text"]


def test_same_article_in_two_sections():
    from kyungbun import validate
    # 구성 [실제: 12/15 12:30 초안 '시장금리 하락 → 은행주 급락' 재료 + 하나금융·신한지주 약세], 문장·언론사·등락률 [임의]
    bad = ("📰 오전장을 움직인 재료\n• 시장금리 하락에 은행주 급락 (머니투데이)\n\n"
           "🧊 오전 약세 종목\n• 하나금융지주 🔽-4.10% - 시장금리 하락에 은행주 동반 약세 (머니투데이)\n"
           "• 신한지주 🔽-3.20% - 은행주 약세 (머니투데이)")
    assert validate.check_same_article(bad)
    ok = ("📰 오전장을 움직인 재료\n• 미 국채 금리 하락에 성장주 매수 (한국경제)\n\n"
          "🧊 오전 약세 종목\n• 하나금융지주 🔽-4.10% - 시장금리 하락에 은행주 동반 약세 (머니투데이)")
    assert validate.check_same_article(ok) == []


def test_night_futures_and_non_econ_source():
    from kyungbun import validate
    from kyungbun.sources import news
    line = "• 코스피200 야간선물이 0.94% 하락했다는 보도 (톱스타뉴스)"          # [실제: 12/15 아침 체크포인트, 사용자 전달]
    f = validate.check_night_futures(line, {})
    assert any("야간선물" in x for x in f) and any("제외 매체(연예·스포츠)" in x for x in f)
    assert validate.check_night_futures("• 한국 ETF(EWY) 142.39 🔽-0.38%", {}) == []        # [실제: 12/14 아침]
    assert news.unrelated({"title": "코스피 야간선물 하락", "source": "톱스타뉴스"})              # 매체로 제외
    assert news.unrelated({"title": "코스피 상승 출발", "source": "한국경제"}) == ""          # [임의]
