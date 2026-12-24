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
    monkeypatch.setattr(ad, "AUDIT", tmp_path / "audit_last.json")
    monkeypatch.setattr(ad, "AUDIT_NEW", tmp_path / "audit_new.json")
    monkeypatch.setattr(ad.os, "chdir", lambda p: None)
    # 배포 흐름 테스트는 시계에 기대지 않게: 평일 14:00 [임의] (작성 시간대 밖), 작성 중 표시는 임시 폴더
    # (실제 시계를 쓰면 09:55~10:10 처럼 작성 시간대에 돌린 테스트가 '미룸'으로 실패했음)
    monkeypatch.setattr(ad, "BUSY", tmp_path / "producing")
    real_quiet = ad.quiet_reason
    from datetime import datetime as _d
    from zoneinfo import ZoneInfo as _zi
    monkeypatch.setattr(ad, "quiet_reason", lambda now=None: real_quiet(now or _d(2026, 12, 8, 14, 0, tzinfo=_zi("Asia/Seoul"))))
    st = {"head": "a" * 40, "origin": "b" * 40, "calls": [], "notes": [], "check_ok": True, "restart": [True]}

    def sh(*args, cwd=None, check=True, timeout=600):
        st["calls"].append(args)
        if args[:2] == ("git", "rev-parse"):
            return st["head"] if args[2] == "HEAD" else st["origin"]
        if args[:2] == ("git", "log"):
            return "새 기능 추가"
        if args[:2] == ("git", "merge"):
            if st.get("merge_err"):
                raise RuntimeError(st["merge_err"])
            st["head"] = st["origin"]
        if args[:2] == ("git", "ls-tree"):
            return "\n".join(st.get("tracked", []))
        if args[:2] == ("git", "reset"):
            st["head"] = args[-1]
        return ""

    def check(new, old, force=False):
        if not st["check_ok"]:
            raise RuntimeError("import kyungbun.bot 실패: SyntaxError")
    monkeypatch.setattr(ad, "sh", sh)
    monkeypatch.setattr(ad, "check_candidate", check)
    monkeypatch.setattr(ad, "restart_and_wait", lambda seconds=20: st["restart"].pop(0) if st["restart"] else True)
    monkeypatch.setattr(ad, "notify", lambda text, regen_button=False: st["notes"].append((text, regen_button)))
    st["post"] = []
    monkeypatch.setattr(ad, "run_post_checks", lambda: st["post"].append(st["head"][:1]) or [])   # 배포 뒤 점검: 호출만 기록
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
    assert fake["head"] == "a" * 40 and "로 되돌림" in fake["notes"][0][0]


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="git 저장소 필요")
def test_check_candidate_on_real_commit(monkeypatch):
    """실제 커밋을 임시 폴더에 꺼내 문법·import 검사 (지금 폴더는 건드리지 않음)."""
    monkeypatch.setattr(ad, "PY", Path(sys.executable))
    ran = []
    monkeypatch.setattr(ad, "run_tests", lambda work: ran.append(work) or "1 passed")   # 테스트 안에서 테스트 재귀 방지
    head = ad.sh("git", "rev-parse", "HEAD")
    assert ad.check_candidate(head, head) == "1 passed" and ran


def _suite(tmp_path, body):
    work = tmp_path / "src"
    (work / "tests").mkdir(parents=True)
    (work / "tests" / "test_x.py").write_text(body, encoding="utf-8")
    return work


def test_run_tests_pass_returns_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(ad, "PY", Path(sys.executable))
    out = ad.run_tests(_suite(tmp_path, "def test_a():\n    assert True\n"))
    assert "1 passed" in out


def test_run_tests_failure_names_tests_and_hides_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(ad, "PY", Path(sys.executable))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    body = ("import os\n"
            "def test_ok():\n    assert 'ANTHROPIC_API_KEY' not in os.environ\n"
            "def test_broken():\n    assert 1 == 2\n")
    with pytest.raises(RuntimeError) as e:
        ad.run_tests(_suite(tmp_path, body))
    msg = str(e.value)
    assert msg.startswith("테스트 실패: 1 failed, 1 passed") and "test_broken" in msg and "\n" not in msg


def test_failed_tests_block_deploy_and_keep_old_version(fake):
    def check(new, old, force=False):
        raise RuntimeError("테스트 실패: 1 failed, 162 passed in 7.1s (test_broken)")
    ad.check_candidate = check
    assert ad.main() == 1
    assert fake["head"] == "a" * 40                                   # 병합 안 함 → 지금 버전 유지
    assert not any(c[:2] == ("git", "merge") for c in fake["calls"])
    assert not any(c[:2] == ("systemctl", "restart") for c in fake["calls"])
    text = fake["notes"][0][0]
    assert "배포 안 함(지금 버전 aaaaaaa 유지)" in text and "test_broken" in text
    assert ad.main() == 0 and len(fake["notes"]) == 1                 # 같은 커밋은 다시 검사·알림 안 함


def test_pytest_install_problem_retries_without_marking_commit(fake):
    def check(new, old, force=False):
        raise ad.EnvProblem("테스트 도구(pytest) 설치 실패: 네트워크")
    ad.check_candidate = check
    assert ad.main() == 1 and fake["head"] == "a" * 40
    assert "배포 보류(지금 버전 유지)" in fake["notes"][0][0]
    assert ad.load_state().get("failed_check_commit") is None


MERGE_ERR = ("git merge -q 실패: error: The following untracked working tree files would be overwritten by merge:\n"
             "\tdata/state/2026-12-07.json\nPlease move or remove them before you merge.\nAborting")


def test_merge_failure_one_line_then_hourly_summary(fake, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(ad.time, "time", lambda: clock[0])
    fake["merge_err"] = MERGE_ERR
    assert ad.main() == 1
    first = fake["notes"][0][0]
    assert first.startswith("🚨 배포 실패") and "서버에만 있는 파일과 새 커밋 파일이 겹침: data/state/2026-12-07.json" in first
    for _ in range(20):                         # 2분마다 재시도 (40분): 알림 없음
        clock[0] += 120
        ad.main()
    assert len(fake["notes"]) == 1 and ad.load_state()["fail_count"] == 21
    clock[0] += 30 * 60                          # 1시간 지나면 요약 한 번
    ad.main()
    assert len(fake["notes"]) == 2 and fake["notes"][1][0].startswith("🔁 배포 실패 계속 중") and "22회" in fake["notes"][1][0]
    fake["merge_err"] = None                     # 고쳐지면 복구 알림
    clock[0] += 120
    assert ad.main() == 0
    assert "22회 실패했다가 복구됨" in fake["notes"][-1][0] and fake["notes"][-1][1]


def test_different_failure_notifies_immediately(fake, monkeypatch):
    fake["merge_err"] = MERGE_ERR
    ad.main()
    fake["merge_err"] = "git merge 실패: fatal: Not possible to fast-forward, aborting."
    ad.main()
    assert len(fake["notes"]) == 2 and "fast-forward 불가" in fake["notes"][1][0]


def test_warns_when_runtime_data_tracked(fake):
    fake["tracked"] = ["data/events.yaml", "data/state/2026-12-07.json"]
    ad.main()
    warns = [t for t, _ in fake["notes"] if t.startswith("⚠️ 실행 데이터가 git 추적 중")]
    assert len(warns) == 1 and "data/state/2026-12-07.json" in warns[0] and "events.yaml" not in warns[0]


def test_one_line_reasons():
    assert ad.one_line(MERGE_ERR) == "서버에만 있는 파일과 새 커밋 파일이 겹침: data/state/2026-12-07.json"
    assert ad.one_line("x\nfatal: unable to access github") == "fatal: unable to access github"


# 배포 시간 제한 (모의 테스트: 시각은 [임의])
from datetime import datetime as _dt  # noqa: E402
from zoneinfo import ZoneInfo as _Z  # noqa: E402


def _k(*a):
    return _dt(*a, tzinfo=_Z("Asia/Seoul"))


@pytest.mark.parametrize("when,blocked", [
    (_k(2026, 12, 8, 7, 39), False), (_k(2026, 12, 8, 7, 40), True), (_k(2026, 12, 8, 7, 55), True),
    (_k(2026, 12, 8, 7, 56), False), (_k(2026, 12, 8, 9, 57), True), (_k(2026, 12, 8, 12, 40), True),
    (_k(2026, 12, 8, 15, 55), True), (_k(2026, 12, 8, 16, 10), True), (_k(2026, 12, 8, 16, 11), False),
    (_k(2026, 12, 13, 21, 5), True), (_k(2026, 12, 13, 7, 45), False),     # 일요일: 주간 브리핑 시간만
    (_k(2026, 12, 12, 10, 0), True), (_k(2026, 12, 8, 21, 0), False),      # 토요일 10:00(2단계부터 미국 주간 브리핑 작성 시각) / 평일 밤
])
def test_quiet_windows(tmp_path, monkeypatch, when, blocked):
    monkeypatch.setattr(ad, "BUSY", tmp_path / "producing")
    assert bool(ad.quiet_reason(when)) is blocked


def test_quiet_window_message():
    assert ad.quiet_reason(_k(2026, 12, 8, 7, 50)) == \
        "브리핑 작성 시간대(07:40~07:55)라 배포를 미룹니다. 07:56 이후 반영"


def test_busy_marker_postpones_until_done_or_stale(tmp_path, monkeypatch):
    import json as _json
    import time as _time
    monkeypatch.setattr(ad, "BUSY", tmp_path / "producing")
    ad.BUSY.write_text(_json.dumps({"kind": "closing", "started_ts": _time.time() - 60}))
    assert "closing 작성 중" in ad.quiet_reason(_k(2026, 12, 8, 14, 0))
    ad.BUSY.write_text(_json.dumps({"kind": "closing", "started_ts": _time.time() - 3600}))   # 1시간 전: 찌꺼기
    assert ad.quiet_reason(_k(2026, 12, 8, 14, 0)) == ""


def test_postponed_deploy_does_not_merge_or_restart(fake, monkeypatch):
    monkeypatch.setattr(ad, "quiet_reason", lambda now=None: "브리핑 작성 시간대(09:55~10:10)라 배포를 미룹니다. 10:11 이후 반영")
    ad.REQUEST.touch()
    assert ad.main() == 0
    assert not any(c[:2] in (("git", "merge"), ("systemctl", "restart")) for c in fake["calls"])
    assert ad.REQUEST.exists()                                   # /deploy 요청은 남겨 두고 다음에 다시
    assert fake["notes"] == [("⏸ 브리핑 작성 시간대(09:55~10:10)라 배포를 미룹니다. 10:11 이후 반영", False)]
    ad.main()
    assert len(fake["notes"]) == 1                               # 같은 사유는 한 번만 알림


def test_bot_marks_producing_while_writing(tmp_path, monkeypatch):
    from kyungbun import bot as botmod
    seen = []
    with botmod.producing("early"):
        seen.append(botmod.BUSY_FILE.exists())
        with botmod.producing("regen"):
            pass
        seen.append(botmod.BUSY_FILE.exists())                  # 안쪽 작업이 끝나도 바깥 작업 중이면 유지
    assert seen == [True, True] and not botmod.BUSY_FILE.exists()


def test_post_checks_after_deploy_and_on_idle_cycles(fake, monkeypatch):
    """배포 뒤 점검: 배포 성공 직후 + 새 커밋 없는 주기에도 남은 항목 확인, 작성 시간대엔 미룸 (12/13)."""
    assert ad.main() == 0 and fake["post"] == ["b"]                       # 배포 직후
    assert ad.main() == 0 and fake["post"] == ["b", "b"]                  # 새 커밋 없음 → 남은 항목 확인
    monkeypatch.setattr(ad, "quiet_reason", lambda now=None: "작성 시간대")
    assert ad.main() == 0 and fake["post"] == ["b", "b"]                  # 작성 시간대 → 안 돌림


def test_run_post_checks_uses_whitelist_runner(tmp_path, monkeypatch):
    """실제 run_post_checks: postcheck.run_pending 에 알림 함수·venv 파이썬·작성 시간대 검사를 넘김."""
    from kyungbun import postcheck
    seen = {}
    monkeypatch.setattr(postcheck, "run_pending", lambda send, python=None, should_stop=None: seen.update(
        send=send, python=python, stop=should_stop) or ["x"])
    assert ad.run_post_checks() == ["x"]
    assert seen["send"] is ad.notify and seen["python"] == str(ad.PY) and seen["stop"] is ad.quiet_reason


# 미국 채널 작성 시각 (2026-12-19): 한국 06:25~06:40, 뉴욕 08:40~08:55 (서머타임 반영, 뉴욕 평일만). 시각은 [임의] 경계값
@pytest.mark.parametrize("when,blocked", [
    (_k(2026, 12, 18, 6, 24), False), (_k(2026, 12, 18, 6, 25), True), (_k(2026, 12, 18, 6, 40), True),
    (_k(2026, 12, 18, 6, 41), False),
    (_k(2026, 12, 19, 6, 30), True),            # 토 06:30 = 뉴욕 금 16:30 (금요일 마감 브리핑)
    (_k(2026, 12, 21, 6, 30), False),           # 월 06:30 = 뉴욕 일요일
    (_k(2026, 12, 18, 22, 39), False), (_k(2026, 12, 18, 22, 40), True), (_k(2026, 12, 18, 22, 55), True),
    (_k(2026, 12, 18, 22, 56), False),          # 겨울: 뉴욕 08:45 = 한국 22:45
    (_k(2027, 3, 15, 21, 45), True), (_k(2027, 3, 15, 22, 45), False),      # 서머타임: 한국 21:45
    (_k(2026, 12, 19, 22, 45), False),          # 토요일 밤 = 뉴욕 토요일
])
def test_us_quiet_windows(tmp_path, monkeypatch, when, blocked):
    monkeypatch.setattr(ad, "BUSY", tmp_path / "producing")
    assert bool(ad.quiet_reason(when)) is blocked


def test_us_quiet_message():
    assert ad.quiet_reason(_k(2027, 3, 15, 21, 45)) == \
        "미국 브리핑 작성 시간대(한국 21:40~21:55)라 배포를 미룹니다. 21:56 이후 반영"


# ---------- 안정화 5단계: audit 이 나빠지면 배포 중단 (모의 테스트, 건수는 모두 [임의]) ----------
def _gate(fake, monkeypatch, result, last=None):
    import json
    monkeypatch.setattr(ad, "run_audit", lambda work, commit: result)
    if last is not None:
        ad.AUDIT.write_text(json.dumps(last), encoding="utf-8")
    monkeypatch.setattr(ad, "check_candidate", lambda new, old, force=False: ad.audit_gate(Path("."), new, force) or "1 passed")


def test_audit_worse_blocks_deploy_and_request_overrides(fake, monkeypatch):
    old = {"items": {"2026-12-24 morning": {}}, "errors": 0}
    bad = {"items": {"2026-12-24 morning": {"A": 2}}, "errors": 0, "cases": {}}
    _gate(fake, monkeypatch, bad, old)
    assert ad.main() == 1 and fake["head"] == "a" * 40
    assert "audit 결과가 앞 배포보다 나빠짐" in fake["notes"][0][0] and "0건 → 2건" in fake["notes"][0][0]
    ad.REQUEST.touch()                                             # /deploy 로 다시 요청하면 알리고 진행
    assert ad.main() == 0 and fake["head"] == "b" * 40
    assert '"A": 2' in ad.AUDIT.read_text(encoding="utf-8")


def test_audit_same_or_first_time_deploys_and_becomes_baseline(fake, monkeypatch):
    _gate(fake, monkeypatch, {"items": {"2026-12-24 morning": {"E": 1}}, "errors": 0})
    assert ad.main() == 0 and ad.AUDIT.exists() and not ad.AUDIT_NEW.exists()


def test_gate_imports_app_when_run_as_script(tmp_path):
    """서버처럼 `python /…/deploy/autodeploy.py` 로 실행하면 sys.path[0] 이 deploy/ 뿐 → 그래도 kyungbun 을 찾아야 함.
    부모의 PYTHONPATH 는 지움 (서버에 임시로 넣어 둔 값이 있으면 이 검사가 옛 코드를 읽음)."""
    import os
    import subprocess
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    code = (f"import sys; sys.path[0] = {str(ROOT / 'deploy')!r}; import autodeploy as a; print(a.audit_worse(None, {{}}), a.audit_changed(None, {{}})); "
            "import kyungbun; print(kyungbun.__file__)")
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-400:]
    assert r.stdout.splitlines()[0] == "[] []" and str(ROOT) in r.stdout


def test_new_check_counts_are_told_not_blocking(fake, monkeypatch):
    """앞 배포에 없던 검사의 건수는 배포를 멈추지 않고 알림에 나옴. 같은 검사의 증가는 멈춤 (건수 [임의])."""
    item = "2026-12-24 morning"
    old = {"items": {item: {}}, "by_check": {item: {"data.pct": 0}}, "ids": ["data.pct"], "errors": 0}
    new = {"items": {item: {}}, "by_check": {item: {"data.undated": 3}}, "ids": ["data.pct", "data.undated"], "errors": 0}
    _gate(fake, monkeypatch, new, old)
    assert ad.main() == 0 and any("새 검사 3건(비교 안 함): data.undated 3" in t for t, _ in fake["notes"])


def test_same_check_increase_still_blocks(fake, monkeypatch):
    item = "2026-12-24 morning"
    old = {"items": {item: {}}, "by_check": {item: {}}, "ids": ["data.pct"], "errors": 0}
    _gate(fake, monkeypatch, {**old, "by_check": {item: {"data.pct": 1}}}, old)
    assert ad.main() == 1 and fake["head"] == "a" * 40 and "data.pct" in fake["notes"][-1][0]


def test_audit_timeout_warns_but_deploys(fake, monkeypatch):
    _gate(fake, monkeypatch, None)
    assert ad.main() == 0 and any("비교 못 함" in t for t, _ in fake["notes"])


def test_audit_runs_against_server_data_readonly(tmp_path, monkeypatch):
    monkeypatch.setattr(ad, "PY", Path(sys.executable))
    monkeypatch.setattr(ad, "DATA", tmp_path)
    got = ad.run_audit(ROOT, "c" * 40)
    assert got["items"] == {} and got["commit"] == "c" * 40 and not list(tmp_path.iterdir())
