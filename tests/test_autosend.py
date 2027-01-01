"""승인 마감 자동 발송 (모의 테스트: 가짜 텔레그램, 스냅샷 값은 [임의])."""
import asyncio
import json
from dataclasses import replace
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from tests.test_autofix import FILL, closing
from tests.test_bot_flow import ADMIN, CHANNEL, FakeBot, FakeJobQueue, make_settings, update_for

from kyungbun import autofix, autosend
from kyungbun import bot as botmod
from kyungbun.config import ALL_KINDS, BriefingSchedule, load_settings
from kyungbun.review import PENDING, PUBLISHED, DraftStore
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 7, 16, 2, tzinfo=KST)
US = "@test_us"


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "snap.json"

    def save(s, test=False):
        path.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
        return path
    monkeypatch.setattr(botmod, "build_snapshot", lambda kind, s, now: closing())
    monkeypatch.setattr(botmod, "save_snapshot", save)
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)
    b = botmod.BriefingBot(replace(make_settings(), briefings={k: BriefingSchedule(time(16, 0), time(17, 30), True) for k in ("closing", "morning")}))
    b._now = lambda: NOW
    b.store, b.writer = DraftStore(tmp_path / "drafts.json"), TemplateWriter()
    return b, FakeBot(), FakeJobQueue()


def make(env, **kw):
    b, fbot, jq = env
    asyncio.run(b.produce("closing", fbot, jq, source="live", **kw))
    return b.store.pending()[-1]


def fire(env, d):
    b, fbot, _ = env
    asyncio.run(b.on_deadline(SimpleNamespace(bot=fbot, job=SimpleNamespace(data=d.id))))


def posts(env):
    return [m.text for m in env[1].sent if m.chat_id == CHANNEL]


def press(env, data):
    b, fbot, _ = env
    said = []

    async def answer(text=None, show_alert=False):
        said.append(text)

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=data, answer=answer, edit_message_reply_markup=noop,
                        message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    return said


def reply(env, d, text):
    b, fbot, _ = env
    m = SimpleNamespace(text=text, reply_to_message=SimpleNamespace(message_id=d.preview_message_id), reply_text=fbot.send_message)
    asyncio.run(b.on_reply(update_for(ADMIN, message=m), SimpleNamespace(bot=fbot)))
    return b.store.get(d.id)


def test_passed_draft_goes_out_once_with_link(env):
    b, fbot, jq = env
    d = make(env)
    info = fbot.sent[-2].text
    assert "자동 발송: ✅ 통과 → 17:30 발송 예정" in info and len(jq.jobs) == 1 and f"{jq.jobs[0].when:%H:%M}" == "17:30"
    fire(env, d)
    assert posts(env) == [d.text] and b.store.get(d.id).status == PUBLISHED
    assert f"https://t.me/test_channel/{d.channel_message_id}" in fbot.sent[-1].text and fbot.sent[-1].chat_id == ADMIN
    fire(env, d)                                                          # 예약이 두 번 울려도
    with pytest.raises(RuntimeError):
        asyncio.run(b.publish(fbot, d))
    assert len(posts(env)) == 1


def test_autofix_is_shown_and_sent(env, monkeypatch):
    b, fbot, _ = env
    bad = "• 반도체 비중을 늘려 보시길 바랍니다"
    w = b.writer.write
    monkeypatch.setattr(b.writer, "write", lambda s, m: w(s, m).replace("\n\n🐱", f"\n\n👀 내일 체크포인트\n{bad}\n\n🐱", 1))
    d = make(env)
    assert bad not in d.text and "🔧 코드 자동 수정 1건" in fbot.sent[-2].text and f"{bad} → 삭제" in fbot.sent[-2].text and d.seen_checks
    fire(env, d)
    assert posts(env) == [d.text]


def test_held_draft_stays_and_says_why(env, monkeypatch):
    b, fbot, _ = env
    monkeypatch.setattr(autofix, "missing_core", lambda t, s: ["국내 지수"])
    d = make(env)
    assert "자동 발송: ⏸ 보류" in fbot.sent[-2].text and "핵심 섹션 빠짐: 국내 지수" in fbot.sent[-2].text
    fire(env, d)
    assert not posts(env) and d.status == PENDING and "핵심 섹션 빠짐" in fbot.sent[-1].text and "마감 시각이지만" in fbot.sent[-1].text


def test_edit_is_rechecked_not_rewritten(env):
    d = make(env)
    d = reply(env, d, d.text.replace("🐱 경분이 한마디:", "👀 내일 체크포인트\n• 반도체 비중을 늘려 보시길 바랍니다\n\n🐱 경분이 한마디:"))
    assert "늘려 보시길" in d.text and d.checks                             # 내가 쓴 줄은 코드가 지우지 않음 → 보류
    fire(env, d)
    assert not posts(env)


def test_changed_text_without_recheck_is_not_sent(env):
    d = make(env)
    d.text += "\n덧붙임"
    fire(env, d)
    assert not posts(env) and "다시 검사하지 않음" in env[1].sent[-1].text


def test_stop_button_and_switch(env):
    b, fbot, _ = env
    d = make(env)
    keys = [x.callback_data for row in fbot.sent[-1].kw["reply_markup"].inline_keyboard for x in row]
    assert f"stop:{d.id}:{d.version}" in keys and f"ok:{d.id}:{d.version}" in keys
    press(env, f"stop:{d.id}:{d.version}")
    d = reply(env, d, d.text)                                              # 고쳐도 중지는 유지
    fire(env, d)
    assert not posts(env) and "중지" in fbot.sent[-1].text
    press(env, f"ok:{d.id}:{d.version}")
    assert len(posts(env)) == 1                                            # 직접 승인은 가능


def test_autosend_command_persists(env):
    b, fbot, _ = env
    upd = update_for(ADMIN, message=SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k)))
    asyncio.run(b.cmd_autosend(upd, SimpleNamespace(args=["off"])))
    assert json.loads(autosend.FILE.read_text(encoding="utf-8"))["on"] is False and "꺼짐" in fbot.sent[-1].text
    d = make(env)
    fire(env, d)
    assert not posts(env) and "자동 발송 꺼짐" in fbot.sent[-1].text
    asyncio.run(b.cmd_autosend(upd, SimpleNamespace(args=["on"])))
    asyncio.run(b.cmd_autosend(upd, SimpleNamespace(args=["status"])))
    assert autosend.is_on() and "켜짐" in fbot.sent[-1].text


def test_old_drafts_and_broken_file_never_go_out(env):
    d = make(env)
    autosend.FILE.write_text(json.dumps({"on": True, "drafts": {}}), encoding="utf-8")       # 기능 배포 전 초안 = 기록 없음
    fire(env, d)
    assert not posts(env) and "배포 전" in env[1].sent[-1].text
    autosend.FILE.write_text("{깨짐", encoding="utf-8")
    assert "못 읽음" in env[0].blockers(d)[0]
    autosend.put("x", v=1)                                                 # 새 초안이 생겨도 저절로 다시 켜지지 않음
    assert autosend.load()["broken"] and not autosend.is_on()
    autosend.switch(True)
    fire(env, d)
    assert not posts(env) and autosend.is_on() and "broken" not in autosend.load()


def restart(env, now):
    b, fbot, _ = env
    b2 = botmod.BriefingBot(b.s)
    b2._now, b2.store, b2.writer = (lambda: now), DraftStore(b.store.path), b.writer
    jq = FakeJobQueue()
    for n in ("run_daily", "run_repeating"):
        setattr(jq, n, lambda *a, **k: None)

    async def quiet(*a, **k):
        return None
    tg = SimpleNamespace(send_message=fbot.send_message, set_my_commands=quiet, get_me=quiet, delete_webhook=quiet)
    before = len(fbot.sent)
    asyncio.run(b2._post_init(SimpleNamespace(job_queue=jq, bot=tg, bot_data={})))
    return (b2, fbot, jq), [m.text for m in fbot.sent[before:]]


def test_restart_restores_future_deadline(env):
    d = make(env)
    env2, _ = restart(env, NOW + timedelta(minutes=10))
    jobs = [j for j in env2[2].jobs if j.data == d.id]
    assert len(jobs) == 1
    fire(env2, d)
    assert len(posts(env2)) == 1


def test_restart_after_deadline_only_tells_once(env):
    d = make(env)
    late = NOW + timedelta(hours=3)
    env2, said = restart(env, late)
    assert any("마감이 지난 초안" in t and d.id in t for t in said) and not [j for j in env2[2].jobs if j.data == d.id]
    fire(env2, d)
    _, again = restart(env, late)
    assert not posts(env) and not any("마감이 지난 초안" in t for t in again)


def test_restart_in_the_middle_of_sending(env):
    d = make(env)
    autosend.put(d.id, **{"try": NOW.isoformat()})                          # 보내는 도중 꺼짐: 올라갔는지 모름
    env2, said = restart(env, NOW + timedelta(minutes=10))
    assert any("채널에 올라갔는지 확인" in t for t in said)
    fire(env2, d)
    assert not posts(env)


def test_real_scheduler_accepts_the_deadline_job(env):
    """진짜 예약 라이브러리에 넣어 봄: 1초 늦어도 건너뛰지 않음 (기본값 1초)."""
    from telegram.ext import JobQueue
    d = make(env)
    q = JobQueue()
    env[0].arm_deadline(q, d)
    assert [j.misfire_grace_time for j in q.scheduler.get_jobs()] == [600]


def test_send_error_is_not_retried(env):
    b, fbot, _ = env
    d = make(env)

    async def boom(*a, **k):
        raise TimeoutError("응답 없음")
    keep, b._publish = b._publish, boom
    fire(env, d)
    assert "다시 보내지 않았다옹" in fbot.sent[-1].text
    b._publish = keep
    fire(env, d)
    assert not posts(env)


def test_unseen_preview_is_not_sent(env):
    b, fbot, _ = env
    d = make(env)

    async def no_dm(bot, text, **k):
        return None if "reply_markup" in k else await fbot.send_message(ADMIN, text)
    b._tell_admin = no_dm
    asyncio.run(b._send_preview(fbot, d))
    fire(env, d)
    assert not posts(env) and "미리보기를 보내지 못함" in fbot.sent[-1].text


def test_flash_text_is_not_touched(env):
    """지표·실적 속보는 지금 방식 유지: 검사만 하고 고치지 않으며 마감 자동 발송 대상도 아님."""
    b, fbot, jq = env
    text = "📢 속보\n• 반도체 비중을 늘려 보시길 바랍니다"
    d = b.store.new("flash", text, "flat", NOW.isoformat(), (NOW + timedelta(hours=1)).isoformat())
    asyncio.run(b._send_preview(fbot, d))
    assert d.text == text and not any("자동 수정" in m.text or "자동 발송:" in m.text for m in fbot.sent)
    b.arm_deadline(jq, d)
    assert not jq.jobs


def test_auto_fixes_are_not_counted_as_my_edits(env, monkeypatch):
    b, fbot, _ = env
    seen = []
    monkeypatch.setattr(botmod.daystate, "published", lambda day, kind, old, new, *a, **k: seen.append((old, new)))
    w = b.writer.write
    monkeypatch.setattr(b.writer, "write", lambda s, m: w(s, m).replace("\n\n🐱", "\n\n📰 시장 이슈\n• 반도체 비중을 늘려 보시길 바랍니다\n\n🐱", 1))
    fire(env, make(env))
    assert len(seen) == 1 and seen[0][0] == seen[0][1]


def test_rewrite_in_progress_blocks(env):
    d = make(env)
    autosend.put(d.id, wait="다시 쓰기가 끝나지 않음")
    fire(env, d)
    assert not posts(env)


def test_us_goes_to_us_channel_only(env):
    b, fbot, _ = env
    d = make(env)
    b.s = replace(b.s, channel_us=US) if hasattr(b.s, "channel_us") else b.s
    d.kind = "us_close"
    b.auto_publish = lambda k: True
    fire(env, d)
    assert [m.chat_id for m in fbot.sent if m.chat_id in (CHANNEL, US)] == [US]


def test_every_briefing_is_on_in_config():
    """미국 설정은 'auto' 로 적혀 있어 읽히지 않던 것 → 키 이름을 맞춤."""
    import yaml
    from kyungbun.config import ROOT
    s = load_settings()
    b = botmod.BriefingBot(s)
    assert {k for k in ALL_KINDS if b.auto_publish(k)} == set(ALL_KINDS) == {
        "morning", "early", "midday", "closing", "weekly", "us_close", "us_pre", "us_weekly"}
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert not [k for k, v in raw["us"]["briefings"].items() if "auto" in v]


def test_links():
    assert autosend.post_link("@abc", 5) == "https://t.me/abc/5" and autosend.post_link("-1001234", 5) == "https://t.me/c/1234/5"
    assert autosend.post_link("", 5) == autosend.post_link("@abc", None) == ""


class CountingWriter(TemplateWriter):
    """Claude 호출 자리: 작성 1번, 판정은 부를 때마다 셈."""
    def __init__(self):
        self.calls = []

    def write(self, snap, mood, slots_=None):
        self.calls.append("write")
        t = super().write(snap, mood, slots_)
        return t.replace("\n\n🐱", "\n\n📰 시장 이슈\n• 테슬라와 엔비디아가 합병 무산 여파로 급락했습니다\n"
                         "• 반도체 비중을 늘려 보시길 바랍니다\n" + "\n".join(FILL) + "\n\n🐱", 1)

    def judge_attribution(self, sents, arts):
        self.calls.append("judge")
        return {i: {"supported": False, "reason": "한 기사에 없음"} for i in range(len(sents))}


def test_api_calls_per_draft_did_not_grow(env):
    """초안 1건: 작성 1 + 뉴스 주어 판정 1 = 바꾸기 전과 같음. 자동 수정 2건·재검사·마감 발송에서 더 부르지 않음."""
    b, fbot, _ = env
    b.writer = CountingWriter()
    d = make(env)
    assert "합병" not in d.text and "늘려" not in d.text
    fire(env, d)
    assert b.writer.calls == ["write", "judge"] and len(posts(env)) == 1, fbot.sent[-1].text
