"""예정 발표 장부·이전 값 수정·나스닥 건너뛰기 (2027-01-01 정비 [D]). 모의 테스트.
일정에 있던 항목과 발표 시각은 [실제: 12/15·12/17·12/18·12/31, 사용자 전달·ForexFactory fixtures/ff_1215_1217.json]. 값은 줄마다 표시."""
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import requests

from kyungbun import flash, invariants, releases, validate, weekreview
from kyungbun.sources import econcal
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")


def snap(kind, at, **kw):
    return {"kind": kind, "as_of": f"{at} KST", **kw}


def got(name, title, line, **kw):
    return {"name": name, "title": title, "lines": [line], "time": "", "reaction": "", "session": "", **kw}


CASES = {      # 앞 브리핑, 이번 브리핑, 수집이 가져온 결과(나머지는 조용히 빠짐), 장부에 있어야 할 이름
    "12/15 아침 오라클": (snap("closing", "2026-12-14 16:00", tomorrow_events=["12/15(화) 🇺🇸 오라클(ORCL) 실적 발표 (새벽, 미국 장 마감 후, 예상 EPS $1.56)"]),   # 1.56 [실제]
                       snap("morning", "2026-12-15 07:45"), [got("오라클 실적", "오라클 실적", "오라클(ORCL) 실적: EPS 2.04달러")],                            # 2.04 [임의]
                       {"오라클 실적"}),
    "12/16 아침 PPI": (snap("closing", "2026-12-15 16:00", tonight_us=["12/15(화) 22:30 미국 생산자물가지수(PPI)", "22:30 미국 근원 생산자물가지수(PPI)"]),
                     snap("morning", "2026-12-16 07:45"), [], {"미국 생산자물가지수(PPI)", "미국 근원 생산자물가지수(PPI)"}),
    "12/18 아침 네 건": (snap("closing", "2026-12-17 16:00", today_events=["22:15 🇪🇺 유럽중앙은행(ECB) 금리 결정", "22:30 🇺🇸 미국 신규 실업수당 청구건수"],
                          tomorrow_events=["🇺🇸 마이크론(MU) 실적 발표 (새벽, 미국 장 마감 후, 예상 EPS $38.01)", "🇺🇸 나이키(NKE) 실적 발표 (미국 시간 미정)"]),     # 38.01 [실제: 나스닥]
                     snap("morning", "2026-12-18 07:45"),
                     [got("미국 신규 실업수당 청구건수", "미국 신규 실업수당 청구건수(12월 12일 주간)", "미국 신규 실업수당 청구건수(12월 12일 주간) 181K")],        # 181K [실제]
                     {"유럽중앙은행(ECB) 금리 결정", "미국 신규 실업수당 청구건수", "마이크론 실적"}),
    "12/31 프리뷰 실업수당": (snap("us_close", "2026-12-31 07:18", tonight_events=["22:30 🇺🇸 미국 신규 실업수당 청구건수 (예상 188K, 이전 181K)"]),
                        snap("us_pre", "2026-12-31 22:45", us_session={"et_date": "2026-12-31"}),
                        [releases.unconfirmed("미국 신규 실업수당 청구건수", "미국 신규 실업수당 청구건수(12월 26일 주간)", "12/31 22:30", releases.REASON_SOURCES)],
                        {"미국 신규 실업수당 청구건수"}),
}


@pytest.mark.parametrize("case", CASES.values(), ids=list(CASES))
def test_every_scheduled_release_is_settled(case):
    """예정이던 것은 모두 결과 줄 또는 '확인 못 함'(경고). 본문엔 '확인 못 함'이 없음."""
    prior, now, rels, want = case
    s = {**now, "releases": [dict(r) for r in rels]}
    releases.settle(s, [prior])
    book = {x["name"]: x for x in s["release_ledger"]}
    assert want <= set(book)
    for x in book.values():
        assert x["status"] == "결과" or (x["reason"] and any(releases.title(releases.NAMES.get(x["name"], x["name"]), datetime.fromisoformat(x["at"])) in w or x["name"] in w
                                                          for w in s["release_warnings"])), x
    text = TemplateWriter().write(s, "flat")
    assert releases.UNCONFIRMED not in text and releases.check(text, s) == []
    assert not [f for f in invariants.check(text, s, scheduled=releases.scheduled([prior], s)) if "release_missing" in f.id]


def test_result_dropped_from_text_fails():
    prior, now, rels, _ = CASES["12/18 아침 네 건"]
    s = {**now, "releases": [dict(r) for r in rels]}
    releases.settle(s, [prior])
    text = "\n".join(ln for ln in TemplateWriter().write(s, "flat").splitlines() if "181K" not in ln)
    assert any("장부" in f for f in releases.check(text, s))
    assert any("장부" in f for f in validate.check(text, s))


def test_ledger_window():
    """직전 브리핑 전에 이미 발표된 것, 아직 안 된 것은 장부에 없음."""
    prior = [snap("morning", "2026-12-17 07:45", today_events=["10:30 🇨🇳 중국 소비자물가지수", "22:30 🇺🇸 미국 신규 실업수당 청구건수"]),
             snap("early", "2026-12-17 10:00")]
    s = snap("midday", "2026-12-17 12:30", releases=[])
    releases.settle(s, prior)
    assert [x["name"] for x in s["release_ledger"]] == ["중국 소비자물가지수"]                # 10:00·12:30·마감에도 장부


# ---------- 이전 값 (수정) ----------
@pytest.mark.parametrize("prev,was,want", [("195K", "193K", True), ("182K", "181K", True),       # [실제: 12/17·12/31 실업수당]
                                           ("181K", "181K", False), ("3.7%", "3.70%", False), ("1,671K", "", False)])
def test_revised_previous(prev, was, want):
    at = "2026-12-31T22:30:00+09:00"
    line = f"미국 신규 실업수당 청구건수(12월 26일 주간) 188K · 예상 188K · 이전 {prev} → 예상 부합"
    r = got(releases.CLAIMS, "미국 신규 실업수당 청구건수(12월 26일 주간)", line,
            results=[{"indicator": releases.CLAIMS, "label": "", "actual": "188K", "consensus": "188K", "previous": prev, "released_at": at}])
    notes = releases.mark_revised([r], lambda before, w: {(releases.CLAIMS, ""): was})
    assert (f"이전 {prev}(수정)" in r["lines"][0]) == want == bool(notes)
    assert releases.mark_revised([r], lambda before, w: {(releases.CLAIMS, ""): was}) == notes and r["lines"][0].count("(수정)") <= 1
    rows = [{"label": "", "actual": "188K", "consensus": "188K", "previous": prev, "surprise": ""}]              # 자동 속보도 같은 판정
    item = {"name": releases.CLAIMS, "kst": datetime.fromisoformat(at), "rows": []}
    flash.mark_revised(item, rows, lambda before, w: {(releases.CLAIMS, ""): was})
    assert ("(수정)" in flash.render([{"item": item, "rows": rows}])) == want


def test_last_actuals_from_snapshots(tmp_path):
    def put(day, val, rel_day):
        (tmp_path / f"{day}_0745_morning.json").write_text(json.dumps({"releases": [{"results": [
            {"indicator": releases.CLAIMS, "label": "", "actual": val, "released_at": f"{rel_day}T22:30:00+09:00"}]}]}), encoding="utf-8")
    put("2026-12-11", "193K", "2026-12-10")          # [실제]
    put("2026-12-18", "181K", "2026-12-17")          # [실제]
    want = {(releases.CLAIMS, "")}
    assert releases.last_actuals(datetime(2026, 12, 17, 22, 30, tzinfo=KST), want, tmp_path) == {(releases.CLAIMS, ""): "193K"}
    assert releases.last_actuals(datetime(2026, 12, 24, 22, 30, tzinfo=KST), want, tmp_path) == {(releases.CLAIMS, ""): "181K"}


def test_weekly_review_hides_unconfirmed():
    rels = [got("x", "미국 CPI", "미국 CPI: 2.9%"), releases.unconfirmed("실적", "미국 12/14(현지) 대형주 실적", "", "실적 일정 확인 안 됨")]                # [임의]
    lines, warns = weekreview.release_lines(None, datetime(2026, 12, 20, 22, 0, tzinfo=KST), [], [date(2026, 12, 14)], lambda *a, **k: (rels, []))
    assert lines == ["미국 CPI: 2.9%"] and any("본문에서 뺌" in w for w in warns)


# ---------- 나스닥 반복 시간 초과 ----------
def test_nasdaq_skipped_after_repeated_timeouts(monkeypatch):
    calls = []

    def slow(url, day):
        calls.append(day)
        raise requests.ReadTimeout("Read timed out.")
    monkeypatch.setattr(econcal, "_ask_once", slow)
    monkeypatch.setattr(econcal, "_timeouts", {"same": {}, "row": 0, "at": 0.0})
    d = date(2026, 12, 31)
    for _ in range(2):
        with pytest.raises(requests.ReadTimeout):
            econcal._get_once(econcal.ECON_URL, d)
    with pytest.raises(econcal.NasdaqSkipped, match="확인 못 함"):       # '없음'이 아님
        econcal._get_once(econcal.ECON_URL, d)
    assert len(calls) == 2
    for n in range(1, 5):
        with pytest.raises(requests.ReadTimeout):
            econcal._get_once(econcal.ECON_URL, d + timedelta(days=n))
    with pytest.raises(econcal.NasdaqSkipped):                          # 날짜가 달라도 여섯 번 이어지면
        econcal._get_once(econcal.EARN_URL, d + timedelta(days=9))
    monkeypatch.setattr(econcal, "_ask_once", lambda u, day: [{"ok": 1}])
    monkeypatch.setattr(econcal, "SKIP_FOR", 0)                         # 30분이 지나면 다시 물어봄
    assert econcal._get_once(econcal.ECON_URL, d) == [{"ok": 1}]
