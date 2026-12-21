"""12/20: 그날 서버에서 브리핑이 어디까지 갔는지 (읽기만, AI·외부 요청 없음).

일요일 주간 브리핑이 채널에 안 왔을 때 원인을 서버 기록으로 가르기 위함:
- 스냅샷: 수집이 돌았는가 (data/snapshots/{날짜}*_{종류}.json)
- 초안: 관리자에게 갔는가, 상태(발송본·검수 대기·취소·마감 취소), 검증 실패 항목
- 봇 로그: 그날 작업 시작·실패·재시작 줄 (키·토큰 가림)
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from .botlog import LOG_FILE, STAMP, mask
from .config import DATA_DIR

STATUS = {"published": "발송본(채널 발송됨)", "pending": "검수 대기", "cancelled": "취소", "expired": "마감 취소(승인 없이 마감)"}
LOG_KEEP = re.compile(r"ERROR|CRITICAL|WARNING|Traceback|briefing|skip|paused|휴장|publish|발송|deadline|마감|"
                      r"bot start|bot stop|Application started|stopping|restart|재시작", re.I)


def _drafts(path: Path) -> list[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return []
    return list(raw.values()) if isinstance(raw, dict) else []


def _log_lines(day: date, log: Path, kind: str | None, limit: int = 40) -> list[str]:
    files = sorted((p for p in log.parent.glob(log.name + ".*") if p.suffix[1:].isdigit()),
                   key=lambda p: -int(p.suffix[1:])) + ([log] if log.exists() else [])
    out, on = [], False
    for f in files:
        for raw in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = STAMP.match(raw)
            if m:
                on = m.group(1)[:10] == day.isoformat()
                if on and (LOG_KEEP.search(raw) or (kind and kind in raw)):
                    out.append(mask(raw))
    return out[-limit:]


def run(day: date, kind: str | None = None, data_dir: Path | None = None, log: Path | None = None) -> str:
    data_dir = data_dir or DATA_DIR
    log = log or (LOG_FILE if data_dir == DATA_DIR else data_dir / "logs" / "bot.log")
    out = [f"[그날 기록] {day.isoformat()}" + (f" · {kind}" if kind else "") + " (서버 data/ 기준, 읽기만)"]

    snaps = sorted(p.name for p in (data_dir / "snapshots").glob(f"{day.isoformat()}*.json")
                   if not kind or p.stem.endswith("_" + kind))
    out.append(f"\n스냅샷(수집) {len(snaps)}개" + ("" if snaps else " → 그 시각 수집이 돌지 않았거나 저장 전에 멈춤"))
    out += [f"  • {n}" for n in snaps]

    ds = sorted((d for d in _drafts(data_dir / "drafts.json")
                 if str(d.get("created_at", ""))[:10] == day.isoformat() and (not kind or d.get("kind") == kind)),
                key=lambda d: d.get("created_at", ""))
    out.append(f"\n초안(관리자에게 간 것) {len(ds)}개" + ("" if ds else " → 관리자 검수 메시지까지 가지 않음"))
    for d in ds:
        t = str(d.get("created_at", ""))[11:16]
        dl = str(d.get("deadline", ""))[11:16]
        st = STATUS.get(d.get("status"), d.get("status"))
        out.append(f"  • {t} {d.get('kind')} #{d.get('id')} {st}{' · 테스트' if d.get('test') else ''} (마감 {dl})")
        for c in (d.get("checks") or [])[:5]:
            out.append(f"      검증 실패: {str(c)[:150]}")
        if d.get("failed_revise"):
            out.append(f"      수정 실패: {str(d['failed_revise'])[:80]}")

    lines = _log_lines(day, log, kind)
    out.append(f"\n봇 로그 {len(lines)}줄 (작업·오류·재시작, 최근 40줄까지)" + ("" if lines else " → 그날 기록 없음"))
    out += [f"  {ln[:220]}" for ln in lines]
    return "\n".join(out)
