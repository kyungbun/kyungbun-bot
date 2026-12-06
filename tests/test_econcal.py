"""자동 일정(경제지표·실적·옵션만기) 테스트. 나스닥 응답 형식 예시이며 실제 값이 아닙니다."""
from datetime import date

from kyungbun.market_calendar import is_trading_day
from kyungbun.sources import econcal

ECON_THU = [  # 2026-12-10(목) 미국 동부 시간
    {"gmt": "14:00", "country": "United States", "eventName": "Fed Interest Rate Decision", "consensus": "4.25%", "previous": "4.00%"},
    {"gmt": "14:30", "country": "United States", "eventName": "FOMC Press Conference", "consensus": " ", "previous": "&nbsp;"},
    {"gmt": "10:30", "country": "United States", "eventName": "Crude Oil Inventories", "consensus": "", "previous": "3.288M"},
    {"gmt": "18:50", "country": "Japan", "eventName": "PPI", "consensus": "7.2%", "previous": "7.1%"},
]
ECON_FRI = [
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


def test_econ_converts_to_kst_and_filters():
    thu = econcal.parse_econ(ECON_THU, date(2026, 12, 10))
    texts = {i["text"]: i["kst_date"] for i in thu}
    # 미국 14:00(동부) = 한국 다음 날 04:00
    assert texts["04:00 🇺🇸 미국 FOMC 금리 결정 (예상 4.25%, 이전 4.00%)"] == date(2026, 12, 11)
    assert texts["04:30 🇺🇸 파월 의장 기자회견"] == date(2026, 12, 11)
    assert not any("Crude" in t or "PPI" in t for t in texts)          # 주요 지표만
    fri = econcal.parse_econ(ECON_FRI, date(2026, 12, 11))
    t = [i["text"] for i in fri]
    assert "22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 -0.1%·3.7%, 이전 0.4%·3.7%)" in t   # 같은 지표 두 줄은 합침
    assert "22:30 🇺🇸 미국 근원 소비자물가지수(CPI) (예상 2.9%, 이전 2.6%)" in t
    assert "🇰🇷 한국 수출 (이전 5.1%)" in t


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
    assert set(days["2026-12-10"]) == {"🇰🇷 국내 선물·옵션 동시만기일", "🇺🇸 Big Bank(BIGC) 실적 발표 (저녁, 미국 장 시작 전, 예상 EPS $2.00)"}
    fri = days["2026-12-11"]
    assert fri[0] == "직접 등록한 일정" and fri[1].startswith("04:00 🇺🇸 미국 FOMC")       # 직접 등록 먼저, 그다음 시각순
    assert fri.index("04:30 🇺🇸 파월 의장 기자회견") < fri.index("22:30 🇺🇸 미국 소비자물가지수(CPI) (예상 -0.1%·3.7%, 이전 0.4%·3.7%)")
    assert any("브로드컴" in x for x in fri)


def test_collect_survives_errors(monkeypatch):
    def boom(url, day):
        raise RuntimeError("403")
    monkeypatch.setattr(econcal, "_get", boom)
    items, errors = econcal.collect(date(2026, 12, 7), date(2026, 12, 13), is_trading_day)
    assert [i["text"] for i in items] == ["🇰🇷 국내 선물·옵션 동시만기일"] and errors
