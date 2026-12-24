"""검사 등록부(kyungbun/checks.py)가 등급과 명령 여부를 정하는 유일한 곳인지 (사용자 지시 2026-12-25). 모의 테스트.
문장은 tests/fixtures/real_sentences.json (출처·판정은 그 파일), 가짜 명령·사유는 [임의]."""
import ast
import inspect
import re
from pathlib import Path

import pytest

from kyungbun import checks, invariants, phrases, validate
from kyungbun.checks import CHECKS
from tests import real_sentences as rs

ROOT = Path(__file__).resolve().parent.parent
HELPERS = {"check_us_kind", "_repeat.drop_sent_today_repeats", "invariant_messages", "phrases.fails", "_p.fails"}


def _called(fn) -> set[str]:
    """그 함수가 부르는 검사 이름: check_* 와 모듈.check·모듈.check_*, *_warnings."""
    out = set()
    for n in ast.walk(ast.parse(inspect.getsource(fn))):
        if not isinstance(n, ast.Call):
            continue
        name = ast.unparse(n.func)
        if re.search(r"(?:^|\.)(?:check(?:_\w+)?|self_check|cross_repeat|week_end_repeat)$|^\w+_warnings$", name):
            out.add(name)
    return out


def test_every_check_is_registered():
    known = {"repeat.week_end_repeat": "repeat.trading_days.wide"}
    names = set().union(*(_called(f) for f in (validate.check, validate.check_us_kind, validate.warnings)))
    assert len(names) > 60
    gone = {n for n in names if n not in HELPERS and not checks.registered(n) and known.get(n) not in CHECKS}
    assert not gone, gone
    assert not {r for r in phrases.rules() if f"phrase.{r}" not in CHECKS}
    assert not {i for i in CHECKS if i.startswith("phrase.") and i[7:] not in phrases.rules()}
    src = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "kyungbun").glob("*.py")}
    used = set(re.findall(r'"((?:data|text|coverage|ledger)\.[a-z_.]+)"', src["invariants.py"] + src["coverage.py"]))
    assert used and not {u for u in used if u not in CHECKS and not (ROOT / "kyungbun" / f"{u}.py").exists()}


def test_registry_shape():
    for i, c in CHECKS.items():
        assert c.id == i and c.group in ("data", "text") and c.level in ("fail", "warn") and c.origin in ("main", "new", "wide")
        assert not c.replaces or (c.group == "data" and CHECKS[c.replaces].group == "text")
        assert c.origin != "wide" or i.endswith(".wide")


def test_new_text_checks_only_warn():
    """새로 넣거나 넓힌 문장 검사는 모두 ⚠️ 이고 관찰 대상."""
    new = [c for c in CHECKS.values() if c.group == "text" and c.origin in ("new", "wide")]
    assert new and all(c.level == "warn" and c.since for c in new)
    assert {c.id for c in new} <= {c.id for c in checks.watched()}


def test_levels_are_decided_only_in_registry():
    src = (ROOT / "kyungbun" / "invariants.py").read_text(encoding="utf-8")
    assert not re.search(r"Finding\([^)\n]*\b(?:FAIL|WARN)\b", src) and not re.search(r"\.level\s*=[^=]", src)
    assert len(re.findall(r"\b(?:FAIL|WARN)\b", src)) == 2                                  # import 한 줄과 "❌ 먼저" 정렬
    f = invariants.Finding("text.day_scope", "x")
    with pytest.raises(AttributeError):
        f.level = "fail"


def test_text_checks_never_give_commands(monkeypatch):
    """실제 문장 전부를 8종에 넣어도 문장 검사 명령 0건. 문장 검사 함수가 명령을 붙여 와도 check() 가 지움."""
    names = [n for n in dir(invariants) if n.startswith("text_")]
    assert len(names) >= 8
    for n in names:
        real = getattr(invariants, n)

        def faked(*a, _real=real, **k):
            got = _real(*a, **k)
            for f in got:
                f.command = "- " + (f.line or "📰 재료")
            return got
        monkeypatch.setattr(invariants, n, faked)
    hit = 0
    for r in rs.load():
        for _, f in rs.findings(r, rs.HM):
            hit += CHECKS[f.id].group == "text"
            assert CHECKS[f.id].group != "text" or f.command == "", (r["text"], f.id, f.command)
    assert hit > 300


def test_catalog_lists_every_check():
    """docs/error_catalog.md 에 검사 id 가 모두 나옴."""
    text = (ROOT / "docs" / "error_catalog.md").read_text(encoding="utf-8")
    assert "`.reworded`" in text and all(i.removesuffix(checks.REWORDED) in CHECKS for i in CHECKS)
    assert not [i for i in CHECKS if not i.endswith(checks.REWORDED) and f"`{i}`" not in text]
