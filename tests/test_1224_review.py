"""12/24 브리핑 검토 반영 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
import asyncio
from datetime import datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import bot as botmod
from kyungbun.config import BriefingSchedule
from kyungbun.review import PENDING, PUBLISHED, SUPERSEDED, DraftStore
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import ADMIN, CHANNEL, FakeBot, FakeJobQueue, make_settings, update_for

KST = ZoneInfo("Asia/Seoul")


def _bot(tmp_path, monkeypatch, now):
    monkeypatch.setattr(botmod, "save_snapshot", lambda s, test=False: tmp_path / "s.json")
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, s, now: {"kind": kind, "as_of": now.strftime("%Y-%m-%d %H:%M KST")})
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "drafts.json")
    b.writer = TemplateWriter()
    b._now = lambda: now
    return b


def _btn(b, fbot, data):
    async def answer(text=None, show_alert=False):
        fbot.alerts = getattr(fbot, "alerts", []) + [text]

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=data, answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))


# ---------- [1] 승인 마감 없애기 ----------
def test_late_approval_needs_second_press(tmp_path, monkeypatch):
    """[실제: 12/24 10:00 초안 #0e837be3 가 10:30 자동 취소] → 마감 뒤에도 검수 대기, 승인은 경고 뒤 한 번 더."""
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))      # 시간대 안
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot, jq = FakeBot(), FakeJobQueue()
    asyncio.run(b.produce("early", fbot, jq))
    d = b.store.pending()[0]
    assert not jq.jobs and "마감 없음 (다음 초안이 올 때까지 수정·승인 가능)" in fbot.sent[-2].text
    b._now = lambda: datetime(2026, 12, 24, 10, 42, tzinfo=KST)                       # 마감 지난 뒤 [임의]
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    assert "⚠️ 작성 41분 전 데이터(10:01 기준)" in fbot.sent[-1].text and b.store.get(d.id).status == PENDING
    _btn(b, fbot, f"okl:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED and [m for m in fbot.sent if m.chat_id == CHANNEL]


def test_on_time_approval_sends_directly(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue()))
    d = b.store.pending()[0]
    _btn(b, fbot, f"ok:{d.id}:{d.version}")
    assert b.store.get(d.id).status == PUBLISHED


def test_new_draft_supersedes_old(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 1, tzinfo=KST))
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue()))
    old = b.store.pending()[0]
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="live"))
    new = b.store.pending()[0]
    assert b.store.get(old.id).status == SUPERSEDED and new.id != old.id and len(b.store.pending()) == 1
    assert any(f"#{old.id}" in m.text and "다음 초안" in m.text and "대체됨" in m.text for m in fbot.sent)
    _btn(b, fbot, f"ok:{old.id}:{old.version}")
    assert "대체된 초안" in fbot.alerts[-1] and b.store.get(old.id).status == SUPERSEDED


def test_auto_publish_kind_keeps_job_and_restart(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 16, 1, tzinfo=KST))
    b.s.briefings["closing"] = BriefingSchedule(time(16, 0), time(17, 30), True)
    jq = FakeJobQueue()
    asyncio.run(b.produce("closing", FakeBot(), jq))
    d = b.store.pending()[0]
    assert [j.data for j in jq.jobs] == [d.id]                     # 자동 발송 켠 종류만 마감 job
    b._now = lambda: datetime(2026, 12, 24, 18, 0, tzinfo=KST)     # 마감 지난 뒤 재시작 [임의]
    jq2 = FakeJobQueue()
    asyncio.run(b._post_init(SimpleNamespace(job_queue=jq2, bot=FakeBot())))
    assert jq2.jobs == [] and b.store.get(d.id).status == PENDING  # 취소하지 않음


def test_status_text_has_no_auto_cancel(tmp_path, monkeypatch):
    src = open(botmod.__file__, encoding="utf-8").read()
    assert "지나면 자동 취소" not in src and "d.status = EXPIRED\n                self.store.update(d)\n            else" not in src


# ---------- [2] 시간대 밖 /run ----------
def test_off_window_run_today_snapshot_sendable(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 36, tzinfo=KST))     # [실제: 12/24 10:36 /run early]
    b.s.briefings["early"] = BriefingSchedule(time(10, 0), time(10, 30), False)
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="live"))
    d = b.store.pending()[0]
    assert d.off_window and not d.test
    info = fbot.sent[-2].text
    assert "/run early live" in info and "발송 가능" in info and "🧪 테스트" not in info
    assert fbot.sent[-1].kw["reply_markup"].inline_keyboard[0][0].callback_data.startswith("ok:")


def test_other_day_replay_stays_test(tmp_path, monkeypatch):
    b = _bot(tmp_path, monkeypatch, datetime(2026, 12, 24, 10, 36, tzinfo=KST))
    monkeypatch.setattr(botmod.regen, "replay", lambda s, day, kind, folder: (
        {"kind": kind, "as_of": "2026-12-23 10:00 KST", "replay_of": "2026-12-23 10:00"}, tmp_path / "x.json"))
    fbot = FakeBot()
    asyncio.run(b.produce("early", fbot, FakeJobQueue(), manual=True, source="2026-12-23"))
    assert b.store.pending()[0].test
