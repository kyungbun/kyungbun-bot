"""내 수정과 자동 수정 비교 (모의 테스트: 초안·스냅샷 값은 [임의])."""
import json
from datetime import date

from tests.test_autofix import closing, put

from kyungbun import autofixcheck, postcheck
from kyungbun.writer import TemplateWriter


def test_counts_auto_missed_and_over(tmp_path):
    s = closing()
    clean = TemplateWriter().write(s, "up", {"headline": "", "remark": ""})
    snap = tmp_path / "s.json"
    snap.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    good = "• 외국인 선물 수급이 이어지는지가 관건입니다"
    bad = "• 반도체 비중을 늘려 보시길 바랍니다"
    row = {"kind": "closing", "status": "published", "mood": "up", "created_at": "2026-12-07T16:02:00+09:00", "snapshot_path": str(snap)}
    drafts = {"a": {**row, "id": "a", "original": put(clean, bad, good), "text": put(clean, good)},                  # 자동으로 같게 지움
              "b": {**row, "id": "b", "original": put(clean, good), "text": put(clean, "• 내일은 배당락일입니다")},      # 검사가 모르는 고침
              "c": {**row, "id": "c", "original": put(clean, bad, good), "text": put(clean, bad, good)},              # 그대로 보낸 줄을 지움
              "d": {**row, "id": "d", "original": clean, "text": clean, "snapshot_path": ""}}
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    out = autofixcheck.run(30, date(2026, 12, 8), p)
    assert "4개 중 3개 확인 · 스냅샷 없음 1개" in out and "자동 1 " in out and "놓침 1" in out and "같은 결과 1" in out, out
    assert "건드림: 1건" in out and bad in out


def test_command_is_allowed_after_deploy():
    assert postcheck.parse("autofixcheck --days 30")[0] == ["autofixcheck", "--days", "30"] and not postcheck.parse("autofixcheck --days 999")[0]
