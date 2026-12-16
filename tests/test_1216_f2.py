"""12/16 [F] 묶음 2 (모의 테스트). 값 출처는 줄마다 [실제: 출처] / [임의]."""
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import collect, flash, postcheck, releases, validate
from kyungbun.sources import econcal, ffcal
from kyungbun.writer import TemplateWriter

FIX = Path(__file__).parent / "fixtures"
KST = ZoneInfo("Asia/Seoul")


def _load(kind):
    return json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))


# 3) PPI 가 발표 결과 대상에 없었음 → 추가
def test_ppi_is_release_target():
    assert releases.TARGETS["미국 생산자물가지수(PPI)"] == "미국 PPI"
    assert releases.TARGETS["미국 근원 생산자물가지수(PPI)"] == "미국 근원 PPI"
    # 12/15 22:30 발표 → '미국 11월 PPI' (전달 지표)
    assert releases.title("미국 PPI", datetime(2026, 12, 15, 22, 30, tzinfo=KST)) == "미국 11월 PPI"


def test_ppi_rows_reach_morning_release_lines():
    # 나스닥 원본 행 [실제: 12/16 나스닥 econ calendar date=2026-12-16 조회, ET 12/15 08:30]
    rows = [
        {"gmt": "08:30", "country": "United States", "eventName": "PPI", "actual": "5.7%", "consensus": "5.9%", "previous": "6.3%"},
        {"gmt": "08:30", "country": "United States", "eventName": "PPI", "actual": "-0.1%", "consensus": "-0.1%", "previous": "0.1%"},
    ]
    # FF 제목(y/y·m/m) 은 [임의] - 예상치로 짝을 맞추는 구조만 확인
    ff = [{"title": "PPI y/y", "country": "USD", "date": "2026-12-15T08:30:00-05:00", "forecast": "5.9%", "previous": "6.3%"},
          {"title": "PPI m/m", "country": "USD", "date": "2026-12-15T08:30:00-05:00", "forecast": "-0.1%", "previous": "0.1%"}]
    settings = SimpleNamespace(raw={}, briefings={}, extra_holidays=set())
    now = datetime(2026, 12, 16, 7, 40, tzinfo=KST)                                 # 아침 수집 시각 [실제: 설정]
    got = releases.collect(settings, now, [], get=lambda u, d: rows if d == date(2026, 12, 16) else [],
                           ff_fetch=lambda: ff, start=datetime(2026, 12, 15, 16, 0, tzinfo=KST), reactions_on=False,
                           texts_of=lambda qs: [])
    rels = got[0]
    assert [r["title"] for r in rels] == ["미국 11월 PPI"]
    assert "5.7%" in rels[0]["lines"][0] and "-0.1%" in rels[0]["lines"][0]


def test_flashlog_cli_whitelisted_and_shows_targets():
    args, why = postcheck.parse("flashlog 2026-12-15")
    assert args == ["flashlog", "2026-12-15"] and not why
    assert postcheck.parse("flashlog 12/15")[0] is None
    st = {"days": {}}
    out = flash.flashlog_report(SimpleNamespace(raw={}), date(2026, 12, 15), st)
    assert "지표 속보 기록 없음" in out and "속보 대상 1등급" in out and "PPI" not in out.split("1등급")[1].split("\n")[0]


# 4) '앞둔/앞두고' 일정은 DATA 오늘·내일 일정에 있는 것만
def _morning(today_events, tomorrow_events=()):
    return {"kind": "morning", "as_of": "2026-12-16T07:40:00+09:00",
            "today_events": list(today_events), "tomorrow_events": list(tomorrow_events)}


def test_ahead_event_not_in_schedule_fails():
    # 첫 문장 구절 '미국 물가·소비 지표를 앞둔' [실제: 12/16 07:45 아침 초안], 나머지 문장·일정 [임의]
    text = "🌅 아침 브리핑\n미국 물가·소비 지표를 앞둔 가운데 코스피는 약세 출발이 예상됩니다.\n"
    snap = _morning(["22:30 🇺🇸 미국 소매판매 (이전 0.4%)"])
    fails = validate.check_ahead_events(text, snap)
    assert len(fails) == 1 and "'물가'" in fails[0]
    snap_ok = _morning(["22:30 🇺🇸 미국 소매판매 (이전 0.4%)"], ["22:30 🇺🇸 미국 소비자물가지수(CPI)"])
    assert validate.check_ahead_events(text, snap_ok) == []


def test_ahead_in_checkpoint_and_failed_calendar_skipped():
    text = "제목\n첫 문장.\n\n📌 오늘 체크포인트\n• 고용 지표를 앞두고 관망 흐름\n"                         # [임의]
    assert validate.check_ahead_events(text, _morning(["10:00 🇨🇳 중국 GDP"]))
    assert validate.check_ahead_events(text, dict(_morning([]), calendar_failed=True)) == []


# 5) EWY 가격 필수
def test_ewy_line_without_price_fails():
    snap = {"global_markets": [{"symbol": "EWY", "section": "kr_open"}]}
    bad = "🇰🇷 국장 출발 신호 (EWY 12/15 미국 종가 · 선물 12/16 07:40)\n• 한국 ETF(EWY) 🔽-3.30%\n"   # 줄 [실제: 12/16 07:45 초안]
    assert validate.check_ewy_price(bad, snap)
    good = bad.replace("🔽-3.30%", "58.12 🔽-3.30%")                                              # 가격 [임의]
    assert validate.check_ewy_price(good, snap) == []
    nop = bad.replace("🔽-3.30%", "가격 확인 못 함 (시세 12/16 06:00) 🔽-3.30%")                  # 시각 [임의]
    assert validate.check_ewy_price(nop, snap) == []


def test_template_ewy_without_price_says_unknown():
    from kyungbun.writer import no_price
    assert no_price({"change_pct": -3.3, "as_of": "12/16 06:00"}).startswith("가격 확인 못 함 (시세 12/16 06:00)")  # [임의]


# 9) 한국 수출: 관세청 월간 발표일(1~3일)이 아닌 나스닥 행은 일정에서 뺌
def test_korea_exports_off_schedule_dropped():
    # [실제: 12/16 나스닥 date=2026-12-16 조회, ET 12/15 19:00 = KST 12/16 09:00 행]
    row = {"gmt": "19:00", "country": "South Korea", "eventName": "Exports", "actual": "100.3%",
           "consensus": "100.2%", "previous": "93.9%"}
    assert econcal.parse_econ([row], date(2026, 12, 16)) == []
    # [실제: 같은 조회 date=2026-12-01, ET 11/30 19:00 = KST 12/01 09:00 행(월간 발표)] 은 유지
    monthly = dict(row, actual="100.2%", consensus="96.8%", previous="93.9%")
    assert [i["name"] for i in econcal.parse_econ([monthly], date(2026, 12, 1))] == ["한국 수출"]


# 10) 주간 다음 주 일정: 하루만 실패(12/21 나스닥 빈 응답 6회) → 그 날짜 '일정을 불러오지 못했습니다'
def test_weekly_one_day_failed_shown_not_zero(monkeypatch):
    fail_q = econcal.econ_query_day(date(2026, 12, 21))     # 12/21 빈 응답 6회 [실제: 12/15 17:07 DM], 나머지 날 응답 [임의]
    ok_row = [{"gmt": "08:30", "country": "United States", "eventName": "CPI", "consensus": "3.0%", "previous": "3.1%"}]

    def get(url, d):
        if url == econcal.ECON_URL and d == fail_q:
            raise ValueError("나스닥 빈 응답 6회 연속 (No record found)")
        return ok_row if url == econcal.ECON_URL else []
    monkeypatch.setattr(econcal, "_get", lambda u, d, **k: get(u, d))
    monkeypatch.setattr(econcal, "fetch_many", lambda pairs, **k: {p: _try(get, p) for p in pairs})
    monkeypatch.setattr(ffcal, "fetch", lambda: [])                                         # 보조 캘린더도 없음 [임의]
    items, errs = econcal.collect(date(2026, 12, 21), date(2026, 12, 27), lambda d: d.weekday() < 5, fomc_days=None)
    assert econcal.CALENDAR_FAILED not in errs
    assert any(e == f"{econcal.DAY_FAILED}: 2026-12-21" for e in errs)

    settings = SimpleNamespace(raw={"calendar": {}}, extra_holidays=set(), tz=KST)
    monkeypatch.setattr(collect.fed, "decision_days", lambda: set())
    st: dict = {}
    collect._calendar_items(settings, [], date(2026, 12, 21), date(2026, 12, 27), st)
    assert st["failed_days"] == ["12/21(월)~12/22(화)"] and not st.get("failed")

    snap = dict(_load("weekly"), next_week_events=[], next_week_events_failed=False,
                next_week_failed_days=st["failed_days"])
    text = TemplateWriter().write(snap, "flat")
    assert "• 12/21(월)~12/22(화) 경제지표: 일정을 불러오지 못했습니다" in text
    assert "확인된 주요 일정이 없습니다" not in text
    assert validate.check_calendar_failed(text, snap) == []
    assert validate.check_calendar_failed("📅 다음 주 주요 일정\n• 확인된 주요 일정이 없습니다", snap)


def _try(fn, p):
    try:
        return fn(*p)
    except Exception as e:  # noqa: BLE001
        return e
