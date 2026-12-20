"""미국주식 채널 2단계 (2026-12-19): 토요일 미국 주간 브리핑(us_weekly) · 장 마감 뒤 빅테크 실적 속보(us_earn).

값 표시 (CLAUDE.md 검증 원칙):
- 지수·종목·업종 가격·등락률, 나스닥 실적 일정 행(EPS 실제·예상), 다음 주 일정 문구는 모두 [임의] (모의 테스트용)
- 시간외 주가 파서는 [실제: 야후 NVDA 12/18 includePrePost 응답, 작업 환경 12/19 조회] (fixtures/yahoo_nvda_prepost_20261218.json)
"""
import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from kyungbun import bot as botmod, channels, mood, us_collect, us_earnings, validate
from kyungbun.review import DraftStore, PUBLISHED
from kyungbun.writer import DISCLAIMER, TemplateWriter

from .test_us_channel import ADMIN, CLOSES, DEPS, KR, US, _k, make_settings

FIX = Path(__file__).parent / "fixtures"
MACRO = {"^TNX": (4.30, 4.20), "^TYX": (4.90, 4.85), "DX-Y.NYB": (99.0, 100.0), "CL=F": (70.0, 68.0), "GC=F": (4000.0, 4100.0)}  # [임의]


def week_bars(sym):
    c, p = {**CLOSES, **MACRO}[sym]
    return {date(2026, 12, 11): (p, p), date(2026, 12, 15): (p * 1.001, p * 1.001), date(2026, 12, 18): (c, c)}


NEXT = [{"date": "2026-12-23", "weekday": "수", "items": ["22:30 🇺🇸 미국 PCE 물가지수"]}]          # [임의]
WDEPS = {**DEPS, "bars_of": week_bars, "next_week": lambda: (NEXT, False, [])}


# ---------- us_weekly ----------
def test_us_weekly_snapshot_template_and_validation():
    snap = us_collect.build("us_weekly", make_settings(), _k(2026, 12, 19, 10, 0), WDEPS)
    assert snap["us_week"]["period"] == "12/14~12/18" and snap["basis"]["us_week"] == "12/18(금) 종가, 12/11 대비"
    nas = next(r for r in snap["us_week_indexes"] if r["symbol"] == "^IXIC")
    assert round(nas["change_pct"], 2) == 2.17 and nas["basis"] == "주간"
    tnx = next(r for r in snap["us_week_macro"] if r["symbol"] == "^TNX")
    assert tnx["change_bp"] == 10.0
    text = TemplateWriter().write(snap, mood.pick_mood(snap))
    assert text.startswith("📅 12/19(토) 경분이 미국 주간 브리핑")
    assert "지난주(12/14~12/18) 미국 증시는 S&P500 🔺+1.48%, 나스닥 🔺+2.17%" in text
    assert "💎 빅테크·관심주 주간 (12/18(금) 종가, 12/11 대비)" in text and "• 엔비디아 180.00달러 🔺+4.65%" in text
    assert "• 미국 10년물 금리 4.30% (🔺+10.0bp)" in text and "• 12/23(수) 22:30 🇺🇸 미국 PCE 물가지수" in text
    assert "간밤" not in text and "코스피" not in text and text.endswith(DISCLAIMER) and len(text) <= 2500
    assert validate.check(text, snap) == []
    bad = text.replace("나스닥 23,500.00 🔺+2.17%", "나스닥 23,500.00 🔺+0.21%")       # 하루 등락처럼 바꾸면 실패
    assert any("나스닥" in f for f in validate.check(bad, snap))


def test_us_weekly_calendar_failed_line():
    snap = us_collect.build("us_weekly", make_settings(), _k(2026, 12, 19, 10, 0),
                            {**WDEPS, "next_week": lambda: ([], True, [])})
    text = TemplateWriter().write(snap, mood.pick_mood(snap))
    assert "• 일정을 불러오지 못했습니다" in text and validate.check(text, snap) == []


def test_us_weekly_runs_saturday_only():
    b = botmod.BriefingBot(make_settings())
    from datetime import time as t
    from kyungbun.config import BriefingSchedule
    b.s.briefings["us_weekly"] = BriefingSchedule(t(10, 0), t(11, 30), False, b.s.tz)
    assert b.next_run_kst("us_weekly", _k(2026, 12, 18, 12, 0)) == _k(2026, 12, 19, 10, 0)
    assert b.in_window("us_weekly", _k(2026, 12, 19, 10, 5)) and not b.in_window("us_weekly", _k(2026, 12, 18, 10, 5))
    assert not b.in_window("us_weekly", _k(2026, 12, 20, 10, 5))           # 일요일 아님


# ---------- 시간외 주가 ----------
def test_postmarket_parser_real_fixture():
    raw = json.loads((FIX / "yahoo_nvda_prepost_20261218.json").read_text(encoding="utf-8"))   # [실제]
    p = us_earnings.postmarket("NVDA", date(2026, 12, 18), get=lambda *a, **k: raw)
    assert p["price"] == pytest.approx(141.77, abs=0.01) and p["regular_close"] == pytest.approx(141.22, abs=0.01)
    assert us_earnings.postmarket("NVDA", date(2026, 12, 17), get=lambda *a, **k: raw) is None


# ---------- 실적 속보 ----------
ET_DAY = date(2026, 12, 17)                     # 목 (뉴욕) [임의: 발표일 가정]


def rows(eps=""):
    return [{"symbol": "NVDA", "name": "NVIDIA Corporation", "time": "time-after-hours", "epsForecast": "$0.75",
             "eps": eps, "marketCap": "$3,400,000,000,000", "lastYearRptDt": "11/20/2025"},
            {"symbol": "AAPL", "name": "Apple Inc.", "time": "time-pre-market", "epsForecast": "$1.60", "eps": "$1.70",
             "marketCap": "$3,500,000,000,000", "lastYearRptDt": "1/30/2026"},                 # 장 전 발표 → 대상 아님
            {"symbol": "ORCL", "name": "Oracle", "time": "time-after-hours", "epsForecast": "$1.50", "eps": "$1.60",
             "marketCap": "$500,000,000,000", "lastYearRptDt": "12/10/2025"}]                   # 대상 종목 아님


POST = {"price": 145.20, "regular_close": 140.80, "change": 4.40, "change_pct": 4.40 / 140.80 * 100,
        "price_ts": _k(2026, 12, 18, 6, 15).timestamp()}                                         # [임의]
NOW = _k(2026, 12, 18, 6, 30)                   # 뉴욕 12/17 16:30


def test_scan_waits_for_actual_then_renders():
    st = us_earnings.load_state(ET_DAY.isoformat())
    s = make_settings()
    none = lambda sym: []                           # noqa: E731
    found, errs = us_earnings.scan(s, NOW, st, get=lambda u, d: rows(""), surprise_of=none, post_of=lambda *a: POST)
    assert found == [] and errs == []               # EPS 실제치 없음 → 아직 초안 없음
    found, _ = us_earnings.scan(s, NOW, st, get=lambda u, d: rows("$0.81"), surprise_of=none, post_of=lambda *a: POST)
    assert [f["symbol"] for f in found] == ["NVDA"]
    text = found[0]["text"]
    assert text.splitlines()[0] == "🇺🇸 ⚡ 엔비디아(NVDA) 실적 발표 (미국 12/17(목) 장 마감 후, 한국 06:30 기준)"
    assert "• EPS 0.81달러 · 예상 0.75달러 → 예상 상회 +8.0% (나스닥 실적 일정)" in text
    assert "• 시간외 145.20달러 🔺+3.12% (정규장 종가 140.80달러 대비, 06:15 시세)" in text and text.endswith(DISCLAIMER)
    assert us_earnings.check(text, found[0]["nums"]) == []
    assert us_earnings.check(text.replace("145.20", "150.00"), found[0]["nums"])               # 없는 숫자 → 실패
    nopost, _ = us_earnings.scan(s, NOW, us_earnings.load_state("x"), get=lambda u, d: rows("$0.81"),
                                 surprise_of=none, post_of=lambda *a: None)
    assert "시간외" not in nopost[0]["text"]                                                     # 값 없으면 줄 생략


def test_window_dst():
    assert us_earnings.in_window(_k(2026, 12, 18, 6, 30))           # 겨울: 뉴욕 16:30
    assert not us_earnings.in_window(_k(2026, 12, 18, 10, 30))      # 뉴욕 20:30
    assert us_earnings.in_window(_k(2027, 3, 16, 5, 30))            # 서머타임: 뉴욕 3/15 16:30
    assert not us_earnings.in_window(_k(2026, 12, 26, 6, 30))       # 뉴욕 12/25 휴장


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, kw=kw, message_id=len(self.sent) + 1))
        return self.sent[-1]

    async def send_photo(self, chat_id, photo, **kw):
        return await self.send_message(chat_id, "[photo]", **kw)

    async def edit_message_reply_markup(self, **kw):
        return None


def _bot(tmp_path, monkeypatch, channel_us=""):
    monkeypatch.setattr(botmod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)
    (tmp_path / "mood_flat.png").write_bytes(b"x")                 # 표정 이미지가 있어도 실적 속보엔 안 붙음
    b = botmod.BriefingBot(make_settings(channel_us))
    b._now = lambda: NOW
    b.store = DraftStore(tmp_path / "drafts.json")
    found = {"n": 0}

    real = us_earnings.scan

    def scan(settings, now, st):
        return real(settings, now, st, get=lambda u, d: rows("$0.81"), surprise_of=lambda s: [],
                                post_of=lambda *a: POST)
    monkeypatch.setattr(us_earnings, "scan", scan)
    return b, found


def _buttons(m):
    return [x.callback_data for row in m.kw["reply_markup"].inline_keyboard for x in row]


def test_job_creates_review_once_and_publishes_to_us_channel(tmp_path, monkeypatch):
    b, _ = _bot(tmp_path, monkeypatch, channel_us=US)
    fb = Bot()
    ctx = SimpleNamespace(bot=fb, job_queue=None)
    asyncio.run(b.job_us_earnings(ctx))
    asyncio.run(b.job_us_earnings(ctx))                             # 같은 종목 두 번 안 만듦
    drafts = b.store.pending()
    assert len(drafts) == 1 and drafts[0].kind == "us_earn"
    d = drafts[0]
    dm = [m for m in fb.sent if m.chat_id == ADMIN]
    assert dm[0].text.startswith("🇺🇸 📝 [검수 요청] 미국 빅테크 실적 속보") and "✅ 숫자 대조 통과" in dm[0].text
    assert f"ok:{d.id}:{d.version}" in _buttons(dm[1])
    asyncio.run(b.publish(fb, d))
    ch = [m for m in fb.sent if m.chat_id == US]
    assert len(ch) == 1 and ch[0].text == d.text and b.store.get(d.id).status == PUBLISHED      # 사진 없이 본문만
    assert not [m for m in fb.sent if m.chat_id == KR]


def test_job_without_channel_has_no_approve_and_reply_check(tmp_path, monkeypatch):
    b, _ = _bot(tmp_path, monkeypatch)
    fb = Bot()
    asyncio.run(b.job_us_earnings(SimpleNamespace(bot=fb, job_queue=None)))
    d = b.store.pending()[0]
    dm = [m for m in fb.sent if m.chat_id == ADMIN]
    assert botmod.NO_US_CHANNEL in dm[0].text and not any(x.startswith("ok:") for x in _buttons(dm[1]))
    # 답장으로 숫자를 바꾸면 검증 실패 표시
    replies = []

    async def reply_text(t, **k):
        replies.append(t)
    msg = SimpleNamespace(text=d.text.replace("145.20", "150.00"), reply_to_message=SimpleNamespace(message_id=dm[1].message_id),
                          reply_text=reply_text)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN), message=msg)
    asyncio.run(b.on_reply(upd, SimpleNamespace(bot=fb)))
    assert any("원래 데이터에 없는 숫자: 150.00" in c for c in b.store.get(d.id).checks)


def test_outside_window_does_nothing(tmp_path, monkeypatch):
    b, _ = _bot(tmp_path, monkeypatch, channel_us=US)
    b._now = lambda: _k(2026, 12, 18, 14, 0)                        # 뉴욕 00:00
    fb = Bot()
    asyncio.run(b.job_us_earnings(SimpleNamespace(bot=fb, job_queue=None)))
    assert fb.sent == [] and b.store.pending() == []


def test_replay_text_mock():
    srows = [{"dateReported": "12/17/2026", "eps": "$0.81", "consensusForecast": "$0.75"},
             {"dateReported": "8/27/2026", "eps": "$0.70", "consensusForecast": "$0.65"}]                 # [임의]
    s = make_settings()
    s.us["earnings_flash"] = {"symbols": ["NVDA", "AAPL"]}
    out = us_earnings.replay_text(s, get=lambda u, d: rows("$0.81"), surprise_of=lambda sym: srows)
    assert "[NVDA 2026-12-17 발표, 검사: 통과]" in out and "EPS 0.81달러" in out
    assert "AAPL 2026-12-17: 그날 일정에 '장 마감 후' 발표로 없음" in out


def test_postcheck_accepts_stage2_commands():
    from kyungbun import postcheck
    assert postcheck.parse("preview us_weekly --no-ai")[0] == ["preview", "us_weekly", "--no-ai"]
    assert postcheck.parse("usearn")[0] == ["usearn"]
