"""미국주식 채널 1단계 (2026-12-19): 채널 고르기·/setchannel·수집·템플릿 검증·미국 지수 속보·일정.

값 표시 (CLAUDE.md 검증 원칙):
- 지수·종목·업종 가격과 등락률, 선물·프리마켓 값은 모두 [임의] (모의 테스트용, 실제 시세 아님)
- NVDA 프리마켓 응답은 [실제: 야후 NVDA 12/18 includePrePost 응답, 작업 환경 12/19 조회] (fixtures/yahoo_nvda_prepost_20261218.json)
- 채널 주소 '@us_test'·채널 이름은 [임의]
"""
import asyncio
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from kyungbun import alerts, bot as botmod, channels, mood, us_collect, validate, writer
from kyungbun.config import BriefingSchedule, Settings, market_of
from kyungbun.review import DraftStore
from kyungbun.sources import yahoo
from kyungbun.writer import DISCLAIMER, TemplateWriter

KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
FIX = Path(__file__).parent / "fixtures"
ADMIN, KR, US = 111, "@kr_test", "@us_test"   # [임의]


def _k(*a):
    return datetime(*a, tzinfo=KST)


def make_settings(channel_us=""):
    kr = BriefingSchedule(time(7, 40), time(8, 30), False)
    b = {k: kr for k in ("morning", "early", "midday", "closing", "weekly")}
    b["us_close"] = BriefingSchedule(time(6, 30), time(7, 35), False, KST)
    b["us_pre"] = BriefingSchedule(time(8, 45), time(9, 20), False, ET)
    return Settings(tz=KST, briefings=b, alerts={}, mood_threshold_pct=0.3, claude_model="x", claude_effort="medium",
                    news={}, dart={}, extra_holidays=[], telegram_token="t", admin_chat_id=ADMIN, channel_kr=KR,
                    channel_us=channel_us,
                    us={"alerts": {"enabled": True, "sp500_move_pct": 1.5, "nasdaq_move_pct": 2.0, "vix_level": 30,
                                   "max_per_day": 3, "silent_hours": [0, 7]},
                        "watch": ["AAPL", "NVDA", "TSLA"], "sectors": ["XLK", "XLE", "XLV", "XLF"]})


# ---------- 1. 채널 고르기 ----------
def test_market_of_and_channel_for():
    s = make_settings(channel_us="@from_env")
    assert [market_of(k) for k in ("morning", "closing", "weekly", "flash", "alert", "us_close", "us_pre", "us_alert")] \
        == ["kr"] * 5 + ["us"] * 3
    assert channels.channel_for(s, "closing") == KR and channels.channel_for(s, "flash") == KR    # 지표 속보는 국내 채널 그대로
    assert channels.channel_for(s, "us_close") == "@from_env" and channels.source_of_us(s) == ".env CHANNEL_US"
    channels.save("us", US, "미국 채널")                       # data/channels.json 이 .env 보다 우선
    assert channels.channel_for(s, "us_pre") == US and channels.source_of_us(s) == "data/channels.json"
    assert channels.channel_for(make_settings(), "morning") == KR


def test_no_us_channel_keyboard_has_no_approve_button():
    d = SimpleNamespace(id="x1", version=1, test=False, kind="us_close")
    kb = botmod.BriefingBot._keyboard(d, can_send=False)
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert not any(x.startswith("ok:") for x in datas) and "nochan:x1" in datas
    assert any(b.text == botmod.NO_US_CHANNEL for row in kb.inline_keyboard for b in row)
    kb2 = botmod.BriefingBot._keyboard(d, can_send=True)
    assert "ok:x1:1" in [b.callback_data for row in kb2.inline_keyboard for b in row]


# ---------- /setchannel ----------
class FakeTg:
    def __init__(self, chat=None, status="administrator", can_post=True, fail=False):
        self.chat, self.status, self.can_post, self.fail = chat, status, can_post, fail

    async def get_chat(self, target):
        if self.fail:
            raise RuntimeError("Chat not found")
        return self.chat

    async def get_me(self):
        return SimpleNamespace(id=999)

    async def get_chat_member(self, chat_id, user_id):
        return SimpleNamespace(status=self.status, can_post_messages=self.can_post)


def _setchannel(b, tg, args):
    replies = []

    async def reply_text(t, **k):
        replies.append(t)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN),
                          message=SimpleNamespace(reply_text=reply_text))
    asyncio.run(b.cmd_setchannel(upd, SimpleNamespace(bot=tg, args=args)))
    return replies[-1]


@pytest.mark.parametrize("tg,word", [
    (FakeTg(fail=True), "채널을 찾지 못했"),
    (FakeTg(chat=SimpleNamespace(id=-1001, type="channel", title="미국"), status="member"), "관리자가 아니"),
    (FakeTg(chat=SimpleNamespace(id=-1001, type="channel", title="미국"), can_post=False), "게시 권한"),
])
def test_setchannel_failure_reasons(tg, word):
    b = botmod.BriefingBot(make_settings())
    msg = _setchannel(b, tg, ["us", US])
    assert word in msg and not channels.load().get("us") and b.channel_for("us_close") == ""


def test_setchannel_success_applies_immediately():
    b = botmod.BriefingBot(make_settings())
    assert "사용법" in _setchannel(b, FakeTg(), ["kr", US])
    msg = _setchannel(b, FakeTg(chat=SimpleNamespace(id=-1001, type="channel", title="경분이네 미국주식 브리핑",
                                                     username="us_test")), ["us", US])
    assert "🚫" not in msg and channels.load()["us"] == US and b.channel_for("us_close") == US
    assert b.channel_for("closing") == KR                       # 국내 채널은 그대로


# ---------- 일정: 다음 실행·시간대 (서머타임) ----------
def test_next_run_and_window_dst():
    b = botmod.BriefingBot(make_settings())
    # 금 12/18 07:00 → us_close 다음 실행: 토 12/19 06:30 (뉴욕 금 16:30 = 금요일 세션 마감 뒤), 그 다음은 화 12/22
    assert b.next_run_kst("us_close", _k(2026, 12, 18, 7, 0)) == _k(2026, 12, 19, 6, 30)
    assert b.next_run_kst("us_close", _k(2026, 12, 19, 7, 0)) == _k(2026, 12, 22, 6, 30)
    # us_pre: 겨울 뉴욕 08:45 = 한국 22:45, 서머타임(2027-03-15 월) = 21:45
    assert b.next_run_kst("us_pre", _k(2026, 12, 18, 12, 0)) == _k(2026, 12, 18, 22, 45)
    assert b.next_run_kst("us_pre", _k(2027, 3, 15, 12, 0)) == _k(2027, 3, 15, 21, 45)
    assert b.in_window("us_pre", _k(2027, 3, 15, 21, 40)) and not b.in_window("us_pre", _k(2027, 3, 15, 22, 40))
    assert not b.in_window("us_close", _k(2026, 12, 21, 6, 40))          # 월 06:40 = 뉴욕 일요일 → 건너뜀
    assert not b.in_window("us_close", _k(2026, 12, 26, 6, 40))          # 토 06:40 = 뉴욕 12/25 크리스마스 휴장


# ---------- 2·3. 수집 (모의 출처) ----------
SESSION = date(2026, 12, 17)        # 목 (뉴욕)
PREV = date(2026, 12, 16)
# 종가·전일 종가 [임의]
CLOSES = {"^GSPC": (6850.0, 6750.0), "^IXIC": (23500.0, 23000.0), "^DJI": (48000.0, 47800.0), "^RUT": (2500.0, 2490.0),
          "^SOX": (7000.0, 6800.0), "^VIX": (16.0, 17.0), "XLK": (300.0, 294.0), "XLE": (90.0, 91.0),
          "XLV": (150.0, 150.3), "XLF": (50.0, 49.8), "AAPL": (250.0, 245.0), "NVDA": (180.0, 172.0), "TSLA": (400.0, 410.0)}


def bars_of(sym):
    c, p = CLOSES[sym]
    return {PREV: (p, p), SESSION: (c, c)}


def quotes(symbols):
    rows = []
    for sym, name in symbols:
        price = {"^TNX": 4.21, "^TYX": 4.80, "ES=F": 6880.0, "NQ=F": 25600.0}.get(sym, 100.0)   # [임의]
        rows.append({"symbol": sym, "name": name, "price": price, "prev_close": price * 0.99,
                     "change": price * 0.01, "change_pct": 1.01, "market_time": _k(2026, 12, 18, 6, 29).timestamp(),
                     **({"change_bp": 3.0, "change_pct": None} if sym in yahoo.RATE_SYMBOLS else {})})
    return rows, []


def quotes_at(when):
    """같은 시세를 when 에 찍힌 것으로 (안정화 사례 11: 30분 넘게 지난 시세는 발송 전 실패)."""
    def get(symbols):
        rows, errs = quotes(symbols)
        return [{**r, "market_time": when.timestamp()} for r in rows], errs
    return get


def premarket(sym, et_day):
    return {"AAPL": {"price": 252.5, "prev_close": 250.0, "change": 2.5, "change_pct": 1.0},       # [임의]
            "NVDA": {"price": 176.4, "prev_close": 180.0, "change": -3.6, "change_pct": -2.0}}.get(sym)  # TSLA 없음 → 줄 생략


DEPS = {"bars_of": bars_of, "quotes": quotes, "premarket": premarket, "news": lambda: [],
        "releases": lambda: ([], []), "tonight": lambda: (["23:00 🇺🇸 미국 신규 실업수당 청구건수"], False, [])}


def test_us_close_snapshot_and_template_pass_validation():
    now = _k(2026, 12, 18, 6, 30)                   # 금 06:30 KST = 목 16:30 ET
    snap = us_collect.build("us_close", make_settings(), now, DEPS)
    assert snap["us_session"]["label"] == "간밤" and snap["us_session"]["et_date"] == "2026-12-17"
    assert snap["basis"]["us_close"] == "종가 기준"
    nas = next(r for r in snap["us_indexes"] if r["symbol"] == "^IXIC")
    assert round(nas["change_pct"], 2) == 2.17 and nas["basis"] == "미국 종가"
    assert [r["symbol"] for r in snap["us_sectors"]] == ["XLK", "XLF", "XLV", "XLE"]
    assert snap["us_open"]["text"] == "23:30 미국 정규장 개장"            # 12/18 금 겨울: 뉴욕 09:30 = 한국 23:30
    text = TemplateWriter().write(snap, mood.pick_mood(snap))
    assert text.startswith("☀️ 12/18(금)") and "🇺🇸 미국 12/17(목) 장 마감 (종가 기준)" in text
    assert "• 나스닥 23,500.00 🔺+2.17%" in text and "• 엔비디아 180.00달러 🔺+4.65%" in text
    assert "• 강한 업종: 기술(XLK)" in text and text.index("23:00 🇺🇸 미국 신규 실업수당") < text.index("23:30 미국 정규장 개장")
    assert text.endswith(DISCLAIMER) and len(text) <= 2200
    assert "코스피" not in text and "EWY" not in text
    assert validate.check(text, snap) == []


def test_us_close_after_weekend_is_not_ganbam():
    snap = us_collect.build("us_close", make_settings(), _k(2026, 12, 21, 6, 30),     # 월 06:30: 직전 세션 금 12/18
                            {**DEPS, "bars_of": lambda s: {date(2026, 12, 17): (1.0, 1.0), date(2026, 12, 18): (1.01, 1.01)}})
    assert snap["us_session"]["label"] == "미국 12/18(금) 장"
    bad = "😺 간밤 뉴욕증시는 올랐습니다."
    assert any("간밤" in e for e in validate.check_us(bad, snap))


def test_us_pre_snapshot_and_template():
    now = _k(2026, 12, 18, 22, 45)                  # 뉴욕 08:45
    snap = us_collect.build("us_pre", make_settings(), now, {**DEPS, "quotes": quotes_at(_k(2026, 12, 18, 22, 35))})
    assert [r["symbol"] for r in snap["us_premarket"]] == ["NVDA", "AAPL"]      # 값 없는 TSLA 는 줄 없음
    text = TemplateWriter().write(snap, mood.pick_mood(snap))
    assert "프리마켓" in text and "엔비디아 176.40달러 🔽-2.00%" in text and "테슬라" not in text
    assert text.endswith(DISCLAIMER) and len(text) <= 2000
    assert validate.check(text, snap) == []


def test_us_domestic_terms_fail():
    snap = us_collect.build("us_close", make_settings(), _k(2026, 12, 18, 6, 30), DEPS)
    assert validate.check_us("오늘 코스피 외국인 수급이 관건입니다.", snap)


def test_premarket_parser_real_fixture():
    raw = json.loads((FIX / "yahoo_nvda_prepost_20261218.json").read_text(encoding="utf-8"))   # [실제]
    p = yahoo.premarket("NVDA", date(2026, 12, 18), get=lambda *a, **k: raw)
    assert p and p["price"] == pytest.approx(137.76, abs=0.01) and p["prev_close"] == pytest.approx(137.77, abs=0.01)
    assert yahoo.premarket("NVDA", date(2026, 12, 17), get=lambda *a, **k: raw) is None


# ---------- 프롬프트 ----------
def test_domestic_prompt_unchanged_and_us_prompt():
    # 국내 프롬프트는 미국 작업이 건드리지 않음: 마지막 국내 프롬프트 변경(2027-01-01 규칙 9 를 사실 후보 구조로) 원문과 글자 하나까지 같아야 함
    # (12/19~12/23 원문은 system_prompt_kr_20261219.txt·20261221.txt·20261222.txt·20261222b.txt·20261223.txt·20261224.txt 에 그대로 보관)
    # [실제: 2027-01-01 정비 커밋의 SYSTEM_PROMPT]
    before = (FIX / "system_prompt_kr_20270101.txt").read_text(encoding="utf-8")
    assert writer.SYSTEM_PROMPT == before
    us = writer.system_for("us_close")
    assert "경분이네 미국주식 브리핑" in us and "서학개미" in us and "2,200" in us
    assert "2,000" in writer.system_for("us_pre")          # 12/23: 프리뷰 보강으로 1,500 → 2,000


# ---------- 4. 미국 지수 속보 ----------
def test_us_alerts_first_crossing_and_cap():
    cfg = make_settings().us["alerts"]
    st = alerts.load_state("2026-12-18", alerts.US_STATE_FILE)
    rows = [{"symbol": "^GSPC", "price": 6700.0, "change_pct": -1.2}, {"symbol": "^IXIC", "price": 22500.0, "change_pct": -2.04},
            {"symbol": "^VIX", "price": 24.0}]                                            # [임의]
    ev = alerts.us_decide(st, rows, cfg)
    assert [e["code"] for e in ev] == ["^IXIC"]
    assert alerts.us_render(ev[0], "00:35") == f"⚡ 나스닥 🔽-2.04% (00:35 기준, 전일 종가 대비)\n\n{DISCLAIMER}"
    assert alerts.us_decide(st, rows, cfg) == []                                          # 같은 선 다시 안 보냄
    rows2 = [{"symbol": "^GSPC", "price": 6600.0, "change_pct": -1.6}, {"symbol": "^IXIC", "price": 22300.0, "change_pct": -3.1},
             {"symbol": "^VIX", "price": 31.0}]                                           # [임의]
    assert len(alerts.us_decide(st, rows2, cfg)) == 2 and st["count"] == 3                # 하루 최대 3
    assert alerts.us_silent(_k(2026, 12, 19, 0, 35), cfg) and not alerts.us_silent(_k(2026, 12, 18, 23, 35), cfg)


def test_job_us_alerts_sends_to_us_channel_silently(monkeypatch):
    b = botmod.BriefingBot(make_settings(channel_us=US))
    b._now = lambda: _k(2026, 12, 19, 0, 35)                     # 뉴욕 12/18 10:35 (정규장)
    ts = _k(2026, 12, 19, 0, 34).timestamp()
    q = {"^GSPC": (6700.0, -1.0), "^IXIC": (22500.0, -2.04), "^VIX": (20.0, 5.0)}           # [임의]
    monkeypatch.setattr(yahoo, "quote", lambda s: {"price": q[s][0], "change_pct": q[s][1], "market_time": ts})
    sent = []

    async def send(chat, text, **kw):
        sent.append((chat, text, kw))
    asyncio.run(b.job_us_alerts(SimpleNamespace(bot=SimpleNamespace(send_message=send))))
    ch = [s for s in sent if s[0] == US]
    assert len(ch) == 1 and ch[0][1].startswith("⚡ 나스닥 🔽-2.04% (00:35 기준") and ch[0][2]["disable_notification"]
    assert not [s for s in sent if s[0] == KR]


def test_us_draft_without_channel_has_no_approve(monkeypatch, tmp_path):
    snap = us_collect.build("us_close", make_settings(), _k(2026, 12, 18, 6, 30), DEPS)
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, s, now: snap)
    (tmp_path / "snap.json").write_text(json.dumps(snap, ensure_ascii=False, default=str), encoding="utf-8")
    monkeypatch.setattr(botmod, "save_snapshot", lambda s, test=False: tmp_path / "snap.json")
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)
    b = botmod.BriefingBot(make_settings())
    b._now = lambda: _k(2026, 12, 18, 6, 35)
    b.store = DraftStore(tmp_path / "drafts.json")
    b.writer = TemplateWriter()
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            sent.append(SimpleNamespace(chat_id=chat_id, text=text, kw=kw, message_id=len(sent) + 1))
            return sent[-1]

        async def send_photo(self, chat_id, photo, **kw):
            return await self.send_message(chat_id, "[photo]", **kw)
    jq = SimpleNamespace(run_once=lambda *a, **k: None)
    asyncio.run(b.produce("us_close", Bot(), jq, manual=True))
    dms = [m for m in sent if m.chat_id == ADMIN]
    joined = "\n".join(m.text for m in dms)
    assert "🇺🇸" in joined and botmod.NO_US_CHANNEL in joined
    kbs = [m.kw["reply_markup"] for m in dms if "reply_markup" in m.kw]
    assert kbs and not any(btn.callback_data.startswith("ok:") for kb in kbs for row in kb.inline_keyboard for btn in row)
    assert not [m for m in sent if m.chat_id in (KR, US)]


def test_replaycheck_us_close_from_snapshot(tmp_path):
    """미국 스냅샷(모의 값 [임의])을 저장 → replaycheck 가 외부 요청 없이 같은 값으로 재현."""
    from kyungbun import replaycheck
    s = make_settings()
    snap = us_collect.build("us_close", s, _k(2026, 12, 18, 6, 30), DEPS)
    folder = tmp_path / "snapshots"
    folder.mkdir()
    (folder / "2026-12-18_0630_us_close.json").write_text(json.dumps(snap, ensure_ascii=False, default=str), encoding="utf-8")
    r = replaycheck.build(s, date(2026, 12, 18), "us_close", folder)
    assert r["found"] and r["mismatch"] == 0, r["summary"]
    assert "외부 요청 시도: 0건" in r["summary"] and "나스닥 23,500.00 🔺+2.17%" in r["draft"]


def test_status_shows_us_channel_and_next_run():
    b = botmod.BriefingBot(make_settings())
    b._now = lambda: _k(2026, 12, 18, 12, 0)
    out = []

    async def reply_text(t, **k):
        out.append(t)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN),
                          message=SimpleNamespace(reply_text=reply_text))
    asyncio.run(b.cmd_status(upd, SimpleNamespace(bot=None, args=[], job_queue=None)))
    text = "\n".join(out)
    assert "🇺🇸 미국 채널: ❌ 미설정 (/setchannel us @아이디)" in text and "12/18(금) 22:45" in text and "12/19(토) 06:30" in text
