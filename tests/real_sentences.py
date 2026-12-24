"""저장소에 남은 실제 발송본·초안 문장 묶음 (오탐 검사용, 사용자 지시 2026-12-24).

모으는 곳: tests/test_*.py 의 [실제 …] 표시가 붙은 문자열·주석·설명 속 따옴표, docs/verification_log.md 의 따옴표 인용.
판정(맞음/틀림/모름/문장 아님)과 근거는 tests/fixtures/real_sentences.json 에 있고, collect() 가 새로 찾은 문장이 그 파일에 없으면 테스트가 실패한다.
"""
from __future__ import annotations

import ast
import io
import json
import re
import tokenize
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
FILE = HERE / "fixtures" / "real_sentences.json"
SKIP = {"test_real_sentences.py"}
QUOTED = re.compile(r"'([^'\n]{6,}?)'(?!\w)|\"([^\"\n]{6,}?)\"|“([^”\n]{6,}?)”|`([^`\n]{6,}?)`")
KOREAN = re.compile(r"[가-힣]")
HM = {"morning": "07:45", "early": "10:00", "midday": "12:30", "closing": "16:00", "weekly": "21:00", "us_close": "06:30", "us_pre": "22:45", "us_weekly": "10:00"}


def _quotes(t: str) -> list[str]:
    return [q for m in QUOTED.finditer(t) if KOREAN.search(q := next(g for g in m.groups() if g))]


def collect(root: Path = HERE.parent) -> list[tuple[str, str, str]]:
    """[(파일, 문장, 문맥)] 같은 문장은 한 번만."""
    out = []
    for p in sorted((root / "tests").glob("test_*.py")):
        if p.name in SKIP:
            continue
        src = p.read_text(encoding="utf-8")
        lines = src.splitlines()
        com = {t.start[0]: t.string for t in tokenize.generate_tokens(io.StringIO(src).readline) if t.type == tokenize.COMMENT}
        for n in ast.walk(ast.parse(src)):
            if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and KOREAN.search(n.value)):
                continue
            tag = next((com[i] for i in range(n.lineno, n.end_lineno + 1) if "[실제" in com.get(i, "")), "")
            above = com.get(n.lineno - 1, "")
            if not tag and "[실제" in above and lines[n.lineno - 2].lstrip().startswith("#"):
                tag = above
            if "[실제" in n.value:
                out += [(p.name, q, n.value.strip()[:160]) for q in _quotes(n.value)]
            elif tag:
                out += [(p.name, ln.strip(), tag[:200]) for ln in n.value.split("\n") if KOREAN.search(ln) and len(ln.strip()) >= 6]
        out += [(p.name, q, c[:200]) for c in com.values() if "[실제" in c for q in _quotes(c)]
    head = ""
    for ln in (root / "docs" / "verification_log.md").read_text(encoding="utf-8").splitlines():
        head = ln if ln.startswith("#") else head
        out += [("verification_log.md", q, f"{head[:40]} | {ln.strip()[:260]}") for q in _quotes(ln)]
    seen: dict[str, tuple[str, str, str]] = {}
    for o in out:
        seen.setdefault(o[1], o)
    return list(seen.values())


CLOSES = {("EWY", "2026-12-23"): 127.34, ("EWY", "2026-12-22"): 124.61, ("^SOX", "2026-12-23"): 9831.26, ("^SOX", "2026-12-22"): 9662.63}     # [실제: 텔레그램 초안, 12/24]


def snap_for(row: dict, kind: str) -> dict:
    from kyungbun.basis import KST
    at = datetime.fromisoformat(f"{row.get('day') or '2026-12-24'} {row.get('hm') or HM[kind]}").replace(tzinfo=KST)
    quote = datetime.fromisoformat(row["quote"]).replace(tzinfo=KST) if row.get("quote") else at - timedelta(minutes=5)      # 따로 적힌 것이 없으면 5분 전 [임의]
    fut = {"symbol": "NQ=F", "name": "나스닥100 선물", "price": 1.0, "price_ts": quote.timestamp()}                       # 가격 [임의]: 시각 대조에만 씀
    return {"kind": kind, "as_of": at.strftime("%Y-%m-%d %H:%M KST"), "us_futures": [fut]}


def fails(row: dict, kinds=None) -> list[tuple[str, str]]:
    """이번에 넣거나 바꾼 검사 전부(A~K 불변 조건·문구·거래일 범위·선물 시각)를 그 문장에 돌려 나온 [(종류, ❌ 사유)].
    빠진 내용(L)과 숫자=데이터 대조는 글 전체와 그날 데이터가 있어야 해서 뺌."""
    from kyungbun import invariants, validate
    out = []
    for kind in kinds or ([row["kind"]] if row.get("kind") else HM):
        snap = snap_for(row, kind)
        text = f"🔔 제목\n인사입니다.\n\n{row.get('head') or '📰 재료'}\n{row['text']}"
        got = [f"[{f.cls}] {f.why}" for f in invariants.check(text, snap, closes=lambda s, d: CLOSES.get((s, d.isoformat()))) if f.level == "fail" and f.cls != "L"]
        for name in ("check_day_scope", "check_futures_times"):
            if hasattr(validate, name):
                got += getattr(validate, name)(*((text,) if name == "check_day_scope" else (text, snap)))
        out += [(kind, g) for g in got]
    return out


def load() -> list[dict]:
    return json.loads(FILE.read_text(encoding="utf-8"))
