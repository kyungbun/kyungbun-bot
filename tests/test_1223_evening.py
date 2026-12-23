"""12/23 22:45 us_pre 초안 검수 반영 (모의 테스트).
값 표시: [실제: 출처] / [임의]. 실제 원본은 tests/fixtures/naver_basic_20261223_evening.json (네이버 응답),
tests/fixtures/ff_thisweek_20261223.json (ForexFactory 이번 주 자료) - 둘 다 12/23 23:2x KST 작업 환경 조회."""
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kyungbun import closingctx, collect, flash, releases, us_collect, uspre_extra as ux, validate
from kyungbun.sources import econcal, ffcal, naver
from tests.test_us_channel import make_settings

KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
FIX = Path(__file__).parent / "fixtures"
NAVER = json.loads((FIX / "naver_basic_20261223_evening.json").read_text(encoding="utf-8"))
FF = json.loads((FIX / "ff_thisweek_20261223.json").read_text(encoding="utf-8"))
DAY = date(2026, 12, 23)
NOW = datetime(2026, 12, 23, 22, 45, tzinfo=KST)                       # [실제: 초안 시각]
REL = datetime(2026, 12, 23, 22, 30, tzinfo=KST)                       # [실제: ForexFactory 08:30 ET]


def quote(code):                                                       # [실제: 네이버 원본]
    return naver.parse_index_basic(NAVER[code], code)


# KRX 정규장 일봉 (한국 날짜)
# 삼성전자 [실제: 야후 005930.KS 일봉 12/23 조회 - 12/22 178,900 · 12/23 180,800]
# SK하이닉스 [실제: 12/23 종가 1,177,000 파이낸셜뉴스·위키트리 / 12/22 1,182,000 = 네이버 integration lastClosePrice]
BARS = {"005930.KS": {date(2026, 12, 22): (178900.0, 178900.0), DAY: (180800.0, 180800.0)},
        "000660.KS": {date(2026, 12, 22): (1182000.0, 1182000.0), DAY: (1177000.0, 1177000.0)}}


# ---------- [1] 국내 종가 ----------
def test_naver_after_hours_is_not_krx_close():
    """원인 확인: 네이버 basic 은 정규장 뒤 넥스트레이드 가격(+1.90%·+0.42%), 부호 뒤집힘(②)은 아님."""
    s, h = quote("005930"), quote("000660")
    assert (s["price"], s["change_pct"], s["session"]) == (182300.0, 1.90, "afterMarket")
    assert (h["price"], h["change"], h["change_pct"]) == (1187000.0, 5000.0, 0.42)        # 폭·등락률 부호 같음
    assert s["price"] - s["change"] == 178900.0 and h["price"] - h["change"] == 1182000.0  # = KRX 전일 종가


def test_krx_close_uses_regular_close():
    s, note = naver.krx_close("005930", DAY, quote=quote, bars_of=BARS.get)
    assert s["price"] == 180800.0 and round(s["change_pct"], 2) == 1.06 and "정규장 뒤" in note
    h, _ = naver.krx_close("000660", DAY, quote=quote, bars_of=BARS.get)
    assert h["price"] == 1177000.0 and round(h["change_pct"], 2) == -0.42


def test_krx_close_mismatch_or_missing_drops_line():
    bad = {"005930.KS": {date(2026, 12, 22): (177600.0, 177600.0), DAY: (180800.0, 180800.0)}}   # 전일 종가 다름 [임의]
    q, note = naver.krx_close("005930", DAY, quote=quote, bars_of=bad.get)
    assert q is None and "불일치" in note

    def down(sym):
        raise RuntimeError("429")
    q, note = naver.krx_close("005930", DAY, quote=quote, bars_of=down)
    assert q is None and "대조 못 함" in note


def test_kr_link_line_uses_krx_close():
    rows = [{"symbol": "NVDA", "name": "엔비디아", "change_pct": -1.0}]                       # [임의]
    warns = []
    link = ux.kr_link(rows, DAY, quote, True, BARS.get, warns)
    assert link["text"].endswith("오늘 국내 삼성전자 +1.06% · SK하이닉스 -0.42%")
    assert "+1.90%" not in link["text"] and any("정규장 뒤" in w for w in warns)
    assert ux.kr_link(rows, DAY, quote, True, lambda s: {}, []) is None                       # 대조 못 하면 줄 생략


def test_closing_rank_check_and_theme_close():
    snap = {"rankings": {"marketValue": [{"name": "삼성전자", "change_pct": 1.90}, {"name": "SK하이닉스", "change_pct": 0.42}]}}
    close_of = lambda code, d: naver.krx_close(code, d, quote=quote, bars_of=BARS.get)     # noqa: E731
    notes = collect.krx_rank_check(snap, DAY, close_of)
    assert len(notes) == 2 and "넥스트레이드" in notes[0]
    snap["rankings"]["marketValue"][0]["change_pct"] = 1.06
    assert len(collect.krx_rank_check(snap, DAY, close_of)) == 1


# ---------- [2] 발표 결과 ----------
def _down(url, day):
    raise ValueError("나스닥 빈 응답 6회 연속 (No record found)")


def _art(src, text, ts=None):
    return {"source": src, "title": text, "summary": "", "published_ts": ts or REL.timestamp() + 600}


# 값 [실제: BEA·노동부 발표 보도 12/23 22:30 - 근원 PCE 전년비 3.4%·전월비 0.2%, 실업수당 181K, GDP 연율 4.3%]
# 기사 문장·언론사는 [임의]
OFFICIAL = [
    {"source": "BEA", "official": True, "indicator": "미국 근원 PCE 물가", "values": {"전월비": "0.2%", "전년비": "3.4%"},
     "published_ts": REL.timestamp(), "title": "BEA"},
    {"source": "BEA", "official": True, "indicator": "미국 GDP", "values": {"연율": "4.3%"}, "published_ts": REL.timestamp(), "title": "BEA"},
    {"source": "미국 노동부", "official": True, "indicator": "미국 신규 실업수당 청구건수", "values": {"": "181K"},
     "published_ts": REL.timestamp(), "title": "DOL"},
]
ARTICLES = [
    _art("연합뉴스", "미국 11월 근원 PCE 전년 대비 3.4% 상승…근원 PCE 전월 대비 0.2% 올라"),
    _art("뉴스1", "미국 3분기 GDP 확정치 연율 4.3% 성장"),
    _art("뉴시스", "미국 신규 실업수당 청구건수 18만1000건"),
]


def _collect(articles):
    errors = []
    return releases.collect(make_settings(), NOW, errors, get=_down, ff_fetch=lambda: FF, start=REL.replace(hour=14),
                            reactions_on=False, articles_of=lambda items: articles, texts_of=lambda qs: [])


def test_ff_schedule_results_filled_from_official_and_articles():
    rels, warns = _collect(OFFICIAL + ARTICLES)
    lines = {r["title"]: r["lines"][0] for r in rels if not r.get("earnings")}
    assert lines["미국 11월 근원 PCE 물가"] == "미국 11월 근원 PCE 물가: 전년비 3.4% · 전월비 0.2%(예상 0.2%)"
    assert lines["미국 3분기 GDP"] == "미국 3분기 GDP: 연율 4.3%(예상 4.3%) → 예상 부합"
    assert lines["미국 신규 실업수당 청구건수(12월 19일 주간)"].startswith("미국 신규 실업수당 청구건수(12월 19일 주간) 181K")
    assert not any(r.get("unconfirmed") for r in rels if not r.get("earnings"))
    assert any("ForexFactory 일정 + 출처 BEA" in w for w in warns)


def test_ff_schedule_without_second_source_neutral_reason():
    rels, warns = _collect(OFFICIAL)                                   # 공식 출처 1곳뿐
    un = [r for r in rels if r.get("unconfirmed") and not r.get("earnings")]
    assert {r["title"] for r in un} >= {"미국 11월 근원 PCE 물가", "미국 3분기 GDP"}
    body = "📢 발표 결과\n" + "\n".join(releases.section_lines(rels))
    assert "ForexFactory" not in body and "나스닥" not in body and "응답 없음" not in body
    assert "결과 확인 못 함 (발표치 출처 2곳 확인 안 됨)" in body
    assert any("나스닥 일정 응답 없음, 일정은 ForexFactory 기준" in w for w in warns)


def test_flash_sent_values_reused():
    st = {"days": {"2026-12-23": {"events": {REL.isoformat(): {"first": "sent", "sent_rows": [
        {"name": "미국 근원 PCE 물가", "rows": [{"label": "전년비", "actual": "3.4%", "consensus": "", "previous": "3.3%"},
                                          {"label": "전월비", "actual": "0.2%", "consensus": "0.2%", "previous": "0.3%"}]}]}}}}}
    it = {"name": "미국 근원 PCE 물가", "kst": REL, "rows": []}
    got, how = releases.backup_fill(it, "미국 근원 PCE 물가", REL, [], NOW, st=st, articles_of=lambda i: [])
    assert how.startswith("자동 속보 발송값") and got["lines"] == ["미국 11월 근원 PCE 물가: 전년비 3.4% · 전월비 0.2%(예상 0.2%)"]


def test_flash_schedule_falls_back_to_ff():
    notes = []
    items = flash.schedule(NOW, get=_down, ff_fetch=lambda: FF, notes=notes)
    names = {i["name"] for i in items}
    assert {"미국 근원 PCE 물가", "미국 GDP", "미국 신규 실업수당 청구건수"} <= names and "ForexFactory" in notes[0]
    pce = next(i for i in items if i["name"] == "미국 근원 PCE 물가")
    rows, ok = flash.rows_of(pce, FF, [])
    assert ok and rows[0]["label"] == "전월비" and rows[0]["consensus"] == "0.2%"


def test_bea_values_sentence_format():
    # BEA 보도자료 문장 형식 [임의: 정례 보도자료 문구 기준, bea.gov 원문은 작업 환경에서 접속 막혀 확인 못 함]
    t = ("The PCE price index increased 0.2 percent. Excluding food and energy, the PCE price index increased 0.2 percent. "
         "From the same month one year ago, the PCE price index for November increased 2.8 percent. Excluding food and "
         "energy, the PCE price index increased 3.4 percent from one year ago.")
    assert flash.bea_values("미국 근원 PCE 물가", t) == {"전월비": "0.2%", "전년비": "3.4%"}
    assert flash.bea_values("미국 PCE 물가", t) == {"전월비": "0.2%", "전년비": "2.8%"}
    g = "Real gross domestic product (GDP) increased at an annual rate of 4.3 percent in the third quarter of 2026"
    assert flash.bea_values("미국 GDP", g) == {"연율": "4.3%"}


def test_ff_titles_and_new_home_sales():
    rows = ffcal.to_nasdaq_rows(FF, DAY)
    titles = {r["ff_title"] for r in rows}
    assert "New Home Sales" in titles and "Core PCE Price Index m/m" in titles
    assert not any(t.startswith("PCE Price Index") for t in (e["title"] for e in FF))       # 헤드라인 PCE 행은 이번 주 자료에 없음
    items = econcal.parse_econ(rows, econcal.econ_query_day(DAY))
    nhs = next(i for i in items if i["name"] == "미국 신규주택판매")
    assert nhs["kst"] == datetime(2026, 12, 24, 0, 0, tzinfo=KST)
    assert releases.title("미국 GDP", REL) == "미국 3분기 GDP"


# ---------- [3] 일정 ----------
def test_next_night_shows_early_close_and_holiday():
    items = econcal.market_holidays(date(2026, 12, 24), date(2026, 12, 25), lambda d: d.isoformat() != "2026-12-25")
    out = us_collect.next_night_items(items, NOW)
    assert "12/25(금) 03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)" in out
    assert "12/25(금) 🇺🇸 미국 증시 휴장 (크리스마스)" in out
    assert not any("국내" in x for x in out)


# ---------- [4] 선물 시각 ----------
def test_since_closing_uses_quote_time():
    ts = datetime(2026, 12, 23, 22, 35, tzinfo=KST).timestamp()           # [실제: 사용자 전달 시세 22:35]
    fut = [{"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": -1.41, "prev_close": 100.0, "price_ts": ts}]  # [임의] 값
    then = {"as_of": "2026-12-23 16:00 KST", "us_futures": [{"symbol": "NQ=F", "change_pct": -0.64, "prev_close": 100.0}]}
    rows = ux.since_closing(fut, then, NOW)
    assert rows[0]["text"] == "나스닥100 선물 16:00 -0.64% → 22:35 -1.41%"
    snap = {"kind": "us_pre", "futures_since_closing": rows, "us_futures": fut}
    good = "🔄 국내 마감 때 대비\n• 나스닥100 선물 16:00 -0.64% → 22:35 -1.41%\n🐱 경분이 한마디: 22:35 나스닥100 선물은 -1.41%입니다."
    assert validate.check_us_pre_times(good, snap) == []
    bad = good.replace("한마디: 22:35", "한마디: 22:45")
    assert validate.check_us_pre_times(bad, snap)


# ---------- [5] 프리마켓 기준일 ----------
def test_premarket_base_date_from_chart_when_daily_fails():
    def pre(sym, et_day):                                                   # 값 [임의], 기준 날짜 = 12/22 정규장
        return {"price": 101.0, "prev_close": 100.0, "change": 1.0, "change_pct": 1.0,
                "price_ts": datetime(2026, 12, 23, 22, 40, tzinfo=KST).timestamp(), "base_date": "2026-12-22"}

    def bars(sym):
        raise RuntimeError("429 Too Many Requests")
    from tests.test_us_channel import DEPS
    snap = us_collect.build("us_pre", make_settings(), NOW, dict(DEPS, premarket=pre, bars_of=bars))
    assert snap["basis"]["premarket"].endswith(", 12/22(화) 종가 대비")            # 예전: '직전 종가 대비'
