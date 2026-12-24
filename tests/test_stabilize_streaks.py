"""안정화 C: 연속 일수·누적은 streaks.records 하나로 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
import ast
from datetime import date
from pathlib import Path

import pytest

from kyungbun import closingctx as cc, streaks
from kyungbun.basis import previous_trading_day

TUE = date(2026, 12, 22)


def _load(n, sign=-1, amount=1000.0, gap=None):
    """TUE 앞 n거래일 같은 방향, 그 앞은 반대. 금액 [임의]."""
    table, d = {}, TUE
    for i in range(n + 1):
        d = previous_trading_day(d)
        v = sign * amount if i < n else -sign * amount
        if i != gap:
            table[d] = {"KOSPI": {"외국인(억원)": v, "기관(억원)": -v / 2, "개인(억원)": -v / 4}}
    return table.get


@pytest.mark.parametrize("n", [1, 2, 3, 9, 10, 11, 12, 19, 20, 21, 30])      # 11 = [실제: 12/22 장중 11일·마감 12일로 갈린 길이]
def test_live_and_close_count_the_same_for_every_actor(n):
    now = {"KOSPI": {"외국인(억원)": -500.0, "기관(억원)": 250.0, "개인(억원)": 125.0}}
    live = {r["actor"]: r["days"] for r in cc.flow_runs(TUE, now, load=_load(n))}
    close = {r["actor"]: r["days"] for r in cc.flow_streaks(TUE, now, load=_load(n))}
    close.update({"기타법인": r["days"] for r in cc.other_streak(TUE, now, load=_load(n)).values() if r["days"] >= 3})
    assert live == close and (n < 2 or set(live.values()) == {n + 1})
    back = {"KOSPI": {"외국인(억원)": 500.0, "기관(억원)": -250.0, "개인(억원)": -125.0}}
    for is_live in (True, False):
        turns = {t["actor"]: t["days"] for t in cc.flow_turns(TUE, back, load=_load(n), live=is_live)}
        assert (set(turns.values()) == {n} and len(turns) == 4) if n >= 2 else turns == {}


def test_total_is_previous_total_plus_today():
    prev = streaks.closing_record(previous_trading_day(TUE), _load(12)(previous_trading_day(TUE)),
                                  lambda d: _load(12)(d))["KOSPI"]["외국인"]
    now = {"KOSPI": {"외국인(억원)": -500.0, "기관(억원)": 250.0, "개인(억원)": 125.0}}
    rec = streaks.closing_record(TUE, now, _load(12))["KOSPI"]["외국인"]
    assert (rec["days"], rec["total"]) == streaks.expected(prev, -500.0)
    assert streaks.expected(prev, 700.0) == (1, 700.0)


def test_missing_day_is_not_a_flip():
    now = {"KOSPI": {"외국인(억원)": -500.0}}
    rec = streaks.records(TUE, now, _load(12, gap=4), include_today=True, actors=streaks.ACTORS[:1])[0]
    assert rec["days"] == 5 and rec["ended"] == "missing"          # 일수는 최소값 → invariants 가 경고


def test_only_streaks_module_counts():
    """연속을 세는 반복문·'일 연속' 괄호를 다른 모듈이 새로 만들지 않음."""
    root = Path(streaks.__file__).parent
    for name in ("collect", "closingctx", "us_collect", "weekreview", "daystate"):
        tree = ast.parse((root / f"{name}.py").read_text(encoding="utf-8"))
        text = "".join(n.value for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for n in n.values
                       if isinstance(n, ast.Constant))
        assert "일 연속" not in text.replace("거래일 연속", "").replace("거래일 이상 연속", ""), name
