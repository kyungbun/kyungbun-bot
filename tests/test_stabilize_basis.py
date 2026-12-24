"""안정화 A·B: 기준일·기준가는 basis.py 한곳에서만 (모의 테스트). 값 표시: [실제: 출처] / [임의]."""
import ast
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from kyungbun import basis, collect, us_collect

KST = basis.KST
# 야후 ^GSPC 일봉 종가 [실제: 12/24 17:50 KST 작업 환경 조회]
GSPC = {date(2026, 12, 17): 7196.60, date(2026, 12, 18): 7301.33, date(2026, 12, 21): 7349.16,
        date(2026, 12, 22): 7318.07, date(2026, 12, 23): 7378.44}
YAHOO_PREV = 7349.16          # 같은 조회의 previousClose [실제] = 12/21 종가 → 이틀 전


def bars(drop=()):
    return {d: (c, c) for d, c in GSPC.items() if d not in drop}


def test_base_is_always_calendar_previous_day():
    c, base, day, src = basis.dated_base("^GSPC", bars(), date(2026, 12, 23))
    assert (day, src) == (date(2026, 12, 22), "일봉")
    assert round(basis.pct(c, base), 2) == 0.82                       # [실제: 사용자 전달 12/24 맞는 값 +0.82%]
    assert round(basis.pct(c, YAHOO_PREV), 2) == 0.40                 # 틀렸던 값 [실제: 12/24 아침 발송본]


@pytest.mark.parametrize("gap", [d for d in GSPC if d != date(2026, 12, 17)])
def test_any_missing_bar_never_shifts_base(gap):
    """종류 전체: 어느 날 일봉이 빠져도 다른 날과 비교하지 않음 (국내 아침 경로·미국 채널 경로 모두)."""
    for day in GSPC:
        if day == date(2026, 12, 17):
            continue
        rows = [{"symbol": "^GSPC", "name": "S&P500", "basis": "미국 종가", "price": GSPC[day], "prev_close": YAHOO_PREV,
                 "change_pct": 0.40}]
        collect.pin_us_close(rows, day, [], bars_of=lambda s: bars([gap]), prev_close_of=lambda s, d: None)
        us = us_collect.close_rows([("^GSPC", "S&P500")], day, [], bars_of=lambda s: bars([gap]))
        want = basis.previous_us_trading_day(day)
        right = round(basis.pct(GSPC[day], GSPC[want]), 2)
        for r in us + [r for r in rows if r.get("pinned_to")]:
            assert round(r["change_pct"], 2) == right and r["base_date"] == want.isoformat()
        if gap == want:
            assert rows[0]["change_pct"] is None and us == []


def test_live_rows_do_not_trust_previous_close():
    # WTI 일봉 12/22 84.34·12/23 81.29, 현재가 80.87 [실제: 12/24 17:50 조회], 출처가 준 기준가 84.34 는 [임의: 하루 밀린 상황]
    r = {"symbol": "CL=F", "name": "WTI 유가", "price": 80.87, "prev_close": 84.34, "change_pct": -4.11,
         "market_time": datetime(2026, 12, 24, 3, 37, tzinfo=basis.ET).timestamp()}
    notes = basis.rebase_live([r], basis.LIVE_DAILY, lambda s: {date(2026, 12, 23): (81.29, 81.29)})
    assert r["base_date"] == "2026-12-23" and round(r["change_pct"], 2) == -0.52 and "보정" in notes[0]


@pytest.mark.parametrize("today,base,word", [
    (date(2026, 12, 21), date(2026, 12, 18), "지난 금요일(12/18)"),         # 월요일 [실제: 달력]
    (date(2026, 12, 23), date(2026, 12, 22), "12/22(화)"),                  # 평일
    (date(2026, 12, 28), date(2026, 12, 24), "지난 목요일(12/24)")])        # 성탄절·주말 뒤
def test_labels_carry_real_dates_every_weekday(today, base, word):
    assert basis.vs_us_close(base, today) == f"{word} 미국 정규장 마감 대비"
    assert basis.previous_us_trading_day(today) == base


def test_normalize_gives_every_row_value_base_date_time():
    snap = {"kind": "early", "as_of": "2026-12-21 10:00 KST",
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5200.0, "change": 50.0}],              # [임의]
            "fx": [{"symbol": "KRW=X", "price": 1338.1, "prev_close": 1340.0, "base_date": "2026-12-18", "price_ts": 1.0}]}
    basis.normalize(snap)
    assert snap["kr_indexes"][0]["quote"] == {"value": 5200.0, "base": 5150.0, "base_date": "2026-12-18", "ts": None}
    assert snap["fx"][0]["quote"]["base_date"] == "2026-12-18"


GENERATORS = ("collect", "us_collect", "closingctx", "alerts", "uspre_extra", "releases", "weekreview", "flash", "daystate",
              "streaks", "ledger", "invariants")
WORDS = re.compile(r"전일\s?(?:서울|미국|종가|대비)|간밤|어젯밤")


def _strings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_relative_day_words_only_in_basis():
    """'전일'·'간밤' 문구를 만드는 곳은 basis.py 뿐 (글자로 새로 쓰면 월요일·휴장 뒤에 또 틀림)."""
    root = Path(basis.__file__).parent
    bad = {m: [s for s in _strings(root / f"{m}.py") if WORDS.search(s)] for m in GENERATORS if (root / f"{m}.py").exists()}
    assert not {k: v for k, v in bad.items() if v}


def test_one_calendar():
    """직전 거래일 계산은 basis(달력 두 모듈)뿐: 다른 모듈이 휴장일 목록을 직접 읽어 거래일을 세지 않음."""
    root = Path(basis.__file__).parent
    for f in root.glob("*.py"):
        if f.name not in ("market_calendar.py", "us_calendar.py"):
            assert "financial_holidays" not in f.read_text(encoding="utf-8"), f.name
