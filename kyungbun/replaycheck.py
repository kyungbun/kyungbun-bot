"""스냅샷 재현 검증: 스냅샷 파일 원본 값과 재현 결과 값을 나란히 보여줌 (AI·외부 요청 없음).

  python -m kyungbun replaycheck 2026-12-07            (기본: morning)
  python -m kyungbun replaycheck 2026-12-07 --kind closing

- 그날 후보 스냅샷 전부와 그중 어느 것을 골랐는지(이유 포함)
- 재현 중 외부 요청을 막고 몇 번 시도됐는지 표시 → 0건이어야 '스냅샷 값만 썼다'는 뜻
- 종목별: 스냅샷 원본 | 재현 데이터 | 재현 초안(숫자만 템플릿)에 그 숫자가 나오는지
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import regen
from .config import KIND_LABEL
from .mood import pick_mood
from .writer import TemplateWriter


@contextmanager
def no_network():
    """재현 중 requests 로 나가는 외부 요청을 막고 시도 횟수를 셈."""
    import requests

    tried: list[str] = []
    real = requests.Session.request

    def blocked(self, method, url, *a, **kw):
        tried.append(f"{method} {url}")
        raise requests.ConnectionError(f"재현 검증 중 외부 요청 차단: {url}")

    requests.Session.request = blocked
    try:
        yield tried
    finally:
        requests.Session.request = real


def _fmt(v) -> str:
    if v is None:
        return "-"
    return f"{v:,.2f}" if isinstance(v, (int, float)) else str(v)


def _pct(v) -> str:
    return "" if v is None else f" ({v:+.2f}%)"


def _rows(snap: dict) -> dict[str, dict]:
    out = {}
    for r in snap.get("global_markets") or []:
        out[r.get("symbol") or r.get("name")] = r
    for key in ("kr_indexes", "kr_previous_close", "fx",
                "us_indexes", "us_watch", "us_sectors", "us_macro", "us_futures", "us_premarket"):   # 미국 종류 (국내 스냅샷엔 없음)
        for r in snap.get(key) or []:
            out[f"{key}:{r.get('code') or r.get('symbol') or r.get('name')}"] = r
    return out


def build(settings, day: date, kind: str = "morning", folder: Path | None = None) -> dict:
    """{'summary': 후보·선택·외부 요청·항목별 비교, 'draft': 재현 초안(숫자만 템플릿), 'mismatch': 다른 항목 수}.
    모든 값은 스냅샷 파일에서 읽은 실제 값입니다(예시·임의 값 없음)."""
    lines = []
    cands = regen.snapshot_candidates(day, kind, folder)
    chosen = regen.find_snapshot(day, kind, None, folder, settings)
    target = settings.briefings[kind].collect.strftime("%H:%M")
    lines.append(f"🔎 재현 검증: {day.month}/{day.day} {KIND_LABEL.get(kind, kind)} (정규 수집 시각 {target})")
    lines.append(f"후보 스냅샷 {len(cands)}개:")
    for c in cands:
        try:
            as_of = json.loads(c.read_text(encoding="utf-8")).get("as_of", "?")
        except Exception:  # noqa: BLE001
            as_of = "읽기 실패"
        lines.append(f"{'▶' if c == chosen else '·'} {c.name} (as_of {as_of})")
    if not chosen:
        lines.append("스냅샷 없음")
        return {"summary": "\n".join(lines), "draft": "", "mismatch": 0, "found": False}
    raw = json.loads(chosen.read_text(encoding="utf-8"))
    with no_network() as tried:
        got = regen.replay(settings, day, kind, folder)
        snap = got[0]
        text = TemplateWriter().write(snap, pick_mood(snap, settings.mood_threshold_pct))
    lines.append(f"재현에 쓴 파일: {got[1].name}")
    lines.append(f"재현 중 외부 요청 시도: {len(tried)}건" + (" ⚠️ " + ", ".join(tried[:3]) if tried else " (스냅샷 값만 사용)"))
    lines.append("")
    lines.append("항목: 스냅샷 원본 → 재현 데이터 | 초안 표시")
    a, b = _rows(raw), _rows(snap)
    mismatch = 0
    dropped = snap.get("dropped_rows") or {}
    for key, ra in a.items():
        if key not in b and key in dropped:
            lines.append(f"• {ra.get('name') or key}: {_fmt(ra.get('price'))}{_pct(ra.get('change_pct'))} → "
                         f"재현에서 제외 ({dropped[key]})")
            continue
        rb = b.get(key, {})
        va, vb = ra.get("price"), rb.get("price")
        diff = va != vb or ra.get("change_pct") != rb.get("change_pct")
        mismatch += diff
        shown = "✅ 표시" if va is not None and _fmt(va) in text else "— 미표시"
        lines.append(f"• {ra.get('name') or key}: {_fmt(va)}{_pct(ra.get('change_pct'))} → "
                     f"{_fmt(vb)}{_pct(rb.get('change_pct'))} | {shown}{' ⚠️ 다름' if diff else ''}")
    lines.append("")
    lines.append("결과: " + ("✅ 원본과 재현 값이 모두 같음" if not mismatch else f"⚠️ {mismatch}개 항목이 원본과 다름"))
    return {"summary": "\n".join(lines), "draft": f"{regen_label(snap)}\n{text}", "mismatch": mismatch, "found": True}


def report(settings, day: date, kind: str = "morning", folder: Path | None = None) -> str:
    r = build(settings, day, kind, folder)
    return r["summary"] + ("\n\n재현 초안 (숫자만 템플릿, AI 미사용):\n" + r["draft"] if r["draft"] else "")


def regen_label(snap: dict) -> str:
    from .bot import replay_label
    return replay_label(snap)
