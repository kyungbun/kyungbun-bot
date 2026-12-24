"""고칠 점 큐 보관(.claude/scripts/fix_queue.py)과 push 훅 예외 (모의 테스트: 임시 저장소, 항목 글 [임의])."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".claude" / "scripts" / "fix_queue.py"
A, B = "- [12/24 · morning · B · 가 → 나 · 확인 못 함]", "- [12/24 · closing · H · 다 · 라]"


def git(cwd, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, capture_output=True, text=True)


def q(cwd, cmd, text=""):
    return subprocess.run([sys.executable, str(SCRIPT), cmd], cwd=cwd, input=text, capture_output=True, text=True, encoding="utf-8")


@pytest.fixture
def two(tmp_path, monkeypatch):
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):      # push 훅 안에서 돌 때 물려받은 값 지움
        monkeypatch.delenv(k, raising=False)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "o.git")
    for n in "ab":
        git(tmp_path, "clone", "-q", "o.git", n)
    a = tmp_path / "a"
    (a / "x.txt").write_text("x")
    git(a, "add", "x.txt"), git(a, "commit", "-qm", "x"), git(a, "push", "-q", "origin", "HEAD:main")
    return a, tmp_path / "b", tmp_path / "o.git"


def show(o):
    return git(o, "show", "fix-queue:docs/fix_queue.md").stdout


def test_queue_survives_other_workspace_and_leaves_main_alone(two):
    a, b, o = two
    main0 = git(o, "rev-parse", "main").stdout
    assert q(a, "add", A).returncode == 0
    assert q(b, "add", f"{A}\n{B}").returncode == 0              # 다른 작업 환경: 있던 항목은 두 번 안 들어감
    assert show(o).count(A) == 1 and B in show(o)
    assert q(a, "done", A).returncode == 0                       # a 의 사본은 옛것이어도 B 는 남음
    assert A not in show(o) and B in show(o)
    assert B in q(b, "pull").stdout or B in (b / "docs/fix_queue.md").read_text(encoding="utf-8")
    assert git(o, "ls-tree", "-r", "--name-only", "fix-queue").stdout.split() == ["docs/fix_queue.md"]
    assert git(o, "rev-parse", "main").stdout == main0


def test_unreachable_remote_is_an_error_not_an_empty_queue(two):
    a, _, o = two
    q(a, "add", A)
    git(a, "remote", "set-url", "origin", str(o) + "-none")
    r = q(a, "pull")
    assert r.returncode != 0 and "❌" in r.stderr
    assert A in (a / "docs/fix_queue.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("ref,files,skipped", [
    ("refs/heads/fix-queue", ["docs/fix_queue.md"], True),
    ("refs/heads/main", ["docs/fix_queue.md"], False),           # main 은 어떤 경우에도 테스트를 거침
    ("refs/heads/fix-queue", ["docs/fix_queue.md", "bad.py"], False)])
def test_hook_skips_tests_only_for_queue_file(two, ref, files, skipped):
    a, _, _ = two
    git(a, "checkout", "-q", "--orphan", "t"), git(a, "rm", "-rqf", ".")
    (a / "docs").mkdir(exist_ok=True)
    for f in files:
        (a / f).write_text("x")
    git(a, "add", "-f", *files), git(a, "commit", "-qm", "q")
    sha = git(a, "rev-parse", "HEAD").stdout.strip()
    git(a, "config", "hooks.python", sys.executable)
    r = subprocess.run(["bash", str(ROOT / ".githooks" / "pre-push")], cwd=a, input=f"t {sha} {ref} {'0' * 40}\n",
                       capture_output=True, text=True)
    assert (r.returncode == 0) is skipped                        # 테스트가 없는 커밋이라, 건너뛰지 않으면 막힘
