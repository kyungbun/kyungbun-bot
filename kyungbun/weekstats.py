"""주간 오류 통계 (2027-01-01 정비 [J]3): 지난주(월~일) 초안의 검증 실패·경고·수동 수정을 유형별로 세어 관리자 DM 으로.

- 검증 실패·경고: 초안마다 한 번이라도 뜬 것(Draft.seen_checks·seen_warnings). 그 기록이 없던 옛 초안은 마지막 미리보기에 남은 것만 셈.
- 수동 수정: daystate 의 edits(초안과 발송본의 줄 차이, '초안에서 N줄 고쳐 나감'과 같은 기록).
- 유형은 docs/error_catalog.md 의 A~L. 문구로 정할 수 없으면 '분류 못 함'으로 두고 지어내지 않음. 읽기만, AI 없음.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import daystate, phrases, state
from .audit import CLASSES
from .config import DATA_DIR, KIND_LABEL
from .remarks import MARK

UNKNOWN = "분류 못 함"
TAG = re.compile(r"^\W*\[([A-L])\]")
WORDS = (("K", r"시세 시각|시각 모름|출처 경고"), ("L", r"수집 실패|못 받|받은 자료|스냅샷\)를 찾지 못함"),
         ("D", r"발표 결과|결과 확인|실제치|예상 상회|발표 결과 값"), ("E", r"일정|거래일|휴장|체크포인트|D-\d|요일|날짜|'앞둔'|만기"),
         ("C", r"수급|순매수|순매도|기타법인|연속|누적"), ("F", r"반복|되풀이|중복|같은 문장|앞선 발송본"),
         ("J", r"매체|언론사|기사|전문가|큰 사건|야간선물|출처|특징주|사유|이유|사실 후보|근거"), ("G", r"권유|짐작|단정|전망|인과|말투|어미"),
         ("H", r"메타|내부|지시문|규칙 문구"), ("B", r"아침 신호|아침 이후|테마의 결말"), ("A", r"기준|등락률|숫자|종가|간밤|주간 값|불일치|다름"),
         ("I", r"제목|괄호|조사|소수|단위|화살표|글자 수|형식|길이"))
_WORDS = tuple((c, re.compile(w)) for c, w in WORDS)


def classify(msg: str) -> str:
    m = TAG.match(msg or "")
    return m[1] if m else next((c for c, rx in _WORDS if rx.search(msg or "")), UNKNOWN)


def edit_type(old: str, new: str) -> str:
    """손으로 고친 줄 하나의 유형: 문구 규칙에 걸리던 줄이면 그 종류, 아니면 고친 모양."""
    hit = phrases.check(old) if old else []
    if hit:
        return f"{hit[0].cls} {CLASSES[hit[0].cls]}"
    if MARK in old or MARK in new:
        return "한마디 고침"
    if not new:
        return "줄 삭제"
    if not old:
        return "줄 추가"
    bare = lambda s: re.sub(r"[🔺🔽+\-]?\d[\d,.]*", "#", s)          # noqa: E731
    return "숫자 고침" if bare(old) == bare(new) else "문장 고침"


def _drafts(path: Path | None) -> list[dict]:
    try:
        return list(json.loads((path or DATA_DIR / "drafts.json").read_text(encoding="utf-8")).values())
    except (OSError, ValueError):
        return []


def collect(start: date, end: date, drafts_path: Path | None = None, state_dir: Path | None = None) -> dict:
    fails, warns, edits, by_kind, old = Counter(), Counter(), Counter(), Counter(), 0
    rows = [d for d in _drafts(drafts_path) if start.isoformat() <= str(d.get("created_at", ""))[:10] <= end.isoformat()
            and not d.get("test") and d.get("kind") in KIND_LABEL]
    for d in rows:
        old += "seen_checks" not in d
        for box, a, b in ((fails, "seen_checks", "checks"), (warns, "seen_warnings", "warnings")):
            for m in d.get(a) or d.get(b) or []:
                box[classify(m)] += 1
    for n in range((end - start).days + 1):
        for e in state.load(start + timedelta(days=n), state_dir).get("edits") or []:
            for x in e.get("diff") or []:
                edits[edit_type(x.get("old") or "", x.get("new") or "")] += 1
                by_kind[e.get("kind")] += 1
    return {"start": start, "end": end, "drafts": len(rows), "old": old, "fails": fails, "warns": warns, "edits": edits, "by_kind": by_kind}


def last_week(today: date) -> tuple[date, date]:
    """일요일에는 그날로 끝나는 주(월~일), 다른 요일에는 지난 일요일로 끝난 주."""
    end = today - timedelta(days=(today.weekday() + 1) % 7)
    return end - timedelta(days=6), end


def _line(c: Counter) -> str:
    return " · ".join(f"{(k + ' ' + CLASSES[k]) if k in CLASSES else k} {n}" for k, n in c.most_common()) or "없음"


def text(got: dict) -> str:
    a, b = got["start"], got["end"]
    if not got["drafts"] and not got["edits"]:
        return f"📈 주간 오류 통계 ({a.month}/{a.day}~{b.month}/{b.day}): 저장된 초안·수정 기록 없음 (확인 못 함)"
    kinds = " · ".join(f"{KIND_LABEL.get(k, k)} {n}" for k, n in got["by_kind"].most_common())
    out = [f"📈 주간 오류 통계 ({a.month}/{a.day}~{b.month}/{b.day}, 초안 {got['drafts']}개)",
           f"❌ 검증 실패 {sum(got['fails'].values())}건: {_line(got['fails'])}",
           f"⚠️ 경고 {sum(got['warns'].values())}건: {_line(got['warns'])}",
           f"✍️ 텔레그램 수동 수정 {sum(got['edits'].values())}줄: {_line(got['edits'])}" + (f"\n   브리핑별: {kinds}" if kinds else "")]
    if got["old"]:
        out.append(f"(초안 {got['old']}개는 처음 뜬 실패 기록이 없어 마지막 미리보기에 남은 것만 셈)")
    return "\n".join(out)


def report(today: date, drafts_path: Path | None = None, state_dir: Path | None = None) -> str:
    return text(collect(*last_week(today), drafts_path, state_dir))
