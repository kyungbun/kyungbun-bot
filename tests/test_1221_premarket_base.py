"""12/21 us_pre 초안: 프리마켓 등락률을 '금요일 종가'가 아니라 '목요일 종가' 기준으로 계산한 버그.

[실제: 12/21 22:45 us_pre 초안(사용자 붙여넣기)] 테슬라 398.29달러 🔺+5.92%, 팔란티어 205.66 🔺+5.57%, 알파벳 292.85 🔺+4.62%
[실제: 야후 일봉, 작업 환경 12/21 23:3x 조회] 종가 12/17 → 12/18: TSLA 376.03 → 393.33, PLTR 194.80 → 204.26, GOOGL 279.92 → 282.49
→ 398.29/376.03 = +5.92% (목 기준, 틀림) vs 398.29/393.33 = +1.26% (금 기준, 맞음)
"""
import copy
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kyungbun import us_collect
from kyungbun.sources import yahoo

from .test_us_channel import DEPS, _k, make_settings

FIX = Path(__file__).parent / "fixtures"
ET = ZoneInfo("America/New_York")


def _monday_chart():
    """실제 12/18 응답 구조를 월요일 장 전 모양으로: 정규장 마지막 = 금(12/18) 종가, chartPreviousClose = 목 종가.
    가격 값은 [실제: 위 TSLA 값], 시각 이동은 [임의: 구조만 재현]."""
    raw = copy.deepcopy(json.loads((FIX / "yahoo_nvda_prepost_20261218.json").read_text(encoding="utf-8")))
    r = raw["chart"]["result"][0]
    m = r["meta"]
    shift = 3 * 86400                                        # 12/18(금) → 12/21(월)
    for k in ("pre", "regular", "post"):
        m["currentTradingPeriod"][k]["start"] += shift
        m["currentTradingPeriod"][k]["end"] += shift
    m["regularMarketPrice"], m["chartPreviousClose"], m["previousClose"] = 393.33, 376.03, 376.03
    m["regularMarketTime"] = int(datetime(2026, 12, 18, 16, 0, tzinfo=ET).timestamp())
    pre = m["currentTradingPeriod"]["pre"]
    r["timestamp"] = [pre["start"] + 60, pre["start"] + 120]
    r["indicators"]["quote"][0]["close"] = [397.0, 398.29]
    return raw


def test_premarket_base_is_last_regular_close():
    p = yahoo.premarket("TSLA", date(2026, 12, 21), get=lambda *a, **k: _monday_chart())
    assert p["prev_close"] == 393.33 and round(p["change_pct"], 2) == 1.26


def test_us_pre_rebases_on_daily_close():
    """프리마켓 값이 목요일 기준으로 와도 일봉 금요일 종가로 다시 계산하고 기록을 남김."""
    def pre(sym, et_day):
        return {"TSLA": {"price": 398.29, "prev_close": 376.03, "change": 22.26, "change_pct": 5.92}}.get(sym)
    bars = {"TSLA": {date(2026, 12, 17): (376.03, 376.03), date(2026, 12, 18): (393.33, 393.33)}}
    s = make_settings()
    s.us["watch"] = ["TSLA"]
    snap = us_collect.build("us_pre", s, _k(2026, 12, 21, 22, 45),
                            {**DEPS, "premarket": pre, "bars_of": lambda sym: bars.get(sym, {})})
    row = snap["us_premarket"][0]
    assert row["prev_close"] == 393.33 and round(row["change_pct"], 2) == 1.26
    assert snap["basis"]["premarket"] == "12/21 22:45 기준, 12/18(금) 종가 대비"      # 12/21 [U4] 제목 형식
    assert any("프리마켓 기준가 보정 TSLA: 376.03 → 12/18(금) 종가 393.33" in e for e in snap["errors"])
