"""자동 수정이 관리자의 수정을 대신했을지 확인 (사용자 지시 2027-01-01, 읽기만·AI 없음).

서버에 남은 초안 원본(drafts.json original)과 실제 발송본의 줄 차이 = 관리자가 고친 것.
그 원본을 저장된 스냅샷으로 autofix 에 다시 넣어, 고친 줄마다 셋 중 하나로 셈:
- 자동: 자동 수정이 그 줄을 고치거나 지움 (관리자와 같은 결과인지도 셈)
- 보류: 그 줄은 남았지만 초안이 보류돼 자동 발송되지 않음 (그 줄이 이유인지, 다른 이유인지 나눔)
- 놓침: 그 줄이 그대로 자동 발송됐을 것
그리고 자동 수정이 건드린 줄 가운데 관리자가 그대로 내보낸 줄 = 잘못 고쳤을 수 있는 것.
AI 판정(전문가·뉴스 주어)은 부르지 않으므로 그 판정으로만 걸리는 것은 '놓침'으로 나올 수 있음.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import autofix, autosend, daystate, recheck, weekstats
from .config import ALL_KINDS, KIND_LABEL

BUDGET = 150                 # 초: 배포 뒤 점검 한 항목의 제한(3분) 안에 끝나게
AUTO, HELD_IT, HELD, MISSED = "자동", "보류(이 줄 때문)", "보류(다른 이유)", "놓침"


def _finish(text: str, snap: dict) -> str:
    """기능 배포 전 원본: 지금은 쓰자마자 거치는 마무리(표기·조사·반복·일정 제목)를 먼저 적용."""
    from . import tidy, writer
    return tidy.run(writer.finalize(text, snap), snap)[0]


def _reason(h: str) -> str:
    """보류 이유의 종류 ('❌ 숫자 불일치: 코스피 …' → '❌ 숫자 불일치')."""
    return re.split(r":|'| - |\d", h, maxsplit=1)[0].strip()[:40]


def judge(d: dict, base: str, snap: dict, old: bool = False) -> tuple[list[tuple[str, dict, bool]], list[autofix.Step], autofix.Result]:
    """(관리자 수정마다 (판정, {old,new}, 관리자와 같은 결과), 그대로 나간 줄을 건드린 자동 수정, 결과)."""
    start = _finish(base, snap) if old else base
    res = autofix.run(start, snap, d.get("mood") or "flat")
    res.steps = [autofix.Step(x["old"], x["new"], "쓴 직후 마무리 코드", "finish") for x in daystate.text_diff(base, start)] + res.steps
    after, sent = {x.strip() for x in res.text.splitlines()}, {x.strip() for x in (d.get("text") or "").splitlines()}
    rows = []
    for x in daystate.text_diff(base, d.get("text") or ""):
        old, new = (x.get("old") or "").strip(), (x.get("new") or "").strip()
        if old and old not in after:
            rows.append((AUTO, x, new in after if new else not any(s.old == old and s.new for s in res.steps)))
        elif res.held:
            rows.append((HELD_IT if old and any(autofix._cites(h, old) for h in res.held) else HELD, x, False))
        else:
            rows.append((MISSED, x, False))
    return rows, [s for s in res.steps if s.old.strip() and s.old.strip() in sent], res


def run(days: int = 14, today: date | None = None, drafts_path: Path | None = None) -> str:
    today, began = today or date.today(), time.monotonic()
    since = (today - timedelta(days=days)).isoformat()
    rows = sorted((d for d in weekstats._drafts(drafts_path) if d.get("status") == "published" and not d.get("test")
                   and d.get("kind") in ALL_KINDS and str(d.get("created_at", ""))[:10] >= since), key=lambda d: d["created_at"], reverse=True)
    if not rows:
        return f"[자동 수정 확인] 최근 {days}일 발송한 브리핑 기록 없음 (확인 못 함)"
    made = autosend.load()["drafts"]
    by: dict[str, Counter] = {}
    same, passed, seen, skip, missed, wrong, held = 0, 0, 0, Counter(), [], [], Counter()
    for d in rows:
        if time.monotonic() - began > BUDGET:
            skip["시간 초과로 못 봄"] += 1
            continue
        done = (made.get(d["id"]) or {}).get("text")
        base = done or d.get("original")       # 기능 배포 뒤 초안은 자동 수정까지 끝난 글이 기준
        snap = recheck._load(d.get("snapshot_path", ""))
        if not base or not snap:
            skip["원본 글 없음" if not base else "스냅샷 없음"] += 1
            continue
        got, bad, res = judge(d, base, snap, old=not done)
        seen += 1
        passed += not res.held
        held.update({_reason(h) for h in res.held})
        tag = f"{d['created_at'][5:10].replace('-', '/')} {KIND_LABEL.get(d['kind'], d['kind'])}"
        for how, x, eq in got:
            by.setdefault(weekstats.edit_type(x.get("old") or "", x.get("new") or ""), Counter())[how] += 1
            same += eq
            if how == MISSED:
                missed.append(f"{tag}: {(x.get('old') or '(없던 줄)').strip()[:80]} → {(x.get('new') or '삭제').strip()[:80]}")
        wrong += [f"{tag}: {s.old[:80]} → {s.new[:60] or '삭제'} ({s.why[:60]})" for s in bad]
    total = sum(by.values(), Counter())
    out = [f"[자동 수정 확인] 최근 {days}일 발송 브리핑 {len(rows)}개 중 {seen}개 확인" + "".join(f" · {k} {n}개" for k, n in skip.items()),
           f"• 원본 그대로면: 자동 발송 {passed}개 · 보류 {seen - passed}개",
           f"• 내가 고친 줄 {sum(total.values())}개: " + (" · ".join(f"{k} {total[k]}" for k in (AUTO, HELD_IT, HELD, MISSED)))
           + (f" (자동 가운데 나와 같은 결과 {same})" if total[AUTO] else "")]
    out += [f"   - {t}: " + " · ".join(f"{k} {c[k]}" for k in (AUTO, HELD_IT, HELD, MISSED) if c[k])
            for t, c in sorted(by.items(), key=lambda kv: -sum(kv[1].values()))]
    if held:
        out.append("• 보류 이유 (초안 수): " + " · ".join(f"{k} {n}" for k, n in held.most_common(15)))
    for title, items in (("놓친 줄 (그대로 나갔을 것)", missed), ("내가 그대로 보낸 줄을 자동 수정이 건드림", wrong)):
        out.append(f"• {title}: {len(items)}건")
        out += [f"   - {m}" for m in items[:40]] + ([f"   - 외 {len(items) - 40}건"] if len(items) > 40 else [])
    out.append("(AI 판정 없이 확인: 전문가·뉴스 주어 판정으로만 걸리는 것은 '놓침'에 들어갈 수 있음)")
    return "\n".join(out)
