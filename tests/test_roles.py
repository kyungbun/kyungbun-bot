"""P1-1 시간대별 역할 (모의 테스트, 값은 모두 [임의])."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, validate
from kyungbun import slots
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

KST = ZoneInfo("Asia/Seoul")


def test_early_format_has_no_banned_sections():
    assert set(slots.SPEC["early"]) == {"headline", "features", "remark"}
    assert not {"issues", "calendar"} & set(slots.SPEC["midday"])
    assert "🇺🇸" not in "".join(slots.ORDER["midday"]) and "📅" not in "".join(slots.ORDER["early"])


def test_role_check_blocks_wrong_sections():
    early = "⏰ 12/8(화) 경분이 오전 장 시황\n📊 지수\n• 코스피\n\n🎙 전문가 시각\n• 키움 한지영: …\n\n📅 오늘 일정\n• …"
    assert validate.check_role(early, "early") == ["10:00 속보에 넣지 않는 섹션: 일정", "10:00 속보에 넣지 않는 섹션: 전문가 시각"]
    midday = "🕧 12/8\n🇺🇸 간밤 미국장\n• S&P500 …\n\n🔄 아침 이후 달라진 점\n• …"
    assert validate.check_role(midday, "midday") == ["12:30 오전장 해석에 넣지 않는 섹션: 미국장 정리(아침에 다룸)"]
    assert validate.check_role(midday, "closing") == []


def test_early_length_is_warning_only():
    snap = {"kind": "early", "as_of": "2026-12-08 10:00 KST"}
    long = "⏰ 제목\n" + "가" * 1400
    assert any(w.startswith("분량: ") for w in validate.warnings(long, snap))
    assert not any("분량" in c for c in validate.check(long, snap))


def _patch_intraday(monkeypatch, tmp_path, morning=None):
    monkeypatch.setattr(collect, "_kr_indexes", lambda errors: [
        {"code": "KOSPI", "name": "코스피", "price": 5250.0, "change_pct": 0.5, "traded_at": "2026-12-08"}])
    monkeypatch.setattr(collect, "_flows", lambda errors: {})
    monkeypatch.setattr(collect.yahoo, "quotes", lambda syms: (
        [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1309.5, "change_pct": -0.3}], []))
    monkeypatch.setattr(collect, "_rankings", lambda errors, size=15: {})
    monkeypatch.setattr(collect.news, "collect", lambda *a, **k: ([], []))
    monkeypatch.setattr(collect, "_dart", lambda *a, **k: [])
    called = []
    monkeypatch.setattr(collect, "_experts", lambda *a, **k: called.append(a[1]) or [])
    monkeypatch.setattr(collect, "DATA_DIR", tmp_path)
    from kyungbun import regen
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)
    (tmp_path / "snapshots").mkdir()
    if morning:
        (tmp_path / "snapshots" / "2026-12-08_0745_morning.json").write_text(json.dumps(morning, ensure_ascii=False),
                                                                             encoding="utf-8")
    return called


def test_early_does_not_collect_experts(monkeypatch, tmp_path):
    called = _patch_intraday(monkeypatch, tmp_path)
    snap = collect.build_snapshot("early", make_settings(), datetime(2026, 12, 8, 10, 0, tzinfo=KST))
    assert snap["expert_views"] == [] and called == [] and "since_morning" not in snap
    text = TemplateWriter().write(snap, "flat")
    assert validate.check_role(text, "early") == [] and "💱" not in text


def test_midday_since_morning(monkeypatch, tmp_path):
    morning = {"kind": "morning", "as_of": "2026-12-08 07:45 KST",
               "global_markets": [{"symbol": "^GSPC", "name": "S&P500", "price": 7222.5, "change_pct": -1.02, "basis": "미국 종가"},
                                  {"symbol": "KRW=X", "name": "원/달러 환율", "price": 1312.29, "change_pct": -0.15}],
               "news": [{"title": "테슬라, 스페이스X 합병 논의 종료"}]}
    called = _patch_intraday(monkeypatch, tmp_path, morning)
    snap = collect.build_snapshot("midday", make_settings(), datetime(2026, 12, 8, 12, 30, tzinfo=KST))
    sm = snap["since_morning"]
    assert called == ["midday"]
    assert sm["fx"]["text"] == "원/달러 아침 1,312.29원 → 지금 1,309.50원 (-2.79원)"
    assert sm["morning_topics"] == ["미국장: S&P500 -1.02%", "테슬라, 스페이스X 합병 논의 종료"]
    text = TemplateWriter().write(snap, "flat")
    print("\n" + text)
    assert "🔄 아침 이후 달라진 점\n• 원/달러 아침 1,312.29원 → 지금 1,309.50원 (-2.79원)" in text
    assert validate.check_role(text, "midday") == []
