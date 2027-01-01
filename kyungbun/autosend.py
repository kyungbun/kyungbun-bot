"""마감 자동 발송 상태 (사용자 승인 2027-01-01): 전체 스위치와 초안마다의 판정·중지·발송 시도 기록.

data/autosend.json = {"on": true, "drafts": {초안 id: {...}}}. drafts.json 과 따로 둔다:
자동 배포가 이전 커밋으로 되돌리면 옛 코드가 모르는 칸 때문에 초안 파일을 못 읽게 되기 때문.

초안 기록 칸
  v      이 기능이 만든 초안 표시. 없으면(기능 배포 전 초안·기록이 깨짐) 절대 자동 발송하지 않음
  pass   통과한 글의 지문과 버전 {"sha", "version"}. 글이 한 글자라도 바뀌면 맞지 않음 → 다시 검사해야 함
  held   보류 이유들        wait  다시 쓰기·AI 수정이 끝나지 않음        stop  '이번 건 자동 발송 중지'를 누름
  late   만들 때 이미 정해진 마감이 지났거나 5분 안 남음        try  발송을 시작한 시각 (있으면 다시 자동 발송하지 않음)
  told   마감 결과를 DM 으로 알림        text  자동 수정까지 끝난 글 (사람이 고친 것과 나누어 세려고, autofixcheck)
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

from .config import DATA_DIR

FILE = DATA_DIR / "autosend.json"
KEEP = 200
GRACE = timedelta(minutes=10)            # 마감보다 이만큼 넘게 늦게 깨어난 예약은 발송하지 않음


def load() -> dict:
    """못 읽으면 꺼진 것으로 (기록이 없으니 어떤 초안도 나가지 않음). 파일이 아직 없으면 켜짐."""
    try:
        got = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"on": True, "drafts": {}}
    except (OSError, ValueError):
        return {"on": False, "drafts": {}, "broken": True}
    if not isinstance(got, dict) or not isinstance(got.get("drafts", {}), dict):
        return {"on": False, "drafts": {}, "broken": True}
    return {"on": got.get("on") is True, "at": got.get("at", ""), "drafts": got.get("drafts") or {}, **({"broken": True} if got.get("broken") else {})}


def _save(data: dict) -> None:
    from .state import readonly
    if readonly():
        return
    data = {"on": data["on"], "at": data.get("at", ""), "drafts": dict(list(data["drafts"].items())[-KEEP:]),
            **({"broken": True} if data.get("broken") else {})}
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def is_on() -> bool:
    return load()["on"]


def switch(on: bool, at: str = "") -> None:
    data = load()
    data.update(on=on, at=at)
    data.pop("broken", None)                 # 관리자가 확인하고 다시 켜거나 끈 것
    _save(data)


def get(draft_id: str) -> dict:
    return load()["drafts"].get(draft_id) or {}


def put(draft_id: str, **kw) -> dict:
    data = load()
    row = {**(data["drafts"].pop(draft_id, None) or {}), **kw}
    data["drafts"][draft_id] = row
    _save(data)
    return row


def sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def blockers(d, *, scheduled: bool, channel: str, paused: bool, now: datetime, firing: bool = False) -> list[str]:
    """지금 상태로는 마감에 자동 발송하지 않을 이유들 (비면 발송). scheduled: 자동 발송 대상 종류인가. firing: 마감 예약이 지금 울린 것 (GRACE 안이면 발송)."""
    a, data = get(d.id), load()
    if not scheduled:
        return ["자동 발송 대상이 아닌 종류"]
    if d.test or d.off_window:
        return ["테스트·시간대 밖 초안"]
    if not a.get("v"):
        return ["자동 발송 기능 배포 전에 만든 초안" if not data.get("broken") else "자동 발송 기록 파일(data/autosend.json)을 못 읽음"]
    out = []
    if a.get("try"):
        out.append("이미 발송을 시도함 (채널 확인 필요)")
    if a.get("stop"):
        out.append("이번 건 자동 발송 중지")
    if not data["on"]:
        out.append("자동 발송 꺼짐 (/autosend on)" if not data.get("broken") else "자동 발송 기록 파일을 못 읽음")
    if paused:
        out.append("자동 일정 멈춤 (/resume)")
    if not channel:
        out.append("채널 미설정")
    if d.revising or a.get("wait"):
        out.append("수정 중" if d.revising else a["wait"])
    if a.get("late"):
        out.append("정해진 승인 마감이 지났거나 거의 다 되어 만든 초안")
    elif a.get("told") or datetime.fromisoformat(d.deadline) + (GRACE if firing else timedelta(0)) <= now:
        out.append("승인 마감이 지남")
    if d.checks:
        out.append(f"검증 실패 {len(d.checks)}건")
    out += [h for h in a.get("held") or []]
    ok = a.get("pass") or {}
    if not out and (ok.get("sha") != sha(d.text) or ok.get("version") != d.version):
        out.append("지금 글을 아직 다시 검사하지 않음")
    return out


def post_link(channel, message_id) -> str:
    """게시물 주소. 공개 채널(@아이디)과 비공개 채널(-100…) 모두. 만들 수 없으면 ''."""
    c = str(channel or "").strip()
    if not message_id:
        return ""
    if c.startswith("@"):
        return f"https://t.me/{c[1:]}/{message_id}"
    return f"https://t.me/c/{c[4:]}/{message_id}" if c.startswith("-100") and c[4:].isdigit() else ""
