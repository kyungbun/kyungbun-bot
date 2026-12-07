"""자동 배포 흐름 (git·systemctl·텔레그램은 가짜로 바꿔서 확인)."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("autodeploy", ROOT / "deploy" / "autodeploy.py")
ad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ad)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(ad, "DATA", tmp_path)
    monkeypatch.setattr(ad, "STATE", tmp_path / "deploy_state.json")
    monkeypatch.setattr(ad, "REQUEST", tmp_path / "deploy_request")
    monkeypatch.setattr(ad.os, "chdir", lambda p: None)
    st = {"head": "a" * 40, "origin": "b" * 40, "calls": [], "notes": [], "check_ok": True, "restart": [True]}

    def sh(*args, cwd=None, check=True, timeout=600):
        st["calls"].append(args)
        if args[:2] == ("git", "rev-parse"):
            return st["head"] if args[2] == "HEAD" else st["origin"]
        if args[:2] == ("git", "log"):
            return "새 기능 추가"
        if args[:2] == ("git", "merge"):
            st["head"] = st["origin"]
        if args[:2] == ("git", "reset"):
            st["head"] = args[-1]
        return ""

    def check(new, old):
        if not st["check_ok"]:
            raise RuntimeError("import kyungbun.bot 실패: SyntaxError")
    monkeypatch.setattr(ad, "sh", sh)
    monkeypatch.setattr(ad, "check_candidate", check)
    monkeypatch.setattr(ad, "restart_and_wait", lambda seconds=20: st["restart"].pop(0) if st["restart"] else True)
    monkeypatch.setattr(ad, "notify", lambda text, regen_button=False: st["notes"].append((text, regen_button)))
    return st


def test_no_change_is_silent(fake):
    fake["origin"] = fake["head"]
    assert ad.main() == 0 and fake["notes"] == []


def test_manual_request_reports_up_to_date(fake):
    fake["origin"] = fake["head"]
    ad.REQUEST.touch()
    ad.main()
    assert "이미 최신" in fake["notes"][0][0] and not ad.REQUEST.exists()


def test_success_notifies_with_regen_button(fake):
    assert ad.main() == 0
    text, button = fake["notes"][0]
    assert text.startswith("✅ 배포 완료 (새 기능 추가)") and button
    assert ad.load_state()["deployed_commit"] == "b" * 40


def test_failed_check_keeps_old_version_and_does_not_repeat(fake):
    fake["check_ok"] = False
    assert ad.main() == 1
    assert not any(c[:2] == ("git", "merge") for c in fake["calls"])          # 실제 폴더는 그대로
    assert "이전 버전 유지" in fake["notes"][0][0]
    assert ad.main() == 0 and len(fake["notes"]) == 1                        # 같은 커밋으로 다시 알리지 않음


def test_restart_failure_rolls_back(fake):
    fake["restart"] = [False, True]
    assert ad.main() == 1
    assert fake["head"] == "a" * 40 and "되돌렸습니다" in fake["notes"][0][0]


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="git 저장소 필요")
def test_check_candidate_on_real_commit(monkeypatch):
    """실제 커밋을 임시 폴더에 꺼내 문법·import 검사 (지금 폴더는 건드리지 않음)."""
    monkeypatch.setattr(ad, "PY", Path(sys.executable))
    head = ad.sh("git", "rev-parse", "HEAD")
    ad.check_candidate(head, head)
