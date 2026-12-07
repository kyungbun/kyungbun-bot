"""자동 배포 (kyungbun-deploy.service 가 2분마다 실행, 봇과 별도 프로세스).

순서
 1. origin/main 에 새 커밋이 있을 때만 진행 (없으면 조용히 끝. /deploy 로 요청한 경우만 '최신 상태' 알림)
 2. 새 커밋을 임시 폴더(git worktree)에 따로 꺼내서 검사 → 지금 돌고 있는 코드는 건드리지 않음
    - requirements.txt 가 바뀌었으면 pip install
    - 문법 검사(compileall) + import 검사 + CLI 도움말 실행
 3. 검사 통과 시에만 실제 폴더를 새 커밋으로 올리고(fast-forward) 봇 재시작 → 켜졌는지 확인
    재시작 후 봇이 안 켜지면 이전 커밋으로 되돌리고 다시 재시작
 4. 결과를 관리자에게만 텔레그램으로: 성공 "✅ 배포 완료 (커밋 메시지)" + [regen 오늘] 버튼, 실패 사유
 검사에 실패한 커밋은 기록해 두고 같은 커밋으로 2분마다 알림이 반복되지 않게 합니다.

임의 명령을 받지 않습니다. 입력은 git 저장소 상태와 data/deploy_request 파일(요청 여부만) 뿐입니다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
DATA = APP / "data"
STATE = DATA / "deploy_state.json"
REQUEST = DATA / "deploy_request"          # /deploy 로 요청하면 봇이 만드는 빈 파일
PY = APP / ".venv" / "bin" / "python"
SERVICE = "kyungbun"


def sh(*args: str, cwd: Path = APP, check: bool = True, timeout: int = 600) -> str:
    r = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} 실패: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def env_value(key: str) -> str:
    try:
        for line in (APP / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def notify(text: str, regen_button: bool = False) -> None:
    """관리자(ADMIN_CHAT_ID)에게만. 토큰은 출력·기록하지 않습니다."""
    import requests

    token, chat = env_value("TELEGRAM_BOT_TOKEN"), env_value("ADMIN_CHAT_ID")
    if not (token and chat):
        print("알림 생략: TELEGRAM_BOT_TOKEN/ADMIN_CHAT_ID 없음")
        return
    body = {"chat_id": chat, "text": text[:4000]}
    if regen_button:
        today = datetime.now().astimezone().date().isoformat()
        body["reply_markup"] = {"inline_keyboard": [[{"text": f"🔁 regen {today}", "callback_data": f"regen:{today}"}]]}
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json=body, timeout=15)
    except Exception as e:  # noqa: BLE001
        print(f"알림 실패: {type(e).__name__}")


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(**kw) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    s = load_state()
    s.update(kw)
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def check_candidate(new: str, old: str) -> None:
    """새 커밋을 임시 폴더에 꺼내 검사. 실패하면 예외 (실제 폴더·봇은 그대로)."""
    sh("git", "worktree", "prune", check=False)
    tmp = Path(tempfile.mkdtemp(prefix="kyungbun-deploy-"))
    work = tmp / "src"
    try:
        sh("git", "worktree", "add", "--detach", "-f", str(work), new)
        changed = sh("git", "diff", "--name-only", old, new).splitlines()
        if "requirements.txt" in changed:
            sh(str(PY), "-m", "pip", "install", "-q", "-r", str(work / "requirements.txt"), timeout=900)
        sh(str(PY), "-m", "compileall", "-q", "kyungbun", cwd=work)
        sh(str(PY), "-c", "import kyungbun.bot, kyungbun.collect, kyungbun.writer, kyungbun.validate, kyungbun.regen",
           cwd=work)
        sh(str(PY), "-m", "kyungbun", "--help", cwd=work)
    finally:
        sh("git", "worktree", "remove", "--force", str(work), check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def restart_and_wait(seconds: int = 20) -> bool:
    sh("systemctl", "restart", SERVICE)
    time.sleep(seconds)
    return sh("systemctl", "is-active", SERVICE, check=False) == "active"


def main() -> int:
    os.chdir(APP)
    requested = REQUEST.exists()
    REQUEST.unlink(missing_ok=True)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        sh("git", "fetch", "-q", "origin", "main", timeout=120)
    except Exception as e:  # noqa: BLE001
        save_state(last_check=now, last_result=f"fetch 실패: {e}")
        if requested:
            notify(f"🚨 배포 확인 실패: GitHub 에서 받아오지 못했습니다 ({str(e)[:200]})")
        return 1
    old, new = sh("git", "rev-parse", "HEAD"), sh("git", "rev-parse", "origin/main")
    save_state(last_check=now)
    if old == new:
        if requested:
            notify(f"ℹ️ 이미 최신입니다: {sh('git', 'log', '-1', '--format=%h %s')}")
        return 0
    if load_state().get("failed_commit") == new and not requested:
        return 0                                            # 이미 실패를 알린 커밋
    msg = sh("git", "log", "-1", "--format=%s", new)
    short = new[:7]
    if sh("git", "status", "--porcelain", "--untracked-files=no"):
        notify("🚨 배포 보류: 서버에서 직접 고친 파일이 있어 자동 배포를 멈췄습니다. (git status 확인 필요)")
        save_state(failed_commit=new, last_result="보류: 서버에 수정된 파일 있음")
        return 1
    try:
        check_candidate(new, old)
    except Exception as e:  # noqa: BLE001
        save_state(failed_commit=new, last_result=f"검사 실패 {short}: {str(e)[:200]}")
        notify(f"🚨 배포 안 함: 새 커밋 검사 실패 → 이전 버전 유지\n커밋: {short} {msg}\n사유: {str(e)[:500]}")
        return 1
    try:
        sh("git", "merge", "-q", "--ff-only", new)
    except Exception as e:  # noqa: BLE001
        save_state(failed_commit=new, last_result=f"반영 실패: {e}")
        notify(f"🚨 배포 안 함: 서버 커밋이 GitHub 과 갈라져 있습니다 → 이전 버전 유지\n{str(e)[:300]}")
        return 1
    if not restart_and_wait():
        sh("git", "reset", "-q", "--hard", old)
        ok = restart_and_wait()
        save_state(failed_commit=new, last_result=f"재시작 실패 {short} → {old[:7]} 로 되돌림")
        notify(f"🚨 배포 실패: 새 버전으로 봇이 켜지지 않아 이전 버전({old[:7]})으로 되돌렸습니다"
               f"{'' if ok else ' (되돌린 뒤에도 봇이 꺼져 있음! 확인 필요)'}\n커밋: {short} {msg}")
        return 1
    save_state(last_deploy=now, deployed_commit=new, deployed_message=msg, failed_commit=None,
               last_result=f"배포 완료 {short}")
    notify(f"✅ 배포 완료 ({msg})\n{old[:7]} → {short}", regen_button=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
