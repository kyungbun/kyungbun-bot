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
    assert futures_line([ES, NQ]) == ("나스닥100 선물 26,533.00 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% "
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


def test_morning_futures_under_ewy_in_kr_open_block():
    ewy = {"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 80.0, "change_pct": -2.65, "basis": "미국 종가",
           "section": "kr_open"}      # -2.65 [실제: 12/8 아침 발송본], 80.0 [임의]
    snap = {"kind": "morning", "as_of": "2026-12-09 07:40 KST", "weekday": "수",
            "basis": {"live": "12/9 07:40 기준", "kr_open": "EWY 12/8(화) 미국 종가 · 선물 12/9 07:40"},
            "global_markets": [dict(IXIC, basis="미국 종가"), ewy, dict(NQ, section="kr_open"), dict(ES, section="kr_open"),
                               {"symbol": "GC=F", "name": "금", "price": 4000.0, "change_pct": 0.1, "basis": "실시간"}]}  # [임의]
    text = TemplateWriter().write(snap, "flat")
    block = ("🇰🇷 국장 출발 신호 (EWY 12/8(화) 미국 종가 · 선물 12/9 07:40)\n• 한국 ETF(EWY) 80.00달러 🔽-2.65%\n"
             "• 나스닥100 선물 26,533.00 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% (미국 정규장 마감 06:00 이후)")
    assert block in text
    assert "💱 환율·원자재 (12/9 07:40 기준)\n• 금" in text and text.count("나스닥100 선물") == 1
    assert validate.check_block_basis(text, snap) == []


def test_closing_tonight_preview_section():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from kyungbun.collect import tonight_us
    kst = ZoneInfo("Asia/Seoul")
    now = datetime(2026, 12, 9, 16, 0, tzinfo=kst)
    # FOMC 12/10 04:00·기자회견 04:30 KST [실제: 사용자 예시, 연준 12/9 ET 결정일], 나머지 [임의]
    items = [{"kst": datetime(2026, 12, 10, 4, 30, tzinfo=kst), "name": "연준 의장 기자회견", "flag": "🇺🇸", "priority": 1},
             {"kst": datetime(2026, 12, 10, 4, 0, tzinfo=kst), "name": "미국 FOMC 금리 결정", "flag": "🇺🇸", "priority": 1},
             {"kst": datetime(2026, 12, 9, 22, 30, tzinfo=kst), "name": "미국 주간 원유 재고", "flag": "🇺🇸", "priority": 2},
             {"kst": datetime(2026, 12, 10, 10, 30, tzinfo=kst), "name": "중국 CPI", "flag": "🇨🇳", "priority": 1},
             {"kst": datetime(2026, 12, 10, 22, 30, tzinfo=kst), "name": "미국 소비자물가(CPI)", "flag": "🇺🇸", "priority": 1}]
    tonight = tonight_us(items, now)
    assert tonight == ["12/10(목) 04:00 🇺🇸 FOMC 금리 결정", "04:30 🇺🇸 연준 의장 기자회견"]   # 12/24 [8]: 시각 먼저
    vs = "전일 미국 정규장 마감 대비"
    snap = {"kind": "closing", "as_of": "2026-12-09 16:00 KST", "weekday": "수",
            "basis": {"live": "12/9 16:00 기준", "tonight": "16:00 기준"},
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5328.41, "change_pct": 2.0}],   # [실제: 12/8 마감 원문]
            "us_futures": [dict(NQ, vs=vs), dict(ES, vs=vs)], "tonight_us": tonight}
    text = TemplateWriter().write(snap, "up")
    assert ("🌙 오늘 밤 미국장 미리보기 (16:00 기준)\n"
            "• 나스닥100 선물 26,533.00 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% (전일 미국 정규장 마감 대비)\n"
            "• 12/10(목) 04:00 🇺🇸 FOMC 금리 결정 · 04:30 🇺🇸 연준 의장 기자회견") in text
    assert validate.check_tonight_preview(text) == []


def test_tonight_preview_no_direction_call():
    for bad in ("선물 상승세로 오늘 밤 미국장은 상승 출발이 예상됩니다", "나스닥이 오를 전망입니다", "강세가 예상됩니다"):
        text = f"🌙 오늘 밤 미국장 미리보기 (16:00 기준)\n• 나스닥100 선물 26,533 🔺+0.16%\n• {bad}"
        assert validate.check_tonight_preview(text), bad
    ok = "🌙 오늘 밤 미국장 미리보기 (16:00 기준)\n• 선물은 소폭 상승 중입니다"
    assert validate.check_tonight_preview(ok) == []


def test_regen_renames_old_nasdaq_futures():
    from kyungbun import regen
    from tests.test_bot_flow import make_settings
    snap = {"kind": "closing", "as_of": "2026-12-08 16:00 KST", "us_futures": [dict(NQ, name="나스닥 선물")]}
    assert regen.upgrade(snap, make_settings(), None, refetch=False)["us_futures"][0]["name"] == "나스닥100 선물"
