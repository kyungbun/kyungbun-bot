"""가짜 텔레그램으로 '초안 작성 → 검수 요청 → 답장 수정 → 승인 → 채널 발송' 흐름을 확인합니다."""
import asyncio
import json
from datetime import date, datetime, time
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from kyungbun import bot as botmod
from kyungbun.config import BriefingSchedule, Settings
from kyungbun.review import CANCELLED, PENDING, PUBLISHED, DraftStore
from kyungbun.writer import DISCLAIMER, TemplateWriter

FIX = Path(__file__).parent / "fixtures"
from datetime import datetime  # noqa: E402
IN_WINDOW = datetime(2026, 12, 7, 7, 50, tzinfo=ZoneInfo("Asia/Seoul"))
ADMIN, CHANNEL = 111, "@test_channel"


class FakeBot:
    def __init__(self):
        self.sent, self._id = [], 100

    async def send_message(self, chat_id, text, **kw):
        self._id += 1
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, kw=kw, message_id=self._id))
        return self.sent[-1]

    async def send_photo(self, chat_id, photo, **kw):
        return await self.send_message(chat_id, "[photo]")


class FakeJobQueue:
    def __init__(self):
        self.jobs = []

    def run_once(self, cb, when, data=None, name=None, job_kwargs=None):
        self.jobs.append(SimpleNamespace(cb=cb, when=when, data=data, name=name))


def make_settings():
    sched = BriefingSchedule(time(7, 40), time(8, 30), False)
    return Settings(tz=ZoneInfo("Asia/Seoul"), briefings={k: sched for k in ("morning", "early", "midday", "closing", "weekly")},
                    alerts={}, mood_threshold_pct=0.3, claude_model="x", claude_effort="medium", news={}, dart={},
                    extra_holidays=[], telegram_token="t", admin_chat_id=ADMIN, channel_kr=CHANNEL)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    snap = json.loads((FIX / "snapshot_closing.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, s, now: snap)
    def save(s, test=False):
        (tmp_path / "snap.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
        return tmp_path / "snap.json"
    monkeypatch.setattr(botmod, "save_snapshot", save)
    (tmp_path / "snap.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)  # 표정 이미지 없음
    b = botmod.BriefingBot(make_settings())
    b._now = lambda: IN_WINDOW                    # 정해진 시간대 안 (월요일 07:50)
    b.store = DraftStore(tmp_path / "drafts.json")
    b.writer = TemplateWriter()
    return b, FakeBot(), FakeJobQueue()


def update_for(user_id, **kw):
    return SimpleNamespace(effective_user=SimpleNamespace(id=user_id), **kw)


def test_full_review_flow(setup):
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))

    d = b.store.pending()[0]
    preview = fbot.sent[-1]
    assert preview.chat_id == ADMIN and preview.text == d.text and "reply_markup" in preview.kw
    assert not jq.jobs                                               # 12/24 [1]: 자동 발송 꺼진 종류는 마감 job 없음
    assert "마감 없음 (다음 초안이 올 때까지 수정·승인 가능)" in fbot.sent[-2].text

    # 1) 초안에 답장해서 직접 교체
    reply = SimpleNamespace(text="직접 고친 마감시황", reply_to_message=SimpleNamespace(message_id=preview.message_id),
                            reply_text=fbot.send_message)
    asyncio.run(b.on_reply(update_for(ADMIN, message=reply), SimpleNamespace(bot=fbot)))
    d = b.store.get(d.id)
    assert d.text.startswith("직접 고친 마감시황") and d.text.endswith(DISCLAIMER)

    # 2) 남이 버튼을 누르면 무시
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def noop(*a, **k):
        return None

    # 예전 버튼(버전 1)은 수정 뒤 무효
    q_old = SimpleNamespace(data=f"ok:{d.id}:1", answer=answer, edit_message_reply_markup=noop,
                            message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q_old), SimpleNamespace(bot=fbot)))
    assert answers.pop() == "이전 버전 초안이다옹. 가장 최근 수정본의 버튼으로 승인해 주세요."
    assert b.store.get(d.id).status != PUBLISHED and d.version == 2

    q = SimpleNamespace(data=f"ok:{d.id}:{d.version}", answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(999, callback_query=q), SimpleNamespace(bot=fbot)))
    assert answers == ["권한이 없습니다."] and b.store.get(d.id).status != PUBLISHED

    # 3) 운영자가 승인하면 채널로 발송
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    channel_msgs = [m for m in fbot.sent if m.chat_id == CHANNEL]
    assert len(channel_msgs) == 1 and channel_msgs[0].text.startswith("직접 고친 마감시황")
    assert b.store.get(d.id).status == PUBLISHED

    # 4) 같은 초안을 다시 승인해도 두 번 나가지 않음
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert len([m for m in fbot.sent if m.chat_id == CHANNEL]) == 1


def test_deadline_keeps_pending_when_not_auto(setup):
    """12/24 [1]: 마감이 지나도 자동 취소 없음 [실제: 12/24 10:00 초안 #0e837be3 가 10:30 자동 취소돼 오전 시황 못 보냄]."""
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    ctx = SimpleNamespace(bot=fbot, job=SimpleNamespace(data=d.id))
    asyncio.run(b.on_deadline(ctx))
    assert b.store.get(d.id).status == "pending"
    assert not [m for m in fbot.sent if m.chat_id == CHANNEL]


def test_writer_failure_falls_back_to_numbers(setup):
    b, fbot, jq = setup

    class Broken:
        def write(self, snap, mood):
            raise RuntimeError("api down")

    b.writer = Broken()
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    assert "AI 작성 실패" in d.note and "코스피" in d.text


def test_build_app_schedules_jobs():
    app = botmod.BriefingBot(make_settings()).build()
    names = sorted(j.name for j in app.job_queue.jobs())
    assert names == ["alerts", "closing", "early", "flash", "midday", "morning", "weekly"]


def test_old_kind_drafts_are_expired_on_start(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from kyungbun.review import EXPIRED, DraftStore
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "d.json")
    old = b.store.new("opening", "예전 초안", "up", "2026-12-07T09:10:00+09:00", "2099-01-01T00:00:00+09:00")
    app = SimpleNamespace(job_queue=FakeJobQueue(), bot=FakeBot())
    asyncio.run(b._post_init(app))
    assert b.store.get(old.id).status == EXPIRED


def test_template_draft_passes_checks(setup):
    """숫자만 넣은 초안은 데이터와 그대로 일치하므로 검증을 통과해야 합니다."""
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    assert d.checks == [], d.checks
    assert any("✅ 발송 전 검증 통과" in m.text for m in fbot.sent if m.chat_id == ADMIN)


def test_failed_checks_block_auto_publish(setup):
    b, fbot, jq = setup
    sched = BriefingSchedule(time(16, 0), time(17, 30), True)            # 자동 발송 켜도
    b.s.briefings["closing"] = sched
    asyncio.run(b.produce("closing", fbot, jq, manual=True, source="live"))
    d = b.store.pending()[0]
    bad = SimpleNamespace(text="근거 있는 종목 없음으로 생략", reply_to_message=SimpleNamespace(message_id=fbot.sent[-1].message_id),
                          reply_text=fbot.send_message)
    d.text = "🔔 마감\n\n🔥 오늘의 특징주\n\n끝입니다.\n\n" + DISCLAIMER     # 빈 섹션이 남은 초안   (사람이 고친 글: 코드가 손대지 않음)
    b.store.update(d)
    asyncio.run(b._send_preview(fbot, d, human=True))
    assert b.store.get(d.id).checks and any("🚫 발송 전 검증 실패" in m.text for m in fbot.sent)
    asyncio.run(b.on_deadline(SimpleNamespace(bot=fbot, job=SimpleNamespace(data=d.id))))
    assert not [m for m in fbot.sent if m.chat_id == CHANNEL]
    del bad


def _snapdir(tmp_path):
    folder = tmp_path / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    snap = json.loads((FIX / "snapshot_closing.json").read_text(encoding="utf-8"))
    snap.update(kind="morning", as_of="2026-12-07 07:40 KST")
    (folder / "2026-12-07_0740_morning.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    return folder


def test_run_outside_window_without_snapshot_says_so(setup, tmp_path, monkeypatch):
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 7, 17, 5, tzinfo=ZoneInfo("Asia/Seoul"))
    b.snap_dir = tmp_path / "empty"
    monkeypatch.setattr(botmod, "build_snapshot", lambda *a: pytest.fail("실시간 수집 금지"))
    asyncio.run(b.produce("early", fbot, jq, manual=True))
    assert not b.store.pending()
    assert any("📭" in m.text and "스냅샷이 없습니다" in m.text for m in fbot.sent)


def test_run_live_outside_window_uses_live_but_test(setup):
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 7, 17, 5, tzinfo=ZoneInfo("Asia/Seoul"))
    asyncio.run(b.produce("closing", fbot, jq, manual=True, source="live"))
    d = b.store.pending()[0]
    assert not d.test and d.off_window                                 # 12/24 [2]: 시간대 밖 /run 도 발송 가능
    # [실제: 12/24 10:36 /run early 가 발송 불가였음] → 늦은 승인 경고 뒤 한 번 더 누르면 발송

    async def answer(text=None, show_alert=False):
        return None

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=f"ok:{d.id}:{d.version}", answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert "⚠️ 작성" in fbot.sent[-1].text and "한 번 더 누르면" in fbot.sent[-1].text
    q.data = f"okl:{d.id}:{d.version}"
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert len([m for m in fbot.sent if m.chat_id == CHANNEL]) == 1 and b.store.get(d.id).status == PUBLISHED


def test_run_outside_window_is_test_mode(setup, tmp_path, monkeypatch):
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 7, 17, 5, tzinfo=ZoneInfo("Asia/Seoul"))   # 아침 시간대 밖
    b.snap_dir = _snapdir(tmp_path)
    monkeypatch.setattr(botmod, "build_snapshot", lambda *a: pytest.fail("시간대 밖에서 실시간 수집하면 안 됨"))
    asyncio.run(b.produce("morning", fbot, jq, manual=True))
    d = b.store.pending()[0]
    assert any("2026-12-07_0740_morning.json" in m.text for m in fbot.sent if m.chat_id == ADMIN)
    assert not d.test and d.off_window                                 # 12/24 [2]: 오늘 스냅샷 재현은 발송 가능
    info = [m.text for m in fbot.sent if m.chat_id == ADMIN]
    assert any("시간대(07:40~08:30) 밖 /run 초안: 발송 가능" in t and "/run morning live" in t for t in info)
    kb = fbot.sent[-1].kw["reply_markup"].inline_keyboard[0]
    assert kb[0].callback_data == f"ok:{d.id}:{d.version}"
    alerts = []

    async def answer(text=None, show_alert=False):
        alerts.append(text)

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=f"ok:{d.id}:{d.version}", answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert "⚠️ 작성 565분 전 데이터(07:40 기준)" in fbot.sent[-1].text and not [m for m in fbot.sent if m.chat_id == CHANNEL]
    kb = fbot.sent[-1].kw["reply_markup"].inline_keyboard[0]
    assert kb[0].callback_data == f"okl:{d.id}:{d.version}"
    q.data = kb[0].callback_data                                       # 한 번 더 누르면 발송 시도
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    # 안정화 사례 16: 오늘 스냅샷은 빠진 값이 있어도 발송됨 (본문에 '[실제 값 없음]' 블록 없이, 빠진 값은 관리자 메모로)
    sent = [m.text for m in fbot.sent if m.chat_id == CHANNEL and hasattr(m, "text")]
    assert b.store.get(d.id).status == PUBLISHED and sent and not any("실제 값 없음" in t for t in sent)
    assert any("그날 기록에 없는 값 (본문에 쓰지 않음)" in t for t in info)
    assert b.in_window("morning", IN_WINDOW) and not b.in_window("morning", datetime(2026, 12, 6, 7, 50, tzinfo=ZoneInfo("Asia/Seoul")))


def test_parse_day():
    from datetime import date
    t = date(2026, 12, 8)
    assert botmod.parse_day("", t) == t and botmod.parse_day("2026-12-07", t) == date(2026, 12, 7)
    assert botmod.parse_day("12/7", t) == date(2026, 12, 7) and botmod.parse_day("rm -rf", t) is None


def test_non_admin_commands_ignored(setup, monkeypatch):
    b, fbot, jq = setup
    replies = []

    async def reply(t, **k):
        replies.append(t)
    calls = []
    monkeypatch.setattr(botmod.subprocess, "run", lambda *a, **k: calls.append(a))
    for uid, chat in ((999, 999), (ADMIN, -100123)):          # 남, 그리고 관리자라도 단체방이면 무시
        upd = SimpleNamespace(effective_user=SimpleNamespace(id=uid), effective_chat=SimpleNamespace(id=chat),
                              message=SimpleNamespace(text="/deploy", reply_text=reply))
        for cmd in (b.cmd_deploy, b.cmd_regen, b.cmd_status, b.cmd_run, b.cmd_start):
            asyncio.run(cmd(upd, SimpleNamespace(bot=fbot, args=[], job_queue=jq)))
    assert replies == [] and calls == [] and fbot.sent == []


def test_deploy_command_starts_service_only(setup, monkeypatch, tmp_path):
    b, fbot, jq = setup
    monkeypatch.setattr(botmod, "DATA_DIR", tmp_path)
    calls, replies = [], []
    monkeypatch.setattr(botmod.subprocess, "run", lambda args, **k: calls.append(args))

    async def reply(t, **k):
        replies.append(t)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN),
                          message=SimpleNamespace(text="/deploy", reply_text=reply))
    asyncio.run(b.cmd_deploy(upd, SimpleNamespace(bot=fbot, args=["; rm -rf /"])))
    assert calls == [["systemctl", "start", "--no-block", "kyungbun-deploy.service"]]   # 인자는 무시, 정해진 명령만
    assert (tmp_path / "deploy_request").exists() and "배포 확인" in replies[0]


def test_regen_button(setup, monkeypatch):
    b, fbot, jq = setup
    from kyungbun import regen
    got = []
    monkeypatch.setattr(regen, "run", lambda s, day, w, dm, refetch, say: got.append((day, dm)) or [{"kind": "x"}])

    async def answer(*a, **k):
        return None
    q = SimpleNamespace(data="regen:2026-12-07", answer=answer)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN),
                          callback_query=q)
    asyncio.run(b.on_button(upd, SimpleNamespace(bot=fbot)))
    from datetime import date
    assert got == [(date(2026, 12, 7), True)] and "재생성 중" in fbot.sent[0].text


def test_preview_shows_cost_and_status_totals(setup, monkeypatch):
    from kyungbun import usage
    b, fbot, jq = setup

    def write(snap, mood):
        usage.record("작성 closing", SimpleNamespace(model="claude-sonnet-5-5", usage=SimpleNamespace(
            input_tokens=10_000, output_tokens=2_000, cache_creation_input_tokens=0, cache_read_input_tokens=0)))
        return TemplateWriter().write(snap, mood)
    b.writer = SimpleNamespace(write=write)
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    info = [m.text for m in fbot.sent if "[검수 요청]" in m.text][-1]
    assert info.splitlines()[-1] == "💰 이번 실행: 약 $0.04 (토큰 12,000개)"
    monkeypatch.setattr(botmod, "deploy_info", lambda: {"commit": "x", "last_deploy": "-", "last_result": "-", "timer": "-"})
    replies = []

    async def reply_text(t, **k):
        replies.append(t)
    upd = SimpleNamespace(effective_user=SimpleNamespace(id=ADMIN), effective_chat=SimpleNamespace(id=ADMIN),
                          message=SimpleNamespace(reply_text=reply_text))
    b._now = lambda: datetime.now(ZoneInfo("Asia/Seoul"))     # 비용 기록은 실제 시각 기준 (자정 넘어도 맞게)
    asyncio.run(b.cmd_status(upd, SimpleNamespace(bot=fbot, args=[])))
    assert "AI 비용(예상): 오늘 $0.04 (1회, 토큰 12,000개) · 이번 달 $0.04 (1회)" in replies[0]


def test_replay_old_morning_snapshot_fixes_basis(setup, tmp_path, monkeypatch):
    """옛 코드(16cfa11)가 만든 12/7 07:45 스냅샷: VIX·10년물이 날짜와 상관없이 '미국 종가'로 저장돼 있음.
    재현하면 새 규칙으로 다시 나눠 종가 블록에서 빠지고, 첫 줄에 재현 표시, 환율 기준은 스냅샷 시각."""
    from kyungbun import validate
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 7, 23, 23, tzinfo=ZoneInfo("Asia/Seoul"))
    fri = datetime(2026, 12, 4, 16, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
    sun = datetime(2026, 12, 6, 17, 30, tzinfo=ZoneInfo("America/New_York")).timestamp()
    row = lambda sym, name, price, pct, ts: {"symbol": sym, "name": name, "price": price, "change_pct": pct,  # noqa: E731
                                             "change": 0.0, "market_time": ts, "basis": "미국 종가"}
    snap = {"kind": "morning", "as_of": "2026-12-07 07:45 KST", "week_start": True,
            "global_markets": [row("^GSPC", "S&P500", 7297.07, -1.47, fri), row("^VIX", "VIX(공포지수)", 22.74, 4.94, sun),
                               row("^TNX", "미국 10년물 금리", 5.01, None, sun),
                               {**row("KRW=X", "원/달러 환율", 1312.87, -0.4, sun), "basis": "실시간"}],
            "us_session": {"date": "12/4(금)", "label": "지난 금요일(12/4)"},
            "kr_previous_session": {"date": "12/4(금)", "label": "지난 금요일(12/4)"},
            "basis": {"us_close": "12/4(금) 미국 종가 기준", "live": "12/7 07:45 기준"},
            "last_week": [{"symbol": "^KS11", "name": "코스피", "price": 5241.55, "change_pct": 6.63, "date": "2026-12-04"},
                          {"symbol": "^KQ11", "name": "코스닥", "price": 711.39, "change_pct": 0.34, "date": "2026-12-04"},
                          {"symbol": "^GSPC", "name": "S&P500", "price": 7297.07, "change_pct": -0.01, "date": "2026-12-04"}],
            "this_week_events": [], "news": [], "expert_views": [], "errors": []}
    folder = tmp_path / "snaps"
    folder.mkdir()
    (folder / "2026-12-07_0745_morning.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    b.snap_dir = folder
    monkeypatch.setattr(botmod, "build_snapshot", lambda *a: pytest.fail("실시간 수집 금지"))
    asyncio.run(b.produce("morning", fbot, jq, manual=True))
    d = b.store.pending()[0]
    info = [m.text for m in fbot.sent if "[검수 요청]" in m.text][-1]
    print("\n----- 검수 요청 -----\n" + info + "\n----- 초안 -----\n" + d.text)
    assert info.splitlines()[0] == "🧪 스냅샷 재현: 12/7 07:45 데이터"
    assert d.text.splitlines()[0] != "🧪 스냅샷 재현: 12/7 07:45 데이터"     # 12/24 [2]: 오늘 재현은 발송 가능 → 본문엔 표시 안 함
    close_block = d.text.split("🇺🇸")[1].split("\n\n")[0]
    assert "S&P500" in close_block and "VIX" not in close_block and "10년물" not in close_block
    assert "💱 환율 (12/7 07:45 기준)" in d.text   # 12/14 [D]: 원자재 행 없음 → 제목에서 원자재 뺌
    assert "23:23" not in d.text
    assert "📊 지난주 코스피 5,241.55 🔺+6.63% · 코스닥 711.39 🔺+0.34% (1주 전 대비)" in d.text   # 12/21 [3]
    assert not [c for c in d.checks if "시점 섞임" in c or "스냅샷" in c]


def _real_0745_and_night(folder, fri_close_vix=True):
    """07:45 스냅샷과, 같은 폴더에 예전 코드가 밤 /run 으로 저장한 23:23 스냅샷.
    [실제 값] 07:45: 원/달러 1,316.59 (-0.07%), VIX 21.67 (+17.39%, 금요일 종가) — 12/7 아침 발송본
              23:23: 원/달러 1,312.87 (-0.40%), VIX 22.74 (+4.94%) — 12/7 23:23 실행
    [임의 값] S&P500 7,297.07 (-1.47%) 와 각 시세 시각(market_time) — 테스트용으로 정한 값"""
    fri = datetime(2026, 12, 4, 16, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
    night = datetime(2026, 12, 7, 9, 20, tzinfo=ZoneInfo("America/New_York")).timestamp()
    sun = datetime(2026, 12, 6, 17, 40, tzinfo=ZoneInfo("America/New_York")).timestamp()

    def snap(as_of, krw, krw_pct, vix, vix_pct, ts_vix, ts_fx):
        row = lambda sym, name, price, pct, ts: {"symbol": sym, "name": name, "price": price,  # noqa: E731
                                                 "change_pct": pct, "change": 0.0, "market_time": ts}
        return {"kind": "morning", "as_of": as_of, "week_start": True,
                "global_markets": [row("^GSPC", "S&P500", 7297.07, -1.47, fri),
                                   row("^VIX", "VIX(공포지수)", vix, vix_pct, ts_vix),
                                   row("KRW=X", "원/달러 환율", krw, krw_pct, ts_fx)],
                "us_session": {"date": "12/4(금)", "label": "지난 금요일(12/4)"},
                "basis": {"us_close": "12/4(금) 미국 종가 기준", "live": f"12/7 {as_of[11:16]} 기준"},
                "this_week_events": [], "news": [], "expert_views": [], "errors": []}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "2026-12-07_0745_morning.json").write_text(json.dumps(
        snap("2026-12-07 07:45 KST", 1316.59, -0.07, 21.67, 17.39, fri, sun), ensure_ascii=False), encoding="utf-8")
    (folder / "2026-12-07_2323_morning.json").write_text(json.dumps(
        snap("2026-12-07 23:23 KST", 1312.87, -0.40, 22.74, 4.94, night, night), ensure_ascii=False), encoding="utf-8")


def test_replay_uses_0745_snapshot_not_night_run(setup, tmp_path, monkeypatch):
    """같은 날 밤 /run 스냅샷(23:23)이 같은 폴더에 있어도, 재현은 정규 수집 시각(07:45) 스냅샷의 값을 씀.
    (예전에는 '그날 마지막 파일'을 골라 23:23 값이 나올 수 있었음)"""
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 8, 0, 10, tzinfo=ZoneInfo("Asia/Seoul"))
    folder = tmp_path / "data" / "snapshots"
    _real_0745_and_night(folder)
    b.snap_dir = folder
    monkeypatch.setattr(botmod, "build_snapshot", lambda *a: pytest.fail("실시간 수집 금지"))
    asyncio.run(b.produce("morning", fbot, jq, manual=True, source="2026-12-07"))
    d = b.store.pending()[0]
    assert d.text.splitlines()[0] == "🧪 스냅샷 재현: 12/7 07:45 데이터"
    assert "1,316.59" in d.text and "21.67" in d.text
    assert "1,312.87" not in d.text and "22.74" not in d.text
    assert any("2026-12-07_0745_morning.json" in m.text for m in fbot.sent)


def test_find_snapshot_prefers_published_draft(tmp_path):
    from kyungbun import regen
    folder = tmp_path / "data" / "snapshots"
    _real_0745_and_night(folder)
    (folder / "2026-12-07_0752_morning.json").write_text("{}", encoding="utf-8")
    assert regen.find_snapshot(date(2026, 12, 7), "morning", None, folder).name == "2026-12-07_0745_morning.json"
    (tmp_path / "data" / "drafts.json").write_text(json.dumps({"x": {
        "kind": "morning", "status": "published", "created_at": "2026-12-07T07:52:00+09:00",
        "snapshot_path": "/root/kyungbun-bot/data/snapshots/2026-12-07_0752_morning.json"}}), encoding="utf-8")
    assert regen.find_snapshot(date(2026, 12, 7), "morning", None, folder).name == "2026-12-07_0752_morning.json"


def test_replaycheck_side_by_side_without_network(tmp_path, monkeypatch):
    from kyungbun import replaycheck
    folder = tmp_path / "data" / "snapshots"
    _real_0745_and_night(folder)
    out = replaycheck.report(make_settings(), date(2026, 12, 7), "morning", folder)
    print("\n" + out)
    assert "▶ 2026-12-07_0745_morning.json" in out and "외부 요청 시도: 0건" in out
    fx = next(l for l in out.splitlines() if l.startswith("• 원/달러"))
    assert fx == "• 원/달러 환율: 1,316.59 (-0.07%) → 1,316.59 (-0.07%) | ✅ 표시"
    vix = next(l for l in out.splitlines() if l.startswith("• VIX"))
    assert vix == "• VIX(공포지수): 21.67 (+17.39%) → 21.67 (+17.39%) | ✅ 표시"
    assert "✅ 원본과 재현 값이 모두 같음" in out
    assert "1,312.87" not in out.split("재현 초안")[1]


def test_replaycheck_command_admin_only(setup, tmp_path):
    b, fbot, jq = setup
    folder = tmp_path / "data" / "snapshots"
    _real_0745_and_night(folder)
    b.snap_dir = folder
    ctx = SimpleNamespace(bot=fbot, args=["2026-12-07"], job_queue=jq)
    asyncio.run(b.cmd_replaycheck(update_for(999), ctx))                 # 관리자 아님 → 무시
    assert fbot.sent == []
    asyncio.run(b.cmd_replaycheck(update_for(ADMIN), ctx))
    texts = [m.text for m in fbot.sent]
    assert all(m.chat_id == ADMIN for m in fbot.sent)
    assert texts[0].startswith("🔎 재현 검증: 12/7 아침 브리핑") and "▶ 2026-12-07_0745_morning.json" in texts[0]
    assert "• 원/달러 환율: 1,316.59 (-0.07%) → 1,316.59 (-0.07%) | ✅ 표시" in texts[0]
    assert texts[1].startswith("📄 재현 초안") and "🧪 스냅샷 재현: 12/7 07:45 데이터" in texts[1]
    assert b.store.pending() == []                                      # 초안 만들지 않음, 발송 없음


def test_replaycheck_command_no_snapshot_and_bad_args(setup, tmp_path):
    b, fbot, jq = setup
    b.snap_dir = tmp_path / "none"
    asyncio.run(b.cmd_replaycheck(update_for(ADMIN), SimpleNamespace(bot=fbot, args=["12/5"])))
    assert "스냅샷 없음" in fbot.sent[-1].text
    asyncio.run(b.cmd_replaycheck(update_for(ADMIN), SimpleNamespace(bot=fbot, args=["어제", "x"])))
    assert fbot.sent[-1].text.startswith("사용법: /replaycheck")


def test_chunks_split_long_text():
    parts = botmod._chunks("\n".join(f"줄 {i} " + "가" * 80 for i in range(200)))
    assert len(parts) > 1 and all(len(p) <= 3900 for p in parts)


def _us_rows(ts):
    return [{"symbol": "^GSPC", "name": "S&P500", "price": 7252.8, "change_pct": -0.61, "change": -44.0, "market_time": ts},
            {"symbol": "^VIX", "name": "VIX(공포지수)", "price": 23.1, "change_pct": 1.2, "change": 0.3, "market_time": ts},
            {"symbol": "KRW=X", "name": "원/달러 환율", "price": 1312.87, "change_pct": -0.4, "change": -5.0, "market_time": ts}]


@pytest.mark.parametrize("kst,open_", [((2026, 12, 7, 23, 58), True), ((2026, 12, 8, 5, 59), True),
                                       ((2026, 12, 7, 23, 29), False), ((2026, 12, 8, 6, 0), False),
                                       ((2026, 12, 8, 7, 45), False)])
def test_us_market_open_window(kst, open_):
    """한국시간 23:30~06:00 (12월, 서머타임 아님) 에만 장중."""
    from kyungbun.collect import us_market_open
    now = datetime(*kst, tzinfo=ZoneInfo("Asia/Seoul"))
    us_day = now.astimezone(ZoneInfo("America/New_York")).date()
    assert us_market_open(now, us_day) is open_


def test_morning_live_during_us_session_says_intraday(monkeypatch):
    """/run morning live 를 미국 장중(12/7 23:58 KST)에 돌리면 '미국 종가 기준' 대신 '미국 장중 (23:58 기준)'."""
    from kyungbun import collect, validate
    from kyungbun.writer import TemplateWriter
    tz = ZoneInfo("Asia/Seoul")
    now = datetime(2026, 12, 7, 23, 58, tzinfo=tz)
    ts = now.timestamp()
    monkeypatch.setattr(collect.yahoo, "quotes", lambda syms: (_us_rows(ts), []))
    monkeypatch.setattr(collect, "_kr_indexes", lambda errors: [])
    for name in ("_calendar", "_news", "_experts", "_disclosures", "_last_week_kr"):
        if hasattr(collect, name):
            monkeypatch.setattr(collect, name, lambda *a, **k: [])
    monkeypatch.setattr(collect.state, "update", lambda *a, **k: None)
    snap = collect.build_snapshot("morning", make_settings(), now)
    assert snap["us_session"]["intraday"] and snap["basis"]["us_close"] == "23:58 기준"
    text = TemplateWriter().write(snap, "down")
    print("\n" + text)
    assert "🇺🇸 미국 장중 (23:58 기준)" in text and "미국 종가" not in text
    block = text.split("🇺🇸")[1].split("\n\n")[0]
    assert "S&P500" in block and "VIX" in block and "원/달러" not in block
    assert validate.check_us_intraday(text, snap) == []
    assert validate.check_us_intraday(text.replace("🇺🇸 미국 장중 (23:58 기준)", "🇺🇸 오늘(12/7) 미국장 (12/7(월) 미국 종가 기준)"), snap)


def test_morning_at_0745_still_close(monkeypatch):
    from kyungbun import collect
    now = datetime(2026, 12, 8, 7, 45, tzinfo=ZoneInfo("Asia/Seoul"))
    close = datetime(2026, 12, 7, 16, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
    snap = {"basis": {"us_close": "12/7(월) 미국 종가 기준"}}
    rows = _us_rows(close)
    collect.mark_basis(rows, date(2026, 12, 7), ZoneInfo("Asia/Seoul"))
    assert not collect.apply_us_intraday(snap, rows, now, ZoneInfo("Asia/Seoul"))
    assert snap["basis"]["us_close"] == "12/7(월) 미국 종가 기준" and rows[0]["basis"] == "미국 종가"


def test_repeat_warning_shown_but_not_blocking(setup, monkeypatch):
    """직전 발송본과 같은 첫 문장 → 검수 요청에 ⚠️ 경고로만 (검증 통과 유지, 자동 발송 조건에 안 들어감). 문장 [임의]"""
    b, fbot, jq = setup
    make = botmod.build_snapshot                     # 이 예전 스냅샷엔 섹션 상태 기록이 없어 '확인 못 함' 경고(L)가 하나 더 생김 → 해당 없음으로 [임의]
    monkeypatch.setattr(botmod, "build_snapshot", lambda *a: {**make(*a), "coverage": {
        k: {"state": "none", "why": "[임의]"} for k in ("flows", "morning_signal", "tonight")}})
    first = TemplateWriter().write(json.loads((FIX / "snapshot_closing.json").read_text(encoding="utf-8")), "up")
    old = b.store.new("closing", first, "up", "2026-12-04T16:00:00+09:00", "2026-12-04T17:30:00+09:00")
    old.status = PUBLISHED
    b.store.update(old)
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    info = [m.text for m in fbot.sent if "[검수 요청]" in m.text][-1]
    assert d.warnings and not any("반복" in c for c in d.checks)
    assert "⚠️ 경고 1건 (발송은 막지 않음, 참고용)" in info and "전날 같은 시간대 발송본(2026-12-04)" in info


def test_pending_draft_survives_restart(setup, tmp_path):
    """16:00 마감시황 초안이 검수 대기 중일 때 봇이 재시작돼도: 승인 마감(17:30) 다시 예약, 답장 수정·승인 버튼 그대로 동작.
    (시각·문장은 [임의])"""
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 8, 16, 1, tzinfo=ZoneInfo("Asia/Seoul"))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), False)
    asyncio.run(b.produce("closing", fbot, jq))                 # 정해진 16:00 실행 → 승인 마감 17:30
    d = b.store.pending()[0]
    preview_id = d.admin_message_ids[-1]

    # 재시작: 같은 drafts.json 으로 새 봇
    b2 = botmod.BriefingBot(b.s)
    b2.store = DraftStore(b.store.path)
    b2.writer = TemplateWriter()
    b2._now = lambda: datetime(2026, 12, 8, 16, 12, tzinfo=ZoneInfo("Asia/Seoul"))
    jq2 = FakeJobQueue()
    asyncio.run(b2._post_init(SimpleNamespace(job_queue=jq2, bot=fbot)))
    assert jq2.jobs == []                                   # 12/24 [1]: 자동 발송 꺼짐 → 마감 job 없음, 취소도 없음
    assert b2.store.get(d.id).status == "pending"
    assert b2.store.get(d.id).status != PUBLISHED

    # 재시작 전 검수 메시지에 답장해서 수정 → 그 초안이 바뀜
    reply = SimpleNamespace(text="재시작 뒤 고친 마감시황", reply_to_message=SimpleNamespace(message_id=preview_id))
    asyncio.run(b2.on_reply(update_for(ADMIN, message=reply, effective_chat=SimpleNamespace(id=ADMIN)),
                            SimpleNamespace(bot=fbot)))
    assert b2.store.get(d.id).text.startswith("재시작 뒤 고친 마감시황")

    # 재시작 전 승인 버튼(callback ok:<id>) → 발송
    async def answer(text=None, show_alert=False):
        return None

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=f"ok:{d.id}:{b2.store.get(d.id).version}", answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b2.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert b2.store.get(d.id).status == PUBLISHED
    assert [m.text for m in fbot.sent if m.chat_id == CHANNEL][-1].startswith("재시작 뒤 고친 마감시황")


def test_alert_checks_logged_gap_warned_and_detect_lag(setup, tmp_path, monkeypatch):
    """속보 점검마다 시각·등락률 기록, 간격 10분 초과 알림, 속보에 '기준 돌파 후 첫 점검까지 걸린 시간'.
    시각·등락률은 [임의] (12/8 15:03~15:23 상황을 흉내 낸 값, 실제 서버 기록 아님)."""
    from kyungbun import alerts as al
    b, fbot, jq = setup
    b.s.alerts = {"index_move_pct": 2.0, "max_per_day": 3}
    sp = tmp_path / "alerts_state.json"
    orig_load, orig_save = al.load_state, al.save_state
    monkeypatch.setattr(al, "load_state", lambda today: orig_load(today, sp))
    monkeypatch.setattr(al, "save_state", lambda st: orig_save(st, sp))
    seq = {"15:03": 2.99, "15:08": 2.99, "15:23": 3.03}
    cur = {}

    def basic(code):
        return {"code": code, "price": 700.0, "change_pct": seq[cur["t"]] if code == "KOSDAQ" else 1.5}
    monkeypatch.setattr(botmod.naver, "index_basic", basic)
    monkeypatch.setattr(botmod.yahoo, "quote", lambda s: (_ for _ in ()).throw(TimeoutError("fx")))
    monkeypatch.setattr(botmod.alerts, "fetch_context", lambda *a, **k: {})
    ctx = SimpleNamespace(bot=fbot)
    for t in seq:
        cur["t"] = t
        h, m = map(int, t.split(":"))
        b._now = lambda h=h, m=m: datetime(2026, 12, 8, h, m, tzinfo=ZoneInfo("Asia/Seoul"))
        asyncio.run(b.job_alerts(ctx))
    day = datetime(2026, 12, 8).date()
    assert [(c["time"], c["KOSDAQ"]) for c in al.checks(day)] == [("15:03", 2.99), ("15:08", 2.99), ("15:23", 3.03)]
    admin = [m.text for m in fbot.sent if m.chat_id == ADMIN]
    assert any("점검 간격이 15분" in t and "15:08 → 15:23" in t for t in admin)
    sent = al.history(day)[-1]
    assert sent["detect"] == "직전 점검 15:08 +2.99% → 15:23 점검에서 감지: 기준 돌파 후 최대 15분"
    assert any("⏱ 직전 점검 15:08" in t for t in admin)
    log_text = al.format_checks(day, "15:00", "15:25")
    assert "15:23 코스피 +1.50% · 코스닥 +3.03%" in log_text and "⚠️간격 15분" in log_text and "📣코스닥 속보" in log_text



def test_ai_revise_marks_busy_and_reports_interrupt(setup, monkeypatch):
    """'!' AI 수정: 수정 중에는 작성 중 표시(자동 배포가 재시작을 미룸), 재시작으로 끊기면 재시작 뒤 관리자에게 알림.
    문장은 [임의] (12/8 마감시황 수정 요청을 흉내 냄)."""
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 8, 16, 1, tzinfo=ZoneInfo("Asia/Seoul"))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), False)
    asyncio.run(b.produce("closing", fbot, jq))
    d = b.store.pending()[0]
    seen = {}

    def revise(text, instruction, snap):
        seen["busy"] = botmod.BUSY_FILE.exists()
        seen["saved"] = DraftStore(b.store.path).get(d.id).revising     # 수정 요청이 파일에 먼저 저장됨
        return "고친 마감시황 본문"
    b.writer.revise = revise
    reply = SimpleNamespace(text="! 첫 문장을 기타법인 중심으로", reply_to_message=SimpleNamespace(message_id=d.admin_message_ids[-1]),
                            reply_text=lambda t, **k: fbot.send_message(ADMIN, t))
    asyncio.run(b.on_reply(update_for(ADMIN, message=reply, effective_chat=SimpleNamespace(id=ADMIN)), SimpleNamespace(bot=fbot)))
    assert seen == {"busy": True, "saved": "첫 문장을 기타법인 중심으로"}
    assert b.store.get(d.id).text.startswith("고친 마감시황 본문") and b.store.get(d.id).revising == ""

    # 수정 도중 재시작된 경우: 파일에 revising 이 남아 있음 → 새 봇이 알림, 초안은 그대로
    d2 = b.store.get(d.id)
    d2.revising = "두 번째 수정 요청"
    b.store.update(d2)
    b2 = botmod.BriefingBot(b.s)
    b2.store = DraftStore(b.store.path)
    b2._now = lambda: datetime(2026, 12, 8, 16, 12, tzinfo=ZoneInfo("Asia/Seoul"))
    asyncio.run(b2._post_init(SimpleNamespace(job_queue=FakeJobQueue(), bot=fbot)))
    assert any("AI 수정 요청이 봇 재시작으로 중단" in m.text and "두 번째 수정 요청" in m.text
               for m in fbot.sent if m.chat_id == ADMIN)
    assert b2.store.get(d.id).revising == "" and b2.store.get(d.id).text.startswith("고친 마감시황 본문")


def test_approve_blocked_while_revising_and_failure_choices(setup):
    """수정 중 승인 차단 → 실패 시 '원본으로 승인 / 같은 요청으로 다시 수정' 버튼 → 다시 수정 성공 → 최신 버전만 승인.
    문장은 [임의]."""
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 8, 16, 1, tzinfo=ZoneInfo("Asia/Seoul"))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), False)
    asyncio.run(b.produce("closing", fbot, jq))
    d = b.store.pending()[0]
    v1 = d.version
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def noop(*a, **k):
        return None

    def press(data):
        q = SimpleNamespace(data=data, answer=answer, edit_message_reply_markup=noop,
                            message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
        asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))

    # 수정 중(revising 표시)인 초안: 승인 버튼은 막힘
    d.revising = "첫 문장 고치기"
    b.store.update(d)
    press(f"ok:{d.id}:{v1}")
    assert answers[-1] == "✏️ 수정 중이라 승인할 수 없다옹. 수정본이 오면 그걸로 승인해 주세요"
    assert b.store.get(d.id).status == PENDING
    d.revising = ""
    b.store.update(d)

    # AI 수정 실패 → 알림 + 원본 승인/다시 수정 버튼
    calls = []

    def revise(text, instruction, snap):
        calls.append(instruction)
        if len(calls) == 1:
            raise TimeoutError("API 시간 초과")
        return "다시 고친 마감시황"
    b.writer.revise = revise
    reply = SimpleNamespace(text="! 첫 문장 고치기", reply_to_message=SimpleNamespace(message_id=d.preview_message_id),
                            reply_text=lambda t, **k: fbot.send_message(ADMIN, t))
    asyncio.run(b.on_reply(update_for(ADMIN, message=reply, effective_chat=SimpleNamespace(id=ADMIN)), SimpleNamespace(bot=fbot)))
    fail_msg = fbot.sent[-1]
    assert "AI 수정 실패" in fail_msg.text
    kb = [x.callback_data for x in fail_msg.kw["reply_markup"].inline_keyboard[0]]
    assert kb == [f"ok:{d.id}:{v1}", f"rv:{d.id}", f"no:{d.id}"]
    assert b.store.get(d.id).failed_revise == "첫 문장 고치기" and b.store.get(d.id).revising == ""

    # 같은 요청으로 다시 수정 → 성공 → 새 버전 미리보기
    press(f"rv:{d.id}")
    d = b.store.get(d.id)
    assert calls == ["첫 문장 고치기", "첫 문장 고치기"] and d.text.startswith("다시 고친 마감시황")
    assert d.version == v1 + 1
    # 원본(이전 버전) 승인 버튼은 무효, 최신 버전 버튼으로 승인
    press(f"ok:{d.id}:{v1}")
    assert answers[-1].startswith("이전 버전 초안") and b.store.get(d.id).status == PENDING
    press(f"ok:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED
    assert [m.text for m in fbot.sent if m.chat_id == CHANNEL][-1].startswith("다시 고친 마감시황")


def test_bang_message_not_reply(setup):
    """'!' 메시지가 초안 답장이 아닐 때: 대기 초안 1개면 그 초안에 적용, 아니면 안내. 문장은 [임의]."""
    b, fbot, jq = setup
    b._now = lambda: datetime(2026, 12, 8, 16, 1, tzinfo=ZoneInfo("Asia/Seoul"))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), False)
    say = lambda t, **k: fbot.send_message(ADMIN, t)   # noqa: E731
    msg = SimpleNamespace(text="! 첫 줄 짧게", reply_text=say)
    asyncio.run(b.on_text(update_for(ADMIN, message=msg), SimpleNamespace(bot=fbot)))
    assert "길게 눌러 '답장'" in fbot.sent[-1].text and "대기 초안이 없어요" in fbot.sent[-1].text

    asyncio.run(b.produce("closing", fbot, jq))
    d = b.store.pending()[0]
    b.writer.revise = lambda text, ins, snap: f"고친 본문 ({ins})"
    asyncio.run(b.on_text(update_for(ADMIN, message=msg), SimpleNamespace(bot=fbot)))
    assert any(m.text == f"#{d.id} 초안에 적용했다옹" for m in fbot.sent)
    assert b.store.get(d.id).text.startswith("고친 본문 (첫 줄 짧게)")

    # 초안이 아닌 메시지에 답장한 '!' 도 같은 처리
    reply = SimpleNamespace(text="! 다시", reply_to_message=SimpleNamespace(message_id=1), reply_text=say)
    asyncio.run(b.on_reply(update_for(ADMIN, message=reply), SimpleNamespace(bot=fbot)))
    assert b.store.get(d.id).text.startswith("고친 본문 (다시)")

    # 대기 초안 2개면 안내만 (같은 종류 새 초안은 이전 초안을 대체하므로 다른 종류로)
    asyncio.run(b.produce("midday", fbot, jq, manual=True, source="live"))
    n = len(fbot.sent)
    asyncio.run(b.on_text(update_for(ADMIN, message=msg), SimpleNamespace(bot=fbot)))
    assert "길게 눌러 '답장'" in fbot.sent[-1].text and "2개" in fbot.sent[-1].text and len(fbot.sent) == n + 1
    # '!' 아닌 일반 메시지는 그대로 무시
    asyncio.run(b.on_text(update_for(ADMIN, message=SimpleNamespace(text="안녕", reply_text=say)), SimpleNamespace(bot=fbot)))
    assert len(fbot.sent) == n + 1


# ---- 12/11 D 19) AI 없이 고치는 답장 명령 ----
def test_quick_edit_commands(setup):
    from kyungbun import quickedit
    b, fbot, jq = setup
    asyncio.run(b.produce("closing", fbot, jq, manual=True))
    d = b.store.pending()[0]
    preview = fbot.sent[-1]
    calls = []
    b.writer.revise = lambda *a, **k: calls.append(a) or "AI 수정본"           # AI 를 부르면 기록

    async def reply_text(t, **kw):
        return await fbot.send_message(ADMIN, t, **kw)

    def send(text):
        reply = SimpleNamespace(text=text, reply_to_message=SimpleNamespace(message_id=preview.message_id),
                                reply_text=reply_text)
        asyncio.run(b.on_reply(update_for(ADMIN, message=reply), SimpleNamespace(bot=fbot)))
        return b.store.get(d.id)

    first = d.text.splitlines()[0]
    word = first.split()[-1]
    d2 = send(f"= {word} → 바꾼말")                              # 문자 그대로 바꾸기
    assert "바꾼말" in d2.text.splitlines()[0] and any("AI 없이 고쳤다옹" in m.text for m in fbot.sent)
    before = d2.text
    d3 = send("- 없는 문구 xyz")                                   # 못 찾음 → 아무것도 안 바꿈
    assert d3.text == before and "못 찾았다옹" in fbot.sent[-1].text
    d4 = send("= 바꾼말 → 또바꿈\n- 없는 문구 xyz")                  # 하나라도 실패하면 전부 취소
    assert d4.text == before
    assert not calls                                             # AI 호출 없음
    assert quickedit.is_command("+ 코스피 >> (잠정)") and not quickedit.is_command("직접 쓴 본문")


def test_quick_edit_apply_rules():
    from kyungbun import quickedit
    text = "📊 지수\n• 코스피 5,150 -3.9%\n• 코스닥 1,000 -2.0%\n\n🐱 경분이 한마디: 숨 고르기"      # [임의]
    new, done, errs = quickedit.apply(text, "+ 코스피 >> (09:07 사이드카)\n- 코스닥\n= 숨 고르기 → 쉬어 가기")
    assert not errs and new == "📊 지수\n• 코스피 5,150 -3.9% (09:07 사이드카)\n\n🐱 경분이 한마디: 쉬어 가기"
    new, _, errs = quickedit.apply(text, "- 코")                  # 두 줄에 있음 → 애매
    assert new is None and "2줄" in errs[0]
