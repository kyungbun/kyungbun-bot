"""회귀 체계 (2027-01-01 정비 [J]). 스냅샷은 tests/fixtures 의 12/06·12/07 자료, 초안·수정 기록은 [임의]."""
import json
import shutil
from datetime import date
from pathlib import Path

import yaml

from kyungbun import postcheck, replaykinds, weekstats
from kyungbun.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_replaykinds_uses_latest_snapshot_without_ai(tmp_path, monkeypatch):
    monkeypatch.setenv("KYUNGBUN_NO_AI", "1")
    folder = tmp_path / "snapshots"
    folder.mkdir()
    for kind, stamp in (("morning", "2026-12-07_0740"), ("closing", "2026-12-07_1600"), ("weekly", "2026-12-06_2100")):
        shutil.copy(ROOT / f"tests/fixtures/snapshot_{kind}.json", folder / f"{stamp}_{kind}.json")
    out = replaykinds.run(load_settings(), date(2026, 12, 9), folder)
    assert "2026-12-07_0740_morning.json" in out and "2026-12-06_2100_weekly.json" in out and "재현 오류" not in out
    assert out.count("스냅샷 없음 → 확인 못 함") == 4 and "[Claude 호출] 0회" in out and "외부 요청 시도 0" in out


def test_weekstats_counts_by_type(tmp_path):
    drafts = {"a": {"kind": "closing", "created_at": "2026-12-28T16:00:00+09:00", "checks": [], "seen_checks": ["[E] 일정에 날짜 없음", "숫자 불일치: 코스피"],
                    "warnings": ["[F] 같은 문장 반복"]},
              "b": {"kind": "morning", "created_at": "2026-12-20T07:45:00+09:00", "checks": ["[A] x"]},                       # 지지난주 → 제외
              "c": {"kind": "midday", "created_at": "2026-12-29T12:30:00+09:00", "checks": ["알 수 없는 말"], "test": False},
              "d": {"kind": "midday", "created_at": "2026-12-29T12:30:00+09:00", "checks": ["[A] y"], "test": True}}          # 테스트 초안 → 제외
    (tmp_path / "drafts.json").write_text(json.dumps(drafts), encoding="utf-8")
    diff = [{"old": "• 코스피 5,100.10 🔺+0.50%", "new": "• 코스피 5,101.20 🔺+0.52%"}, {"old": "• 지울 줄", "new": ""}, {"old": "", "new": "• 더한 줄"},
            {"old": "🐱 경분이 한마디: 가", "new": "🐱 경분이 한마디: 나"}, {"old": "• 확인하시는 편이 정확합니다", "new": "• 확인됩니다"}]
    (tmp_path / "2026-12-28.json").write_text(json.dumps({"edits": [{"kind": "closing", "at": "", "diff": diff}]}), encoding="utf-8")
    got = weekstats.collect(*weekstats.last_week(date(2027, 1, 3)), tmp_path / "drafts.json", tmp_path)
    assert (got["start"], got["end"]) == (date(2026, 12, 28), date(2027, 1, 3)) and got["drafts"] == 2 and got["old"] == 1
    assert got["fails"] == {"E": 1, "A": 1, weekstats.UNKNOWN: 1} and got["warns"] == {"F": 1}
    assert {k: got["edits"][k] for k in ("숫자 고침", "줄 삭제", "줄 추가", "한마디 고침")} == {"숫자 고침": 1, "줄 삭제": 1, "줄 추가": 1, "한마디 고침": 1}
    assert sum(got["edits"].values()) == 5
    text = weekstats.text(got)
    assert "수동 수정 5줄" in text and "E 일정·날짜 1" in text and "분류 못 함 1" in text
    assert "확인 못 함" in weekstats.report(date(2026, 11, 1), tmp_path / "none.json", tmp_path / "none")


def test_seen_checks_survive_fixing(tmp_path):
    from kyungbun.review import DraftStore
    store = DraftStore(tmp_path / "drafts.json")
    d = store.new("closing", "글", "flat", "2026-12-28T16:00:00+09:00", "2026-12-28T17:30:00+09:00")
    d.seen_checks = ["[E] x"]
    store.update(d)
    assert list(DraftStore(tmp_path / "drafts.json")._drafts.values())[0].seen_checks == ["[E] x"]


def test_every_deploy_items_are_allowed():
    items = yaml.safe_load((ROOT / "deploy/post_deploy.yaml").read_text(encoding="utf-8"))["items"]
    every = {i["cmd"].split()[0] for i in items if i.get("every_deploy")}
    assert {"recheck", "replaykinds", "audit"} <= every
    assert all(postcheck.parse(i["cmd"])[0] for i in items) and len({i["id"] for i in items}) == len(items)
