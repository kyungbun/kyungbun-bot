#!/usr/bin/env python3
"""고칠 점 큐(docs/fix_queue.md)를 fix-queue 브랜치에 보관합니다. main 에는 커밋하지 않습니다(main push = 배포·재시작).

  fix_queue.py pull             브랜치의 큐를 작업 사본에 받아 보여줌 (작업 사본에만 있던 줄은 브랜치에도 올림)
  fix_queue.py add  < 항목들    '- [...]' 줄을 끝에 추가하고 push (이미 있는 줄은 건너뜀)
  fix_queue.py done < 항목들    똑같은 줄만 지우고 push

작업 브랜치·인덱스는 건드리지 않습니다. 커밋 메시지 끝에 붙일 표기 줄은 환경변수 FIX_QUEUE_TRAILER 로 넘깁니다.
"""
import os
import subprocess
import sys
from pathlib import Path

BRANCH, FILE = "fix-queue", "docs/fix_queue.md"
HEAD = "# 고칠 점 큐\n\n[날짜 · 브리핑 종류 · 오류 종류 · 원문 문장 · 맞는 값(출처)]\n\n"
WHO = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER")
       for k, v in (("NAME", "kyungbun"), ("EMAIL", "kyungbun@users.noreply.github.com"))}


def git(*args, data=None, check=True):
    r = subprocess.run(["git", *args], input=data, capture_output=True, text=True, encoding="utf-8", env={**os.environ, **WHO})
    if check and r.returncode:
        raise SystemExit(f"❌ git {args[0]} 실패: {r.stderr.strip()[-600:]}")
    return r


def items(text: str) -> list[str]:
    return [ln.rstrip() for ln in text.splitlines() if ln.startswith("- ")]


def remote() -> tuple[str | None, list[str]]:
    """(브랜치 끝 커밋, 항목). 브랜치가 아직 없을 때만 (None, []): 접속 실패를 빈 큐로 보지 않는다."""
    if not git("ls-remote", "--heads", "origin", f"refs/heads/{BRANCH}").stdout.strip():
        return None, []
    git("fetch", "-q", "origin", f"refs/heads/{BRANCH}")
    tip = git("rev-parse", "FETCH_HEAD").stdout.strip()
    return tip, items(git("show", f"{tip}:{FILE}").stdout)


def render(rows: list[str]) -> str:
    return HEAD + "".join(f"{r}\n" for r in rows)


def push(tip: str | None, rows: list[str], message: str) -> bool:
    """큐 파일 하나만 든 커밋을 만들어 push. 그 사이 브랜치가 앞서 갔으면 False."""
    blob = git("hash-object", "-w", "--stdin", data=render(rows)).stdout.strip()
    sub = git("mktree", data=f"100644 blob {blob}\t{Path(FILE).name}\n").stdout.strip()
    tree = git("mktree", data=f"040000 tree {sub}\t{Path(FILE).parent}\n").stdout.strip()
    trailer = os.environ.get("FIX_QUEUE_TRAILER", "").strip()
    sha = git("commit-tree", tree, *(["-p", tip] if tip else []), data=message + (f"\n\n{trailer}" if trailer else "") + "\n").stdout.strip()
    r = git("push", "origin", f"{sha}:refs/heads/{BRANCH}", check=False)
    if r.returncode == 0:
        return True
    if any(w in r.stderr for w in ("non-fast-forward", "fetch first", "cannot lock ref")):
        return False
    raise SystemExit(f"❌ push 실패(브랜치에 저장 안 됨): {r.stderr.strip()[-600:]}")


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) == 2 else ""
    if cmd not in ("pull", "add", "done"):
        print(__doc__)
        return 2
    os.chdir(git("rev-parse", "--show-toplevel").stdout.strip())
    local = Path(FILE)
    given = items(local.read_text(encoding="utf-8") if local.exists() else "") if cmd == "pull" else items(sys.stdin.read())
    if cmd != "pull" and not given:
        raise SystemExit("❌ '- ' 로 시작하는 항목이 없습니다")
    for _ in range(4):
        tip, rows = remote()
        if cmd == "done":
            missing = [g for g in given if g not in rows]
            new = [r for r in rows if r not in given]
            if missing:
                print("⚠️ 큐에 없는 항목:", *missing, sep="\n")
        else:
            new = rows + [g for g in dict.fromkeys(given) if g not in rows]
        n = abs(len(new) - len(rows))
        if new == rows or push(tip, new, f"고칠 점 큐: {n}건 {'처리' if cmd == 'done' else '추가'}"):
            local.parent.mkdir(exist_ok=True)
            local.write_text(render(new), encoding="utf-8")
            print(f"{BRANCH}: {n}건 {'지움' if cmd == 'done' else '추가'}, 남은 항목 {len(new)}건", *new, sep="\n")
            return 0
    raise SystemExit("❌ 다른 곳에서 계속 큐를 바꾸고 있어 저장하지 못했습니다")


if __name__ == "__main__":
    sys.exit(main())
