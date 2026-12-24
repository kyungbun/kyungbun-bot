"""하루 상태 저장소: 브리핑끼리 초안 글이 아니라 계산된 값을 공유한다 (2026-12-24 안정화, error_catalog 종류 B).

data/state/YYYY-MM-DD.json 의 'values'·'fixes'·'edits' (state.update 로만 씀 → 읽기 전용 실행은 저장 안 함)
- values[종류]: 그 브리핑의 시세 줄(quote 포함)·장중 수급·기준. 채널로 나간 뒤에는 같은 종류를 다시 만들어도 덮지 않는다
  (독자가 본 값이 '아침 값'이다). 틀린 값을 고칠 때만 correct() 로 바꾼다.
- fixes: 뒤 브리핑에서 다시 계산해 고친 값 [{kind, key, name, old, new, why, at}]. 그 뒤 브리핑은 모두 고친 값을 읽는다.
- edits: 답장 명령·AI 수정으로 초안과 달라진 발송본의 차이 → 다음 브리핑 검수 요청에 알린다.
"""
from __future__ import annotations

import copy
import difflib
import json
from datetime import date
from pathlib import Path

from . import state
from .config import market_of

SHARED = ("investor_flows_intraday", "investor_flows", "basis", "us_session", "kr_previous_session", "as_of")
ROW_KEYS = ("global_markets", "kr_previous_close", "kr_indexes", "fx", "us_futures", "us_indexes", "us_macro")
VALUE_FIELDS = ("price", "prev_close", "change", "change_pct", "change_bp", "base_date", "prev_close_date", "pinned_to",
                "prev_close_source", "quote")


def _key(r: dict) -> str:
    return str(r.get("symbol") or r.get("code") or r.get("name"))


def save(day: date, snap: dict, folder: Path | None = None) -> bool:
    """브리핑을 만든 뒤 값 저장. 이미 채널로 나간 종류면 그대로 둠."""
    kind = snap.get("kind")
    values = state.load(day, folder).get("values") or {}
    if not kind or (values.get(kind) or {}).get("published"):
        return False
    item = {k: snap[k] for k in SHARED if snap.get(k)}
    item["rows"] = {k: [copy.deepcopy(r) for r in snap[k]] for k in ROW_KEYS if snap.get(k)}
    values[kind] = item
    state.update(day, folder, values=values)
    return True


def published(day: date, kind: str, original: str, sent: str, at: str, folder: Path | None = None) -> list[dict]:
    """채널 발송 뒤: 값 고정 + 초안과 발송본의 차이 기록 → 그 차이."""
    data = state.load(day, folder)
    values, edits = data.get("values") or {}, data.get("edits") or []
    if kind in values:
        values[kind]["published"] = at
    diff = text_diff(original, sent) if original else []
    if diff:
        edits = [e for e in edits if e.get("kind") != kind] + [{"kind": kind, "at": at, "diff": diff}]
    state.update(day, folder, values=values, edits=edits)
    return diff


def text_diff(a: str, b: str) -> list[dict]:
    """줄 단위 차이 [{old, new}] (빈 줄 무시. old '' = 덧붙임, new '' = 지움)."""
    x = [s.strip() for s in (a or "").splitlines() if s.strip()]
    y = [s.strip() for s in (b or "").splitlines() if s.strip()]
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            out.append({"old": x[i1 + k] if i1 + k < i2 else "", "new": y[j1 + k] if j1 + k < j2 else ""})
    return out


def correct(day: date, kind: str, row: dict, old: float, why: str, folder: Path | None = None) -> bool:
    """앞 브리핑 값이 틀렸음을 알아냄 → 저장소의 값을 바꾸고 fixes 에 남김 (같은 고침은 한 번만)."""
    data = state.load(day, folder)
    values, fixes = data.get("values") or {}, data.get("fixes") or []
    if kind not in values:                # 저장소가 생기기 전 날짜의 재현: 기록을 새로 만들지 않음
        return False
    hit = False
    for rows in ((values.get(kind) or {}).get("rows") or {}).values():
        for r in rows:
            if _key(r) == _key(row):
                r.update({k: row[k] for k in VALUE_FIELDS if k in row})
                hit = True
    entry = {"kind": kind, "key": _key(row), "name": row.get("name") or _key(row), "old": round(old, 2),
             "new": round(row["change_pct"], 2), "why": why}
    if not any(f.get("kind") == kind and f.get("key") == entry["key"] and f.get("new") == entry["new"] for f in fixes):
        fixes.append(entry)
        hit = True
    if hit:
        state.update(day, folder, values=values, fixes=fixes)
    return hit


def overlay(day: date, kind: str, snap: dict, folder: Path | None = None) -> dict:
    """그 종류 스냅샷 위에 저장소 값을 덮어 돌려줌 (고친 값이 우선, 저장소가 없으면 스냅샷 그대로)."""
    item = (state.load(day, folder).get("values") or {}).get(kind)
    if not item or (item.get("as_of") and snap.get("as_of") and item["as_of"] != snap["as_of"]):
        return snap                                    # 다른 실행분(테스트·재실행)의 값과 섞지 않음
    for key, rows in (item.get("rows") or {}).items():
        fixed = {_key(r): r for r in rows}
        for r in snap.get(key) or []:
            src = fixed.get(_key(r))
            if src:
                r.update({k: src[k] for k in VALUE_FIELDS if k in src})
    return snap


def load_snapshot(day: date, kind: str, settings=None, snap_dir: Path | None = None) -> dict | None:
    """앞 브리핑 값을 읽는 유일한 길: 그날 그 종류 스냅샷 + 저장소(고친 값). 스냅샷을 직접 읽지 말 것."""
    from . import regen
    sp = regen.find_snapshot(day, kind, None, folder=snap_dir, settings=settings)
    if not sp:
        return None
    try:
        snap = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return overlay(day, kind, snap, sp.parent.parent / "state")


def notices(day: date, kind: str, folder: Path | None = None) -> list[str]:
    """검수 요청에 보일 줄: 오늘 앞 브리핑이 초안과 다르게 나갔거나(답장 수정), 값이 뒤늦게 고쳐진 것 (같은 채널만)."""
    from .config import KIND_LABEL
    data, out = state.load(day, folder), []
    for e in data.get("edits") or []:
        if e.get("kind") == kind or market_of(e.get("kind", "")) != market_of(kind):
            continue
        out.append(f"{KIND_LABEL.get(e['kind'], e['kind'])} 발송본은 초안에서 {len(e['diff'])}줄 고쳐 나감")
        for d in e["diff"][:3]:
            out.append(f"  '{d['old'][:45] or '(없음)'}' → '{d['new'][:45] or '(삭제)'}'")
    for f in data.get("fixes") or []:
        if f.get("kind") != kind and market_of(f.get("kind", "")) == market_of(kind):
            out.append(f"{KIND_LABEL.get(f['kind'], f['kind'])} {f['name']} {f['old']:+.2f}% 는 틀린 값 → 이 브리핑부터 "
                       f"{f['new']:+.2f}% 사용 ({f['why']})")
    return out
