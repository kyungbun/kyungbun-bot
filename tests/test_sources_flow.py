"""12/9 현대모비스 '외국인·기관 순매수 1위' 오류 재발 방지 + 줄별 출처(/sources, 📎 출처 보기).

숫자 출처 표시:
- 현대모비스 12/9 투자자별 순매수(주): 개인 -75,518 · 외국인 -19,120 · 기관 +94,059 [실제: 사용자 증권사 앱 종목투자자 화면]
- 현대모비스 12/9 등락률 +9.13% [실제: 12/9 마감시황 발송본·연합뉴스 등 기사 제목]
- 남도일보 기사 발행 12/09 15:34 [실제: 구글 뉴스 RSS pubDate, 12/9 19시 조회]
- 수집 시각 15:58, 그 밖의 ts·링크·다른 종목 값 [임의]
"""
import asyncio
import json
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import citations, collect, stockflow
from kyungbun.sources import naver
from kyungbun.review import PUBLISHED

from tests.test_bot_flow import ADMIN, setup, update_for  # noqa: F401  (fixture)

KST = ZoneInfo("Asia/Seoul")
PUB = datetime(2026, 12, 9, 15, 34, tzinfo=KST).timestamp()          # [실제: 구글 뉴스 RSS]
COLLECTED = datetime(2026, 12, 9, 15, 58, tzinfo=KST).timestamp()    # [임의]
MOBIS = {"date": "2026-12-09", "개인": -75518.0, "외국인": -19120.0, "기관": 94059.0}   # [실제: 증권사 앱]
LINE = "• 현대모비스 🔺+9.13% - 외국인·기관 순매수 1위, 전기차 세액공제 훈풍 (남도일보)"   # [실제: 12/9 발송 문구]


def snap(flows=True, **kw):
    s = {"kind": "closing", "as_of": "2026-12-09 15:58 KST", "as_of_ts": COLLECTED,
         "rankings": {"KOSPI 상승률 상위": [{"name": "현대모비스", "code": "012330", "change_pct": 9.13}]},
         "news": [{"title": "[특징주]현대모비스, 외국인·기관 순매수 1위에 9.13% 오름세…전기차 세액공제 훈풍",
                   "source": "남도일보", "link": "https://example.com/namdo?a=1&b=2",       # 링크 [임의]
                   "published_ts": PUB, "collected_ts": COLLECTED}]}
    if flows:
        s["stock_flows"] = {"현대모비스": dict(MOBIS)}
    s.update(kw)
    return s


def test_mobis_foreign_claim_removed_with_real_flows():
    text, notes = stockflow.fix(f"🔥 오늘의 특징주\n{LINE}", snap())
    assert text.splitlines()[1] == "• 현대모비스 🔺+9.13% - 전기차 세액공제 훈풍 (남도일보)"
    assert "외국인 실제 -19,120주(순매도)" in notes[0]


def test_no_today_data_means_no_flow_claims():
    s = snap(flows=False)
    text, notes = stockflow.fix(f"🔥 오늘의 특징주\n{LINE}", s)
    assert "순매수" not in text and "오늘 종목별 투자자 데이터 없음" in notes[0]
    s = snap(stock_flows={"현대모비스": {**MOBIS, "date": "2026-12-08"}})      # 전날 값은 근거가 안 됨
    assert "순매수" not in stockflow.fix(f"🔥 특징주\n{LINE}", s)[0]


def test_matching_direction_kept_but_rank_needs_list():
    s = snap()
    ok = "• 현대모비스 🔺+9.13% - 전기차 세액공제 훈풍, 기관 순매수 (남도일보)"
    assert stockflow.fix(f"🔥 특징주\n{ok}", s) == (f"🔥 특징주\n{ok}", [])
    ranked = "• 현대모비스 🔺+9.13% - 기관 순매수 1위, 전기차 세액공제 훈풍 (남도일보)"
    text, notes = stockflow.fix(f"🔥 특징주\n{ranked}", s)
    assert "1위" not in text and "순위 근거" in notes[0]
    s["flow_rank"] = {"기관": ["현대모비스"]}                                      # 순매수 상위 목록에 있으면 유지
    assert stockflow.fix(f"🔥 특징주\n{ranked}", s)[1] == []


def test_line_dropped_when_only_flow_reason_and_validate_blocks():
    text, notes = stockflow.fix("🔥 특징주\n• 현대모비스 🔺+9.13% - 외국인 순매수 (남도일보)\n• 끝", snap())
    assert "현대모비스" not in text and any("줄을 뺌" in n for n in notes)
    assert stockflow.check(f"🔥 특징주\n{LINE}", snap())           # 고치지 않은 본문은 검증 실패
    assert stockflow.check("📊 지수 마감\n• 수급: 외국인 순매도 4,000억", snap()) == []   # 지수 수급 줄은 대상 아님


def test_parse_stock_trend_and_collect_today_only():
    row = [{"bizdate": "20261209", "foreignerPureBuyQuant": "-19,120", "organPureBuyQuant": "+94,059",
            "individualPureBuyQuant": "-75,518"}]
    assert naver.parse_stock_trend(row) == MOBIS
    s = snap(flows=False)
    collect.stock_flows(s, date(2026, 12, 9), [], fetch=lambda code: dict(MOBIS))
    assert s["stock_flows"] == {"현대모비스": MOBIS}
    s = snap(flows=False)
    collect.stock_flows(s, date(2026, 12, 9), [], fetch=lambda code: {**MOBIS, "date": "2026-12-08"})
    assert s["stock_flows"] == {} and s["stock_flows_missing"] == ["현대모비스"]


def test_citations_match_and_render():
    rows = citations.match("🔥 특징주\n• 현대모비스 🔺+9.13% - 전기차 세액공제 훈풍 (남도일보)", snap())
    assert len(rows) == 1 and rows[0]["source"] == "남도일보"
    out = citations.render(rows, datetime(2026, 12, 9, 15, 58, tzinfo=KST), KST, "📎 출처")
    assert "남도일보 | [특징주]현대모비스" in out and "발행 12/09 15:34 | 수집 15:58" in out
    assert '<a href="https://example.com/namdo?a=1&amp;b=2">링크</a>' in out and "⚠️" not in out
    late = citations.render(rows, datetime(2026, 12, 10, 16, 0, tzinfo=KST), KST, "x")      # 하루 넘게 지남 [임의]
    assert "⚠️24시간 넘음" in late


def test_bot_saves_sources_fixes_flow_and_shows_button(setup, tmp_path):
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    (tmp_path / "snap.json").write_text(json.dumps(snap(), ensure_ascii=False), encoding="utf-8")
    reply = SimpleNamespace(text=f"🔔 마감시황\n\n🔥 오늘의 특징주\n{LINE}",
                            reply_to_message=SimpleNamespace(message_id=fbot.sent[-1].message_id),
                            reply_text=fbot.send_message)
    asyncio.run(b.on_reply(update_for(ADMIN, message=reply), SimpleNamespace(bot=fbot)))
    d = b.store.get(d.id)
    assert "외국인" not in d.text and "전기차 세액공제 훈풍 (남도일보)" in d.text
    assert d.sources and d.sources[0]["source"] == "남도일보"
    info = fbot.sent[-2].text
    assert "근거 없는 수급·순위 주장을 지웠습니다" in info and "-19,120주" in info
    rows = fbot.sent[-1].kw["reply_markup"].inline_keyboard
    assert rows[1][0].callback_data == f"src:{d.id}" and "출처" in rows[1][0].text

    got = []

    async def answer(*a, **k):
        return None

    async def reply_text(t, **k):
        got.append((t, k))
    q = SimpleNamespace(data=f"src:{d.id}", answer=answer, message=SimpleNamespace(reply_text=reply_text))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert "남도일보" in got[0][0] and got[0][1]["parse_mode"] == "HTML"

    d.status = PUBLISHED                                   # /sources (인자 없음) → 가장 최근 발송본
    b.store.update(d)
    got.clear()
    msg = SimpleNamespace(reply_text=reply_text)
    asyncio.run(b.cmd_sources(update_for(ADMIN, message=msg), SimpleNamespace(args=[])))
    assert "발송본" in got[0][0] and "남도일보" in got[0][0]
    got.clear()
    asyncio.run(b.cmd_sources(update_for(ADMIN, message=msg), SimpleNamespace(args=["12/7", "closing"])))
    assert got and "#" + d.id in got[0][0]


def test_old_draft_without_sources_uses_snapshot(setup, tmp_path):
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    d.text, d.sources = "🔥 특징주\n• 현대모비스 🔺+9.13% - 전기차 세액공제 훈풍 (남도일보)", []
    (tmp_path / "snap.json").write_text(json.dumps(snap(), ensure_ascii=False), encoding="utf-8")
    out = b.sources_text(d)
    assert "스냅샷으로 다시 맞춤" in out and "남도일보" in out
