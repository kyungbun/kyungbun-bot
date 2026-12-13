"""12/13 [A]: 주간 브리핑 수집이 나스닥 무응답에도 멈추지 않는지 (단계별 시간 예산).
나스닥 응답·시세 값은 모두 [임의] (무응답 흉내)."""
import time as _time
from datetime import datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, releases, weekreview
from kyungbun.sources import BudgetExceeded, econcal, ffcal, news, req_timeout, run_budget, yahoo

KST = ZoneInfo("Asia/Seoul")
SUN = datetime(2026, 12, 13, 21, 0, tzinfo=KST)


def test_run_budget_returns_on_time_and_requests_shrink():
    t0 = _time.monotonic()
    done, res = run_budget(lambda: _time.sleep(30), 0.5)
    assert not done and _time.monotonic() - t0 < 4                        # 멈춘 작업을 기다리지 않음

    def inner():
        a = req_timeout()
        _time.sleep(0.6)
        try:
            req_timeout()
        except BudgetExceeded:
            return a, "예산 끝"
    done, res = run_budget(inner, 0.7)
    assert done and res[0][0] <= 0.7 and res[1] == "예산 끝"                # 남은 시간으로 timeout 축소 → 끝나면 예외
    assert req_timeout() == (5, 10)                                         # 예산 밖은 기본값


def _settings():
    from tests.test_bot_flow import make_settings
    s = make_settings()
    s.raw = {"weekly_budget": {"금요일 미국장": 1, "주간 등락": 1, "다음 주 일정": 1.5, "기사": 1, "지난주 돌아보기": 1.5}}
    return s


def test_weekly_snapshot_does_not_hang_when_nasdaq_silent(monkeypatch):
    def silent(url, day, *a, **k):                       # 나스닥 무응답: 예산과 상관없이 오래 멈춤 [임의]
        _time.sleep(20)
        return []
    monkeypatch.setattr(econcal, "_get", silent)
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    monkeypatch.setattr(collect, "_us_last_session", lambda errs: {"indexes": [], "session_date": "12/11(금)"})
    monkeypatch.setattr(yahoo, "weekly", lambda syms: ([], []))
    monkeypatch.setattr(news, "collect", lambda *a, **k: ([], []))
    t0 = _time.monotonic()
    snap = collect.build_snapshot("weekly", _settings(), now=SUN)
    took = _time.monotonic() - t0
    assert took < 15, took                                                   # 단계 예산 합(6초) + 여유
    st = {t["stage"]: t["status"] for t in snap["timings"]}
    assert st["다음 주 일정"].startswith("예산") and st["지난주 돌아보기"].startswith("예산")
    assert snap["week_review"] == {} and snap["next_week_events"] == []
    assert any("지난주 돌아보기" in w and "섹션 생략" in w for w in snap["calendar_warnings"])     # 관리자 경고
    assert any("다음 주 일정" in w for w in snap["calendar_warnings"])
    assert st["금요일 미국장"] == "완료"                                      # 다른 단계는 그대로 진행


def test_fetch_many_parallel(monkeypatch):
    def slow(url, day):                                    # 요청마다 0.5초 [임의]
        _time.sleep(0.5)
        return [{"day": str(day)}]
    pairs = [("u", f"d{i}") for i in range(6)]
    t0 = _time.monotonic()
    got = econcal.fetch_many(pairs, get=slow)
    assert _time.monotonic() - t0 < 1.5 and len(got) == 6                  # 순서대로면 3초


def test_weekreview_releases_use_prefetch(monkeypatch):
    calls = []
    monkeypatch.setattr(econcal, "_get", lambda url, day: calls.append((url, day)) or [])
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    days = weekreview.week_days(SUN.date())
    lines, warns = weekreview.release_lines(_settings(), SUN, [], days)
    assert lines == [] and len(calls) == len(set(calls))                    # 같은 날짜를 두 번 받지 않음
