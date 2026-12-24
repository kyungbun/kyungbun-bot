"""자동 배포 (kyungbun-deploy.service 가 2분마다 실행, 봇과 별도 프로세스).

순서
 1. origin/main 에 새 커밋이 있을 때만 진행 (없으면 조용히 끝. /deploy 로 요청한 경우만 '최신 상태' 알림)
 2. 새 커밋을 임시 폴더(git worktree)에 따로 꺼내서 검사 → 지금 돌고 있는 코드는 건드리지 않음
    - requirements.txt 가 바뀌었으면 pip install
    - 문법 검사(compileall) + import 검사 + CLI 도움말 실행
    - 테스트 전체(pytest) 실행: 하나라도 실패하면 배포하지 않고 지금 버전을 그대로 둔 채 알림
      (pytest 가 없으면 requirements-dev.txt 로 설치. 설치가 안 되면 역시 배포 보류)
 3. 검사 통과 시에만 실제 폴더를 새 커밋으로 올리고(fast-forward) 봇 재시작 → 켜졌는지 확인
    재시작 후 봇이 안 켜지면 이전 커밋으로 되돌리고 다시 재시작
 5. 배포 뒤 점검: deploy/post_deploy.yaml 에서 아직 안 돌린 항목을 읽기 전용으로 실행해 관리자 DM (kyungbun/postcheck.py).
    배포 직후와, 새 커밋이 없을 때도 매 주기 남은 항목 확인. 작성 시간대·작성 중이면 미룸. 화이트리스트 밖 명령은 거부.
 4. 결과를 관리자에게만 텔레그램으로: 성공 "✅ 배포 완료 (커밋 메시지)" + [regen 오늘] 버튼, 실패 사유 한 줄
 실패 알림: 새로운 실패는 바로 한 번, 같은 실패가 반복되면 1시간마다 요약만 (몇 번째, 언제부터).
 코드 검사에 실패한 커밋은 다시 검사하지 않습니다(새 커밋을 기다림). 병합 실패 등 서버 상태 때문인
 실패는 2분마다 다시 시도합니다(서버 상태가 고쳐지면 자동 복구).
 병합 전 점검: 새 커밋에 실행 데이터(data/ 아래, 예시 data/events.yaml 제외)가 git 추적 대상으로 들어 있으면 경고.

임의 명령을 받지 않습니다. 입력은 git 저장소 상태(배포 뒤 점검 목록 포함, 읽기 전용 화이트리스트만 실행)와
data/deploy_request 파일(요청 여부만) 뿐입니다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
if str(APP) not in sys.path:                # `python /…/deploy/autodeploy.py` 로 실행하면 sys.path[0] 이 deploy/ 라 kyungbun 을 못 찾음
    sys.path.insert(0, str(APP))
DATA = APP / "data"
STATE = DATA / "deploy_state.json"
AUDIT = DATA / "audit_last.json"            # 지금 배포된 커밋의 audit 결과 (다음 배포와 비교)
AUDIT_NEW = DATA / "audit_new.json"
REQUEST = DATA / "deploy_request"          # /deploy 로 요청하면 봇이 만드는 빈 파일
BUSY = DATA / "producing"                  # 봇이 브리핑을 만드는 동안 있는 파일 (내용: 종류·시작 시각)
BUSY_STALE_SECONDS = 20 * 60               # 이보다 오래된 표시는 남은 찌꺼기로 보고 무시
KST = "Asia/Seoul"
# 정해진 작성 시각 앞 5분 ~ 뒤 10분은 배포(재시작)를 미룸
QUIET_BEFORE, QUIET_AFTER = 5, 10
DEFAULT_COLLECT = {"morning": "07:45", "early": "10:00", "midday": "12:30", "closing": "16:00", "weekly": "21:00"}
# 미국 채널 (2026-12-19): (작성 시각, 그 시각의 시간대). us_pre 는 뉴욕 08:45 → 한국 22:45(겨울)/21:45(서머타임)
DEFAULT_US_COLLECT = {"us_close": ("06:30", "Asia/Seoul"), "us_pre": ("08:45", "America/New_York"),
                      "us_weekly": ("10:00", "Asia/Seoul")}   # 토 10:00 = 뉴욕 금요일 밤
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


class EnvProblem(RuntimeError):
    """코드가 아니라 서버 환경 문제(테스트 도구 설치 실패 등): 커밋을 '실패'로 찍지 않고 2분마다 다시 시도."""


TEST_TIMEOUT = 600


def ensure_pytest(work: Path) -> None:
    if subprocess.run([str(PY), "-c", "import pytest"], capture_output=True).returncode == 0:
        return
    req = work / "requirements-dev.txt"
    try:
        sh(str(PY), "-m", "pip", "install", "-q", *(["-r", str(req)] if req.exists() else ["pytest"]), timeout=900)
    except Exception as e:  # noqa: BLE001
        raise EnvProblem(f"테스트 도구(pytest) 설치 실패: {one_line(e)}") from e


def run_tests(work: Path) -> str:
    """새 커밋의 테스트 전체 실행. 실패하면 예외(한 줄 요약: 몇 개 실패, 어떤 테스트)."""
    ensure_pytest(work)
    env = {k: v for k, v in os.environ.items()
           if not k.endswith(("_KEY", "_TOKEN", "_SECRET", "_ID"))}      # 테스트에 실제 키가 들어가지 않게
    try:
        r = subprocess.run([str(PY), "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=work, env=env,
                           capture_output=True, text=True, timeout=TEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"테스트 실패: {TEST_TIMEOUT // 60}분 안에 끝나지 않음") from None
    out = (r.stdout or "") + (r.stderr or "")
    summary = next((l.strip("= ").strip() for l in reversed(out.splitlines())
                    if re.search(r"\d+ (passed|failed|error)", l)), "")
    if r.returncode != 0:
        failed = [l.split()[1].split("::")[-1] for l in out.splitlines() if l.startswith(("FAILED ", "ERROR "))]
        names = ", ".join(failed[:3]) + (" 외" if len(failed) > 3 else "")
        raise RuntimeError(f"테스트 실패: {summary or f'pytest 종료 코드 {r.returncode}'}"
                           + (f" ({names})" if names else ""))
    return summary


def check_candidate(new: str, old: str, force: bool = False) -> str:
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
        tests = run_tests(work)
        audit_gate(work, new, force)
        return tests
    finally:
        sh("git", "worktree", "remove", "--force", str(work), check=False)
        shutil.rmtree(tmp, ignore_errors=True)


AUDIT_TIMEOUT = 180


def run_audit(work: Path, commit: str) -> dict | None:
    """새 코드(임시 폴더)로 서버 data/ 를 읽기 전용 검사 → 오류 종류별 건수. 시간 초과면 None, 실행 오류면 예외."""
    fd, name = tempfile.mkstemp(prefix="kyungbun-audit-", suffix=".json")
    os.close(fd)
    env = {**os.environ, "KYUNGBUN_READONLY": "1", "KYUNGBUN_NO_AI": "1", "KYUNGBUN_DATA_DIR": str(DATA)}
    try:
        r = subprocess.run([str(PY), "-m", "kyungbun", "audit", "--json", name], cwd=work, env=env,
                           capture_output=True, text=True, timeout=AUDIT_TIMEOUT)
        if r.returncode != 0:
            raise RuntimeError(f"audit 실행 실패: {(r.stderr or r.stdout).strip()[-300:]}")
        return {**json.loads(Path(name).read_text(encoding="utf-8")), "commit": commit}
    except subprocess.TimeoutExpired:
        return None
    finally:
        Path(name).unlink(missing_ok=True)


def audit_worse(old: dict | None, new: dict) -> list[str]:
    from kyungbun.audit import worse
    return worse(old, new)


def audit_changed(old: dict | None, new: dict) -> list[str]:
    try:
        from kyungbun.audit import changed
        return changed(old, new)
    except Exception:  # noqa: BLE001 - 알림용이라 배포 판정에 영향 없음
        return []


def audit_gate(work: Path, commit: str, force: bool = False) -> None:
    """안정화 5단계: 배포마다 audit. 앞 배포 때와 같은 날짜·종류에서 오류 건수가 늘면 배포를 멈춤(예외 → 관리자 알림).
    검사를 늘려서 건수가 느는 것은 /deploy 로 다시 요청하면 통과(force)."""
    new = run_audit(work, commit)
    if new is None:
        notify(f"⚠️ 배포 전 audit 이 {AUDIT_TIMEOUT // 60}분 안에 안 끝나 비교 못 함 → 배포는 계속")
        return
    try:
        old = json.loads(AUDIT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    bad = audit_worse(old, new)
    note = audit_changed(old, new)
    if note:
        notify("ℹ️ 배포 전 audit: " + " / ".join(note))
    if bad and not force:
        raise RuntimeError("audit 결과가 앞 배포보다 나빠짐: " + " / ".join(bad[:3]) + " (검사를 늘려서 그런 것이면 /deploy 로 진행)")
    if bad:
        notify("⚠️ audit 결과가 나빠졌지만 /deploy 요청이라 배포 계속\n" + "\n".join(bad[:5]))
    AUDIT_NEW.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")


RUNTIME_DATA_OK = {"data/events.yaml"}          # data/ 아래에서 저장소에 있어도 되는 파일(예시)
REPEAT_NOTIFY_SECONDS = 3600


def one_line(err: object) -> str:
    """실패 사유를 사람이 읽는 한 줄로."""
    text = str(err)
    files = re.findall(r"^\s+(\S+)$", text, re.M)
    if "untracked working tree files would be overwritten" in text:
        return f"서버에만 있는 파일과 새 커밋 파일이 겹침: {', '.join(files[:3]) or '?'}"
    if "Your local changes" in text or "local changes to the following files" in text:
        return f"서버에서 고친 파일이 새 커밋과 겹침: {', '.join(files[:3]) or '?'}"
    if "Not possible to fast-forward" in text or "fatal: Not possible" in text:
        return "서버 커밋이 GitHub 과 갈라져 있음 (fast-forward 불가)"
    lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith(("hint:", "Please", "Aborting"))]
    return (lines[-1] if lines else text)[:200]


def _signature(reason: str) -> str:
    return re.sub(r"\b[0-9a-f]{7,40}\b", "#", reason)


def report_failure(reason: str, short: str, msg: str, now: float, extra: str = "") -> None:
    """같은 실패면 처음 한 번 + 1시간마다 요약. 다른 실패면 바로 알림."""
    st = load_state()
    sig = _signature(reason)
    stamp = time.strftime("%H:%M", time.localtime(now))
    if st.get("fail_sig") != sig:
        save_state(fail_sig=sig, fail_since=now, fail_count=1, fail_notified_at=now, last_result=f"실패: {reason}")
        notify(f"🚨 배포 실패 → 이전 버전 유지\n사유: {reason}\n커밋: {short} {msg}"
               + (f"\n{extra}" if extra else "") + "\n(같은 실패가 계속되면 1시간마다 요약만 보냅니다)")
        return
    count = int(st.get("fail_count") or 0) + 1
    save_state(fail_count=count, last_result=f"실패({count}회째): {reason}")
    if now - float(st.get("fail_notified_at") or 0) >= REPEAT_NOTIFY_SECONDS:
        since = time.strftime("%m/%d %H:%M", time.localtime(float(st.get("fail_since") or now)))
        save_state(fail_notified_at=now)
        notify(f"🔁 배포 실패 계속 중 ({since}부터 {count}회, 지금 {stamp})\n사유: {reason}\n최신 커밋: {short} {msg}")


def clear_failure() -> str:
    st = load_state()
    if not st.get("fail_sig"):
        return ""
    since = time.strftime("%m/%d %H:%M", time.localtime(float(st.get("fail_since") or time.time())))
    save_state(fail_sig=None, fail_since=None, fail_count=0, fail_notified_at=None)
    return f"\n(그동안 {since}부터 {st.get('fail_count', 0)}회 실패했다가 복구됨)"


def tracked_runtime_data(commit: str) -> list[str]:
    files = sh("git", "ls-tree", "-r", "--name-only", commit, "--", "data", check=False).splitlines()
    return [f for f in files if f not in RUNTIME_DATA_OK]


def colliding_untracked(old: str, new: str) -> list[str]:
    """새 커밋이 추가하는 파일 중 서버에 '추적 안 되는 파일'로 이미 있는 것 (병합이 덮어쓰기 충돌로 실패)."""
    added = sh("git", "diff", "--name-only", "--diff-filter=A", old, new, check=False).splitlines()
    return [f for f in added if (APP / f).exists()]


def restart_and_wait(seconds: int = 20) -> bool:
    sh("systemctl", "restart", SERVICE)
    time.sleep(seconds)
    return sh("systemctl", "is-active", SERVICE, check=False) == "active"


def collect_times() -> dict[str, str]:
    """config.yaml 의 브리핑 작성 시각 (없으면 기본값)."""
    times = dict(DEFAULT_COLLECT)
    try:
        import yaml
        cfg = yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8")) or {}
        for kind, b in (cfg.get("briefings") or {}).items():
            if kind in times and (b or {}).get("collect"):
                times[kind] = str(b["collect"])
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 기본 시각
        pass
    return times


def us_collect_times() -> dict[str, tuple[str, str]]:
    """config.yaml us.briefings 의 미국 브리핑 작성 시각과 시간대 (없으면 기본값)."""
    times = dict(DEFAULT_US_COLLECT)
    try:
        import yaml
        cfg = yaml.safe_load((APP / "config.yaml").read_text(encoding="utf-8")) or {}
        for kind, b in (((cfg.get("us") or {}).get("briefings")) or {}).items():
            if kind in times and (b or {}).get("collect"):
                times[kind] = (str(b["collect"]), str(b.get("tz") or times[kind][1]))
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 기본 시각
        pass
    return times


def us_quiet_reason(now: datetime) -> str:
    """미국 브리핑 작성 시각 앞 5분 ~ 뒤 10분 (한국 06:25~06:40, 뉴욕 08:40~08:55 → 한국 시각으로 계산해 서머타임 반영).
    뉴욕 날짜가 평일일 때만 (us_close 한국 06:30 = 뉴욕 전날 16:30)."""
    from datetime import time as _time, timedelta
    from zoneinfo import ZoneInfo
    kst, et = ZoneInfo(KST), ZoneInfo("America/New_York")
    if now.astimezone(et).weekday() >= 5:
        return ""
    cur = now.replace(second=0, microsecond=0)
    for kind, (hm, tzname) in us_collect_times().items():
        tz = ZoneInfo(tzname)
        h, m = map(int, hm.split(":"))
        target = datetime.combine(now.astimezone(tz).date(), _time(h, m), tz)
        start, end = target - timedelta(minutes=QUIET_BEFORE), target + timedelta(minutes=QUIET_AFTER)
        if start <= cur <= end:
            s, e = start.astimezone(kst), end.astimezone(kst)
            return (f"미국 브리핑 작성 시간대(한국 {s:%H:%M}~{e:%H:%M})라 배포를 미룹니다. "
                    f"{e + timedelta(minutes=1):%H:%M} 이후 반영")
    return ""


def quiet_reason(now: datetime | None = None) -> str:
    """배포를 미뤄야 하면 이유(한 줄), 아니면 ''.
    - 작성 시각 앞뒤(07:40~07:55, 09:55~10:10, 12:25~12:40, 15:55~16:10 평일 / 일요일 20:55~21:10)
    - 미국 작성 시각 앞뒤(한국 06:25~06:40, 뉴욕 08:40~08:55 = 한국 22:40~22:55, 서머타임 21:40~21:55; 뉴욕 평일)
    - 봇이 지금 브리핑을 만드는 중(data/producing)"""
    from zoneinfo import ZoneInfo
    now = (now or datetime.now(ZoneInfo(KST))).astimezone(ZoneInfo(KST))
    minute = now.hour * 60 + now.minute
    for kind, hm in collect_times().items():
        if (kind == "weekly") != (now.weekday() == 6) or (kind != "weekly" and now.weekday() >= 5):
            continue
        h, m = map(int, hm.split(":"))
        start, end = h * 60 + m - QUIET_BEFORE, h * 60 + m + QUIET_AFTER
        if start <= minute <= end:
            return (f"브리핑 작성 시간대({start // 60:02d}:{start % 60:02d}~{end // 60:02d}:{end % 60:02d})라 "
                    f"배포를 미룹니다. {(end + 1) // 60:02d}:{(end + 1) % 60:02d} 이후 반영")
    us = us_quiet_reason(now)
    if us:
        return us
    if BUSY.exists():
        try:
            info = json.loads(BUSY.read_text(encoding="utf-8") or "{}")
        except Exception:  # noqa: BLE001
            info = {}
        age = time.time() - float(info.get("started_ts") or BUSY.stat().st_mtime)
        if age < BUSY_STALE_SECONDS:
            return f"봇이 {info.get('kind', '브리핑')} 작성 중이라 배포를 미룹니다 (끝나면 반영)"
    return ""


def postpone(reason: str, requested: bool, now: str) -> int:
    save_state(last_check=now, last_result=f"배포 대기: {reason}")
    if requested:
        REQUEST.touch()                                  # 요청은 남겨 두고 다음 주기에 다시
        st = load_state()
        if st.get("postpone_notified") != reason:
            save_state(postpone_notified=reason)
            notify(f"⏸ {reason}")
    return 0


def run_post_checks() -> list[str]:
    """배포 뒤 점검 남은 항목 실행 (실패해도 배포 결과에는 영향 없음)."""
    try:
        from kyungbun import postcheck
        return postcheck.run_pending(notify, python=str(PY), should_stop=quiet_reason)
    except Exception as e:  # noqa: BLE001
        notify(f"⚠️ 배포 뒤 점검 실행 실패: {type(e).__name__}: {str(e)[:200]}")
        return []


def main() -> int:
    os.chdir(APP)
    requested = REQUEST.exists()
    REQUEST.unlink(missing_ok=True)
    now_ts = time.time()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        sh("git", "fetch", "-q", "origin", "main", timeout=120)
    except Exception as e:  # noqa: BLE001
        save_state(last_check=now)
        report_failure(f"GitHub 에서 받아오기 실패: {one_line(e)}", "-", "", now_ts)
        return 1
    old, new = sh("git", "rev-parse", "HEAD"), sh("git", "rev-parse", "origin/main")
    save_state(last_check=now)
    if old == new:
        if requested:
            notify(f"ℹ️ 이미 최신입니다: {sh('git', 'log', '-1', '--format=%h %s')}")
        if not quiet_reason():
            run_post_checks()                            # 남은 배포 뒤 점검 (지난 주기에 미뤘거나 중단된 것)
        return 0
    reason = quiet_reason()
    if reason:                                           # 작성 시간대·작성 중: 검사·재시작 모두 미룸
        return postpone(reason, requested, now)
    st = load_state()
    if st.get("failed_check_commit") == new and not requested:
        return 0                                            # 코드 검사에 실패한 커밋: 새 커밋을 기다림
    msg = sh("git", "log", "-1", "--format=%s", new)
    short = new[:7]

    # 병합 전 점검: 실행 데이터가 git 추적 대상이면 경고 (커밋마다 한 번)
    warn = ""
    tracked = tracked_runtime_data(new)
    if tracked:
        warn = (f"⚠️ 실행 데이터가 git 추적 중: {', '.join(tracked[:5])}{' 외' if len(tracked) > 5 else ''}"
                f" → 저장소에서 git rm --cached 하고 .gitignore 에 추가 필요 (서버 파일과 충돌해 배포가 막힐 수 있음)")
        if st.get("warned_commit") != new:
            save_state(warned_commit=new)
            notify(warn + f"\n커밋: {short} {msg}")

    dirty = sh("git", "status", "--porcelain", "--untracked-files=no")
    if dirty:
        files = [l[3:] for l in dirty.splitlines()][:3]
        report_failure(f"서버에서 직접 고친 파일이 있어 배포 보류: {', '.join(files)}", short, msg, now_ts)
        return 1
    clash = colliding_untracked(old, new)
    if clash:
        report_failure(f"서버에만 있는 파일과 새 커밋 파일이 겹침: {', '.join(clash[:3])}", short, msg, now_ts, warn)
        return 1
    try:
        AUDIT_NEW.unlink(missing_ok=True)
        tests = check_candidate(new, old, requested)
    except EnvProblem as e:                                 # 서버 환경 문제: 다음 주기에 다시 시도
        report_failure(f"배포 보류(지금 버전 유지): {one_line(e)}", short, msg, now_ts)
        return 1
    except Exception as e:  # noqa: BLE001
        save_state(failed_check_commit=new)
        report_failure(f"배포 안 함(지금 버전 {old[:7]} 유지) - 새 커밋 검사 실패: {one_line(e)}", short, msg, now_ts)
        return 1
    reason = quiet_reason()                              # 검사(테스트) 도는 사이 작성이 시작됐으면 재시작 전에 다시 미룸
    if reason:
        return postpone(reason, requested, now)
    try:
        sh("git", "merge", "-q", "--ff-only", new)
    except Exception as e:  # noqa: BLE001
        report_failure(one_line(e), short, msg, now_ts, warn)
        return 1
    if not restart_and_wait():
        sh("git", "reset", "-q", "--hard", old)
        ok = restart_and_wait()
        save_state(failed_check_commit=new)
        report_failure(f"새 버전으로 봇이 켜지지 않아 {old[:7]} 로 되돌림"
                       f"{'' if ok else ' (되돌린 뒤에도 봇 꺼짐! 확인 필요)'}", short, msg, now_ts)
        return 1
    recovered = clear_failure()
    if AUDIT_NEW.exists():
        AUDIT_NEW.replace(AUDIT)                         # 배포된 커밋의 결과가 다음 비교 기준
    save_state(last_deploy=now, deployed_commit=new, deployed_message=msg, failed_check_commit=None,
               failed_commit=None, last_result=f"배포 완료 {short}")
    notify(f"✅ 배포 완료 ({msg})\n{old[:7]} → {short} · 테스트 {tests or '통과'}{recovered}", regen_button=True)
    run_post_checks()
    return 0


if __name__ == "__main__":
    sys.exit(main())
