"""자동 일정(경제지표·실적·옵션만기) 테스트. 나스닥 응답 형식 예시이며 실제 값이 아닙니다."""
from datetime import date

from kyungbun.market_calendar import is_trading_day
from kyungbun.sources import econcal

ECON_THU = [  # API date=2026-12-10 응답 = 미국 동부 12/9(수) 일정 (UTC 자정 → 동부 전날)
    {"gmt": "14:00", "country": "United States", "eventName": "Fed Interest Rate Decision", "consensus": "4.25%", "previous": "4.00%"},
    {"gmt": "14:30", "country": "United States", "eventName": "FOMC Press Conference", "consensus": " ", "previous": "&nbsp;"},
    {"gmt": "07:00", "country": "United States", "eventName": "MBA Mortgage Applications", "consensus": "", "previous": "0.2%"},
    {"gmt": "10:30", "country": "United States", "eventName": "Crude Oil Inventories", "consensus": "", "previous": "3.288M"},
    {"gmt": "18:50", "country": "Japan", "eventName": "PPI", "consensus": "7.2%", "previous": "7.1%"},
]
ECON_FRI = [  # API date=2026-12-11 응답 = 미국 동부 12/10(목) 일정
    {"gmt": "08:30", "country": "United States", "eventName": "Initial Jobless Claims", "consensus": "220K", "previous": "215K"},
    {"gmt": "08:30", "country": "United States", "eventName": "CPI", "consensus": "-0.1%", "previous": "0.4%"},
    {"gmt": "08:30", "country": "United States", "eventName": "CPI", "consensus": "3.7%", "previous": "3.7%"},
    {"gmt": "08:30", "country": "United States", "eventName": "Core CPI", "consensus": "2.9%", "previous": "2.6%"},
    {"gmt": "24H", "country": "South Korea", "eventName": "Exports", "consensus": "", "previous": "5.1%"},
]
EARN_THU = [
    {"symbol": "AVGO", "name": "Broadcom Inc.", "marketCap": "$1,600,000,000,000", "time": "time-after-hours", "epsForecast": "$1.87"},
    {"symbol": "ORCL", "name": "Oracle Corporation", "marketCap": "$500,000,000,000", "time": "time-after-hours", "epsForecast": ""},
    {"symbol": "XYZ", "name": "Small Co, Inc.", "marketCap": "$2,000,000,000", "time": "time-pre-market", "epsForecast": "$0.10"},
    {"symbol": "BIGC", "name": "Big Bank Corp", "marketCap": "$150,000,000,000", "time": "time-pre-market", "epsForecast": "$2.00"},
]


def test_econ_api_day_is_utc_midnight():
    """원인: API date 는 UTC 자정으로 해석 → 동부 시간 전날. 반대 방향 변환도 맞는지."""
    assert econcal.econ_et_day(date(2026, 12, 10)) == date(2026, 12, 9)
    assert econcal.econ_et_day(date(2026, 7, 1)) == date(2026, 6, 30)      # 서머타임 중에도 같음
    for d in (date(2026, 12, 9), date(2026, 3, 9), date(2026, 11, 2)):
        assert econcal.econ_et_day(econcal.econ_query_day(d)) == d


def test_weekday_sanity_mba_crude_wed_jobless_thu():
    """MBA·원유재고는 수요일, 실업수당 청구는 목요일(미국 시간)에 나와야 합니다."""
    wed = {e: et for _, e, et, _ in econcal.event_times(ECON_THU, date(2026, 12, 10))}
    thu = {e: et for _, e, et, _ in econcal.event_times(ECON_FRI, date(2026, 12, 11))}
    assert wed["MBA Mortgage Applications"].weekday() == 2
    assert wed["Crude Oil Inventories"].weekday() == 2
    assert thu["Initial Jobless Claims"].weekday() == 3


def test_econ_converts_to_kst_and_filters():
    thu = econcal.parse_econ(ECON_THU, date(2026, 12, 10))
    texts = {i["text"]: i["kst_date"] for i in thu}
    # 미국 12/9(수) 14:00(동부) = 한국 12/10(목) 04:00
    assert texts["04:00 🇺🇸 미국 FOMC 금리 결정 (예상 4.25%, 이전 4.00%)"] == date(2026, 12, 10)
    assert texts["04:30 🇺🇸 연준 의장 기자회견"] == date(2026, 12, 10)
    assert not any("Crude" in t or "PPI" in t for t in texts)          # 주요 지표만
    fri = econcal.parse_econ(ECON_FRI, date(2026, 12, 11))
    t = [i["text"] for i in fri]
    assert "22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 -0.1%·3.7%, 이전 0.4%·3.7%)" in t   # 같은 지표 두 줄은 합침
    assert "22:30 🇺🇸 미국 근원 소비자물가지수(CPI) (예상 2.9%, 이전 2.6%)" in t
    assert "22:30 🇺🇸 미국 신규 실업수당 청구건수 (예상 220K, 이전 215K)" in t
    assert {i["kst_date"] for i in fri if i["kst"]} == {date(2026, 12, 10)}     # 미국 목 08:30 = 한국 목 22:30
    assert not any("한국 수출" in x for x in t)     # 12/16 [F]9: 관세청 월간 발표일(1~3일)이 아닌 한국 수출 행은 뺌


def test_earnings_big_caps_and_kst_dates():
    rows = econcal.parse_earnings(EARN_THU, date(2026, 12, 10), min_cap_billion=100)
    texts = [(r["kst_date"], r["text"]) for r in rows]
    assert texts[0] == (date(2026, 12, 11), "🇺🇸 브로드컴(AVGO) 실적 발표 (새벽, 미국 장 마감 후, 예상 EPS $1.87)")
    assert (date(2026, 12, 11), "🇺🇸 오라클(ORCL) 실적 발표 (새벽, 미국 장 마감 후)") in texts
    assert (date(2026, 12, 10), "🇺🇸 Big Bank(BIGC) 실적 발표 (저녁, 미국 장 시작 전, 예상 EPS $2.00)") in texts
    assert not any("XYZ" in t for _, t in texts)


def test_option_expiry():
    rows = econcal.kr_option_expiry(date(2026, 12, 1), date(2027, 1, 31), is_trading_day)
    assert [(r["kst_date"], r["text"]) for r in rows] == [
        (date(2026, 12, 10), "🇰🇷 국내 선물·옵션 동시만기일"), (date(2027, 1, 14), "🇰🇷 국내 옵션만기일")]


def test_collect_and_group(monkeypatch):
    data = {(econcal.ECON_URL, date(2026, 12, 10)): ECON_THU, (econcal.ECON_URL, date(2026, 12, 11)): ECON_FRI,
            (econcal.EARN_URL, date(2026, 12, 10)): EARN_THU}
    monkeypatch.setattr(econcal, "_get", lambda url, day: data.get((url, day), []))
    items, errors = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day)
    grouped = econcal.group(items, [{"date": "2026-12-11", "weekday": "금", "items": ["직접 등록한 일정"]}])
    days = {g["date"]: g["items"] for g in grouped}
    assert errors == []
    thu = days["2026-12-10"]
    assert thu[0].startswith("04:00 🇺🇸 미국 FOMC")                       # 시각순
    assert thu.index("04:30 🇺🇸 연준 의장 기자회견") < thu.index("22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 -0.1%·3.7%, 이전 0.4%·3.7%)")
    assert "🇰🇷 국내 선물·옵션 동시만기일" in thu
    assert "🇺🇸 Big Bank(BIGC) 실적 발표 (저녁, 미국 장 시작 전, 예상 EPS $2.00)" in thu
    fri = days["2026-12-11"]
    assert fri[0] == "직접 등록한 일정"                                     # 직접 등록 먼저
    assert any("브로드컴" in x for x in fri)                               # 장 마감 후 실적 = 한국 다음 날 새벽


def test_fomc_cross_check_with_fed(monkeypatch):
    """나스닥에 FOMC가 엉뚱한 날짜로 있으면 빼고, 연준 공식 결정일(12/9 수)로 채웁니다."""
    wrong = [{"gmt": "14:00", "country": "United States", "eventName": "Fed Interest Rate Decision",
              "consensus": "", "previous": ""}]
    monkeypatch.setattr(econcal, "_get", lambda url, day: wrong if (url, day) == (econcal.ECON_URL, date(2026, 12, 12)) else [])
    items, _ = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day, fomc_days={date(2026, 12, 9)})
    fomc = sorted((i["kst_date"], i["text"]) for i in items if "FOMC" in i["text"] or "연준 의장" in i["text"])
    assert fomc == [(date(2026, 12, 10), "04:00 🇺🇸 미국 FOMC 금리 결정"), (date(2026, 12, 10), "04:30 🇺🇸 연준 의장 기자회견")]


def test_fed_calendar_parse():
    from kyungbun.sources import fed
    html = ('<h4>2026 FOMC Meetings</a></h4><div class="fomc-meeting__month x"><strong>December</strong></div>'
            '<div class="fomc-meeting__date y">8-9</div>'
            '<div class="fomc-meeting__month x"><strong>Oct/Nov</strong></div><div class="fomc-meeting__date y">31-1</div>'
            '<h4>2027 FOMC Meetings</h4><div class="fomc-meeting__month x"><strong>January</strong></div>'
            '<div class="fomc-meeting__date y">26-27*</div>')
    assert fed.parse(html) == {date(2026, 12, 9), date(2026, 11, 1), date(2027, 1, 27)}


def test_estimated_earnings_dropped():
    rows = [{"symbol": "BHP", "name": "BHP Group", "marketCap": "$192,212,287,000", "time": "time-not-supplied",
             "lastYearRptDt": "N/A"},
            {"symbol": "GME", "name": "GameStop", "marketCap": "$120,000,000,000", "time": "time-not-supplied",
             "lastYearRptDt": "12/09/2025"}]
    texts = [r["text"] for r in econcal.parse_earnings(rows, date(2026, 12, 8))]
    assert not any("BHP" in t for t in texts) and any("GME" in t for t in texts)


def test_collect_survives_errors(monkeypatch):
    def boom(url, day):
        raise RuntimeError("403")
    monkeypatch.setattr(econcal, "_get", boom)
    items, errors = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day)
    assert [i["text"] for i in items] == ["🇰🇷 국내 선물·옵션 동시만기일"] and errors


def test_asian_events_use_same_et_column_and_local_time_is_sane():
    """나스닥 'Time' 칸은 아시아 지표도 미국 동부 시간. 외부 캘린더(ForexFactory)와 같은 결과인지:
    중국 CPI = 동부 12/8 20:30 = 한국 12/9(수) 10:30 = 베이징 09:30.  한국 GDP = 한국 08:00."""
    rows = [{"gmt": "20:30", "country": "China", "eventName": "CPI", "consensus": "", "previous": ""},
            {"gmt": "18:00", "country": "South Korea", "eventName": "GDP", "consensus": "", "previous": ""}]
    items = {i["name"]: i for i in econcal.parse_econ(rows, date(2026, 12, 9))}
    cn, kr = items["중국 소비자물가지수"], items["한국 GDP"]
    assert cn["kst_date"] == date(2026, 12, 9) and cn["text"].startswith("10:30") and cn["local"] == "현지 12/09 09:30 CST"
    assert kr["kst_date"] == date(2026, 12, 9) and kr["text"].startswith("08:00") and kr["local"] == "현지 12/09 08:00 KST"


def test_midnight_local_time_is_rejected():
    rows = [{"gmt": "08:30", "country": "China", "eventName": "CPI", "consensus": "", "previous": ""}]   # 베이징 21:30 OK
    assert econcal.parse_econ(rows, date(2026, 12, 9))
    rows = [{"gmt": "13:00", "country": "China", "eventName": "CPI", "consensus": "", "previous": ""}]   # 베이징 02:00 → 버림
    assert econcal.parse_econ(rows, date(2026, 12, 9)) == []


def test_top_keeps_important_first():
    d = date(2026, 12, 10)
    items = [{"kst": None, "kst_date": d, "text": f"소형 실적 {i}", "priority": 3} for i in range(5)]
    items += [{"kst": None, "kst_date": d, "text": "FOMC", "priority": 1}, {"kst": None, "kst_date": d, "text": "어도비", "priority": 2}]
    assert [i["text"] for i in econcal.top(items, 3)] == ["FOMC", "어도비", "소형 실적 0"]


REAL_GET = econcal._get      # conftest 가 테스트마다 _get 을 바꾸기 전의 진짜 함수


def test_empty_response_is_retried_then_reported(monkeypatch):
    import pytest
    answers = [[], [{"gmt": "08:30"}]]
    monkeypatch.setattr(econcal, "_get_once", lambda url, day: answers.pop(0))
    monkeypatch.setattr(econcal.time, "sleep", lambda s: None)
    assert REAL_GET("u", date(2026, 12, 9)) == [{"gmt": "08:30"}]          # 한 번 비어도 다시 받아옴
    monkeypatch.setattr(econcal, "_get_once", lambda url, day: [])
    with pytest.raises(ValueError, match="빈 응답"):
        REAL_GET("u", date(2026, 12, 9))                                    # 끝까지 비면 '없음'이 아니라 실패


def test_forexfactory_backup_when_nasdaq_empty(monkeypatch):
    from kyungbun.sources import ffcal
    ff = [{"title": "CPI m/m", "country": "USD", "date": "2026-12-10T08:30:00-05:00", "forecast": "0.2%", "previous": "0.3%"},
          {"title": "Unemployment Claims", "country": "USD", "date": "2026-12-10T08:30:00-05:00", "forecast": "220K", "previous": "215K"},
          {"title": "CPI y/y", "country": "CNY", "date": "2026-12-08T20:30:00-05:00", "forecast": "0.6%", "previous": "0.7%"},
          {"title": "Bank Holiday", "country": "USD", "date": "2026-12-10T00:00:00-05:00"}]
    monkeypatch.setattr(ffcal, "fetch", lambda: ff)

    def nasdaq(url, day):
        raise ValueError("평일인데 빈 응답")
    monkeypatch.setattr(econcal, "_get", nasdaq)
    items, errors = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day)
    days = {g["date"]: g["items"] for g in econcal.group(items)}
    assert "22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 0.2%, 이전 0.3%)" in days["2026-12-10"]
    assert "22:30 🇺🇸 미국 신규 실업수당 청구건수 (예상 220K, 이전 215K)" in days["2026-12-10"]
    assert days["2026-12-09"][0] == "10:30 🇨🇳 중국 소비자물가지수 (예상 0.6%, 이전 0.7%)"
    assert any("ForexFactory" in e for e in errors)


def test_forexfactory_fills_events_missing_from_partial_nasdaq(monkeypatch):
    """나스닥이 성공했지만 일부 지표(중국 CPI)가 빠진 응답이면 보조 캘린더로 보충, 이미 있는 건 중복 안 함."""
    from kyungbun.sources import ffcal
    ff = [{"title": "CPI y/y", "country": "CNY", "date": "2026-12-08T20:30:00-05:00", "forecast": "0.6%", "previous": "0.7%"},
          {"title": "CPI m/m", "country": "USD", "date": "2026-12-10T08:30:00-05:00", "forecast": "0.2%", "previous": "0.3%"}]
    monkeypatch.setattr(ffcal, "fetch", lambda: ff)
    us_cpi = [{"gmt": "08:30", "country": "United States", "eventName": "CPI", "consensus": "0.2%", "previous": "0.3%"}]
    monkeypatch.setattr(econcal, "_get", lambda url, day: us_cpi if (url == econcal.ECON_URL and day == date(2026, 12, 11))
                        else ([{"gmt": "06:00", "country": "United States", "eventName": "NFIB Small Business Optimism"}]
                              if url == econcal.ECON_URL else []))
    items, errors = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day)
    days = {g["date"]: g["items"] for g in econcal.group(items)}
    assert "10:30 🇨🇳 중국 소비자물가지수 (예상 0.6%, 이전 0.7%)" in days["2026-12-09"]
    assert sum("미국 소비자물가지수(CPI)" in t for t in days["2026-12-10"]) == 1
    assert any("보충" in e and "중국 소비자물가지수" in e for e in errors)
