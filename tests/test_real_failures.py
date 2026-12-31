"""tests/fixtures/real_failures.yaml 전부를 지금 코드로 (모의 테스트: 문장은 [실제], 넘기는 값은 자료 파일의 note 표시)."""
from pathlib import Path

import pytest
import yaml

from kyungbun import facts, phrases, releases, remarks, tidy, validate, writer

ROWS = yaml.safe_load((Path(__file__).parent / "fixtures" / "real_failures.yaml").read_text(encoding="utf-8"))
MARK = "🐱 경분이 한마디: "


def remark(x):
    """한마디 하나: 발송 전 검사(말투·인과·메타·성격)에 걸리는가."""
    return "fail" if remarks.tone_problems(x["text"], []) or phrases.check(MARK + x["text"]) else "pass"


def repeat(x):
    """같은 틀이 이어지면 그 유형의 후보를 빼는가."""
    f = facts.Fact(x["type"], (), (), "", "", (), x["text"])
    return "drop" if any(facts.repeats(f, r) for r in x["recent"]) and remarks.frame_repeat(x["text"], x["recent"]) else "pass"


def snap_of(x):
    return {"kind": x["kind"], "as_of": f"{x['day']} 08:00 KST", **(x.get("snap") or {})}


def headline(x):
    return "fail" if writer.headline_problems(x["text"], snap_of(x)) else "pass"


def _draft(x):
    return f"제목\n인사말입니다.\n\n{x['head']}\n• {x['text']}\n\n{MARK}조용한 하루였습니다."


def tidied(x):
    """작성 직후 다듬기에서 지워지는가. 지워진다면 고친 글에 남아 있어도 검증에서 ❌ 여야 함."""
    text, notes = tidy.run(_draft(x), snap_of(x))
    gone = x["text"] not in text
    assert gone == bool(notes) and (not gone or x["head"] not in text)          # 남는 줄이 없으면 제목째
    raw = validate.check_schedule_lines(_draft(x), snap_of(x)) + validate.check_checkpoint_info(_draft(x), snap_of(x))
    assert bool(raw) == gone
    return "drop" if gone else "pass"


def release(x):
    snap = {"releases": [{"name": x["text"].split("(")[0], "title": x["text"].split(" 181K")[0], "lines": [x["text"]]}]}
    return "fail" if releases.check(f"📢 발표 결과\n• {x['text']}", snap) else "pass"


def revised(x):
    r = {"title": "t", "lines": [x["text"]], "results": [{"indicator": "i", "label": "", "previous": x["text"].split()[-1], "released_at": f"{x['day']}T22:30:00+09:00"}]}
    releases.mark_revised([r], lambda before, want: {("i", ""): x["was"]})
    return r["lines"][0]


RUN = {"release": release, "revised": revised, "remark": remark, "repeat": repeat, "headline": headline, "tidy": tidied}


@pytest.mark.parametrize("x", ROWS, ids=[r["id"] for r in ROWS])
def test_real_failure(x):
    got = RUN[x["check"]](x)
    assert got == (x["expect"] if x["expect"] != "fix" else x["to"]), x["text"]


def test_rows_are_complete():
    assert len({r["id"] for r in ROWS}) == len(ROWS)
    for r in ROWS:
        assert r["expect"] in ("fail", "drop", "fix", "warn", "pass") and r["day"] and r["kind"] and r["check"] in RUN
