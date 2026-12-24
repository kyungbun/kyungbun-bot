"""12/18 [H2]·[H3] (모의 테스트). 값 출처는 줄마다 [실제: 출처] / [임의]."""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import collect, flash
from kyungbun.sources import econcal

KST = ZoneInfo("Asia/Seoul")


# [H2]1 실업수당 전주 수정치
def test_dol_revised_previous_used():
    # 노동부 보도자료 문장 형식 [임의: 형식만, 작업 환경에서 dol.gov 403 으로 원문 확인 못 함], 193,000→195,000 [실제: 사용자 전달·캘린더 '이전 195']
    text = ("In the week ending December 13, the advance figure for seasonally adjusted initial claims was 181,000, "
            "a decrease of 14,000 from the previous week's revised level. The previous week's level was revised up by "
            "2,000 from 193,000 to 195,000.")
    assert flash.dol_revised_previous(text) == 195000
    assert flash.dol_revised_previous("The previous week's level was unrevised at 193,000.") is None      # [임의]
    item = {"name": flash.CLAIMS, "kst": datetime(2026, 12, 17, 22, 30, tzinfo=KST)}
    rows = [{"label": "", "actual": "181K", "consensus": "195K", "previous": "193K", "surprise": "예상 하회"}]   # 181K·195K·193K [실제]
    flash.fill_from_official(item, rows, [{"official": True, "indicator": flash.CLAIMS, "source": "미국 노동부",
                                           "values": {"": "181K"}, "revised_previous": {"": "195K"}}])
    assert rows[0]["previous"] == "195K"
    line = flash._row_text("미국 신규 실업수당 청구건수", rows[0], item=item)
    assert "이전 19만 5천 건(수정)" in line and "18만 1천 건" in line


# [H2]2 G1 실패 속보 승인 → 한 번 더 확인
def test_g1_failed_detect():
    assert flash.g1_failed([["G1", False, "출처 1곳"], ["G2", True, ""]])
    assert not flash.g1_failed([("G1", True, "2곳"), ("G3", False, "x")])
    assert not flash.g1_failed(None)


def test_flash_ok_asks_again_when_g1_failed(tmp_path, monkeypatch):
    import json
    from kyungbun import bot as botmod
    from kyungbun.review import PENDING, PUBLISHED, DraftStore
    from tests.test_bot_flow import ADMIN, CHANNEL, FakeBot, make_settings, update_for
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "drafts.json")
    b._now = lambda: datetime.fromisoformat("2026-12-17T22:45:00+09:00")      # 마감 전 승인 [임의]
    snap = tmp_path / "flash.json"
    snap.write_text(json.dumps({"kind": "flash", "gates": [["G1", False, "출처 1곳"]]}), encoding="utf-8")   # [임의]
    d = b.store.new("flash", "📊 속보 본문", "flat", "2026-12-17T22:40:00+09:00", "2026-12-17T23:10:00+09:00", str(snap))
    monkeypatch.setattr(b, "_after_flash_approved", lambda bot, d: asyncio.sleep(0))
    fbot, answers = FakeBot(), []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def noop(*a, **k):
        return None
    msg = SimpleNamespace(reply_text=lambda t, **k: fbot.send_message(ADMIN, t, **k))
    q = SimpleNamespace(data=f"ok:{d.id}:{d.version}", answer=answer, edit_message_reply_markup=noop, message=msg)
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q), SimpleNamespace(bot=fbot)))
    assert b.store.get(d.id).status == PENDING and not [m for m in fbot.sent if m.chat_id == CHANNEL]
    assert flash.G1_CONFIRM in fbot.sent[-1].text
    q2 = SimpleNamespace(data=f"ok2:{d.id}:{d.version}", answer=answer, edit_message_reply_markup=noop, message=msg)
    asyncio.run(b.on_button(update_for(ADMIN, callback_query=q2), SimpleNamespace(bot=fbot)))
    assert b.store.get(d.id).status == PUBLISHED and [m for m in fbot.sent if m.chat_id == CHANNEL]


# [H3]1 네 마녀의 날
def test_us_quad_witching():
    got = econcal.us_quad_witching(date(2026, 12, 1), date(2027, 6, 30))
    assert [(i["kst_date"], i["kst"].strftime("%H:%M")) for i in got] == [
        (date(2026, 12, 18), "23:30"), (date(2027, 3, 19), "22:30"), (date(2027, 6, 18), "22:30")]   # 셋째 금요일 [실제: 달력], 3·6월은 미국 서머타임
    now = datetime(2026, 12, 18, 15, 40, tzinfo=KST)                                             # 12/18 마감 [실제: 해당일]
    assert collect.tonight_us(got, now) == ["12/18(금) 23:30 🇺🇸 분기 동시 만기일(네 마녀의 날)"]


def _settings():
    return SimpleNamespace(raw={"calendar": {}}, extra_holidays=set(), tz=KST)


def _item(kst, name, pri=1):
    return {"kst": kst, "kst_date": kst.date(), "name": name, "flag": "🇺🇸", "text": f"{kst:%H:%M} 🇺🇸 {name}",
            "priority": pri, "rows": []}


# [H3]2 금요일 밤 → 토요일 00:00 일정은 '내일(토) 00:00'
def test_friday_overnight_event_labeled_tomorrow(monkeypatch):
    mich = _item(datetime(2026, 12, 19, 0, 0, tzinfo=KST), "미국 미시간대 소비자심리", 2)   # 12/19(토) 00:00 [실제: ForexFactory 12/18 10:00 ET]
    monkeypatch.setattr(collect, "_calendar_items", lambda *a, **k: ([dict(mich)], []))
    ev = collect.morning_events(_settings(), [], date(2026, 12, 18), False, next_day=date(2026, 12, 21),
                                now=datetime(2026, 12, 18, 7, 40, tzinfo=KST))
    assert ev["today_events"] == ["내일(토) 00:00 🇺🇸 미국 미시간대 소비자심리"]


# [H3]3 금요일 '다음 주 체크포인트'에 다음 주 일정 D-N
def test_friday_close_has_next_week_upcoming(monkeypatch):
    pce = _item(datetime(2026, 12, 23, 22, 30, tzinfo=KST), "미국 근원 PCE 물가")              # 12/23 22:30 [실제: 나스닥 12/17 조회]
    late = _item(datetime(2026, 12, 25, 22, 30, tzinfo=KST), "미국 가상 지표")                 # [임의] 다음 주 금요일 → 범위 안
    seen = {}

    def items(settings, errors, start, end, status=None):
        seen["end"] = end
        return [dict(pce), dict(late)], []
    monkeypatch.setattr(collect, "_calendar_items", items)
    ev = collect.morning_events(_settings(), [], date(2026, 12, 18), False, next_day=date(2026, 12, 21),
                                now=datetime(2026, 12, 18, 15, 40, tzinfo=KST))
    assert seen["end"] == date(2026, 12, 25)
    assert ev["upcoming_key"][0] == "12/23(수) 22:30 🇺🇸 미국 근원 PCE 물가 (D-5)"
    from kyungbun import validate
    snap = {"kind": "closing", "checkpoint_title": "다음 주 체크포인트", "upcoming_key": ev["upcoming_key"]}
    assert validate.check_upcoming_kept("👀 다음 주 체크포인트\n• 외국인 수급 흐름", snap)           # 빠지면 실패
    assert validate.check_upcoming_kept("\n".join(f"• {u}" for u in ev["upcoming_key"]), snap) == []
