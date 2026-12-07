"""P1-2 하루 발송 이력 (모의 테스트).
인스피언 +29.88%: [실제: docs/경분이_개선요청서.md 예시, 10:00·12:30 반복] / 나머지 값·문장: [임의]"""
import asyncio
import json
from datetime import date

from kyungbun import repeat, sentlog, validate

DAY = date(2026, 12, 8)
RANK = {"KOSDAQ 상승률 상위": [{"name": "인스피언", "change_pct": 29.88}, {"name": "에코프로", "change_pct": 5.1}]}
EARLY = ("⏰ 12/8(화) 경분이 오전 장 시황 (10:00 기준)\n😺📈 장 초반 코스닥이 강합니다.\n\n"
         "🔥 특징주\n• 인스피언 🔺+29.88% - 공급 계약 (A일보)\n\n🐱 경분이 한마디: 숫자는 금방 바뀝니다.")
VIEW = {"firm": "키움증권", "name": "한지영", "link": "https://x/1",
        "quote": "미국 기술주 약세 영향으로 국내 증시도 반도체 중심의 매물 압력이 이어질 전망"}


def test_record_then_filter_and_check():
    snap = {"rankings": RANK, "news": [{"title": "인스피언 공급 계약 체결 상한가", "source": "A일보", "link": "https://n/1"}],
            "expert_views": []}
    sent = sentlog.record(DAY, "early", EARLY.replace("공급 계약 (A일보)", "인스피언 공급 계약 체결 상한가 (A일보)"), snap)
    assert sent["stocks"] == {"인스피언": {"pct": 29.88, "kind": "early"}} and "https://n/1" in sent["links"]

    midday = {"rankings": RANK, "news": [{"title": "같은 기사", "link": "https://n/1"}, {"title": "새 기사", "link": "https://n/2"}],
              "expert_views": [VIEW], "already_sent": sentlog.load(DAY)}
    notes = sentlog.filter_snapshot(midday, midday["already_sent"])
    assert [n["link"] for n in midday["news"]] == ["https://n/2"] and notes == ["기사 1건 제외(오늘 이미 씀)"]

    same = "🕧 12/8\n😺📈 오전장 정리\n\n🔥 오전 강세 종목\n• 인스피언 🔺+29.88% - 공급 계약 (A일보)"
    fails, _ = sentlog.check(same, midday)
    assert fails == ["오늘 이미 소개한 종목 반복: 인스피언 (+29.88% → +29.88%, 새 정보 없으면 빼기)"]
    moved = same.replace("+29.88%", "+12.40%")
    assert sentlog.check(moved, midday)[0] == []                       # 등락률이 크게 바뀌면 허용
    assert any("인스피언" in f for f in validate.check(same, {"kind": "midday", "as_of": "2026-12-08 12:30 KST", **midday}))


def test_expert_once_per_person_and_max_two_briefings():
    snap = {"expert_views": [VIEW, {"firm": "B증권", "name": "김철수", "link": "https://x/2"}]}
    sent = {**sentlog.empty(), "experts": ["한지영"], "expert_briefings": 1}
    assert sentlog.filter_snapshot(snap, sent) == ["전문가 제외(오늘 이미 소개): 키움증권 한지영"]
    assert [v["name"] for v in snap["expert_views"]] == ["김철수"]
    snap = {"expert_views": [VIEW]}
    assert sentlog.filter_snapshot(snap, {**sentlog.empty(), "expert_briefings": 2}) == ["전문가 시각: 오늘 이미 2회 → 이번엔 생략"]
    assert snap["expert_views"] == []


def test_big_event_repeat_is_warning():
    snap = {"already_sent": {**sentlog.empty(), "events": {"FOMC": "morning"}}}
    fails, warns = sentlog.check("FOMC 결과를 앞두고 관망", snap)
    assert fails == [] and warns == ["큰 이벤트 재언급: FOMC (오늘 morning 브리핑에서 다룸, 새 정보가 있을 때만)"]


def test_opening_copies_expert_and_checkpoint_repeats_opening():
    text = ("☀️ 12/8(화) 경분이 아침 브리핑\n😿📉 미국 기술주 약세 영향으로 국내 증시도 반도체 중심의 매물 압력이 이어질 전망입니다.\n\n"
            "🇰🇷 오늘 국장 체크포인트\n• 반도체 중심의 매물 압력이 이어질지 여부\n• 12:00 중국 무역수지\n")
    warns = repeat.self_check(text, {"expert_views": [VIEW]})
    print(warns)
    assert any(w.startswith("첫 문장이 전문가 코멘트와 거의 같음(키움증권 한지영)") for w in warns)
    assert any(w.startswith("체크포인트가 첫 문장 내용을 반복") for w in warns)
    ok = ("☀️ 12/8\n😿📉 코스피 선물이 0.8% 내리며 출발 전부터 약세 신호가 보입니다.\n\n"
          "🇰🇷 오늘 국장 체크포인트\n• 12:00 중국 무역수지\n• 외국인 반도체 순매도 규모\n")
    assert repeat.self_check(ok, {"expert_views": [VIEW]}) == []


def test_publish_records_sent(tmp_path, monkeypatch):
    from tests.test_bot_flow import ADMIN, FakeBot, FakeJobQueue, make_settings  # noqa: F401
    from kyungbun import bot as botmod
    from kyungbun.review import DraftStore
    b = botmod.BriefingBot(make_settings())
    b.store = DraftStore(tmp_path / "drafts.json")
    snap_path = tmp_path / "s.json"
    snap_path.write_text(json.dumps({"rankings": RANK}, ensure_ascii=False), encoding="utf-8")
    d = b.store.new("early", EARLY, "up", "2026-12-08T10:00:00+09:00", "2026-12-08T10:30:00+09:00", str(snap_path))
    monkeypatch.setattr(botmod, "ASSETS_DIR", tmp_path)
    asyncio.run(b.publish(FakeBot(), d))
    assert sentlog.load(DAY)["stocks"]["인스피언"]["pct"] == 29.88
