"""12/14 [C] 주간 미리보기 피드백 보완 (모의 테스트). 지표 값·기사 제목은 [임의], 날짜 요일은 [실제: 달력]."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, releases, weekreview
from kyungbun.sources import econcal, ffcal

KST = ZoneInfo("Asia/Seoul")
SUN = datetime(2026, 12, 13, 21, 0, tzinfo=KST)


class _S:
    raw = {"calendar": {}}
    extra_holidays = []
    tz = KST


def test_weekly_review_includes_claims(monkeypatch):
    thu = date(2026, 12, 10)                         # 목요일 [실제: 달력]
    rows = [{"gmt": "08:30", "country": "United States", "eventName": "Initial Jobless Claims",
             "actual": "236K", "consensus": "220K", "previous": "191K"}]          # [임의]

    def get(url, day):
        if url == econcal.ECON_URL and econcal.econ_et_day(day) == thu:
            return rows
        return []
    monkeypatch.setattr(econcal, "_get", get)
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    monkeypatch.setattr(releases, "news_texts", lambda qs, s: [])
    lines, _ = weekreview.release_lines(_S(), SUN, [], weekreview.week_days(SUN.date()))
    assert any(l.startswith("미국 신규 실업수당 청구건수(12월 5일 주간) 236K · 예상 220K") for l in lines), lines
    # 12/18 [H1]: 아침·장중 발표 결과에도 실업수당 포함 (12/17 22:30 실업수당이 12/18 아침에 없었음 [실제])
    rels, _ = releases.collect(_S(), SUN, [], start=datetime(2026, 12, 7, 0, 0, tzinfo=KST), reactions_on=False)
    assert any("실업수당" in l for r in rels for l in r["lines"])


def test_live_name_no_nested_parens():
    snap = {"basis": {}}
    rows = [{"symbol": "KRW=X", "name": "원/달러 환율", "date": "2026-12-13", "basis": "종가"},
            {"symbol": "BTC-USD", "name": "비트코인(달러)", "date": "2026-12-13", "basis": "종가"}]
    collect._split_weekly(snap, rows, datetime(2026, 12, 13, 21, 0))
    names = [r["name"] for r in snap["last_week_live"]]
    assert names == ["원/달러 환율 · 12/13(일) 기준", "비트코인(달러) · 12/13(일) 기준"]
    assert not any("((" in n or ")(" in n or "기준))" in n for n in names)


def test_stage_log_once(monkeypatch, capsys, caplog):
    import logging
    monkeypatch.setenv("KYUNGBUN_STAGES", "1")
    with caplog.at_level(logging.INFO, logger="kyungbun.collect"):
        collect._stage_log("[단계] 기사 시작")
    assert capsys.readouterr().err.count("[단계] 기사 시작") == 1 and not caplog.records
    monkeypatch.delenv("KYUNGBUN_STAGES")
    with caplog.at_level(logging.INFO, logger="kyungbun.collect"):
        collect._stage_log("[단계] 기사 끝")
    assert len(caplog.records) == 1


def test_unrelated_news_dropped(monkeypatch):
    from kyungbun.sources import news
    vn = {"title": "12월 14일~18일 주간 주식 시장 전망: VN 지수는 자본 유입으로 인한 상승 모멘텀을 여전히 기다리고 있습니다.",
          "source": "Vietnam.vn"}                       # [실제: 12/13 23:25 주간 미리보기 출력]
    assert news.unrelated(vn)
    assert news.unrelated(dict(vn, source="연합뉴스"))      # 매체가 국내여도 VN 지수만 다루면 제외 [임의 매체]
    for t in ("다음주 증시 일정: FOMC·CPI 주목", "코스피, 베트남 투자 확대 기대에 상승",       # [임의] 한국 시장 낱말 있으면 유지
              "뉴욕증시 마감: 나스닥 1% 상승"):
        assert news.unrelated({"title": t, "source": "한국경제"}) == "", t
    monkeypatch.setattr(news, "search", lambda q, h=18, **k: [vn, {"title": "주간 증시 전망", "source": "매일경제", "published_ts": 1}])
    rows, _ = news.collect(["q"], 5)
    assert [r["source"] for r in rows] == ["매일경제"]


class _R:
    def __init__(self, code, headers=None):
        self.status_code, self.headers, self.content = code, headers or {}, b"<rss><channel></channel></rss>"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_news_429_retry_within_budget(monkeypatch):
    from kyungbun.sources import news
    import kyungbun.sources as src
    waits = []
    monkeypatch.setattr(news, "budget_sleep", waits.append)
    seq = iter([_R(429, {"Retry-After": "30"}), _R(429), _R(200)])        # 상태 코드 순서 [임의]
    news._fetch("u", get=lambda *a, **k: next(seq))
    assert waits == [news.RETRY_AFTER_MAX, news.RETRY_429[1]]              # Retry-After 30초는 8초로 줄임
    seq = iter([_R(429)] * 3)
    try:
        news._fetch("u", get=lambda *a, **k: next(seq))
        raise AssertionError("429 세 번이면 오류")
    except RuntimeError as e:
        assert "429" in str(e)
    # 예산이 모자라면 기다리지 않고 BudgetExceeded
    monkeypatch.setattr(news, "budget_sleep", src.sleep)
    ok, res = src.run_budget(lambda: news._fetch("u", get=lambda *a, **k: _R(429, {"Retry-After": "5"})), 1.0)
    assert ok and isinstance(res, src.BudgetExceeded)                       # 1초 예산에 5초 대기 → 바로 포기


def test_news_cache_only_when_asked(monkeypatch):
    from kyungbun.sources import news
    news._cache.clear()
    calls = []
    get = lambda *a, **k: calls.append(1) or _R(200)                         # noqa: E731
    news.search("코스피", cache_ttl=300, get=get)
    news.search("코스피", cache_ttl=300, get=get)
    assert len(calls) == 1
    news.search("코스피", get=get)                                           # 자동 속보 경로: 캐시 안 씀
    assert len(calls) == 2
    news._cache.clear()


def _ts(d, h, m):
    return datetime(2026, 12, d, h, m, tzinfo=KST).timestamp()


def test_halts_detect_days_from_news():
    from kyungbun.sources import halts
    # 제목·언론사 [임의], 12/11 09:07 코스피 매도 사이드카는 [실제: verification_log 12/11, 구글 뉴스]
    rows = [{"title": "코스피 매도 사이드카 발동…9시 7분", "source": "연합뉴스", "published_ts": _ts(11, 9, 10)},
            {"title": "코스피200 선물 급락에 매도 사이드카 발동", "source": "한국경제", "published_ts": _ts(11, 9, 20)},
            {"title": "코스닥 매수 사이드카 발동", "source": "머니투데이", "published_ts": _ts(9, 10, 0)},   # 1곳뿐 → 제외
            {"title": "어제 코스피 매도 사이드카 발동 여파", "source": "매일경제", "published_ts": _ts(12, 8, 0)}]
    days = weekreview.week_days(SUN.date())
    got = halts.detect_days(days, SUN, search=lambda q, h: rows if q == halts.QUERIES[0] else [])
    assert list(got) == ["2026-12-11"]
    assert got["2026-12-11"][0]["text"] == "코스피 매도 사이드카 발동 (09:07)" and "기사 2곳" in got["2026-12-11"][0]["basis"]


def test_week_review_halts_fill_only_missing_days(tmp_path):
    days = weekreview.week_days(SUN.date())
    stored = {days[1]: [{"text": "코스닥 매수 사이드카 발동 (10:01)"}]}               # [임의] 서버 기록
    asked = []

    def fill(missing):
        asked.extend(missing)
        return {"2026-12-11": [{"text": "코스피 매도 사이드카 발동 (09:07)", "basis": "기사 2곳, 시각은 기사 본문 표기"}],
                "2026-12-08": [{"text": "중복 아님 확인용", "basis": "기사 2곳"}]}
    out = weekreview.halts(days, load=lambda d: stored.get(d), news_fill=fill)
    assert days[1] not in asked                                                   # 기록 있는 날은 기사 검색 안 함
    assert [h["text"] for h in out] == ["12/8(화) 코스닥 매수 사이드카 발동 (10:01)", "12/11(금) 코스피 매도 사이드카 발동 (09:07)"]
    assert "basis" not in out[0] and out[1]["basis"].startswith("기사 2곳")


def test_build_warns_news_filled_halts():
    out = weekreview.build(_S(), SUN, [], snap_dir=None, collect=lambda *a, **k: ([], []),
                           halt_news=lambda miss: {"2026-12-11": [{"text": "코스피 매도 사이드카 발동 (09:07)", "basis": "기사 2곳"}]})
    assert out["week_review"]["halts"][0]["text"].startswith("12/11(금)")
    assert any("기사로 보충" in w for w in out["week_review_warnings"])


def test_week_review_release_values_no_arrows():
    from kyungbun.writer import normalize_arrows
    # 줄 [실제: 12/14 07:45 작업 환경 preview weekly --no-ai 출력, 나스닥 실제 값]
    line = "• 미국 11월 CPI: 전년비 3.7%(예상 3.7%) · 전월비 -0.1%(예상 -0.1%) → 예상 부합 (12/10 22:30 발표)"
    out = normalize_arrows("🔁 지난주 돌아보기\n" + line + "\n\n📊 지난주 성적표\n• 코스피 5,064.32 -3.38%")
    assert line in out and "🔽-0.1%" not in out
    assert "• 코스피 5,064.32 🔽-3.38%" in out                     # 다른 섹션 등락률은 그대로 화살표
