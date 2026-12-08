"""선물 줄: 가격+등락률 한 줄, '나스닥100 선물' 이름 (2026-12-08 요청). 값 표시: [실제: 출처] / [임의]."""
from kyungbun import validate
from kyungbun.writer import TemplateWriter, futures_line

# 가격 [실제: 12/8 regen 보고서 - 나스닥 선물 26,533.00 / S&P500 선물 7,234.75 는 사용자 예시], 등락률 [실제: 사용자 예시 형식]
NQ = {"symbol": "NQ=F", "name": "나스닥100 선물", "price": 26533.00, "change_pct": 0.16, "basis": "실시간",
      "vs": "미국 정규장 마감 06:00 이후"}
ES = {"symbol": "ES=F", "name": "S&P500 선물", "price": 7234.75, "change_pct": 0.04, "basis": "실시간",
      "vs": "미국 정규장 마감 06:00 이후"}
IXIC = {"symbol": "^IXIC", "name": "나스닥", "price": 23826.04, "change_pct": 0.5}   # 23,826.04 [실제: 12/8 regen], 등락률 [임의]


def test_line_format_and_order():
    assert futures_line([ES, NQ]) == ("나스닥100 선물 26,533 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% "
                                      "(미국 정규장 마감 06:00 이후)")
    assert futures_line([]) == ""


def test_futures_price_checked_separately_from_nasdaq_composite():
    snap = {"kind": "morning", "global_markets": [IXIC, NQ, ES]}
    ok = "💱 환율·선물\n• " + futures_line([NQ, ES])
    assert validate.check_numbers(ok, snap) == []
    bad = "💱 환율·선물\n• S&P500 선물 7,334.75 🔺+0.04%"
    assert validate.check_numbers(bad, snap)
    mixed = "🇺🇸 미국장\n• 나스닥 23,826.04 🔺+0.50%"
    assert validate.check_numbers(mixed, snap) == []


def test_morning_template_one_line():
    snap = {"kind": "morning", "as_of": "2026-12-09 07:40 KST", "weekday": "수", "basis": {"live": "12/9 07:40 기준"},
            "global_markets": [dict(IXIC, basis="미국 종가"), NQ, ES]}
    text = TemplateWriter().write(snap, "flat")
    assert "• 나스닥100 선물 26,533 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% (미국 정규장 마감 06:00 이후)" in text
    assert text.count("나스닥100 선물") == 1 and "• S&P500 선물" not in text   # 한 줄로 합쳐짐


def test_closing_template_futures_section():
    vs = "전일 미국 정규장 마감 대비"
    snap = {"kind": "closing", "as_of": "2026-12-09 16:00 KST", "weekday": "수", "basis": {"live": "12/9 16:00 기준"},
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5328.41, "change_pct": 2.0}],   # [실제: 12/8 마감 원문]
            "us_futures": [dict(NQ, vs=vs), dict(ES, vs=vs)]}
    text = TemplateWriter().write(snap, "up")
    assert "🇺🇸 미국 지수 선물 (12/9 16:00 기준)\n• 나스닥100 선물 26,533 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% (전일 미국 정규장 마감 대비)" in text


def test_regen_renames_old_nasdaq_futures():
    from kyungbun import regen
    from tests.test_bot_flow import make_settings
    snap = {"kind": "closing", "as_of": "2026-12-08 16:00 KST", "us_futures": [dict(NQ, name="나스닥 선물")]}
    assert regen.upgrade(snap, make_settings(), None, refetch=False)["us_futures"][0]["name"] == "나스닥100 선물"
