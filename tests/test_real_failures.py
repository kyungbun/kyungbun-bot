"""tests/fixtures/real_failures.yaml 전부를 지금 코드로 (모의 테스트: 문장은 [실제], 넘기는 값은 자료 파일의 note 표시)."""
from pathlib import Path

import pytest
import yaml

from kyungbun import facts, phrases, remarks

ROWS = yaml.safe_load((Path(__file__).parent / "fixtures" / "real_failures.yaml").read_text(encoding="utf-8"))
MARK = "🐱 경분이 한마디: "


def remark(x):
    """한마디 하나: 발송 전 검사(말투·인과·메타·성격)에 걸리는가."""
    return "fail" if remarks.tone_problems(x["text"], []) or phrases.check(MARK + x["text"]) else "pass"


def repeat(x):
    """같은 틀이 이어지면 그 유형의 후보를 빼는가."""
    f = facts.Fact(x["type"], (), (), "", "", (), x["text"])
    return "drop" if any(facts.repeats(f, r) for r in x["recent"]) and remarks.frame_repeat(x["text"], x["recent"]) else "pass"


RUN = {"remark": remark, "repeat": repeat}


@pytest.mark.parametrize("x", ROWS, ids=[r["id"] for r in ROWS])
def test_real_failure(x):
    got = RUN[x["check"]](x)
    assert got == (x["expect"] if x["expect"] != "fix" else x["to"]), x["text"]


def test_rows_are_complete():
    assert len({r["id"] for r in ROWS}) == len(ROWS)
    for r in ROWS:
        assert r["expect"] in ("fail", "drop", "fix", "warn", "pass") and r["day"] and r["kind"] and r["check"] in RUN
