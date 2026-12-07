"""regen: 저장된 초안·스냅샷으로 수정 전/후 비교."""
import json
from pathlib import Path

from kyungbun import regen
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

FIX = Path(__file__).parent / "fixtures"


def test_regen_compares_before_after(tmp_path, monkeypatch):
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)
    monkeypatch.setattr(regen, "OUT", tmp_path / "regen")
    (tmp_path / "snapshots").mkdir()
    drafts = {}
    for i, kind in enumerate(regen.KINDS4):
        snap = json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))
        sp = tmp_path / "snapshots" / f"2026-12-07_0{i}00_{kind}.json"
        sp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        drafts[kind] = {"kind": kind, "text": f"예전 {kind} 초안\n🔥 특징주\n• 근거 있는 종목 없음으로 생략",
                        "status": "published", "created_at": f"2026-12-07T0{i}:00:00+09:00", "snapshot_path": str(sp)}
    (tmp_path / "drafts.json").write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    out = []
    res = regen.run(make_settings(), __import__("datetime").date(2026, 12, 7), TemplateWriter(), dm=False,
                    refetch=False, say=out.append)
    assert [r["kind"] for r in res] == list(regen.KINDS4)
    for r in res:
        assert r["before"].startswith("예전") and r["before_checks"]      # 예전 초안은 내부 문구로 실패
        # 예시 스냅샷들은 서로 따로 만든 가짜 숫자라 '아침 기준가와 다름' 경고는 정상 → 그 외 실패가 없어야 함
        others = [c for c in r["after_checks"] if not c.startswith("기준가/수급 경고: 코스")]
        assert others == [], (r["kind"], others)
    assert (tmp_path / "regen" / "2026-12-07_closing.json").exists() and "[수정 후]" in out[0]
