"""안정화 B: 브리핑끼리 값 공유는 daystate 로만 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
import json
from datetime import date

from kyungbun import collect, daystate, state

DAY = date(2026, 12, 24)


def _files(tmp_path):
    folder = tmp_path / "snapshots"
    folder.mkdir()
    # EWY 127.34 -0.05%, 필라델피아 반도체 9,831.26 -2.91% [실제: 사용자 전달 12/24 아침 발송본]
    rows = [{"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 127.34, "change_pct": -0.05, "basis": "미국 종가",
             "pinned_to": "2026-12-23", "section": "kr_open"},
            {"symbol": "^SOX", "name": "필라델피아 반도체", "price": 9831.26, "change_pct": -2.91, "basis": "미국 종가",
             "pinned_to": "2026-12-23"}]
    m = {"kind": "morning", "as_of": "2026-12-24 07:45 KST", "global_markets": rows}
    (folder / "2026-12-24_0745_morning.json").write_text(json.dumps(m), encoding="utf-8")
    # 12/22 종가: EWY 124.61 [실제: 야후 일봉 12/24 조회], 반도체는 +1.75% 가 되는 값 9,662.17 [임의: 맞는 값 +1.75% 에서 거꾸로 계산]
    old = {"kind": "morning", "as_of": "2026-12-23 07:45 KST", "global_markets": [
        {"symbol": "EWY", "price": 124.61, "pinned_to": "2026-12-22"}, {"symbol": "^SOX", "price": 9662.17, "pinned_to": "2026-12-22"}]}
    (folder / "2026-12-23_0745_morning.json").write_text(json.dumps(old), encoding="utf-8")
    return folder, m


def _pcts(m):
    return [round(r["change_pct"], 2) for r in m["global_markets"]]


def test_corrected_value_reaches_every_later_brief(tmp_path):
    folder, m = _files(tmp_path)
    daystate.save(DAY, m)
    first, notes = collect.load_morning(DAY, None, folder)
    assert _pcts(first) == [2.19, 1.75] and len(notes) == 2                       # [실제: 사용자 전달 맞는 값]
    (folder / "2026-12-23_0745_morning.json").unlink()                             # 다시 계산할 근거가 없어져도
    assert _pcts(daystate.load_snapshot(DAY, "morning", None, folder)) == [2.19, 1.75]     # 저장된 고친 값
    for kind in ("early", "midday", "closing"):
        assert any("-0.05%" in n and "+2.19%" in n for n in daystate.notices(DAY, kind)), kind
    assert daystate.notices(DAY, "us_pre") == []                                   # 다른 채널 검수엔 안 섞음


def test_published_values_are_frozen_and_edits_reported(tmp_path):
    _, m = _files(tmp_path)
    daystate.save(DAY, m)
    sent = "• EWY 127.34달러 🔺+2.19%\n인사"
    daystate.published(DAY, "morning", "• EWY 127.34달러 🔽-0.05%\n인사", sent, "2026-12-24T08:00")
    again = {**m, "as_of": "2026-12-24 11:00 KST", "global_markets": []}
    assert daystate.save(DAY, again) is False
    assert state.load(DAY)["values"]["morning"]["as_of"] == "2026-12-24 07:45 KST"
    text = "\n".join(daystate.notices(DAY, "early"))
    assert "1줄 고쳐" in text and "-0.05%" in text and "+2.19%" in text
    assert daystate.notices(DAY, "morning") == []


def test_no_module_reads_previous_brief_snapshot_directly():
    """종류 전체: 앞 브리핑 스냅샷 파일을 직접 여는 곳이 daystate·재현 도구 말고 없어야 함."""
    from pathlib import Path
    root = Path(daystate.__file__).parent
    allowed = {"daystate.py", "regen.py", "replaycheck.py", "bot.py", "audit.py"}
    users = {f.name for f in root.glob("*.py") if "find_snapshot(" in f.read_text(encoding="utf-8")}
    assert users - allowed <= {"collect.py"}       # collect 는 지난주 종가(week_wrap) 조회 한 곳
    assert (root / "collect.py").read_text(encoding="utf-8").count("find_snapshot(") == 1
