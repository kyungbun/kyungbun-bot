"""12/14 [D] 아침 초안 피드백 (모의 테스트). 문구·값 출처는 줄마다 [실제]/[임의] 표시."""
import json
from datetime import date
from pathlib import Path

from kyungbun import collect, releases, validate
from kyungbun.sources import econcal, yahoo
from kyungbun.writer import TemplateWriter

FIX = Path(__file__).parent / "fixtures"


def _morning():
    return json.loads((FIX / "snapshot_morning.json").read_text(encoding="utf-8"))     # 픽스처 [임의]


# 1) 체크포인트 지수 숫자 줄 금지
def test_checkpoint_index_line_fails():
    bad = ("🇰🇷 오늘 국장 체크포인트\n"
           "• 코스피 5,064.32 (🔽-5.36%) · 코스닥 707.88 (🔽-0.49%)\n"      # 코스피 [실제: 12/14 07:45 아침 초안], 코스닥 값 [임의]
           "• 반도체 대형주 반등 여부")                                           # [임의]
    assert any("체크포인트에 지수 숫자 줄" in f for f in validate.check_checkpoint_numbers(bad, {}))
    ok = "🇰🇷 오늘 국장 체크포인트\n• 코스피 5,000선 지지 여부\n• 외국인 반도체 매도 강도"   # [임의] 판단 포인트
    assert validate.check_checkpoint_numbers(ok, {}) == []
    # 체크포인트 밖 국내 지수 블록은 그대로 허용
    assert validate.check_checkpoint_numbers("🇰🇷 전일 국내 지수\n• 코스피 5,064.32 🔽-5.36%", {}) == []


# 2) 💱 환율·원자재 제목과 원자재 줄
def test_live_title_needs_commodity_line():
    snap = {"global_markets": [{"symbol": "CL=F", "name": "WTI 유가"}]}
    bad = "💱 환율·원자재 (07:45 기준)\n• 원/달러 환율 1,324.86 🔺+0.20%"               # 값 [임의]
    assert validate.check_live_title(bad, snap)
    assert validate.check_live_title(bad + "\n• WTI 유가 58.10 🔽-3.20%", snap) == []    # 값 [임의]
    assert validate.check_live_title("💱 환율 (07:45 기준)\n• 원/달러 환율 1,324.86 🔺+0.20%", snap) == []


def test_template_title_follows_rows():
    snap = _morning()
    with_cmd = any(r.get("symbol") in validate.COMMODITY_SYMBOLS and r.get("basis") == "실시간" for r in snap["global_markets"])
    text = TemplateWriter().write(snap, "flat")
    assert ("💱 환율·원자재" in text) == with_cmd and validate.check_live_title(text, snap) == []
    snap["global_markets"] = [r for r in snap["global_markets"] if r.get("symbol") not in validate.COMMODITY_SYMBOLS]
    text = TemplateWriter().write(snap, "flat")
    assert "💱 환율·원자재" not in text


# 3) 금리 소수 둘째 자리
def test_rate_decimals():
    assert validate.check_rate_decimals("• 미국 10년물 금리 4.883% (🔺2.1bp)", {})             # 4.883 [실제: 12/14 아침 초안], bp [임의]
    assert validate.check_rate_decimals("• 미국 10년물 금리 4.88% (🔺2.1bp)", {}) == []
    assert validate.check_rate_decimals("• 한국 수출 (이전 100.2%)", {}) == []


def test_yahoo_rate_rounded(monkeypatch):
    monkeypatch.setattr(yahoo, "quote", lambda s: {"price": 4.883, "prev_close": 4.862, "change": 0.021, "change_pct": 0.43})  # [임의]
    rows, _ = yahoo.quotes([("^TNX", "미국 10년물 금리")])
    assert rows[0]["price"] == 4.88 and rows[0]["change_bp"] == 2.1 and rows[0]["change_pct"] is None


# 4) 예상=이전 → 본문엔 이전만, 경고 유지
def test_same_forecast_previous_body_shows_previous_only():
    # 나스닥 원본 행 [실제: 12/14 07:5x KST 나스닥 econ calendar 2026-12-15 조회, 한국 Exports 19:00 ET]
    row = {"gmt": "19:00", "country": "South Korea", "eventName": "Exports", "actual": "&nbsp;",
           "consensus": "100.2%", "previous": "100.2%"}
    # 12/16 [F]9: 12/15(관세청 발표일 아님) 한국 수출 행은 이제 일정에서 빠짐 → 같은 값 표시 규칙은 날짜만 12/01 로 바꿔 확인 [임의: 날짜]
    assert econcal.parse_econ([row], date(2026, 12, 15)) == []
    q = date(2026, 12, 1)
    it = [i for i in econcal.parse_econ([row], q) if i["name"] == "한국 수출"][0]
    assert it["text"] == "09:00 🇰🇷 한국 수출 (이전 100.2%)" and it["kst"].strftime("%m/%d %H:%M") == "12/01 09:00"
    assert collect.calendar_warnings([it]) == ["일정 예상치와 이전치가 같음(예상 100.2%) → 본문엔 이전만: 09:00 🇰🇷 한국 수출 (이전 100.2%)"]
    diff = dict(row, consensus="98.0%")                                                     # [임의]
    assert "예상 98.0%" in econcal.parse_econ([diff], q)[0]["text"]


def test_multi_row_keeps_real_forecast():
    # CPI 전년비 예상=이전이어도 전월비 예상이 다르면 예상은 진짜 → 둘 다 유지 (값 [실제: 12/10 CPI 일정, test_releases 와 같은 값])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    kst = datetime(2026, 12, 10, 22, 30, tzinfo=ZoneInfo("Asia/Seoul"))
    ff = [{"title": "CPI y/y", "forecast": "3.7%", "previous": "3.7%"}, {"title": "CPI m/m", "forecast": "-0.1%", "previous": "0.4%"}]
    rows = [{"consensus": "3.7%", "previous": "3.7%"}, {"consensus": "-0.1%", "previous": "0.4%"}]
    it = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": kst, "rows": rows, "text": "x"}
    releases.label_calendar([it], ff)
    assert "전년비 예상 3.7%·이전 3.7%" in it["text"] and not it["same_forecast_previous"]
    rows2 = [{"consensus": "3.7%", "previous": "3.7%"}, {"consensus": "0.4%", "previous": "0.4%"}]        # [임의] 모든 행 같음
    it2 = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": kst, "rows": rows2, "text": "x"}
    releases.label_calendar([it2], [dict(ff[0]), dict(ff[1], forecast="0.4%")])
    assert "예상" not in it2["text"] and it2["same_forecast_previous"]


def test_flat_commodity_uses_last_session(monkeypatch):
    # 일봉 종가 [실제: 12/14 07:58 KST 야후 CL=F range=5d 일봉], 타임스탬프 [실제: 같은 응답]
    daily = {"chart": {"result": [{"timestamp": [1796878800, 1796965200],
                                   "indicators": {"quote": [{"close": [81.91000366210938, 77.19999694824219]}]}}]}}
    monkeypatch.setattr(yahoo, "quote", lambda s: {"price": 77.2, "prev_close": 77.2, "change": 0.0, "change_pct": 0.0})
    monkeypatch.setattr(yahoo, "get_json", lambda url, params=None: daily)
    rows, errs = yahoo.quotes([("CL=F", "WTI 유가")])
    r = rows[0]
    assert round(r["change_pct"], 2) == -5.75 and r["vs"] == "12/11(금) 마감, 전 거래일 대비" and errs == []
    # 움직임이 있는 종목·환율은 그대로
    monkeypatch.setattr(yahoo, "quote", lambda s: {"price": 1324.86, "prev_close": 1322.0, "change": 2.86, "change_pct": 0.22})  # [임의]
    rows, _ = yahoo.quotes([("KRW=X", "원/달러 환율"), ("CL=F", "WTI 유가")])
    assert all("vs" not in r for r in rows)
