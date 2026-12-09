"""2차 regen(2026-12-08) 피드백 1~4. 값 표시: [실제: 출처] / [임의]."""
import asyncio
from datetime import date

import pytest

from kyungbun import closingctx as cc, sentlog, validate
from kyungbun.newsclean import price_mismatches
from kyungbun.sources import econcal


# 1) 한국 GDP 예상·이전 칸
def test_econ_rows_keep_fields_and_flag_same():
    # [실제: 나스닥 economicevents date=2026-12-09, 12/8 19시 조회]
    rows = [{"gmt": "18:00", "country": "South Korea", "eventName": "GDP", "consensus": "3.4%", "previous": "3.7%"},
            {"gmt": "18:00", "country": "South Korea", "eventName": "GDP", "consensus": "1.0%", "previous": "0.6%"}]
    it = econcal.parse_econ(rows, date(2026, 12, 9))[0]
    assert it["text"] == "08:00 🇰🇷 한국 GDP (예상 3.4%·1.0%, 이전 3.7%·0.6%)"
    assert not it["same_forecast_previous"] and len(it["rows"]) == 2
    same = [dict(r, previous=r["consensus"]) for r in rows]            # 이전 칸 = 예상 칸 [임의: 12/8 발송본 증상 재현]
    assert econcal.parse_econ(same, date(2026, 12, 9))[0]["same_forecast_previous"]


def test_forecast_equals_previous_warning():
    text = "📅 내일 일정\n• 08:00 🇰🇷 한국 GDP (예상 1.0%·3.4%, 이전 1.0%·3.4%)"     # [실제: 12/8 regen 보고서 2차]
    assert validate.forecast_previous_warnings(text, {})
    ok = "• 08:00 🇰🇷 한국 GDP (예상 3.4%·1.0%, 이전 3.7%·0.6%)"                    # [실제: 나스닥 조회]
    assert validate.forecast_previous_warnings(ok, {}) == []


# 2) 테마의 결말 선정
def test_theme_outcome_ranks_and_groups_peers():
    mentions = {"LG에너지솔루션": {"pct": 4.47, "slot": "10:00"},        # [실제: 12/8 10:00 발송본]
                "빅웨이브로보틱스": {"pct": 10.0, "slot": "12:30"},      # [임의]
                "KB금융": {"pct": 1.0, "slot": "12:30"}}                 # [임의]
    closes = {"LG에너지솔루션": 7.95, "빅웨이브로보틱스": 11.0, "KB금융": 1.5}   # LG엔솔 [실제: 마감 원문] / 나머지 [임의]
    out = cc.theme_outcome(mentions, closes, peers={"삼성SDI": 7.47, "에코프로": None})  # 삼성SDI [실제: 마감 원문]
    # 12/9 피드백 8번: 그날 처음 나온 같은 테마 종목(삼성SDI)은 묶지 않음 → 다룬 종목만, 변화 폭 순
    assert out["lines"][0] == "LG에너지솔루션 10:00 +4.47% → 마감 +7.95%"
    assert out["lines"][1].startswith("빅웨이브로보틱스")
    assert len(out["lines"]) == 3 and "삼성SDI" not in out["names"]


def test_peer_alone_not_added_without_mention():
    out = cc.theme_outcome({"KB금융": {"pct": 1.0, "slot": "12:30"}}, {"KB금융": 1.5}, peers={"삼성SDI": 7.47})  # [임의]
    assert out["lines"] == ["KB금융 12:30 +1.00% → 마감 +1.50%"]


def test_stocks_in_multi_stock_line():
    snap = {"rankings": {"r": [{"name": "삼성전자"}, {"name": "LG에너지솔루션"}]}}
    text = "• 삼성전자 🔺+0.50% · LG에너지솔루션 🔺+4.47%"            # 0.50 [임의] / 4.47 [실제: 10:00 발송본]
    assert sentlog.stocks_in(text, snap) == {"삼성전자": 0.5, "LG에너지솔루션": 4.47}


def test_theme_priority_and_no_overlap_with_bigcaps():
    to = cc.theme_outcome({"LG에너지솔루션": {"pct": 4.47, "slot": "10:00"}, "삼성SDI": {"pct": 3.0, "slot": "12:30"}},
                          {"LG에너지솔루션": 7.95, "삼성SDI": 7.47})               # 삼성SDI 12:30 3.0 [임의]
    snap = {"kind": "closing", "theme_outcome": to}
    bad = ("🔔 마감\n😺 인사\n\n🧩 오늘 테마의 결말\n• 빅웨이브로보틱스 마감 +11.00%\n\n🏢 대형주 흐름\n"
           "• LG에너지솔루션 +7.95% · 삼성SDI +7.47%")
    fails = validate.check_theme_outcome(bad, snap)
    assert any("테마의 결말 누락" in f for f in fails)
    dup = "🧩 오늘 테마의 결말\n• " + to["lines"][0] + "\n\n🏢 대형주 흐름\n• 삼성SDI +7.47%"
    assert any("중복" in f for f in validate.check_theme_outcome(dup, snap))
    good = "🧩 오늘 테마의 결말\n• " + to["lines"][0] + "\n\n🏢 대형주 흐름\n• 삼성전자 +0.81%"
    assert validate.check_theme_outcome(good, snap) == []


# 3) 구간 표현
@pytest.mark.parametrize("text,ok", [
    ("원/달러 환율 1,319원대 마감", True),     # 실제 1,319.68 [실제: 12/8 마감 원문]
    ("환율 1,318원대", False),
    ("코스피 5,300선 회복", True),             # 실제 5,328.41 [실제: 12/8 마감 원문]
    ("코스피 5,300포인트대", True),
    ("코스피 5,400선 돌파", False),
    ("원/달러 1,320원 대비", True),            # 대비 는 구간 아님 → 기존처럼 정확값(허용오차) 비교
])
def test_range_expressions(text, ok):
    snap = {"fx": [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1319.68}],
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5328.41}]}
    assert (price_mismatches(text, snap) == []) is ok


# 4) 재현 전용 블록
def test_repro_block_blocked_on_live():
    text = "🔔 마감\n\n⚠️ 재현에 쓸 그날 값이 없는 항목\n• 장중 고가·저가: [실제 값 없음]"
    assert validate.check_repro_block(text, {"kind": "closing"})
    assert validate.check_repro_block(text, {"kind": "closing", "reproduction": True}) == []


def test_template_live_path_never_prints_block():
    from kyungbun.writer import TemplateWriter
    snap = {"kind": "closing", "as_of": "2026-12-08 16:00 KST", "weekday": "화", "missing_values": ["x"],
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5328.41, "change_pct": 2.0}]}  # [실제: 마감 원문]
    assert "[실제 값 없음]" not in TemplateWriter().write(snap, "up")


def test_publish_refuses_repro_block():
    from types import SimpleNamespace
    from kyungbun.bot import BriefingBot
    self = SimpleNamespace(s=SimpleNamespace(channel_kr="@x"))
    d = SimpleNamespace(test=False, text="본문\n⚠️ 재현에 쓸 그날 값이 없는 항목\n• a: [실제 값 없음]")
    with pytest.raises(RuntimeError, match="재현 전용"):
        asyncio.run(BriefingBot.publish(self, None, d))
