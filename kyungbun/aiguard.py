"""Claude 호출 막기·세기 (12/16 [F]: --no-ai 미리보기에서 전문가 관련성 판정이 api.anthropic.com 을 호출했음
[실제: 12/15 17:07 배포 뒤 점검 DM stderr 'POST api.anthropic.com']).

- KYUNGBUN_NO_AI=1 (preview/regen --no-ai, 배포 뒤 점검·/run 하위 프로세스): 작성·판정 포함 모든 Claude 요청 금지.
  요청 직전(ClaudeWriter._create)에서 막으므로 새 호출 경로가 생겨도 새지 않음. 건너뛴 판정은 skipped 에 남겨 출력.
- calls: 이 프로세스에서 실제로 보낸 Claude 요청 수.
"""
from __future__ import annotations

import os

calls = 0
skipped: list[str] = []


class AIBlocked(RuntimeError):
    pass


def no_ai() -> bool:
    return os.environ.get("KYUNGBUN_NO_AI") == "1"


def skip(purpose: str) -> None:
    if purpose not in skipped:
        skipped.append(purpose)


def before_call(purpose: str = "") -> None:
    """요청 직전 확인. 막힌 상태면 AIBlocked, 아니면 횟수 +1."""
    global calls
    if no_ai():
        skip(purpose or "Claude 요청")
        raise AIBlocked(f"AI 호출 금지 상태(KYUNGBUN_NO_AI=1): {purpose or 'Claude 요청'}")
    calls += 1


def summary() -> str:
    head = f"[Claude 호출] {calls}회" + (" (AI 금지 모드)" if no_ai() else "")
    return head + ("".join(f"\n  - 건너뜀: {s}" for s in skipped) if skipped else "")
