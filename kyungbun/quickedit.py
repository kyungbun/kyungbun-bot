"""AI 없이 초안을 고치는 답장 명령 (12/11 요청, 비용 절감).

한 줄에 명령 하나, 여러 줄이면 위에서부터 차례로:
  = 바꿀 문구 → 새 문구      문자 그대로 바꾸기 ('->' 도 됨, 같은 문구가 여럿이면 모두)
  + 기준 문구 >> 추가할 문구  기준 문구가 있는 줄 끝에 덧붙이기 (그런 줄이 하나일 때만)
  - 문구                     그 문구가 있는 줄 삭제 (그런 줄이 하나일 때만)
하나라도 못 찾거나 애매하면 아무것도 바꾸지 않습니다. 메시지의 모든 줄이 이 형식일 때만 명령으로 봅니다
(그 밖의 답장은 예전처럼 초안 전체 교체, '!'는 AI 수정).
"""
from __future__ import annotations

import re

CMD = re.compile(r"^\s*([=+\-])\s+(.+?)\s*$")
ARROW = re.compile(r"\s*(?:→|->)\s*")
APPEND = re.compile(r"\s*>>\s*")


def is_command(message: str) -> bool:
    lines = [ln for ln in (message or "").splitlines() if ln.strip()]
    return bool(lines) and all(CMD.match(ln) for ln in lines)


def apply(text: str, message: str) -> tuple[str | None, list[str], list[str]]:
    """(새 본문 | None, 적용 내역, 실패 사유). 실패가 하나라도 있으면 새 본문은 None (아무것도 안 바꿈)."""
    done, errs = [], []
    cur = text
    for ln in [x for x in message.splitlines() if x.strip()]:
        op, arg = CMD.match(ln).groups()
        if op == "=":
            parts = ARROW.split(arg, maxsplit=1)
            if len(parts) != 2 or not parts[0]:
                errs.append(f"'{ln.strip()}': '바꿀 문구 → 새 문구' 형식이 아님")
                continue
            old, new = parts
            n = cur.count(old)
            if not n:
                errs.append(f"못 찾았다옹: '{old}'")
                continue
            cur = cur.replace(old, new)
            done.append(f"바꿈 {n}곳: '{old}' → '{new}'")
        elif op == "+":
            parts = APPEND.split(arg, maxsplit=1)
            if len(parts) != 2 or not parts[0] or not parts[1]:
                errs.append(f"'{ln.strip()}': '기준 문구 >> 추가할 문구' 형식이 아님")
                continue
            base, add = parts
            rows = cur.split("\n")
            hit = [i for i, r in enumerate(rows) if base in r]
            if not hit:
                errs.append(f"못 찾았다옹: '{base}'")
                continue
            if len(hit) > 1:
                errs.append(f"'{base}' 가 {len(hit)}줄에 있다옹 (한 줄만 가리키게 더 길게 써 주세요)")
                continue
            i = hit[0]
            rows[i] = rows[i].rstrip() + ("" if re.match(r"^[,.)\]·]", add) else " ") + add
            cur = "\n".join(rows)
            done.append(f"덧붙임: '{base}' 줄 끝에 '{add}'")
        else:
            rows = cur.split("\n")
            hit = [i for i, r in enumerate(rows) if arg in r]
            if not hit:
                errs.append(f"못 찾았다옹: '{arg}'")
                continue
            if len(hit) > 1:
                errs.append(f"'{arg}' 가 {len(hit)}줄에 있다옹 (한 줄만 가리키게 더 길게 써 주세요)")
                continue
            removed = rows.pop(hit[0])
            cur = "\n".join(rows)
            done.append(f"삭제: '{removed.strip()[:40]}'")
    if errs:
        return None, done, errs
    return re.sub(r"\n{3,}", "\n\n", cur), done, []
