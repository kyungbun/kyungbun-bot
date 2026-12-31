"""12/18 [H1] 발표 결과 누락 (모의 테스트). 값 출처는 줄마다 [실제: 출처] / [임의].
fixtures/ff_1215_1217.json: ForexFactory 이번 주 일정 중 12/15·12/17 미국·유럽 행 [실제: 작업 환경이 12/16~12/17 받은 data/ff_cache.json 그대로]."""
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import releases
from kyungbun.sources import econcal
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
FF = json.loads((Path(__file__).parent / "fixtures" / "ff_1215_1217.json").read_text(encoding="utf-8"))
S = SimpleNamespace(raw={}, briefings={}, extra_holidays=set())


def _run(now, start, econ=None, earn=None):
    def get(url, d):
        if url == econcal.ECON_URL:
            if econ is None:
                raise ValueError("나스닥 빈 응답 6회 연속")
            return econ.get(d, [])
        if earn is None:
            raise ValueError("나스닥 빈 응답 6회 연속")
        return earn.get(d, [])
    return releases.collect(S, now, [], get=get, ff_fetch=lambda: FF, start=start, reactions_on=False, texts_of=lambda q: [],
                            surprise_of=lambda sym: [])


def test_targets_include_claims_and_ecb():
    for n in ("미국 신규 실업수당 청구건수", "유럽중앙은행(ECB) 금리 결정", "미국 생산자물가지수(PPI)"):
        assert n in releases.TARGETS


def test_1218_morning_claims_and_ecb_results():
    # 12/17 나스닥 행: 실업수당 발표 181K [실제: 사용자 전달, 노동부·캘린더 화면], 예상 195K [실제: ForexFactory], 이전 195K [실제: 캘린더 '이전 195']
    # ECB 행 값은 [임의] (작업 환경에서 나스닥 응답 없음, 확인 못 함)
    qd = econcal.econ_query_day(date(2026, 12, 17))
    econ = {qd: [
        {"gmt": "08:30", "country": "United States", "eventName": "Initial Jobless Claims", "actual": "181K", "consensus": "195K", "previous": "195K"},
        {"gmt": "08:15", "country": "Euro Zone", "eventName": "Deposit Facility Rate", "actual": "2.75%", "consensus": "2.75%", "previous": "2.50%"},
        {"gmt": "08:15", "country": "Euro Zone", "eventName": "ECB Interest Rate Decision", "actual": "2.90%", "consensus": "2.90%", "previous": "2.65%"}]}
    rels, _ = _run(datetime(2026, 12, 18, 7, 40, tzinfo=KST), datetime(2026, 12, 17, 16, 0, tzinfo=KST), econ, earn={})
    lines = [l for r in rels for l in r["lines"]]
    assert any(l.startswith("미국 신규 실업수당 청구건수(12월 12일 주간) 181K") for l in lines), lines
    assert any(l.startswith("ECB 금리 결정: 예금금리 2.75%") and "기준금리(재융자) 2.90%" in l for l in lines), lines


def test_nasdaq_down_gives_unconfirmed_lines_from_ff_schedule():
    # 12/15 22:30 PPI [실제 일정: ForexFactory], 12/17 22:15 ECB·22:30 실업수당 [실제 일정: ForexFactory]
    rels, warns = _run(datetime(2026, 12, 16, 7, 40, tzinfo=KST), datetime(2026, 12, 15, 16, 0, tzinfo=KST))
    titles = [r["title"] for r in rels if r.get("unconfirmed")]
    assert "미국 11월 PPI" in titles and "미국 11월 근원 PPI" in titles
    rels, warns = _run(datetime(2026, 12, 18, 7, 40, tzinfo=KST), datetime(2026, 12, 17, 16, 0, tzinfo=KST))
    lines = [l for r in rels for l in r["lines"]]
    # 12/23 [2]: 본문엔 출처 내부 사정 대신 중립 이유, 자세한 이유는 경고(DM)
    assert "ECB 금리 결정: 결과 확인 못 함 (발표치 출처 2곳 확인 안 됨)" in lines
    assert any("나스닥 일정 응답 없음, 일정은 ForexFactory 기준" in w for w in warns)
    assert any(l.startswith("미국 신규 실업수당 청구건수(12월 12일 주간): 결과 확인 못 함") for l in lines)
    assert any("대형주 실적: 결과 확인 못 함 (실적 일정 확인 안 됨)" in l for l in lines)
    assert warns


def test_earnings_unknown_time_and_missing_eps_not_silent():
    # 마이크론·나이키 12/17 장 마감 뒤 [실제: 사용자 전달], 'time-not-supplied'·EPS 없음은 [임의] (나스닥 응답 확인 못 함)
    d = date(2026, 12, 17)
    earn = {d: [{"symbol": "MU", "name": "Micron Technology", "time": "time-not-supplied", "epsForecast": "$4.00", "eps": "",
                 "marketCap": "$150,000,000,000"},
                {"symbol": "NKE", "name": "Nike", "time": "time-after-hours", "epsForecast": "$0.40", "eps": "",
                 "marketCap": "$90,000,000,000"}]}
    rels, warns = _run(datetime(2026, 12, 18, 7, 40, tzinfo=KST), datetime(2026, 12, 17, 16, 0, tzinfo=KST), econ={}, earn=earn)
    got = {r["title"]: r["lines"][0] for r in rels}
    assert got["마이크론 실적"] == "마이크론 실적: 결과 확인 못 함 (EPS 실제치 없음, 발표 시각 미정)"
    assert got["나이키 실적"] == "나이키 실적: 결과 확인 못 함 (EPS 실제치 없음)"


def test_gate_fails_when_release_silently_missing():
    """2027-01-01 [D]1: 결과 줄이 빠지면 실패. '확인 못 함'은 본문에 쓰면 실패 (검수 경고로만)."""
    rel = {"name": "유럽중앙은행(ECB) 금리 결정", "title": "ECB 금리 결정", "time": "12/17 22:15", "lines": ["ECB 금리 결정: 예금금리 2.75%"]}       # 값 [임의]
    assert any(f.startswith("발표 결과 누락: 'ECB 금리 결정'") for f in releases.check("📢 발표 결과\n• 다른 줄", {"releases": [rel]}))
    assert releases.check("📢 발표 결과\n" + "\n".join(releases.section_lines([rel])), {"releases": [rel]}) == []
    lost = releases.unconfirmed(rel["name"], rel["title"], rel["time"], releases.REASON_SOURCES)
    assert any("채널 본문에 쓰지 않음" in f for f in releases.check("📢 발표 결과\n" + "\n".join(releases.section_lines([lost])), {"releases": [lost]}))
    assert releases.check("본문", {"releases": [lost]}) == []
