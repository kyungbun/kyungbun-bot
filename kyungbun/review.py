"""검수 대기 중인 초안 저장소 (봇이 재시작돼도 유지되도록 JSON 파일에 저장)."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .config import DATA_DIR

PENDING, PUBLISHED, CANCELLED, EXPIRED = "pending", "published", "cancelled", "expired"
SUPERSEDED = "superseded"   # 12/24 [1]: 같은 종류의 새 초안이 와서 정리됨 (승인 마감으로 자동 취소하지 않음)


@dataclass
class Draft:
    id: str
    kind: str
    text: str
    mood: str
    created_at: str
    deadline: str
    status: str = PENDING
    snapshot_path: str = ""
    admin_message_ids: list[int] = field(default_factory=list)
    channel_message_id: int | None = None
    note: str = ""
    checks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)   # 발송을 막지 않는 경고 (예: 직전 발송본과 표현 반복)
    test: bool = False      # 정해진 시간대 밖에서 /run 으로 만든 초안: 채널 발송 불가   # 발송 전 검증 실패 항목 (있으면 자동 발송 안 함)
    revising: str = ""      # 진행 중인 AI 수정 요청 (끝나면 비움). 재시작 뒤 남아 있으면 중단된 것 → 관리자에게 알림
    failed_revise: str = ""  # 실패·중단된 AI 수정 요청 ('같은 요청으로 다시 수정' 버튼용)
    version: int = 0        # 미리보기를 보낼 때마다 +1. 승인 버튼은 최신 버전에만 유효
    preview_message_id: int | None = None   # 최신 미리보기(버튼 달린 본문) 메시지
    sources: list[dict] = field(default_factory=list)   # 줄별 기사 출처 (언론사·제목·발행·수집 시각·링크) → /sources
    flow_notes: list[str] = field(default_factory=list)  # 근거 없어 지운 수급·순위 주장 (검수 메시지 표시)
    expert_notes: list[str] = field(default_factory=list)  # 대조 실패로 자동으로 뺀 전문가 줄 (12/21 [K6], 검수 메시지 표시)
    original: str = ""      # 처음 만든 초안 글 (발송본과의 차이 기록용, daystate.published)
    seen_checks: list[str] | None = None     # 한 번이라도 뜬 검증 실패·경고 (고치면 checks 에서 사라지므로 주간 통계용, weekstats)
    seen_warnings: list[str] | None = None
    off_window: bool = False  # 12/24 [2]: 정해진 시간대 밖 /run 초안 (발송 가능, 승인 때 한 번 더 확인)


class DraftStore:
    def __init__(self, path: Path | None = None):
        self.path = path or DATA_DIR / "drafts.json"
        self._lock = threading.Lock()
        self._drafts: dict[str, Draft] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            known = {f.name for f in fields(Draft)}            # 새 버전이 남긴 모르는 칸은 무시 (이전 커밋으로 되돌려도 읽히게)
            self._drafts = {k: Draft(**{a: b for a, b in v.items() if a in known}) for k, v in raw.items()}

    def _save(self):
        from .state import readonly
        if readonly():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 최근 200개만 보관
        items = sorted(self._drafts.values(), key=lambda d: d.created_at)[-200:]
        self._drafts = {d.id: d for d in items}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({d.id: asdict(d) for d in items}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def new(self, kind, text, mood, created_at, deadline, snapshot_path="", note="") -> Draft:
        with self._lock:
            d = Draft(id=uuid.uuid4().hex[:8], kind=kind, text=text, mood=mood, created_at=created_at,
                      deadline=deadline, snapshot_path=snapshot_path, note=note, original=text)
            self._drafts[d.id] = d
            self._save()
            return d

    def get(self, draft_id: str) -> Draft | None:
        return self._drafts.get(draft_id)

    def by_admin_message(self, message_id: int) -> Draft | None:
        for d in self._drafts.values():
            if message_id in d.admin_message_ids:
                return d
        return None

    def update(self, d: Draft) -> None:
        with self._lock:
            self._drafts[d.id] = d
            self._save()

    def pending(self) -> list[Draft]:
        return [d for d in self._drafts.values() if d.status == PENDING]
