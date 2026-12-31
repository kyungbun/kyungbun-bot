"""12/17 [G] 묶음 2 (모의 테스트). 값 출처는 줄마다 [실제: 출처] / [임의]."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, releases, relevance, usnews, validate
from kyungbun.sources import econcal, news

KST = ZoneInfo("Asia/Seoul")
EWY_DIV = {"div": 16.082, "div_dates": [1797345000.0], "split": 1.0}   # [실제: 야후 EWY 일봉 events, 12/15 14:30 UTC]


# [G]1 EWY 가격 검사
def test_ewy_check_passes_on_normal_day():
    rows = [{"symbol": "EWY", "price": 123.53, "change_pct": 3.5283}]    # [실제: 야후 12/17 아침 EWY]
    msg, w = collect.ewy_price_check(rows, date(2026, 12, 17), KST, prev=(119.32, "2026-12-16"),   # 전날 발송 119.32 [실제: 야후 12/15 종가]
                                     events_of=lambda s, t: {"div": 0, "div_dates": [], "split": 1.0})
    assert msg.endswith("통과") and w == [] and rows[0]["price"] == 123.53


def test_ewy_check_explained_by_distribution():
    rows = [{"symbol": "EWY", "price": 119.32, "change_pct": -3.30}]     # [실제: 12/16 아침 '119.32 🔽-3.30%']
    msg, w = collect.ewy_price_check(rows, date(2026, 12, 16), KST, prev=(139.47, "2026-12-15"),   # [실제: 12/15 아침 발송본]
                                     events_of=lambda s, t: EWY_DIV)
    assert rows[0]["price"] == 119.32 and rows[0]["vs"] == "12/15 분배금 16.08달러 반영"
    assert "가격 유지" in msg and w


def test_ewy_check_unexplained_removes_price():
    rows = [{"symbol": "EWY", "price": 123.53, "change_pct": 3.53, "as_of": "12/17 06:00"}]   # 시각 [임의]
    msg, w = collect.ewy_price_check(rows, date(2026, 12, 17), KST, prev=(139.47, "2026-12-16"),  # 분배금 없다고 가정 [임의]
                                     events_of=lambda s, t: {"div": 0, "div_dates": [], "split": 1.0})
    assert rows[0]["price"] is None and "가격 뺌" in msg and w


# [G]2 큰 사건 주장 2곳
def test_big_event_single_source_dropped():
    one = [{"title": "애플과 마이크론, 85억달러 규모 반도체 계약", "source": "이코노미블록"},   # 제목 [실제: 12/17 아침 본문 구절로 재구성], 매체 [실제]
           {"title": "코스피 외국인 매도 지속", "source": "연합뉴스"}]                          # [임의]
    keep, dropped, w = usnews.confirm_big_events(one)
    assert [d["source"] for d in dropped] == ["이코노미블록"] and len(keep) == 1 and w
    two = one + [{"title": "마이크론, 애플과 반도체 공급 계약 체결", "source": "한국경제"}]       # [임의]
    keep2, dropped2, _ = usnews.confirm_big_events(two)
    assert dropped2 == [] and len(keep2) == 3
    body = "• 애플과 마이크론의 85억달러 규모 반도체 계약 소식 (이코노미블록)"                    # [실제: 12/17 아침]
    assert usnews.check_big_events(body, {"big_event_dropped": dropped})


# [G]2·3 제외 매체: 모든 섹션 같은 목록
def test_excluded_sources_everywhere():
    assert news.excluded_source("topstarnews.net")                                              # [실제: 12/17 12:30 전문가 출처]
    assert news.excluded_source("이코노미블록", title="애플 마이크론 계약")                     # 증시 사건 근거 제외
    assert news.excluded_source("이코노미블록", title="비트코인 9만 달러 회복") == ""            # 가상자산 기사는 남김 [임의]
    assert news.excluded_source("newscenter.co.kr") == ""                                       # 'center' 오탐 없음 [임의]
    view = {"quote": "코스피 반등 여지", "headline": "증시 전망", "source": "topstarnews.net", "link": "https://www.topstarnews.net/x"}
    assert "제외 매체(연예·스포츠)" in relevance.why_unrelated(view, ["코스피"])
    assert validate.check_night_futures("• 반도체 업황 개선 기대 (topstarnews.net)", {})


# [G]4 일정: 값 구분 모르면 이름·시각만, PCE 두 행은 크기로 라벨
def test_pce_rows_labeled_and_unknown_has_no_paren():
    # 나스닥 date=2026-12-23 조회 행 [실제: 12/17 작업 환경 조회]
    rows = [{"gmt": "08:30", "country": "United States", "eventName": "Core PCE Price Index", "consensus": "", "previous": "3.3%"},
            {"gmt": "08:30", "country": "United States", "eventName": "Core PCE Price Index", "consensus": "", "previous": "0.3%"},
            {"gmt": "08:30", "country": "United States", "eventName": "PCE Price index", "consensus": "", "previous": "3.8%"},
            {"gmt": "08:30", "country": "United States", "eventName": "PCE price index", "consensus": "", "previous": "0.3%"}]
    q = econcal.econ_query_day(date(2026, 12, 23))
    items = econcal.parse_econ(rows, q)
    releases.label_calendar(items, [])
    texts = sorted(i["text"] for i in items)
    assert texts == ["22:30 🇺🇸 미국 PCE 물가 (전년비 이전 3.8%, 전월비 이전 0.3%)",
                     "22:30 🇺🇸 미국 근원 PCE 물가 (전년비 이전 3.3%, 전월비 이전 0.3%)"]
    low = [dict(rows[0], previous="0.2%"), dict(rows[1], previous="0.3%")]                       # 둘 다 1% 미만 [임의]
    it = econcal.parse_econ(low, q)
    releases.label_calendar(it, [])
    assert it[0]["text"] == "22:30 🇺🇸 미국 근원 PCE 물가" and it[0]["calendar_warning"]


def test_prev_sent_ewy_reads_last_morning(monkeypatch):
    from kyungbun import repeat
    sent = [{"kind": "morning", "created_at": "2026-12-15T07:46:00", "text": "• 한국 ETF(EWY) 139.47 🔽-2.05%"},   # 가격 [실제: 12/15 아침 발송본], 등락 [임의]
            {"kind": "closing", "created_at": "2026-12-16T16:00:00", "text": "EWY 1.00"},                           # [임의]
            {"kind": "morning", "created_at": "2026-12-17T07:46:00", "text": "• 한국 ETF(EWY) 123.53달러 🔺+3.53%"}]  # 오늘 것은 제외 [실제 줄]
    monkeypatch.setattr(repeat, "_published", lambda path: sent)
    assert collect._prev_sent_ewy(date(2026, 12, 17)) == (139.47, "2026-12-15")
