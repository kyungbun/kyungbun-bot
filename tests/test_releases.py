"""📢 발표 결과 (2026-12-08 요청 3). 값 표시: [실제: 출처] / [임의]."""
from datetime import datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from kyungbun import releases, validate
from kyungbun.config import DEFAULT_TIMES, _parse_hm
from kyungbun.sources import econcal
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
# 실제 운영 수집 시각 (config.yaml: 07:45 / 10:00 / 12:30 / 16:00)
SETTINGS = SimpleNamespace(extra_holidays=(), briefings={k: SimpleNamespace(collect=_parse_hm(v[0]))
                                                          for k, v in DEFAULT_TIMES.items()})


def _item(name, kst, rows, flag="🇺🇸"):
    return {"name": name, "kst": kst, "flag": flag, "rows": rows}


def run_at(now, items, ff=(), bars=None):
    def fake_parse(rows, qd):
        return items
    orig = econcal.parse_econ
    econcal.parse_econ = fake_parse
    try:
        return releases.collect(SETTINGS, now, [], get=lambda url, d: [], ff_fetch=lambda: list(ff),
                                bars_of=bars or (lambda s: []))
    finally:
        econcal.parse_econ = orig


@pytest.mark.parametrize("release,first_briefing", [
    (datetime(2026, 12, 10, 4, 0, tzinfo=KST), datetime(2026, 12, 10, 7, 45, tzinfo=KST)),     # FOMC → 아침
    (datetime(2026, 12, 9, 8, 0, tzinfo=KST), datetime(2026, 12, 9, 10, 0, tzinfo=KST)),       # 한국 GDP → 10:00
    (datetime(2026, 12, 9, 10, 30, tzinfo=KST), datetime(2026, 12, 9, 12, 30, tzinfo=KST)),    # 중국 CPI → 12:30
    (datetime(2026, 12, 10, 22, 30, tzinfo=KST), datetime(2026, 12, 11, 7, 45, tzinfo=KST)),   # 미국 CPI → 다음 날 아침
])
def test_first_briefing_after_release(release, first_briefing):
    # 발표 시각 [실제: 나스닥 일정 12/8 조회 - FOMC 12/10 04:00, 한국 GDP 12/9 08:00, 미국 CPI 12/10 22:30], 중국 CPI 10:30 [실제: 사용자 예시]
    items = [_item("한국 GDP", release, [{"event": "GDP", "actual": "1.1%", "consensus": "1.0%", "previous": "0.6%"}])]  # actual [임의]
    slots = [datetime.combine(first_briefing.date(), t, tzinfo=KST) for t in (time(7, 45), time(10), time(12, 30), time(16))]
    hits = [s for s in slots if run_at(s, items)]
    assert first_briefing in hits
    assert all(s >= first_briefing for s in hits)
    nxt = [s for s in slots if s > first_briefing]
    if nxt:
        assert run_at(nxt[0], items) == []           # 그다음 브리핑에는 다시 안 나옴


def test_lines_labels_from_ff_and_surprise():
    # 예상·이전 [실제: 나스닥 12/10 미국 CPI '예상 -0.1%·3.7%, 이전 0.4%·3.7%'], 발표치 3.9%·0.2% [임의], FF 제목 [실제 형식]
    it = _item("미국 소비자물가지수(CPI)", datetime(2026, 12, 10, 22, 30, tzinfo=KST),
               [{"actual": "0.2%", "consensus": "-0.1%", "previous": "0.4%"},
                {"actual": "3.9%", "consensus": "3.7%", "previous": "3.7%"}])
    ff = [{"country": "USD", "title": "CPI m/m", "forecast": "-0.1%"}, {"country": "USD", "title": "CPI y/y", "forecast": "3.7%"}]
    lines, pending = releases.lines_for(it, ff)
    assert lines == ["미국 CPI(전월비) 0.2% · 예상 -0.1% · 이전 0.4% → 예상 상회",
                     "미국 CPI(전년비) 3.9% · 예상 3.7% · 이전 3.7% → 예상 상회"] and not pending


def test_unlabeled_duplicate_rows_and_pending():
    # [실제: 나스닥 12/9 한국 GDP 예상 1.0%·3.4%, 이전 0.6%·3.7%, 발표치 아직 없음]
    it = _item("한국 GDP", datetime(2026, 12, 9, 8, 0, tzinfo=KST),
               [{"actual": "", "consensus": "1.0%", "previous": "0.6%"}, {"actual": "", "consensus": "3.4%", "previous": "3.7%"}],
               flag="🇰🇷")
    lines, pending = releases.lines_for(it, [])
    assert pending and lines[0] == "한국 GDP 발표치 수집 전 (예상 1.0%, 이전 0.6%)"
    assert lines[-1].startswith("(출처 일정에 한국 GDP의 전기비·전년비 구분이 없어")


def test_fomc_line():
    # 예상 4.25%·이전 4.00% [실제: 나스닥 12/9 FOMC], 발표 4.25% [임의]
    it = _item(releases.FOMC, datetime(2026, 12, 10, 4, 0, tzinfo=KST),
               [{"actual": "4.25%", "consensus": "4.25%", "previous": "4.00%"}])
    assert releases.lines_for(it, [])[0] == ["FOMC 기준금리 4.25% · 예상 4.25% · 이전 4.00% → 인상, 예상 부합"]
    it["rows"][0]["actual"] = ""
    assert releases.lines_for(it, [])[0] == ["FOMC 기준금리 발표치 수집 전 (예상 4.25%, 이전 4.00%)"]


def test_reaction_facts_and_missing_before():
    rel = datetime(2026, 12, 10, 22, 30, tzinfo=KST)
    now = datetime(2026, 12, 11, 7, 45, tzinfo=KST)
    t0, t1 = rel.timestamp() - 300, now.timestamp() - 300
    bars = {"^TNX": [(t0, 4.10), (t1, 4.132)], "NQ=F": [(t0, 26500.0), (t1, 26579.5)],
            "KRW=X": [(t1, 1320.0)]}                      # [임의] 원/달러는 발표 직전 값 없음 → 생략
    r = releases.reaction(rel, now, lambda s: bars[s])
    assert r == "시장 반응(발표 직전 → 07:45): 미국 10년물 +3.2bp · 나스닥100 선물 +0.30%"
    assert releases.reaction(rel, rel, lambda s: bars[s]) == ""          # 발표 직후(5분 전)면 없음


def test_check_blocks_advice_and_made_up_numbers():
    snap = {"releases": [{"lines": ["미국 CPI(전년비) 3.9% · 예상 3.7% · 이전 3.7% → 예상 상회"], "time": "12/10 22:30",
                          "reaction": "시장 반응(발표 직전 → 07:45): 미국 10년물 +3.2bp · 나스닥100 선물 +0.30%"}]}  # [임의]
    base = ("📢 발표 결과\n• 미국 CPI(전년비) 3.9% · 예상 3.7% · 이전 3.7% → 예상 상회 (12/10 22:30 발표)\n"
            "• 시장 반응(발표 직전 → 07:45): 미국 10년물 +3.2bp · 나스닥100 선물 +0.30%\n")
    ok = base + "• 예상보다 높은 물가는 일반적으로 금리 인상 부담으로 해석됩니다. 예상 상회에도 나스닥100 선물은 +0.30%입니다."
    assert releases.check(ok, snap) == []
    assert releases.check(base + "• 코스피가 내릴 것으로 보입니다", snap)
    assert releases.check(base + "• 지금이 매수 기회입니다", snap)
    assert any("DATA 에 없는 숫자" in f for f in releases.check(base + "• 근원 CPI는 4.1%였습니다", snap))
    assert validate.check_numbers(base, {"kind": "morning", "global_markets": [
        {"symbol": "NQ=F", "name": "나스닥100 선물", "price": 26533.0, "change_pct": 0.16}]}) == []   # 다른 블록 값과 대조 안 함


def test_template_section():
    snap = {"kind": "early", "as_of": "2026-12-09 10:00 KST", "weekday": "수", "basis": {"live": "12/9 10:00 기준"},
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5328.41, "change_pct": 2.0}],   # [실제: 12/8 마감 원문]
            "releases": [{"lines": ["한국 GDP 발표치 수집 전 (예상 1.0%, 이전 0.6%)"], "time": "12/9 08:00", "reaction": ""}]}
    text = TemplateWriter().write(snap, "up")
    assert "📢 발표 결과\n• 한국 GDP 발표치 수집 전 (예상 1.0%, 이전 0.6%) (12/9 08:00 발표)" in text
    assert releases.check(text, snap) == [] and validate.check_cleanliness(text) == []
