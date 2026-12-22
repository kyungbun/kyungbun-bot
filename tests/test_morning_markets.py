"""원/달러 서울 종가 기준, 선물 마감 이후 변화, 국장 출발 신호(EWY) - 모의 테스트.
값 표시: [실제: 출처] / [임의]"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, regen
from kyungbun.sources import yahoo
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")


def kst(*a):
    return datetime(*a, tzinfo=KST).timestamp()


# [실제: 야후 KRW=X 5분봉, 2026-12-08 08:01 KST 조회] 12/7 15:25 봉 종가 1,314.28 / [임의] 나머지 봉
FX_BARS = [(kst(2026, 12, 4, 15, 25), 1322.28), (kst(2026, 12, 7, 15, 20), 1314.5),
           (kst(2026, 12, 7, 15, 25), 1314.28), (kst(2026, 12, 7, 15, 30), 1314.9), (kst(2026, 12, 8, 7, 40), 1312.29)]
# [실제: 야후 ES=F 5분봉, 2026-12-08 07:57 KST 조회] 15:55 ET 봉 7,231.50 / 16:55 ET 봉 7,230.75
ES_BARS = [(datetime(2026, 12, 7, 15, 50, tzinfo=ET).timestamp(), 7233.0),       # [임의]
           (datetime(2026, 12, 7, 15, 55, tzinfo=ET).timestamp(), 7231.5),
           (datetime(2026, 12, 7, 16, 55, tzinfo=ET).timestamp(), 7230.75)]


def bars(monkeypatch, table):
    monkeypatch.setattr(yahoo, "_bars", lambda sym, rng: table[sym])


def test_price_at_uses_bar_before():
    assert yahoo.price_at(FX_BARS, kst(2026, 12, 7, 15, 30)) == 1314.28
    assert yahoo.price_at(FX_BARS, kst(2026, 12, 6, 15, 30)) is None          # 일요일: 30분 안에 봉 없음


def test_fx_vs_previous_seoul_close(monkeypatch):
    """[실제: 사용자 보고] 어제 마감 1,314.22 → 오늘 1,312.29 이면 약 -0.15% (예전엔 -0.44%)."""
    bars(monkeypatch, {"KRW=X": FX_BARS})
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1312.29, "change_pct": -0.44}]   # [실제: 12/8 아침 발송본]
    errors = []
    collect.apply_seoul_fx(rows, date(2026, 12, 8), "morning", datetime(2026, 12, 8, 7, 45, tzinfo=KST),
                           make_settings(), errors)
    r = rows[0]
    assert r["prev_close"] == 1314.28 and round(r["change_pct"], 2) == -0.15 and r["vs"] == "12/7(월) 서울 종가 대비"   # 12/22 [2]
    assert errors == []
    assert "1,312.29원 🔽-0.15% (12/7(월) 서울 종가 대비)" in TemplateWriter().write(
        {"kind": "early", "as_of": "2026-12-08 10:00 KST", "fx": rows}, "flat")


def test_fx_monday_names_friday_and_closing_uses_1530(monkeypatch):
    bars(monkeypatch, {"KRW=X": FX_BARS})
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1316.0}]                       # [임의]
    collect.apply_seoul_fx(rows, date(2026, 12, 7), "morning", datetime(2026, 12, 7, 7, 45, tzinfo=KST),
                           make_settings(), [])
    assert rows[0]["vs"] == "12/4(금) 서울 종가 대비" and rows[0]["prev_close"] == 1322.28
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1315.5}]                       # [임의] 16:00 값
    collect.apply_seoul_fx(rows, date(2026, 12, 7), "closing", datetime(2026, 12, 7, 16, 0, tzinfo=KST),
                           make_settings(), [])
    assert rows[0]["price"] == 1314.28 and rows[0]["vs"] == "12/4(금) 서울 종가 대비"   # 12/21 [16]: '오늘 서울 종가,' 삭제


def test_fx_without_seoul_close_says_so(monkeypatch):
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1312.29, "change_pct": -0.44}]
    errors = []
    collect.apply_seoul_fx(rows, date(2026, 12, 8), "morning", datetime(2026, 12, 8, 7, 45, tzinfo=KST),
                           make_settings(), errors)
    assert rows[0]["vs"] == "야후 직전 종가 대비" and rows[0]["change_pct"] == -0.44
    assert "서울 종가(15:30)를 못 받아" in errors[-1]


def test_futures_since_us_close_or_dropped(monkeypatch):
    bars(monkeypatch, {"ES=F": ES_BARS, "NQ=F": []})
    rows = [{"symbol": "ES=F", "name": "S&P500 선물", "price": 7230.75, "change_pct": -1.02},   # [실제: 12/8 아침 발송본 -1.02%]
            {"symbol": "NQ=F", "name": "나스닥 선물", "price": 1.0, "change_pct": -1.2},         # [임의]
            {"symbol": "CL=F", "name": "WTI 유가", "price": 83.0, "change_pct": 0.2}]            # [임의]
    errors = []
    out = collect.apply_futures_since_close(rows, datetime(2026, 12, 8, 7, 45, tzinfo=KST), KST, errors)
    assert [r["symbol"] for r in out] == ["ES=F", "CL=F"]                                    # 계산 못 한 선물은 뺌
    es = out[0]
    assert es["prev_close"] == 7231.5 and round(es["change_pct"], 2) == -0.01
    # 마지막 봉 06:55 (CME 휴장 07:00~08:00) → 시세 시각을 밝힘 (12/10)
    assert es["vs"] == "미국 정규장 마감 06:00 이후 · 06:55 시세" and es["basis"] == "실시간"
    assert "나스닥 선물" in errors[0]


def test_ewy_in_kr_open_block():
    snap = {"kind": "morning", "as_of": "2026-12-08 07:45 KST", "us_session": {"label": "간밤", "date": "12/7(월)"},
            "basis": {"us_close": "12/7(월) 미국 종가 기준", "live": "12/8 07:45 기준"},
            "global_markets": [{"symbol": "^GSPC", "name": "S&P500", "price": 7252.8, "change_pct": -0.61, "basis": "미국 종가"},
                               {"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 80.1, "change_pct": -1.3,
                                "basis": "미국 종가", "section": "kr_open"}]}                      # [임의]
    text = TemplateWriter().write(snap, "down")
    print("\n" + text)
    us = text.split("🇺🇸")[1].split("\n\n")[0]
    assert "EWY" not in us
    assert "🇰🇷 국장 출발 신호 (12/7(월) 미국 종가 기준)\n• 한국 ETF(EWY) 80.10달러 🔽-1.30%" in text


def test_replay_old_snapshot_drops_daily_futures():
    snap = {"kind": "morning", "as_of": "2026-12-07 07:45 KST",
            "global_markets": [{"symbol": "ES=F", "name": "S&P500 선물", "price": 7200.0, "change_pct": -1.0},
                               {"symbol": "KRW=X", "name": "원/달러 환율", "price": 1316.59, "change_pct": -0.07},
                               {"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 80.0, "change_pct": 1.0}]}  # [임의]
    regen._upgrade_morning_basis(snap, KST)
    syms = [r["symbol"] for r in snap["global_markets"]]
    assert syms == ["KRW=X", "EWY"] and "ES=F" in snap["dropped_rows"]
    assert snap["global_markets"][0]["vs"] == "야후 직전 종가 대비"
    assert snap["global_markets"][1]["section"] == "kr_open"


def test_preopen_naver_uses_last_daily_close(monkeypatch):
    """[실제: 네이버 m.stock 2026-12-08 08:06 KST 응답] basic: PREOPEN, 5,223.94, 0.00%, localTradedAt 12/8
    / 일별 시세: 12/7 5,223.94 (-17.61, -0.34%)"""
    from kyungbun.sources import naver
    basic = {"code": "KOSPI", "name": "코스피", "price": 5223.94, "change": 0.0, "change_pct": 0.0,
             "market_status": "PREOPEN", "traded_at": "2026-12-08T08:06:22+09:00"}
    daily = [{"localTradedAt": "2026-12-07", "closePrice": "5,223.94", "compareToPreviousClosePrice": "-17.61",
              "compareToPreviousPrice": {"code": "5", "text": "하락", "name": "FALLING"}, "fluctuationsRatio": "-0.34"},
             {"localTradedAt": "2026-12-04", "closePrice": "5,241.55", "compareToPreviousClosePrice": "-276.72",
              "compareToPreviousPrice": {"code": "5"}, "fluctuationsRatio": "-5.01"}]
    monkeypatch.setattr(naver, "get_json", lambda url, params=None: daily)
    out = collect._fix_preopen([basic], date(2026, 12, 8), [])
    assert out == [{"code": "KOSPI", "name": "코스피", "price": 5223.94, "change": -17.61, "change_pct": -0.34,
                    "market_status": "CLOSE", "traded_at": "2026-12-07"}]
    errors = []
    monkeypatch.setattr(naver, "get_json", lambda url, params=None: [])
    assert collect._fix_preopen([basic], date(2026, 12, 8), errors) == [] and "뺌" in errors[-1]
    closed = {**basic, "market_status": "CLOSE", "traded_at": "2026-12-07T15:30:00+09:00"}
    assert collect._fix_preopen([closed], date(2026, 12, 8), []) == [closed]
