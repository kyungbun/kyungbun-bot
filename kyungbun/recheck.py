"""12/18 [H6] 회귀 확인: 최근 N일 채널 발송본 전체를 지금 검증 규칙으로 다시 검사 → '새로 실패하게 된 발송본' 목록.
새 규칙이 정상 문장을 막는지 배포 직후 보이게 (배포 뒤 점검 DM). 읽기만, AI 없음.
비교 기준: 발송 당시 기록된 검증 실패(draft.checks). 메시지 앞부분(첫 ':' 앞)으로 같은 종류인지 봄."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from .repeat import _published


def _kind(msg: str) -> str:
    return msg.split(":", 1)[0].strip()[:40]


def _load(path: str) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def run(days: int = 7, today: date | None = None, drafts_path: Path | None = None, check=None) -> str:
    from . import validate
    check = check or (lambda text, snap: validate.check(text, snap))
    today = today or date.today()
    start = (today - timedelta(days=days)).isoformat()
    rows = sorted((d for d in _published(drafts_path) if d.get("kind") != "flash" and str(d.get("created_at", ""))[:10] >= start),
                  key=lambda d: d.get("created_at", ""))
    out, newly, nosnap = [], 0, 0
    for d in rows:
        snap = _load(d.get("snapshot_path", ""))
        tag = f"{str(d['created_at'])[5:16].replace('T', ' ')} {d.get('kind')}"
        if not snap:
            nosnap += 1
            out.append(f"⚪ {tag}: 스냅샷 없음 → 검사 못 함")
            continue
        try:
            now_fails = check(d["text"], snap)
        except Exception as e:  # noqa: BLE001
            out.append(f"⚪ {tag}: 검사 오류 {type(e).__name__}: {e}")
            continue
        old = {_kind(c) for c in d.get("checks") or []}
        new = [f for f in now_fails if _kind(f) not in old]
        if new:
            newly += 1
            out.append(f"❌ {tag}: 새로 실패 {len(new)}건" + "".join(f"\n    - {f[:160]}" for f in new[:8]))
        else:
            out.append(f"✅ {tag}: 새 실패 없음" + (f" (발송 당시 실패 {len(old)}종 그대로)" if old else ""))
    head = (f"[발송본 재검사] 최근 {days}일 {len(rows)}개 중 새로 실패 {newly}개 · 스냅샷 없음 {nosnap}개 "
            f"(기준: 발송 당시 검증 실패 기록, AI 판정 없음)")
    return head + ("\n" + "\n".join(out) if out else "\n(발송본 없음)")
