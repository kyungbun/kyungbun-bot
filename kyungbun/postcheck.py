"""배포 뒤 자동 점검 + 관리자 /run 읽기 전용 명령 (12/13 요청: 사용자가 서버 명령을 직접 돌리지 않게).

- deploy/post_deploy.yaml 의 항목(id·cmd·why)을 아직 안 돌린 것만 실행하고 결과를 관리자 DM 으로
  (항목마다 명령·종료 코드·출력, 길면 나눠서). 실행 기록은 data/post_deploy_done.json → 같은 항목 두 번 안 돌림.
- 허용: kyungbun 하위 명령 화이트리스트(읽기 전용)만. 셸을 거치지 않고 인자 목록으로 실행, 항목당 3분 제한.
- 실행 프로세스에는 KYUNGBUN_READONLY=1 → 상태·초안·한마디·일정·속보 상태 파일 쓰기를 건너뜀(state.readonly()).
  캐시 파일(ForexFactory·야후 통계·BLS 사용량)은 예외로 씀.
- 채널 발송·regen·run(봇)·setkey 같은 명령은 거부.
- 자동 배포(deploy/autodeploy.py)가 배포 직후와, 새 커밋이 없을 때도 2분마다 남은 항목을 확인. 작성 시간대에는 배포와 같이 미룸.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT / "deploy" / "post_deploy.yaml"
DONE = ROOT / "data" / "post_deploy_done.json"
TIMEOUT = 180
CHUNK = 3800
ARG = re.compile(r"^[A-Za-z0-9가-힣_.:/\-]+$")


def _day(v: str) -> bool:
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def _when(v: str) -> bool:
    try:
        datetime.fromisoformat(v.replace(" ", "T"))
        return True
    except ValueError:
        return False


KINDS = ("morning", "early", "midday", "closing", "weekly")
ALL_KINDS = KINDS + ("us_close", "us_pre", "us_weekly")       # 미국 채널 (2026-12-19)
BLOG_KINDS = ("kr_close", "weekly", "calendar", "release", "us_close", "kr_corp", "bigtech", "outlook")      # 네이버 블로그 초안 (2026-12-27)
# 하위 명령 → 인자 검사 (위치 인자 목록, 허용 옵션{이름: 값 검사 또는 None(값 없음)})
WHITELIST = {
    "remarks": ([_day, _day], {"--check": None}),
    "preview": ([lambda v: v in ALL_KINDS], {"--offline": None, "--no-ai": None}),
    "replaycheck": ([_day], {"--kind": lambda v: v in ALL_KINDS}),
    "flashreplay": ([_when], {}),
    "flashlog": ([_day], {}),
    "releasecheck": ([_when], {}),
    "daylog": ([_day], {"--kind": lambda v: v in KINDS}),
    "recheck": ([], {"--days": lambda v: v.isdigit() and 0 < int(v) <= 30}),
    "replaykinds": ([], {}),       # 종류별 최신 스냅샷 1개씩 재현 (읽기만, AI·외부 요청 없음) - 2027-01-01 [J]2
    "autofixcheck": ([], {"--days": lambda v: v.isdigit() and 0 < int(v) <= 60}),       # 자동 수정이 내 수정을 대신했을지 (읽기만) - 2027-01-01
    "weekstats": ([], {}),         # 지난주 검증 실패·경고·수동 수정 유형별 집계 (읽기만) - 2027-01-01 [J]3
    "audit": ([], {"--since": _day}),            # 안정화 4단계: 12/07 이후 저장본 전체 검사 (읽기만)
    "cost": ([], {"--days": lambda v: v.isdigit() and 0 < int(v) <= 60}),
    "check": ([], {}),
    "blog": ([lambda v: v in BLOG_KINDS, _day], {"--no-ai": None}),       # 블로그 초안 + 교차검증 출력 (저장·발송 안 함)
    "usearn": ([], {}),            # 미국 빅테크 실적 속보 재현 (2단계, 읽기만·발송 안 함)
}


def parse(cmd: str | list[str]) -> tuple[list[str] | None, str]:
    """(인자 목록, 거부 사유). 'flashreplay 2026-12-10 22:30' 처럼 시각의 공백은 하나로 합쳐 받음."""
    args = cmd.split() if isinstance(cmd, str) else list(cmd)
    if not args:
        return None, "명령 없음"
    name, rest = args[0], args[1:]
    if name not in WHITELIST:
        return None, f"허용되지 않은 명령 '{name}' (허용: {', '.join(WHITELIST)})"
    if name in ("flashreplay", "releasecheck") and len(rest) == 2 and _day(rest[0]):
        rest = [f"{rest[0]} {rest[1]}"]
    if any(not ARG.match(a.replace(" ", "")) for a in rest):
        return None, "인자에 허용되지 않은 문자"
    pos_checks, opts = WHITELIST[name]
    pos, i = [], 0
    out = [name]
    while i < len(rest):
        a = rest[i]
        if a.startswith("--"):
            if a not in opts:
                return None, f"허용되지 않은 옵션 {a}"
            if opts[a] is None:
                out.append(a)
            else:
                if i + 1 >= len(rest) or not opts[a](rest[i + 1]):
                    return None, f"옵션 {a} 값이 올바르지 않음"
                out += [a, rest[i + 1]]
                i += 1
        else:
            pos.append(a)
        i += 1
    if len(pos) != len(pos_checks) or not all(chk(v) for chk, v in zip(pos_checks, pos)):
        return None, f"인자가 올바르지 않음 ({name} 인자 {len(pos_checks)}개)"
    return out[:1] + pos + out[1:], ""


def run(args: list[str], python: str | None = None, timeout: int = TIMEOUT) -> tuple[int | None, str]:
    """(종료 코드 | None=시간 초과, 출력). args 는 parse() 를 통과한 것만."""
    env = {**os.environ, "KYUNGBUN_READONLY": "1", "KYUNGBUN_NO_AI": "1"}     # 12/16 [F]: 배포 뒤 점검·/run 은 Claude 호출 금지
    try:
        r = subprocess.run([python or sys.executable, "-m", "kyungbun", *args], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        def _s(v):
            return v.decode("utf-8", "replace") if isinstance(v, bytes) else (v or "")
        out, err = _s(e.stdout), _s(e.stderr)          # 단계별 시각(stderr)도 남겨서 어디서 멈췄는지 보이게
        return None, (out + (("\n[stderr]\n" + err) if err.strip() else "")
                      + f"\n(시간 제한 {timeout // 60}분 초과로 중단)").strip()
    return r.returncode, ((r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr.strip() else "")).strip()


def chunks(text: str, size: int = CHUNK) -> list[str]:
    """줄 단위로 나눔 (한 줄이 너무 길면 자름)."""
    out, cur = [], ""
    for line in text.splitlines():
        while len(line) > size:
            out.append(cur) if cur else None
            cur = ""
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out or [""]


def current_commit(root: Path | None = None) -> str:
    """서버에 지금 깔린 커밋 '짧은해시 제목' (12/14 요청: DM 맨 위에 표시해 배포 여부 확인). 못 구하면 '확인 못 함'."""
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%h %s"], cwd=str(root or ROOT),
                           capture_output=True, text=True, timeout=10)
        out = (r.stdout or "").strip()
        return out[:80] if r.returncode == 0 and out else "확인 못 함"
    except (OSError, subprocess.SubprocessError):
        return "확인 못 함"


def report(item_id: str, why: str, args: list[str], code: int | None, output: str,
           commit: str = "") -> list[str]:
    head = (f"서버 커밋: {commit}\n" if commit else "") + (f"🧪 배포 뒤 점검 [{item_id}]" + (f" - {why}" if why else "") +
            f"\n$ kyungbun {' '.join(args)}\n종료 코드: {'시간 초과' if code is None else code}\n")
    parts = chunks(output or "(출력 없음)")
    n = len(parts)
    return [(head if i == 0 else f"🧪 [{item_id}] ({i + 1}/{n})\n") + p for i, p in enumerate(parts)]


def load_plan(path: Path | None = None) -> list[dict]:
    import yaml
    try:
        data = yaml.safe_load((path or PLAN).read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return []
    return [i for i in (data.get("items") or []) if isinstance(i, dict) and i.get("id") and i.get("cmd")]


def load_done(path: Path | None = None) -> dict:
    try:
        return json.loads((path or DONE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _mark(item_id: str, code, path: Path | None = None) -> None:
    p = path or DONE
    done = load_done(p)
    done[item_id] = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "code": code}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")


def run_pending(send, plan: Path | None = None, done: Path | None = None, python: str | None = None,
                should_stop=lambda: "", runner=None, commit: str | None = None) -> list[str]:
    """아직 안 돌린 항목 실행 → send(text) 로 DM. 돌린 id 목록. should_stop() 이 사유를 주면 그 자리에서 멈춤(다음에 이어서).
    거부된 항목도 기록하고 사유를 DM (같은 거부를 2분마다 반복하지 않게)."""
    runner = runner or (lambda a: run(a, python))
    ran = []
    head = None
    for it in load_plan(plan):
        iid = str(it["id"])
        if it.get("every_deploy"):            # 12/18 [H6]: 배포(커밋)마다 한 번 → 기록 키에 커밋 해시
            if head is None:
                head = commit if commit is not None else current_commit()
            iid = f"{iid}@{head.split()[0] if head else '?'}"
        if iid in load_done(done):
            continue
        if should_stop():
            break
        if head is None:
            head = commit if commit is not None else current_commit()
        args, why_not = parse(str(it["cmd"]))
        if args is None:
            _mark(iid, "거부", done)
            send(f"서버 커밋: {head}\n🚫 배포 뒤 점검 [{iid}] 거부: {why_not}\n명령: {it['cmd']}")
            ran.append(iid)
            continue
        _mark(iid, "실행 중", done)              # 도중에 죽어도 같은 항목을 무한 반복하지 않게
        code, out = runner(args)
        _mark(iid, code, done)
        for msg in report(iid, str(it.get("why") or ""), args, code, out, head):
            send(msg)
            time.sleep(0.3)
        ran.append(iid)
    return ran
