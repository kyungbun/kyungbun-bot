"""브리핑 종류별 최신 실제 스냅샷 1개씩 새 코드로 재현 (2027-01-01 정비 [J]2). AI·외부 요청 없음, 읽기만.
종류마다 한 묶음: 쓴 파일, 원본과 다른 값, 검증 실패·경고, 자동으로 뺀 줄. 마지막 줄에 Claude 호출 수."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

KINDS = ("morning", "early", "midday", "closing", "weekly", "us_close", "us_pre")
BACK_DAYS = 14


def latest(kind: str, today: date, folder: Path | None = None) -> date | None:
    from . import regen
    return next((d for n in range(BACK_DAYS + 1) if regen.snapshot_candidates(d := today - timedelta(days=n), kind, folder)), None)


def run(settings, today: date | None = None, folder: Path | None = None) -> str:
    import os
    os.environ["KYUNGBUN_NO_AI"] = "1"
    from . import aiguard, regen, validate
    from .config import KIND_LABEL
    from .mood import pick_mood
    from .replaycheck import no_network
    from .writer import TemplateWriter
    today, out, bad, before = today or date.today(), [], 0, aiguard.calls
    for kind in KINDS:
        name, day = KIND_LABEL.get(kind, kind), latest(kind, today, folder)
        if not day:
            out.append(f"⚪ {name}: 최근 {BACK_DAYS}일 스냅샷 없음 → 확인 못 함")
            continue
        try:
            with no_network() as tried:
                snap, src = regen.replay(settings, day, kind, folder)
                text = TemplateWriter().write(snap, pick_mood(snap, settings.mood_threshold_pct))
                fails, warns = validate.check(text, snap), validate.warnings(text, snap)
        except Exception as e:  # noqa: BLE001
            bad += 1
            out.append(f"🚨 {name} ({day:%m/%d}): 재현 오류 {type(e).__name__}: {e}")
            continue
        bad += bool(fails)
        out.append(f"{'❌' if fails else '✅'} {name} [실제: {src.name}] {len(text)}자 · 검증 실패 {len(fails)} · 경고 {len(warns)} · 자동 정리 {len(snap.get('tidy_notes') or [])} · 외부 요청 시도 {len(tried)}")
        out += [f"    ❌ {f[:150]}" for f in fails[:5]] + [f"    ⚠️ {w[:120]}" for w in warns[:3]]
    return f"[종류별 재현] 실제 스냅샷, 숫자만 초안 (--no-ai). 확인할 것 {bad}종\n" + "\n".join(out) + f"\n[Claude 호출] {aiguard.calls - before}회 (AI 금지 모드)"
