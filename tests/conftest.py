import pytest

from kyungbun import remarks


@pytest.fixture(autouse=True)
def _isolated_remarks(tmp_path, monkeypatch):
    """테스트가 실제 data/recent_remarks.json·발송 기록(drafts.json)을 건드리지 않게."""
    monkeypatch.setattr(remarks, "FILE", tmp_path / "recent_remarks.json")
    monkeypatch.setattr(remarks, "FILE_US", tmp_path / "recent_remarks_us.json")
    monkeypatch.setattr(remarks, "sent_recent", lambda n=5, drafts_file=None, market="kr", before="": [])


@pytest.fixture(autouse=True)
def _no_calendar_network(monkeypatch):
    """자동 일정 수집이 테스트 중 인터넷에 나가지 않게 (빈 캘린더)."""
    from kyungbun.sources import econcal
    monkeypatch.setattr(econcal, "_get", lambda url, day: [])
    monkeypatch.setattr(econcal, "latest_eps", lambda sym: None)      # 실적 EPS 이상치 확인(직전 분기)도 막음
    from kyungbun.sources import fed
    monkeypatch.setattr(fed, "decision_days", lambda: set())


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    from kyungbun import naver_usage, state
    monkeypatch.setattr(state, "FOLDER", tmp_path / "state")
    monkeypatch.setattr(naver_usage, "FILE", tmp_path / "naver_usage.json")     # 12/24 [11]: 실제 호출 수 파일 안 건드림


@pytest.fixture(autouse=True)
def _no_article_network(monkeypatch):
    from kyungbun.sources import experts

    def blocked(url):
        raise RuntimeError("테스트 중 원문 접속 차단")
    monkeypatch.setattr(experts, "fetch_article", blocked)


@pytest.fixture(autouse=True)
def _no_ff_network(tmp_path, monkeypatch):
    from kyungbun.sources import ffcal
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    monkeypatch.setattr(ffcal, "_cache_file", lambda: tmp_path / "ff_cache.json")


@pytest.fixture(autouse=True)
def _isolated_usage(tmp_path, monkeypatch):
    from kyungbun import usage
    monkeypatch.setattr(usage, "FILE", tmp_path / "usage.jsonl")
    monkeypatch.setattr(usage, "ALERT_FILE", tmp_path / "budget_alert.json")


@pytest.fixture(autouse=True)
def _isolated_events(tmp_path, monkeypatch):
    from kyungbun import events
    monkeypatch.setattr(events, "EVENTS_FILE", tmp_path / "events_local.yaml")
    monkeypatch.setattr(events, "LEGACY_FILE", tmp_path / "events_legacy.yaml")


@pytest.fixture(autouse=True)
def _isolated_yahoo(tmp_path, monkeypatch):
    from kyungbun.sources import yahoo
    monkeypatch.setattr(yahoo, "STATS_FILE", tmp_path / "yahoo_stats.json")
    monkeypatch.setattr(yahoo, "_cache", {})
    monkeypatch.setattr(yahoo, "_bad_hosts", set())


@pytest.fixture(autouse=True)
def _no_intraday_network(monkeypatch):
    """5분봉(서울 종가·선물 마감 이후 변화)은 테스트 중 인터넷에 나가지 않게: 기본은 '받지 못함'."""
    from kyungbun.sources import yahoo

    def blocked(symbol, rng):
        raise RuntimeError("테스트 중 5분봉 접속 차단")
    monkeypatch.setattr(yahoo, "_bars", blocked)


@pytest.fixture(autouse=True)
def _isolated_busy(tmp_path, monkeypatch):
    from kyungbun import bot
    monkeypatch.setattr(bot, "BUSY_FILE", tmp_path / "producing")


@pytest.fixture(autouse=True)
def _isolated_flash(tmp_path, monkeypatch):
    """자동 속보 상태(② 저장값)·미국장 일봉: 실제 data/flash_state.json·인터넷을 건드리지 않게."""
    from kyungbun import flash, releases
    monkeypatch.setattr(flash, "STATE_FILE", tmp_path / "flash_state.json")
    monkeypatch.setattr(flash, "BLS_USAGE_FILE", tmp_path / "bls_usage.json")

    def blocked(sym):
        raise RuntimeError("테스트 중 일봉 접속 차단")
    monkeypatch.setattr(releases, "_daily_closes", blocked)
    monkeypatch.setattr(releases, "backup_articles", lambda items, settings, hours: [])   # 12/23 [2] 공식 출처·기사


@pytest.fixture(autouse=True)
def _no_krx_close_network(monkeypatch):
    """12/23 [1]: KRX 종가 대조(네이버·야후 일봉)가 테스트 중 인터넷에 나가지 않게. 대체 함수를 넘긴 호출은 그대로."""
    from kyungbun.sources import naver
    orig = naver.krx_close

    def blocked(*a, **k):
        raise RuntimeError("테스트 중 KRX 종가 접속 차단")
    monkeypatch.setattr(naver, "krx_close",
                        lambda code, day, quote=None, bars_of=None: orig(code, day, quote or blocked, bars_of or blocked))


@pytest.fixture(autouse=True)
def _no_surprise_network(monkeypatch):
    """실적 서프라이즈 표: 테스트 중 인터넷에 나가지 않게."""
    from kyungbun import releases

    def blocked(sym):
        raise RuntimeError("테스트 중 실적 서프라이즈 접속 차단")
    monkeypatch.setattr(releases, "surprise_rows", blocked)


@pytest.fixture(autouse=True)
def _no_halts_network(monkeypatch):
    from kyungbun.sources import halts
    monkeypatch.setattr(halts, "detect", lambda now, search=None: [])


@pytest.fixture(autouse=True)
def _no_halt_news_network(monkeypatch):
    """주간 돌아보기의 사이드카 기사 보충(구글 뉴스)이 테스트 중 인터넷에 나가지 않게."""
    from kyungbun import weekreview
    monkeypatch.setattr(weekreview, "_halt_news", lambda missing, now: {})


@pytest.fixture(autouse=True)
def _no_bar_network(monkeypatch):
    """마감 장중 고저 시각(야후 5분봉)이 테스트 중 인터넷에 나가지 않게."""
    from kyungbun import closingctx
    monkeypatch.setattr(closingctx, "bar_extremes", lambda ranges, bars_of=None: {})


@pytest.fixture(autouse=True)
def _no_daily_bar_network(monkeypatch):
    """12/18 [H4]1 미국 종가 기준 고정(야후 일봉)이 테스트 중 인터넷에 나가지 않게 (직접 시험하는 테스트는 bars_of 를 넘김)."""
    from kyungbun.sources import yahoo

    def _blocked(symbol, get=None):
        raise RuntimeError("테스트: 일봉 요청 막음")
    monkeypatch.setattr(yahoo, "daily_bars", _blocked)


@pytest.fixture(autouse=True)
def _isolated_us(tmp_path, monkeypatch):
    """미국 채널: 실제 data/channels.json·data/us_alerts_state.json 을 건드리지 않게 (2026-12-19)."""
    from kyungbun import alerts, channels
    monkeypatch.setattr(channels, "FILE", tmp_path / "channels.json")
    monkeypatch.setattr(alerts, "US_STATE_FILE", tmp_path / "us_alerts_state.json")
    from kyungbun import us_earnings
    monkeypatch.setattr(us_earnings, "STATE_FILE", tmp_path / "us_earnings_state.json")


@pytest.fixture(autouse=True)
def _isolated_blog(tmp_path, monkeypatch):
    """블로그 초안: 실제 data/blog·drafts.json 을 건드리지 않고, 교차검증이 인터넷에 나가지 않게 (2026-12-27)."""
    from kyungbun import blog, blog_check
    monkeypatch.setattr(blog, "DIR", tmp_path / "blog")
    monkeypatch.setattr(blog, "DRAFTS", tmp_path / "drafts.json")

    def blocked(*a):
        raise RuntimeError("테스트 중 블로그 교차검증 접속 차단")
    monkeypatch.setattr(blog_check, "DEPS", {k: blocked for k in blog_check.DEPS})


@pytest.fixture(autouse=True)
def _isolated_autosend(tmp_path, monkeypatch):
    """마감 자동 발송 스위치·초안 기록을 테스트마다 새 파일로 (2027-01-01)."""
    from kyungbun import autosend
    monkeypatch.setattr(autosend, "FILE", tmp_path / "autosend.json")
