"""오탐 검사: 저장소에 남은 실제 발송본·초안 문장 전부에 이번에 넣거나 바꾼 검사를 돌림 (사용자 지시 2026-12-24).
모의 테스트: 서버 스냅샷이 없어 시세 시각 등은 문맥에 적힌 값, 없으면 [임의]. 문장·판정·근거: tests/fixtures/real_sentences.json."""
from collections import Counter

import pytest
from tests import real_sentences as rs

ROWS = rs.load()


def test_labels_have_basis_and_nothing_hidden():
    got = Counter(r["label"] for r in ROWS)
    assert set(got) == {"맞음", "틀림", "모름", "문장 아님"} and all(r["basis"] for r in ROWS)
    assert got["맞음"] >= 120 and got["틀림"] >= 110


def test_right_sentences_are_never_blocked():
    bad = {r["text"]: f for r in ROWS if r["label"] == "맞음" and (f := rs.fails(r))}
    assert not bad, bad


# 판정 근거가 없는 문장의 ❌ (숨기지 않고 그대로 적어 둠)
UNKNOWN_BLOCKED: set[str] = set()        # 하나 있던 '예상 1.89달러(기사 기준, 나스닥 일정 1.56달러)'는 사용자 지시(2026-12-25)로 '틀림'


def test_unknown_sentences_blocked_are_listed():
    assert {r["text"] for r in ROWS if r["label"] == "모름" and rs.fails(r)} == UNKNOWN_BLOCKED


def test_new_sentences_are_judged_before_blocking():
    """새로 적힌 [실제] 문장·인용이 ❌ 를 받으면 fixtures/real_sentences.json 에 맞음/틀림과 근거를 적어야 함."""
    have = {r["text"] for r in ROWS}
    new = [{"text": t, "day": "2026-12-24"} for _, t, _ in rs.collect() if t not in have]
    assert not {r["text"]: f[0] for r in new if (f := rs.fails(r))}


@pytest.mark.parametrize("cls,least", [("[J]", 3), ("[B]", 2), ("거래일 수에 기간이 없음", 2), ("[I]", 10)])
def test_wrong_sentences_still_blocked(cls, least):
    """❌ 또는 ⚠️ 로 뜸 (새로 넣거나 넓힌 문장 검사는 ⚠️)."""
    assert sum(any(cls in g for _, g in rs.fails(r) + rs.warns(r)) for r in ROWS if r["label"] == "틀림") >= least


def test_no_command_for_any_sentence():
    """문장 하나만으로는(저장된 값의 오류가 없으면) 어떤 문장에도 답장 명령이 나가지 않음."""
    assert not {r["text"]: c for r in ROWS if (c := [f.command for _, f in rs.findings(r, rs.HM) if f.command])}


@pytest.mark.parametrize("text", [                              # 세 번째 검토(문제 5)가 빠졌다고 짚은 인용: 닫는 따옴표 뒤 조사, 문장 바로 위 [실제] 주석
    "(EWY 12/8(화) 미국 종가 · 선물 12/9 07:40)", "(12/21 22:45 기준, 12/18(금) 종가 대비)", "미국 12/21(현지) 대형주 실적: 결과 확인 못 함", "금 3,634.60달러",
    "• 삼성전자 🔺+2.58% · SK하이닉스 🔺+1.90% (지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%)"])
def test_collector_finds_quotes_with_particles(text):
    assert text in {t for _, t, _ in rs.collect()} and text in {r["text"] for r in ROWS}
