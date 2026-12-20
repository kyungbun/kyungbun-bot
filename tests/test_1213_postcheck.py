"""배포 뒤 자동 점검·/run 읽기 전용 명령 (deploy/post_deploy.yaml). 날짜·출력은 [임의]."""
from datetime import date
from pathlib import Path

from kyungbun import postcheck, state


def test_parse_whitelist():
    ok = {"remarks 2026-12-07 2026-12-13": ["remarks", "2026-12-07", "2026-12-13"],
          "preview weekly --no-ai": ["preview", "weekly", "--no-ai"],
          "replaycheck 2026-12-11 --kind closing": ["replaycheck", "2026-12-11", "--kind", "closing"],
          "flashreplay 2026-12-10 22:30": ["flashreplay", "2026-12-10 22:30"],
          "cost --days 7": ["cost", "--days", "7"], "check": ["check"]}
    for cmd, want in ok.items():
        assert postcheck.parse(cmd) == (want, ""), cmd
    for bad in ("run", "regen 2026-12-11", "setkey", "preview weekly; rm -rf data", "remarks 2026-12-07",
                "preview weekly --send", "cost --days 999", "replaycheck 2026-12-11 --kind x", "bash -c ls",
                "remarks 2026-12-07 $(id)", ""):
        args, why = postcheck.parse(bad)
        assert args is None and why, bad


def _plan(tmp: Path, items: str) -> Path:
    p = tmp / "post_deploy.yaml"
    p.write_text("items:\n" + items, encoding="utf-8")
    return p


def test_run_pending_once_and_rejects(tmp_path):
    plan = _plan(tmp_path, "  - id: a\n    cmd: remarks 2026-12-07 2026-12-13\n    why: 한마디\n"
                           "  - id: b\n    cmd: regen 2026-12-11\n")
    done, sent, calls = tmp_path / "done.json", [], []
    runner = lambda a: (calls.append(a), (0, "줄1\n" * 2000))[1]          # noqa: E731 - 긴 출력 → 나눠 보냄
    ran = postcheck.run_pending(sent.append, plan, done, runner=runner, commit="abc1234 제목")   # [임의] 커밋
    assert ran == ["a", "b"] and calls == [["remarks", "2026-12-07", "2026-12-13"]]
    assert sent[0].startswith("서버 커밋: abc1234 제목\n🧪 배포 뒤 점검 [a] - 한마디\n$ kyungbun remarks 2026-12-07 2026-12-13\n종료 코드: 0")
    assert len(sent) > 2 and all(len(m) <= 4000 for m in sent) and "(2/" in sent[1]
    assert not sent[1].startswith("서버 커밋")                                       # 이어지는 조각엔 안 붙임
    assert sent[-1].startswith("서버 커밋: abc1234 제목\n🚫 배포 뒤 점검 [b] 거부: 허용되지 않은 명령 'regen'")
    assert postcheck.load_done(done)["a"]["code"] == 0 and postcheck.load_done(done)["b"]["code"] == "거부"
    assert postcheck.run_pending(sent.append, plan, done, runner=runner) == []          # 두 번 안 돌림


def test_run_pending_stops_in_quiet_time(tmp_path):
    plan = _plan(tmp_path, "  - id: a\n    cmd: check\n")
    ran = postcheck.run_pending(lambda t: None, plan, tmp_path / "d.json", runner=lambda a: (0, ""),
                                should_stop=lambda: "작성 시간대")
    assert ran == [] and postcheck.load_done(tmp_path / "d.json") == {}                  # 다음 주기에 이어서


def test_timeout_reported(tmp_path):
    msgs = postcheck.report("x", "", ["check"], None, "부분 출력\n(시간 제한 3분 초과로 중단)")
    assert "종료 코드: 시간 초과" in msgs[0]


def test_readonly_blocks_state_writes(monkeypatch, tmp_path):
    monkeypatch.setenv("KYUNGBUN_READONLY", "1")
    state.update(date(2026, 12, 14), folder=tmp_path, x=1)
    assert not list(tmp_path.iterdir())


def test_real_subprocess_readonly_remarks():
    """실제 하위 프로세스로 remarks 실행 (작업 환경에는 data/drafts.json 이 없어 0개) — 경로·환경 변수 확인."""
    code, out = postcheck.run(["remarks", "2026-12-07", "2026-12-13"], timeout=60)
    assert code == 0 and "채널 발송본 한마디" in out


def test_repo_plan_is_valid():
    items = postcheck.load_plan()
    assert items and all(postcheck.parse(str(i["cmd"]))[0] for i in items)
    assert len({i["id"] for i in items}) == len(items)


from tests.test_bot_flow import setup  # noqa: E402,F401 - 봇 픽스처


def test_bot_run_readonly(setup, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from tests.test_bot_flow import ADMIN
    b, fbot, jq = setup
    monkeypatch.setattr(postcheck, "run", lambda a: (0, f"실행됨 {' '.join(a)}"))
    replies = []

    async def reply(t, **k):
        replies.append(t)

    def upd(uid):
        return SimpleNamespace(effective_user=SimpleNamespace(id=uid), effective_chat=SimpleNamespace(id=uid),
                               message=SimpleNamespace(reply_text=reply))
    ctx = SimpleNamespace(args=["remarks", "2026-12-07", "2026-12-13"], bot=fbot, job_queue=jq)
    asyncio.run(b.cmd_run(upd(ADMIN), ctx))
    assert "실행 중" in replies[0] and "종료 코드: 0" in replies[1] and "실행됨 remarks 2026-12-07 2026-12-13" in replies[1]
    replies.clear()
    asyncio.run(b.cmd_run(upd(999), ctx))                                   # 관리자 아님 → 무시
    assert replies == []
    asyncio.run(b.cmd_run(upd(ADMIN), SimpleNamespace(args=["remarks", "x"], bot=fbot, job_queue=jq)))
    assert replies and replies[0].startswith("🚫 실행 안 함")


def test_current_commit(tmp_path):
    """12/14: DM 맨 위 '서버 커밋' — 이 저장소의 실제 HEAD 와 같아야 함, git 아닌 곳은 '확인 못 함'."""
    import subprocess
    head = subprocess.run(["git", "log", "-1", "--format=%h"], cwd=postcheck.ROOT, capture_output=True, text=True).stdout.strip()
    assert postcheck.current_commit().split()[0] == head
    assert postcheck.current_commit(tmp_path) == "확인 못 함"
    sent = []
    postcheck.run_pending(sent.append, _plan(tmp_path, "  - id: a\n    cmd: check\n"), tmp_path / "d.json",
                          runner=lambda a: (0, "ok"))
    assert sent[0].startswith(f"서버 커밋: {head} ")


def test_parse_us_kinds():
    assert postcheck.parse("preview us_close --no-ai")[0] == ["preview", "us_close", "--no-ai"]
    assert postcheck.parse("preview us_pre --no-ai")[0] == ["preview", "us_pre", "--no-ai"]
    assert postcheck.parse("replaycheck 2026-12-18 --kind us_close")[0]
