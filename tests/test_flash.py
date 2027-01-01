"""주요 지표 자동 속보 ①② 모의 테스트 (2026-12-09 요청).

값 표시:
- 예상치·이전치·발표 시각·ForexFactory 제목 = [실제: 나스닥 경제 일정·ForexFactory 12/9 16:2x 조회]
  CPI 전월비 예상 -0.1%·이전 0.4%, 전년비 예상 3.7%·이전 3.7% / 근원 전월비 예상 0.2%·이전 0.3%, 전년비 예상 2.9%·이전 2.6%
  신규 실업수당 예상 193K·이전 181K / FOMC 예상 4.25%·이전 4.00% (12/10 04:00)
- 발표치·기사·언론사·선물 등 시세 = [임의] (아직 발표 전)
"""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from kyungbun import bot as botmod, flash
from kyungbun.review import DraftStore

KST = ZoneInfo("Asia/Seoul")
T = datetime(2026, 12, 10, 22, 30, tzinfo=KST)                                  # [실제: 나스닥]
C = {**flash.DEFAULTS}
FF = [{"country": "USD", "title": "Core CPI m/m", "forecast": "0.2%", "previous": "0.3%"},     # [실제: FF]
      {"country": "USD", "title": "Core CPI y/y", "forecast": "2.9%", "previous": "2.6%"},
      {"country": "USD", "title": "CPI m/m", "forecast": "-0.1%", "previous": "0.4%"},
      {"country": "USD", "title": "CPI y/y", "forecast": "3.7%", "previous": "3.7%"}]


def items(cpi=("0.0%", "3.8%"), core=("0.2%", "3.0%"), claims="190K", kst=T):
    """나스닥 행 순서도 실제 응답 그대로 (CPI: 전월비 행이 먼저). 발표치는 [임의]."""
    return [
        {"name": "미국 소비자물가지수(CPI)", "kst": kst, "flag": "🇺🇸",
         "rows": [{"consensus": "-0.1%", "previous": "0.4%", "actual": cpi[0]},
                  {"consensus": "3.7%", "previous": "3.7%", "actual": cpi[1]}]},
        {"name": "미국 근원 소비자물가지수(CPI)", "kst": kst, "flag": "🇺🇸",
         "rows": [{"consensus": "0.2%", "previous": "0.3%", "actual": core[0]},
                  {"consensus": "2.9%", "previous": "2.6%", "actual": core[1]}]},
        {"name": "미국 신규 실업수당 청구건수", "kst": kst, "flag": "🇺🇸",
         "rows": [{"consensus": "193K", "previous": "181K", "actual": claims}]},
    ]


def art(src, text, minutes=2):
    return {"source": src, "title": text, "summary": "", "published_ts": (T + timedelta(minutes=minutes)).timestamp()}


# [임의] 발표 직후 기사
ARTICLES = [art("연합뉴스", "美 11월 소비자물가 전년비 3.8%↑…예상 웃돌아, 근원 CPI 전년비 3.0%"),
            art("뉴시스", "미국 11월 CPI 전월 대비 0.0%, 근원 소비자물가 전월비 0.2%"),
            art("이데일리", "美 신규 실업수당 청구 19만건…예상 하회")]


def test_auto_flash_text_and_gates_pass():
    res = flash.evaluate(items(), T + timedelta(minutes=2), C, FF, ARTICLES)
    assert res["ok"], res["gates"]
    assert res["text"].splitlines()[:5] == [
        "🚨 미국 11월 CPI(전년비) 3.8% · 예상 3.7% · 이전 3.7% → 예상 상회",
        "🚨 미국 11월 CPI(전월비) 0.0% · 예상 -0.1% · 이전 0.4% → 예상 상회",
        "🚨 미국 11월 근원 CPI(전년비) 3.0% · 예상 2.9% · 이전 2.6% → 예상 상회",
        "🚨 미국 11월 근원 CPI(전월비) 0.2% · 예상 0.2% · 이전 0.3% → 예상 부합",
        "🚨 미국 신규 실업수당 청구건수(12월 5일 주간) 19만 건 · 예상 19만 3천 건 · 이전 18만 1천 건 → 예상 부합"]
    assert res["text"].splitlines()[-1].startswith("(12/10 22:30 발표 · 출처: 나스닥 경제지표 일정")
    assert [g for g, ok, _ in res["gates"]] == ["G1", "G2", "G3", "G4", "G5"]


def test_g1_waits_then_review():
    only_nasdaq = flash.evaluate(items(), T + timedelta(minutes=2), C, FF, [])
    assert not only_nasdaq["ok"] and only_nasdaq["pending"]                  # 기사 기다림
    still = flash.evaluate(items(), T + timedelta(minutes=7), C, FF, [])
    assert not still["ok"] and still["pending"]                               # CPI 는 여러 줄 지표: 20분까지 기다림 (12/13)
    late = flash.evaluate(items(), T + timedelta(minutes=21), C, FF, [])
    assert not late["ok"] and not late["pending"]                             # 20분 지나면 검수 요청
    preview = [art("한국경제", "미국 11월 CPI 3.8% 예상", minutes=-30)]       # 발표 전 기사는 출처로 안 셈
    assert not flash.evaluate(items(), T + timedelta(minutes=7), C, FF, preview)["ok"]
    wrong_month = [art("연합뉴스", "美 10월 소비자물가 3.8%")]                 # G3: 기준 기간이 다른 기사
    assert flash.evaluate(items(), T + timedelta(minutes=7), C, FF, wrong_month)["gates"][0][1] is False


def test_g2_range_and_g3_labels():
    far = flash.evaluate(items(cpi=("0.0%", "4.5%")), T + timedelta(minutes=2), C, FF,
                         ARTICLES + [art("연합뉴스", "美 11월 소비자물가 4.5%")])
    g2 = dict((g, (ok, why)) for g, ok, why in far["gates"])["G2"]
    assert g2[0] is False and "차이 0.8" in g2[1] and not far["pending"]   # 즉시 검수 요청
    # ForexFactory 없음 → 크기 추정으로 구분 (12/10 22:30 원인 대책)
    guessed = flash.evaluate(items(), T + timedelta(minutes=2), C, [], ARTICLES)
    g3 = dict((g, (ok, why)) for g, ok, why in guessed["gates"])["G3"]
    assert g3[0] and "크기 추정" in g3[1]
    # 크기로도 못 가리면(둘 다 1% 미만 [임의]) G3 실패, 같은 이름 두 줄 대신 예상치로 구분해 보고
    low = items()
    low[0]["rows"] = [{"consensus": "0.2%", "previous": "0.1%", "actual": "0.2%"},
                      {"consensus": "0.4%", "previous": "0.3%", "actual": "0.4%"}]
    nolabel = flash.evaluate(low, T + timedelta(minutes=2), C, [], ARTICLES)
    g3 = dict((g, ok) for g, ok, _ in nolabel["gates"])["G3"]
    assert g3 is False and not nolabel["ok"]
    assert "미국 11월 CPI(전년비·전월비 구분 확인 필요) 0.2%" in nolabel["text"]
    g1 = dict((g, why) for g, ok, why in nolabel["gates"])["G1"]
    assert "미국 CPI(구분 모름, 예상 0.2%)" in g1 and "미국 CPI(구분 모름, 예상 0.4%)" in g1


def test_g4_g5_on_edited_text():
    good = "🚨 미국 11월 CPI(전년비) 3.8% · 예상 3.7%"
    assert all(ok for _, ok, _ in flash.reaction_gates(good, [good]))
    bad = good + " → 증시 하락할 것으로 보입니다"
    assert not dict((g, ok) for g, ok, _ in flash.reaction_gates(bad, [good]))["G4"]
    wrong = good.replace("3.8%", "3.9%")
    assert not dict((g, ok) for g, ok, _ in flash.reaction_gates(wrong, [good]))["G5"]
    assert not dict((g, ok) for g, ok, _ in flash.reaction_gates("📊 발표치 수집 전", []))["G4"]


FOMC_T = datetime(2026, 12, 10, 4, 0, tzinfo=KST)                              # [실제: 나스닥 일정]


def fomc(actual="4.25%"):
    """예상 4.25%·이전 4.00% [실제: 나스닥], 발표치 [임의]."""
    return {"name": "미국 FOMC 금리 결정", "kst": FOMC_T, "flag": "🇺🇸",
            "rows": [{"consensus": "4.25%", "previous": "4.00%", "actual": actual}]}


def fed_src(upper="4.25"):
    return {"source": "연준 성명", "official": True, "indicator": "미국 FOMC 금리 결정", "summary": "",
            "published_ts": FOMC_T.timestamp(), "title": f"FOMC 기준금리 4.00~{upper}%", "values": {"": f"{upper}%"}}


def test_tonight_fomc_is_in_scope_tier2_waits_until_noon():
    """12/9 저녁 요청: 1등급은 12/10 03:50부터 (오늘 밤 FOMC 포함), 2등급은 12/10 12:00부터."""
    st = {"paused": False, "days": {}}
    assert len(flash.due_groups([fomc()], FOMC_T + timedelta(minutes=2), C, st)) == 1
    claims_am = dict(items()[2], kst=datetime(2026, 12, 10, 8, 30, tzinfo=KST))          # [임의] 오전 2등급
    assert flash.due_groups([claims_am], claims_am["kst"] + timedelta(minutes=2), C, st) == []
    assert len(flash.due_groups(items(), T + timedelta(minutes=2), C, st)[0]) == 3       # 22:30 은 둘 다


def test_fomc_with_fed_statement_no_dots():
    res = flash.evaluate([fomc()], FOMC_T + timedelta(minutes=2), C, [], [fed_src()])
    assert res["ok"], res["gates"]
    assert res["text"] == ("🚨 FOMC 기준금리 4.00~4.25%(상단 기준 0.25%p 인상) · 예상 4.00~4.25% · 이전 3.75~4.00% → 예상 부합\n"
                           "(12/10 04:00 발표 · 출처: 연준 성명, 나스닥 경제지표 일정)")
    assert "점도표" not in res["text"]


def test_fomc_nasdaq_late_filled_from_fed_needs_article():
    """나스닥이 늦으면 연준 성명 값 + 기사 1곳으로 G1 통과, 기사도 없으면 기다렸다가 실패."""
    only_fed = flash.evaluate([fomc("")], FOMC_T + timedelta(minutes=2), C, [], [fed_src()])
    assert not only_fed["ok"] and only_fed["pending"]
    assert "연준 성명 1곳뿐" in dict((g, w) for g, _, w in only_fed["gates"])["G1"]
    news = {"source": "연합뉴스", "title": "연준 기준금리 4.00~4.25%로 인상", "summary": "",
            "published_ts": (FOMC_T + timedelta(minutes=3)).timestamp()}                      # [임의]
    res = flash.evaluate([fomc("")], FOMC_T + timedelta(minutes=4), C, [], [fed_src(), news])
    assert res["ok"] and res["text"].endswith("(12/10 04:00 발표 · 출처: 연준 성명, 연합뉴스)")
    # 성명 접속 실패 → 나스닥 + 기사
    assert flash.evaluate([fomc()], FOMC_T + timedelta(minutes=4), C, [], [news])["ok"]
    # 성명·기사 다 없으면 시간 지나 실패
    late = flash.evaluate([fomc()], FOMC_T + timedelta(minutes=7), C, [], [])
    assert not late["ok"] and not late["pending"]


def test_quiet_hours():
    assert flash.quiet(FOMC_T + timedelta(minutes=2), C) and flash.quiet(datetime(2026, 12, 10, 0, 0, tzinfo=KST), C)
    assert not flash.quiet(datetime(2026, 12, 10, 7, 0, tzinfo=KST), C) and not flash.quiet(T, C)


def test_count_forms_and_value_in():
    assert "19만" in flash.count_forms(190000) and "6만4천" in flash.count_forms(64000)
    assert flash.value_in("비농업 고용 6만4천 명 증가", "64K")
    assert flash.value_in("금리 3.50~3.75%로", "3.75%", rate_decision=True)
    assert flash.value_in("CPI 3.80% 상승", "3.8%") and not flash.value_in("CPI 13.8%", "3.8%")


def test_reaction_text_and_correction():
    k = T.timestamp()
    bars = {"NQ=F": [(k - 300, 25000.0), (k + 600, 24887.5)],         # [임의] -0.45%
            "^TNX": [(k - 300, 4.150), (k + 600, 4.182)],              # [임의] +3.2bp
            "DX-Y.NYB": [(k - 300, 99.00), (k + 600, 99.20)]}          # [임의] +0.20%
    text, missing = flash.reaction_text(items(), T + timedelta(minutes=15), bars.__getitem__)
    assert text == ("📊 미국 11월 CPI · 미국 11월 근원 CPI · 미국 신규 실업수당 청구건수 발표 15분 뒤 시장 (발표 직전 22:30 → 22:45)\n"
                    "• 나스닥100 선물 -0.45% · 미국 10년물 +3.2bp · 달러인덱스 +0.20%")
    assert missing == [] and all(ok for _, ok, _ in flash.reaction_gates(text, [text]))
    kr = [{"name": "한국은행 기준금리 결정", "kst": T, "flag": "🇰🇷", "rows": []}]
    assert flash.reaction_symbols(kr)[2][1] == "원/달러"
    sent = [{"name": "미국 소비자물가지수(CPI)", "kst": T.isoformat(),
             "rows": flash.rows_of(items()[0], FF)[0]}]
    assert flash.correction(sent, items(), FF) == ""
    fix = flash.correction(sent, items(cpi=("0.0%", "3.9%")), FF)            # 나스닥이 값을 고침 [임의]
    assert fix == "🔁 정정\n• 미국 11월 CPI(전년비): 3.9% (앞서 3.8%로 잘못 전함)"


# ---------- 봇 흐름 (가짜 텔레그램) ----------
class FakeBot:
    def __init__(self):
        self.sent, self._id = [], 100

    async def send_message(self, chat_id, text, **kw):
        self._id += 1
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, kw=kw, message_id=self._id))
        return self.sent[-1]

    async def edit_message_reply_markup(self, **kw):
        return None


class FakeJQ:
    def __init__(self):
        self.jobs = []

    def run_once(self, cb, when, data=None, name=None, job_kwargs=None):
        self.jobs.append((name, data))


@pytest.fixture
def fb(tmp_path, monkeypatch):
    from tests.test_bot_flow import make_settings
    monkeypatch.setattr(flash, "STATE_FILE", tmp_path / "flash_state.json")
    monkeypatch.setattr(botmod, "DATA_DIR", tmp_path)
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "drafts.json")
    from kyungbun.sources import ffcal, yahoo
    monkeypatch.setattr(ffcal, "fetch", lambda: FF)
    k = T.timestamp()
    bars = {"NQ=F": [(k - 300, 25000.0), (k + 600, 24887.5)], "^TNX": [(k - 300, 4.150), (k + 600, 4.182)],
            "DX-Y.NYB": [(k - 300, 99.00), (k + 600, 99.20)]}
    monkeypatch.setattr(yahoo, "_bars", lambda s, r: bars[s])
    return b, FakeBot(), SimpleNamespace(bot=None, job_queue=FakeJQ()), monkeypatch


def run_at(b, fbot, ctx, when):
    b._now = lambda: when
    ctx.bot = fbot
    asyncio.run(b.job_flash(ctx))


def test_bot_auto_number_then_reaction(fb):
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: items())
    mp.setattr(flash, "articles_for", lambda g, s: ARTICLES)
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    ch = [m for m in fbot.sent if m.chat_id == "@test_channel"]
    assert len(ch) == 1 and ch[0].text.startswith("🚨 미국 11월 CPI(전년비) 3.8%")
    admin = [m.text for m in fbot.sent if m.chat_id == 111]
    assert any("✅ G1" in t and "✅ G5" in t for t in admin)                 # 발송 뒤 게이트 내역은 관리자에게만
    run_at(b, fbot, ctx, T + timedelta(minutes=5))                            # 중복 발송 없음
    assert len([m for m in fbot.sent if m.chat_id == "@test_channel"]) == 1
    run_at(b, fbot, ctx, T + timedelta(minutes=15))
    ch = [m for m in fbot.sent if m.chat_id == "@test_channel"]
    assert len(ch) == 2 and ch[1].text.startswith("📊") and "나스닥100 선물 -0.45%" in ch[1].text
    st = flash.load_state()
    assert st["days"]["2026-12-10"]["count"] == 2 and st["days"]["2026-12-10"]["events"][T.isoformat()]["done"]


def test_bot_gate_fail_goes_to_review_and_reaction_too(fb):
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: items())
    mp.setattr(flash, "articles_for", lambda g, s: [])                        # 기사 없음 → G1 실패
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    assert fbot.sent == []                                                    # 기다림
    run_at(b, fbot, ctx, T + timedelta(minutes=7))
    assert fbot.sent == []                                                    # 여러 줄 지표(CPI): 20분까지 기다림 (12/13)
    run_at(b, fbot, ctx, T + timedelta(minutes=21))
    assert not [m for m in fbot.sent if m.chat_id == "@test_channel"]
    d = b.store.pending()[0]
    assert d.kind == "flash" and d.text.startswith("🚨 미국 11월 CPI") and any("G1" in c for c in d.checks)
    assert any("검수 요청으로 전환한 이유: 게이트 실패: G1" in m.text for m in fbot.sent)
    run_at(b, fbot, ctx, T + timedelta(minutes=15))       # 12/11: ①이 안 나갔으면 ② 단독 검수 요청 금지 → 보류
    assert not [m for m in fbot.sent if m.chat_id == "@test_channel"]
    assert len(b.store.pending()) == 1
    ev = flash.load_state()["days"]["2026-12-10"]["events"][T.isoformat()]
    assert ev["reaction"]["held"] and ev["reaction"]["text"].startswith("📊")
    assert flash.releases.stored_reaction(T, flash.load_state())                  # 아침 브리핑 자료로는 남음
    asyncio.run(b.publish(fbot, d))                       # ① 검수 승인 → 보류된 ② 함께
    ch = [m.text for m in fbot.sent if m.chat_id == "@test_channel"]
    assert ch[0].startswith("🚨 미국 11월 CPI") and ch[1].startswith("📊")
    assert flash.load_state()["days"]["2026-12-10"]["events"][T.isoformat()]["reaction"]["sent"]


def test_bot_pause_cap_and_correction(fb):
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: items())
    mp.setattr(flash, "articles_for", lambda g, s: ARTICLES)
    st = flash.load_state()
    st["paused"] = True
    flash.save_state(st)
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    assert fbot.sent == []                                                    # /autopause
    st["paused"] = False
    st["days"]["2026-12-10"] = {"count": 10, "events": {}}
    flash.save_state(st)
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    assert not [m for m in fbot.sent if m.chat_id == "@test_channel"]       # 하루 10건 한도 → 검수 요청
    assert b.store.pending() and any("하루 최대 10건" in m.text for m in fbot.sent)

    # 정정: 보낸 뒤 나스닥 값이 바뀜
    st = flash.load_state()
    st["days"]["2026-12-10"] = {"count": 0, "events": {}}
    flash.save_state(st)
    fbot.sent.clear()
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    mp.setattr(flash, "schedule", lambda now: items(cpi=("0.0%", "3.9%")))
    run_at(b, fbot, ctx, T + timedelta(minutes=15))
    fixes = [d for d in b.store.pending() if d.text.startswith("🔁 정정")]
    assert fixes and "3.9% (앞서 3.8%로 잘못 전함)" in fixes[0].text


def test_autopause_commands(fb):
    b, fbot, ctx, mp = fb
    replies = []

    async def reply(t, **k):
        replies.append(t)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=111), effective_chat=SimpleNamespace(id=111),
                          message=SimpleNamespace(reply_text=reply, text="/autopause"))
    asyncio.run(b.cmd_autopause(upd, ctx))
    assert flash.load_state()["paused"] and "껐다옹" in replies[-1]
    asyncio.run(b.cmd_autoresume(upd, ctx))
    assert not flash.load_state()["paused"] and "켰다옹" in replies[-1]


def test_replay_uses_only_articles_within_wait(monkeypatch):
    from tests.test_bot_flow import make_settings
    s = make_settings()
    late = art("한국경제", "美 11월 소비자물가 3.8%", minutes=30)                      # 20분 뒤 기사 → 재현에서 제외 [임의]
    monkeypatch.setattr(flash, "schedule", lambda now, get=None: items())
    monkeypatch.setattr(flash, "articles_for", lambda g, st, search=None, age=2: ARTICLES + [late])
    out = flash.replay(s, "2026-12-10 22:30", ff_fetch=lambda: FF, bars_of=lambda sym: [])
    assert "① 자동 발송" in out and "🚨 미국 11월 CPI(전년비) 3.8%" in out and "기사: 발표 뒤 20분 안에 나온 3건만" in out
    assert "② 시장 반응 값 없음" in out


def test_fed_statement_as_second_source():
    """연준 성명 문장 형식 [실제: federalreserve.gov 10/28 성명 'at 3-3/4 to 4 percent'], 12/9 성명·시각은 [임의]."""
    k = datetime(2026, 12, 10, 4, 0, tzinfo=KST)
    feed = ("<rss><channel><item><title>Federal Reserve issues FOMC statement</title>"
            "<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm]]></link>"
            "<pubDate><![CDATA[Wed, 09 Dec 2026 19:00:00 GMT]]></pubDate></item></channel></rss>")
    page = "<p>The Committee decided to raise the target range for the federal funds rate to 4 to 4-1/4 percent.</p>"
    src = flash.official_sources([{"name": "미국 FOMC 금리 결정", "kst": k}],
                                 get_text=lambda url: feed if url == flash.FED_FEED else page)
    assert len(src) == 1 and src[0]["title"] == "FOMC 기준금리 4.00~4.25%" and src[0]["values"] == {"": "4.25%"}
    fomc = {"name": "미국 FOMC 금리 결정", "kst": k, "flag": "🇺🇸",
            "rows": [{"consensus": "4.25%", "previous": "4.00%", "actual": "4.25%"}]}
    res = flash.evaluate([fomc], k + timedelta(minutes=2), C, [], src)
    assert res["ok"] and "연준 성명" in dict((g, w) for g, _, w in res["gates"])["G1"]


def test_bot_fomc_night_silent_auto(fb):
    """새벽 04:00 FOMC: 연준 성명이 잡히면 자동 발송, 무음(disable_notification). 발표치·시세 [임의]."""
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: [fomc()])
    mp.setattr(flash, "articles_for", lambda g, s: [fed_src()])
    run_at(b, fbot, ctx, FOMC_T + timedelta(minutes=2))
    ch = [m for m in fbot.sent if m.chat_id == "@test_channel"]
    assert len(ch) == 1 and ch[0].kw.get("disable_notification") is True
    assert ch[0].text.startswith("🚨 FOMC 기준금리 4.00~4.25%(상단 기준 0.25%p 인상)") and "점도표" not in ch[0].text
    rep = next(m for m in fbot.sent if m.chat_id == 111)
    assert "새벽 무음" in rep.text and "G1: 2분" in rep.text and "[공식] 연준 성명: 2분 / 0분" in rep.text
    ev = flash.load_state()["days"]["2026-12-10"]["events"][FOMC_T.isoformat()]
    assert ev["silent"] is True and ev["checks"][0]["gates"]["G1"]
    log = flash.flashlog_text(flash.load_state(), FOMC_T.date())
    assert "① 자동 발송" in log and "무음" in log and "G1: 2분" in log


def test_bot_fomc_night_fail_goes_to_morning_not_review(fb):
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: [fomc()])
    mp.setattr(flash, "articles_for", lambda g, s: [])                    # 성명 접속 실패 + 기사 없음
    for m in range(1, 8):
        run_at(b, fbot, ctx, FOMC_T + timedelta(minutes=m))
    assert not [m for m in fbot.sent if m.chat_id == "@test_channel"]
    assert b.store.pending() == []                                           # 새벽엔 검수 요청 안 만듦
    note = [m for m in fbot.sent if m.chat_id == 111]
    assert len(note) == 1 and "07:45 아침 브리핑" in note[0].text and note[0].kw.get("disable_notification") is True
    assert "G1: 통과 못 함" in note[0].text


def test_sourcecheck_text():
    rows = flash.source_check(get=lambda url: SimpleNamespace(
        status_code=200, content=b"<rss>" if "federalreserve" in url else b"x"))
    txt = flash.source_check_text(rows, T)
    assert "✅ 연준 성명 (RSS)" in txt and "❌ BLS API" in txt and "ms" in txt


# ---------- 공식 출처 (BLS·노동부·한국은행): 응답 형식은 공개 API 문서 기준, 값은 모두 [임의] ----------
def _bls(series: dict) -> dict:
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
        {"seriesID": sid, "data": [{"year": y, "period": f"M{m:02d}", "value": str(v)} for (y, m), v in vals.items()]}
        for sid, vals in series.items()]}}


@pytest.fixture(autouse=True)
def _bls_usage_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(flash, "BLS_USAGE_FILE", tmp_path / "bls_usage.json")


def test_bls_cpi_values_and_freshness():
    resp = _bls({"CUUR0000SA0": {("2025", 11): 300.0, ("2026", 10): 310.5, ("2026", 11): 311.4},
                 "CUSR0000SA0": {("2026", 10): 312.0, ("2026", 11): 312.0}})
    src = flash.bls_source(items()[0], lambda url, body: resp)
    assert src["source"] == "BLS" and src["values"] == {"전년비": "3.8%", "전월비": "0.0%"}
    stale = _bls({"CUUR0000SA0": {("2025", 10): 300.0, ("2026", 10): 310.5},
                  "CUSR0000SA0": {("2026", 9): 311.0, ("2026", 10): 312.0}})          # 11월 자료가 아직 없음
    assert flash.bls_source(items()[0], lambda url, body: stale) is None
    res = flash.evaluate(items(), T + timedelta(minutes=2), C, FF, [src])               # 기사 없이 나스닥 + BLS
    g1 = dict((g, (ok, w)) for g, ok, w in res["gates"])["G1"]
    assert "미국 CPI 전년비" not in g1[1] and "미국 근원 CPI 전년비 3.0%: 두 번째 출처" in g1[1] and not g1[0]  # 근원·실업수당은 아직
    core = flash.bls_source(items()[1], lambda url, body: _bls({"CUUR0000SA0L1E": {("2025", 11): 300.0, ("2026", 11): 309.0},
                                                                 "CUSR0000SA0L1E": {("2026", 10): 300.0, ("2026", 11): 300.6}}))
    claims = {"source": "미국 노동부", "official": True, "indicator": "미국 신규 실업수당 청구건수", "values": {"": "190K"},
              "published_ts": T.timestamp(), "title": "", "summary": ""}
    assert flash.evaluate(items(), T + timedelta(minutes=2), C, FF, [src, core, claims])["ok"]           # 기사 없이도 통과


def test_bls_payrolls_sign_matters():
    jobs = {"name": "미국 비농업 고용", "kst": datetime(2026, 12, 4, 22, 30, tzinfo=KST), "flag": "🇺🇸",
            "rows": [{"consensus": "92K", "previous": "144K", "actual": "-6K"}]}          # [실제: 나스닥 12/4]
    up = flash.bls_source(jobs, lambda u, b: _bls({"CES0000000001": {("2026", 10): 159000, ("2026", 11): 159006}}))
    down = flash.bls_source(jobs, lambda u, b: _bls({"CES0000000001": {("2026", 10): 159000, ("2026", 11): 158994}}))
    assert up["values"] == {"": "6K"} and down["values"] == {"": "-6K"}
    rows, _ = flash.rows_of(jobs, [])
    assert flash.corroborate(jobs, rows, [up]) == [[]] and flash.corroborate(jobs, rows, [down]) == [["BLS"]]


def test_dol_and_bok_parsers():
    txt = ("In the week ending December 6, the advance figure for seasonally adjusted initial claims was 190,000, "
           "a decrease of 3,000 from the previous week's revised level.")
    assert flash.dol_claims(txt) == ("December 6", 190000)
    assert flash.bok_rate("한국은행 금융통화위원회는 다음 통화정책방향 결정시까지 한국은행 기준금리를 현 수준(2.50%)에서 유지하여") == "2.50%"
    assert flash.bok_rate("한국은행 기준금리를 2.50%에서 2.25%로 하향 조정하여") == "2.25%"


def test_bls_one_request_per_check_and_budget(monkeypatch):
    """CPI+근원 CPI 를 한 번에 요청, 하루 한도(키 없음 25회) 직전엔 요청하지 않음. 응답 값 [임의]."""
    calls = []
    resp = _bls({"CUUR0000SA0": {("2025", 11): 300.0, ("2026", 11): 311.4}, "CUSR0000SA0": {("2026", 10): 312.0, ("2026", 11): 312.0},
                 "CUUR0000SA0L1E": {("2025", 11): 300.0, ("2026", 11): 309.0},
                 "CUSR0000SA0L1E": {("2026", 10): 300.0, ("2026", 11): 300.6}})

    def post(url, body):
        calls.append((url, body))
        return resp
    src = flash.official_sources(items()[:2], post_json=post, get_text=lambda u: "", get_bytes=lambda u: b"")
    assert len(calls) == 1 and len(calls[0][1]["seriesid"]) == 4 and "registrationkey" not in calls[0][1]
    assert {s["indicator"] for s in src} == {"미국 소비자물가지수(CPI)", "미국 근원 소비자물가지수(CPI)"}
    assert flash.bls_usage()["count"] == 1
    flash.official_sources(items()[:2], post_json=post, get_text=lambda u: "", bls_key="k")
    assert calls[-1][0] == flash.BLS_URL_V2 and calls[-1][1]["registrationkey"] == "k"
    u = flash.bls_usage()
    u["count"] = 22
    flash.BLS_USAGE_FILE.write_text(json.dumps(u))
    assert flash.official_sources(items()[:2], post_json=post, get_text=lambda u: "") == [] and len(calls) == 2
    txt = flash.source_check_text([], T)
    assert "BLS 오늘" in txt and "요청 22회 / 한도 25회" in txt and txt.splitlines()[-1].startswith("참고: ❌로 표시된")


def test_status_shows_start_by_tier(fb):
    b, fbot, ctx, mp = fb
    assert flash.start_text(C) == "시작: 1등급 발표 시각 기준 · 2등급 12/10 12:00"
    assert "시작: 1등급 발표 시각 기준 · 2등급 12/10 12:00" in b._flash_status(T)


# ---------- ③ 과거 사례 (12/9 결정: CPI 전년비만, 중앙값, 부합 생략, 처음 2주 검수 요청) ----------
# 중앙값·횟수는 [실제: kyungbun/history_cpi_yoy.json = 나스닥 경제 일정 + 야후 일봉, 12/9 수집]

def test_history_text_from_real_data():
    up = flash.history_text("상회")
    assert up.splitlines() == [
        "📊 과거 사례: CPI 전년비 예상 상회",
        "2022년 이후 19회: 발표일 S&P500 상승 4회 / 하락 15회 (중앙값 -0.40%) · 10년물 중앙값 +5.1bp",
        "2019년 이후 전체 37회: 상승 16회 / 하락 21회 (중앙값 -0.16%)",
        "물가 걱정이 적었던 2019~2021년에는 반대로 오르는 경우가 많았습니다.",
        "과거 패턴이 반복된다는 보장은 없습니다."]
    down = flash.history_text("하회")      # 2019~2021 은 4/5·중앙값 -0.03% → 반대 방향이라 보기 어려워 설명 줄 없음
    assert down.splitlines() == [
        "📊 과거 사례: CPI 전년비 예상 하회",
        "2022년 이후 21회: 발표일 S&P500 상승 16회 / 하락 5회 (중앙값 +0.49%) · 10년물 중앙값 -2.4bp",
        "2019년 이후 전체 30회: 상승 20회 / 하락 10회 (중앙값 +0.37%)",
        "과거 패턴이 반복된다는 보장은 없습니다."]
    assert flash.history_text("부합") == ""


def test_history_summary_in_file_matches_rows():
    import json
    d = json.loads(flash.HISTORY_FILE.read_text(encoding="utf-8"))
    for s in ("상회", "하회"):
        for key, (a, b) in {"2022년 이후": (2022, 9999), "2019년 이후 전체": (0, 9999), "2019~2021": (2019, 2021)}.items():
            g = flash._group(d["rows"], s, a, b)
            assert {k: round(v, 2) if isinstance(v, float) else v for k, v in g.items() if k != "since"} == d["summary"][s][key]


def test_history_small_recent_sample_drops_line():
    # [임의] 표본: 2022년 이후 4회(5회 미만) → 그 줄 생략, 전체 줄만
    rows = ([{"day": "2020-01-10", "s": "상회", "spx": 0.5, "ndx": 0.5, "tnx": 1.0}] * 6
            + [{"day": "2023-01-10", "s": "상회", "spx": -0.5, "ndx": -0.5, "tnx": 1.0}] * 4)
    t = flash.history_text("상회", rows)
    assert "2022년 이후" not in t and "2019~2021년" not in t and "2020년 이후 전체 10회" in t
    assert flash.history_text("상회", rows[:4]) == ""


def test_bot_history_off_then_review(fb):
    b, fbot, ctx, mp = fb
    mp.setattr(flash, "schedule", lambda now: items())                        # CPI 전년비 3.8% vs 3.7% → 상회 [임의 발표치]
    mp.setattr(flash, "articles_for", lambda g, s: ARTICLES)
    mp.setitem(flash.DEFAULTS, "history_mode", "off")
    run_at(b, fbot, ctx, T + timedelta(minutes=2))
    assert not b.store.pending()                                              # 꺼짐: ③ 없음
    assert "③ 과거 사례 꺼짐" in b._flash_status(T)
    mp.setitem(flash.DEFAULTS, "history_mode", "review")
    run_at(b, fbot, ctx, T + timedelta(minutes=3))
    d = b.store.pending()[0]
    assert d.kind == "flash" and d.text.startswith("📊 과거 사례: CPI 전년비 예상 상회")
    assert not any(m.text.startswith("📊 과거") for m in fbot.sent if m.chat_id == "@test_channel")   # 자동 발송 아님
    run_at(b, fbot, ctx, T + timedelta(minutes=4))
    assert len(b.store.pending()) == 1                                        # 한 번만


def test_history_skipped_when_in_line():
    sent = [{"name": "미국 소비자물가지수(CPI)", "rows": [{"label": "전년비", "actual": "3.7%", "surprise": "예상 부합"}]}]
    assert flash.history_for(sent)[0] == ""


def test_fed_range_hike_sentence_and_utf8():
    # [실제: 연준 성명 12/9 (monetary20261209a.htm)·10/28 원문 문장]
    hike = ("The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point "
            "to 4 to 4-1/4 percent, in support of")
    assert flash.fed_statement_range(hike) == (4.0, 4.25)
    hold = "decided to maintain the target range for the federal funds rate at 3-3/4 to 4 percent."
    assert flash.fed_statement_range(hold) == (3.75, 4.0)
    cut = "decided to lower the target range for the federal funds rate by 1/2 percentage point to 3-1/4 to 3-1/2 percent"
    assert flash.fed_statement_range(cut) == (3.25, 3.5)                      # 인하 문장 [임의 수치]



# ---------- 12/10 FOMC 뒤 보완: G1 = 서로 다른 2곳 일치, 발표 정각 기준 ----------
def test_fomc_articles_two_sources_pass_when_nasdaq_and_fed_empty():
    # 예상 4.25%·이전 4.00% [실제: 나스닥], 기사 문구 형식 [실제: 12/10 기사 '연 4.00~4.25%'], 언론사·시각 [임의]
    it = fomc()
    it["rows"][0]["actual"] = ""
    arts = [{"source": "노컷뉴스", "title": "美 연준 기준금리 0.25%p 인상…연 4.00~4.25%", "summary": "",
             "published_ts": FOMC_T.timestamp() + 210},
            {"source": "한국경제TV", "title": "연준, 기준금리 4.00~4.25%로 인상", "summary": "",
             "published_ts": FOMC_T.timestamp() + 210}]
    res = flash.evaluate([it], FOMC_T + timedelta(minutes=4), C, [], arts)
    assert res["ok"], res["gates"]
    assert res["text"].startswith("🚨 FOMC 기준금리 4.00~4.25%(상단 기준 0.25%p 인상)")
    assert "출처: 노컷뉴스, 한국경제TV" in res["text"]
    one = flash.evaluate([dict(it, rows=[dict(it["rows"][0], actual="")])], FOMC_T + timedelta(minutes=4), C, [], arts[:1])
    assert not one["ok"] and "기사 2곳 일치 없음" in dict((g, w) for g, _, w in one["gates"])["G1"]


def test_cpi_articles_split_headline_and_core():
    # 예상치 [실제: 나스닥·FF], 발표치·기사 [임의]
    blank = items(cpi=("", ""), core=("", ""))[:2]
    arts = [art("연합뉴스", "美 11월 CPI 전년 대비 3.8%, 전월 대비 0.0%…근원 CPI 전년 대비 3.0%·전월 대비 0.2%"),
            art("뉴시스", "미국 11월 소비자물가 전년비 3.8% 전월비 0.0%, 근원 소비자물가 전년비 3.0% 전월비 0.2%")]
    res = flash.evaluate(blank, T + timedelta(minutes=3), C, FF, arts)
    assert res["ok"], res["gates"]
    lines = res["text"].splitlines()
    assert lines[0].startswith("🚨 미국 11월 CPI(전년비) 3.8%") and lines[2].startswith("🚨 미국 11월 근원 CPI(전년비) 3.0%")


def test_g2_says_actual_missing_not_consensus():
    it = fomc()
    it["rows"][0]["actual"] = ""
    res = flash.evaluate([it], FOMC_T + timedelta(minutes=1), C, [], [])
    g2 = dict((g, w) for g, _, w in res["gates"])["G2"]
    assert "발표치 없음" in g2 and "예상치 없음" not in g2


def test_checks_from_release_minute_and_tier1_any_date():
    st = {"paused": False, "days": {}}
    assert flash.due_groups([fomc()], FOMC_T, C, st)                          # 발표 정각부터
    old = dict(fomc(), kst=datetime(2026, 1, 28, 4, 0, tzinfo=KST))           # 날짜 제한 없음 [임의 날짜]
    assert flash.due_groups([old], old["kst"], C, st)


# ---- 12/10 요청 3: 발표 1분 전 시세 내부 저장 → ② 기준값 ----
def test_pre_due_and_reaction_uses_pre():
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _Z
    kst = _Z("Asia/Seoul")
    k = _dt(2026, 12, 10, 22, 30, tzinfo=kst)        # [실제: 나스닥 일정 미국 CPI 12/10 22:30]
    c = dict(flash.DEFAULTS, start_at_tier1="release")
    items = [{"name": n, "kst": k, "rows": []} for n in c["tier1"][:1]]
    st = {"paused": False, "days": {}}
    assert flash.pre_due(items, _dt(2026, 12, 10, 22, 28, tzinfo=kst), c, st) == []
    assert flash.pre_due(items, _dt(2026, 12, 10, 22, 29, 10, tzinfo=kst), c, st) == [k]
    assert flash.pre_due(items, k, c, st) == []
    flash.day_state(st, k.date())["events"][k.isoformat()] = {"pre": {"prices": {}}}
    assert flash.pre_due(items, _dt(2026, 12, 10, 22, 29, 10, tzinfo=kst), c, st) == []
    # 분봉에 발표 직전 값이 없을 때 저장값 사용. 가격 [임의]
    after = [(k.timestamp() + 600, 101.0)]
    text, missing = flash.reaction_text(items, _dt(2026, 12, 10, 22, 45, tzinfo=kst), lambda s: after,
                                        {"NQ=F": 100.0, "^TNX": 100.0, "DX-Y.NYB": 100.0})
    assert "나스닥100 선물 +1.00%" in text and not missing
    text2, missing2 = flash.reaction_text(items, _dt(2026, 12, 10, 22, 45, tzinfo=kst), lambda s: after)
    assert text2 == "" and len(missing2) == 3
