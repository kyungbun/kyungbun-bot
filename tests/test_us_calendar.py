# tests/test_us_calendar.py  (날짜·결과는 [실제: holidays.NYSE 라이브러리 값], NYSE 공지 기준)
from datetime import date, datetime
from kyungbun.us_calendar import *
from zoneinfo import ZoneInfo

def test_holidays():  # [실제: holidays.NYSE 라이브러리 값]
    assert not is_us_trading_day(date(2026, 12, 25))
    assert not is_us_trading_day(date(2027, 1, 18))
    assert not is_us_trading_day(date(2027, 3, 26))      # Good Friday (한국은 평일)
    assert is_us_trading_day(date(2026, 12, 21))
    assert next_us_trading_day(date(2026, 12, 24)) == date(2026, 12, 28)

def test_early_close():
    assert is_early_close(date(2026, 11, 27)) and is_early_close(date(2026, 12, 24))
    assert is_early_close(date(2027, 11, 26))
    assert not is_early_close(date(2027, 12, 24))           # 대체 휴장일
    assert not is_early_close(date(2026, 12, 23))

def test_dst_session():
    o, c = session_kst(date(2026, 12, 18))                  # 겨울: 23:30~06:00
    assert (o.hour, o.minute, c.hour, c.day) == (23, 30, 6, 19)
    o, c = session_kst(date(2027, 3, 15))                   # 서머타임 시작 다음 날: 22:30~05:00
    assert (o.hour, c.hour) == (22, 5)
    assert is_dst(date(2027, 3, 15)) and not is_dst(date(2027, 3, 12))

def test_last_closed():
    kst = ZoneInfo("Asia/Seoul")
    assert last_closed_session(datetime(2026, 12, 19, 6, 30, tzinfo=kst)) == date(2026, 12, 18)
    assert last_closed_session(datetime(2026, 12, 19, 5, 59, tzinfo=kst)) == date(2026, 12, 17)
    assert last_closed_session(datetime(2026, 12, 28, 6, 30, tzinfo=kst)) == date(2026, 12, 24)  # 성탄 연휴 뒤 월요일 아침
    assert last_closed_session(datetime(2026, 12, 25, 3, 5, tzinfo=kst)) == date(2026, 12, 24)   # 조기 폐장 03:00

def test_kst_hm():
    assert kst_hm(date(2026, 12, 18), OPEN) == "23:30"
    assert kst_hm(date(2026, 12, 18), CLOSE) == "12/19 06:00"


def test_closed_reason():  # [실제: holidays.NYSE 라이브러리 값]
    assert closed_reason(date(2026, 12, 25)) == "크리스마스"
    assert closed_reason(date(2027, 12, 24)) == "크리스마스 대체 휴일"
    assert closed_reason(date(2026, 12, 19)) == "주말"
    assert closed_reason(date(2026, 12, 21)) == ""
