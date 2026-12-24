from email.utils import formatdate
import json
from datetime import date
from pathlib import Path

import pytest

from kyungbun import alerts
from kyungbun.market_calendar import is_trading_day
from kyungbun.mood import pick_mood
from kyungbun.review import PENDING, DraftStore
from kyungbun.sources import dart, naver, news, to_float, yahoo
from kyungbun import slots
from kyungbun.writer import DISCLAIMER, MAX_CHARS, TemplateWriter, finalize

FIX = Path(__file__).parent / "fixtures"


def snap(kind):
    return json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))


# ---------- 숫자 파싱 ----------
@pytest.mark.parametrize("raw,expected", [("2,512.30", 2512.30), ("+1.25", 1.25), ("-0.53%", -0.53),
                                          (12, 12.0), (None, None), ("-", None), ("abc", None)])
def test_to_float(raw, expected):
    assert to_float(raw) == expected


# ---------- 휴장일 ----------
def test_trading_days():
    assert is_trading_day(date(2026, 12, 7))            # 월요일
    assert not is_trading_day(date(2026, 12, 5))        # 토요일
    assert not is_trading_day(date(2026, 12, 25))       # 성탄절
    assert not is_trading_day(date(2026, 12, 31))       # 연말 휴장
    assert not is_trading_day(date(2027, 5, 3), ["2027-05-03"])  # 설정 추가 휴장
    assert not is_trading_day(date(2026, 5, 1))         # 근로자의 날


# ---------- 표정 ----------
def test_mood():
    assert pick_mood(snap("morning")) == "up"            # S&P +0.82, 나스닥 +1.25
    s = snap("closing")
    s["kr_indexes"][0]["change_pct"] = -1.0
    assert pick_mood(s) == "down"
    s["kr_indexes"][0]["change_pct"] = 0.1
    assert pick_mood(s) == "flat"
    assert pick_mood({"kind": "midday", "kr_indexes": []}) == "flat"


# ---------- 작성 ----------
@pytest.mark.parametrize("kind", ["morning", "early", "midday", "closing"])
def test_template_writer(kind):
    text = TemplateWriter().write(snap(kind), "up")
    assert text.endswith(DISCLAIMER)
    assert len(text) <= MAX_CHARS
    assert "코스피" in text or "S&P500" in text


def test_prompt_contains_data_and_excludes_errors():
    s = snap("midday")
    s["errors"] = ["naver up KOSDAQ: Timeout"]
    p, _ = slots.prompt(s, "up", [])
    assert "SK하이닉스" in p and "12:30" in p
    assert "Timeout" not in p


def test_finalize_adds_disclaimer_and_truncates():
    assert finalize("안녕").endswith(DISCLAIMER)
    long = finalize("가" * 6000)
    assert len(long) <= MAX_CHARS and long.endswith(DISCLAIMER)
    assert finalize("본문\n\n" + DISCLAIMER).count(DISCLAIMER) == 1


# ---------- 초안 저장소 ----------
def test_draft_store_roundtrip(tmp_path):
    store = DraftStore(tmp_path / "d.json")
    d = store.new("morning", "본문", "up", "2026-12-07T07:40:00+09:00", "2026-12-07T08:30:00+09:00")
    d.admin_message_ids += [11, 12]
    store.update(d)
    again = DraftStore(tmp_path / "d.json")
    assert again.by_admin_message(12).id == d.id
    assert again.pending()[0].status == PENDING


# ---------- 속보 ----------
def test_alerts_fire_once_per_level(tmp_path):
    cfg = {"index_move_pct": 2.0, "fx_move_won": 10, "max_per_day": 3}
    st = alerts.load_state("2026-12-07", tmp_path / "s.json")
    kospi = {"code": "KOSPI", "price": 2550.0, "change_pct": -2.3}
    assert len(alerts.evaluate(st, [kospi], None, cfg, "10:00")) == 1
    assert alerts.evaluate(st, [kospi], None, cfg, "10:05") == []          # 같은 구간 반복 안 함
    kospi["change_pct"] = -3.1
    assert "3%" in alerts.evaluate(st, [kospi], None, cfg, "10:10")[0]    # 더 큰 구간은 다시 알림
    fx = {"price": 1395.0, "change": 12.5}
    assert "환율" in alerts.evaluate(st, [], fx, cfg, "10:15")[0]
    assert alerts.evaluate(st, [{"code": "KOSDAQ", "price": 700, "change_pct": 5}], None, cfg, "11:00") == []  # 하루 3건 한도


# ---------- 외부 응답 파싱 (응답 형식 예시 기준) ----------
def test_yahoo_parse():
    data = {"chart": {"result": [{"meta": {"regularMarketPrice": 6850.1, "chartPreviousClose": 6794.4},
                                  "indicators": {"quote": [{"close": [6800, None, 6850.1]}]}}]}}
    r = yahoo.parse_chart(data)
    assert round(r["change_pct"], 2) == 0.82


def test_naver_parse_index_sign():
    d = {"stockName": "코스피", "closePrice": "2,610.33", "compareToPreviousClosePrice": "11.05",
         "compareToPreviousPrice": {"code": "5", "name": "FALLING"}, "fluctuationsRatio": "-0.42"}
    r = naver.parse_index_basic(d, "KOSPI")
    assert r["price"] == 2610.33 and r["change"] == -11.05 and r["change_pct"] == -0.42


def test_naver_parse_ranking_and_trend():
    rows = naver.parse_ranking({"stocks": [{"stockName": "삼성전자", "itemCode": "005930", "closePrice": "72,000",
                                            "fluctuationsRatio": "2.40", "accumulatedTradingValue": "410,000"}]})
    assert rows[0]["name"] == "삼성전자" and rows[0]["change_pct"] == 2.4
    mixed = {"stocks": [{"stockName": "KODEX 인버스", "stockEndType": "etf"},
                        {"stockName": "인버스 2X ETN", "stockEndType": "etn"},
                        {"stockName": "한진칼우", "itemCode": "180645", "stockEndType": "stock"},
                        {"stockName": "부산산업", "itemCode": "011390", "stockEndType": "stock", "fluctuationsRatio": "29.76"}]}
    assert [r["name"] for r in naver.parse_ranking(mixed)] == ["부산산업"]
    t = naver.parse_index_trend([{"bizdate": "20261207", "personalValue": "-6,120", "foreignValue": "+4,850",
                                  "institutionalValue": "1,320"}])
    assert t["외국인(억원)"] == 4850 and t["개인(억원)"] == -6120


def test_dart_filter():
    items = [{"corp_name": "A", "corp_cls": "Y", "report_nm": "단일판매ㆍ공급계약체결", "rcept_dt": "20261207", "rcept_no": "1"},
             {"corp_name": "B", "corp_cls": "K", "report_nm": "임원ㆍ주요주주특정증권등소유상황보고서", "rcept_no": "2"}]
    rows = dart.filter_disclosures(items, ["공급계약"])
    assert [r["company"] for r in rows] == ["A"] and rows[0]["market"] == "코스피"


def test_news_parse_strips_source():
    rss = ("""<?xml version="1.0"?><rss><channel><item>
      <title>\xec\xbd\x94\xec\x8a\xa4\xed\x94\xbc \xec\x83\x81\xec\x8a\xb9 - \xed\x95\x9c\xea\xb5\xad\xea\xb2\xbd\xec\xa0\x9c</title>
      <pubDate>{pub}</pubDate><link>https://example.com/a</link><source url="https://hankyung.com">\xed\x95\x9c\xea\xb5\xad\xea\xb2\xbd\xec\xa0\x9c</source>
    </item></channel></rss>""").format(pub=formatdate()).encode()
    rows = news.parse_feed(rss)
    assert rows[0]["title"] == "코스피 상승" and rows[0]["source"] == "한국경제"


def test_finalize_removes_unknown_reason_lines_and_links():
    draft = ("🔥 오늘의 특징주\n"
             "• 삼성전자 -5.02% - 챗GPT 쇼크 보도 (파이낸셜뉴스)\n"
             "• 한진칼 -17.42% - 뚜렷한 재료 확인 안 됨. 거래대금 1,704억원\n"
             "• 엑스게이트 +22.44% - 이유 불명\n"
             "• 코스피 주간 +6.63% ([www.standingout.kr](https://www.standingout.kr))\n"
             "• 참고 https://example.com/a")
    out = finalize(draft)
    assert "삼성전자" in out and "한진칼" not in out and "엑스게이트" not in out
    assert "(standingout.kr)" in out and "http" not in out and "](" not in out
    assert "• 참고" not in out          # 12/10: 특징주 섹션에서 등락률 없는 줄은 지움


def test_midday_collect_keeps_only_today_flows(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from kyungbun import collect
    from tests.test_bot_flow import make_settings
    monkeypatch.setattr(naver, "index_basic", lambda c: {"code": c, "name": c, "price": 1.0, "change_pct": 0.5})
    monkeypatch.setattr(naver, "index_trend", lambda c: {"date": "20261207" if c == "KOSPI" else "20261204",
                                                        "개인(억원)": -1.0, "외국인(억원)": 2.0, "기관(억원)": 3.0})
    monkeypatch.setattr(naver, "ranking", lambda *a: [])
    monkeypatch.setattr(yahoo, "quotes", lambda syms: ([], []))
    monkeypatch.setattr(news, "collect", lambda *a, **k: ([], []))
    s = collect.build_snapshot("midday", make_settings(), datetime(2026, 12, 7, 12, 30, tzinfo=ZoneInfo("Asia/Seoul")))
    assert list(s["investor_flows_intraday"]) == ["KOSPI"]       # 코스닥은 전일(12/4) 수치라 제외
    text = TemplateWriter().write(s, "up")
    assert "🕧 12/7(월) 경분이 오전장 브리핑 (12:30 기준)" in text and "💰 코스피 수급 (장중 잠정)" in text   # 12/21 [16]: 시장별 수급 블록


def test_four_daily_briefings_schedule():
    from kyungbun.config import load_settings
    s = load_settings()
    times = {k: (b.collect.strftime("%H:%M"), b.deadline.strftime("%H:%M")) for k, b in s.briefings.items()}
    assert times["morning"] == ("07:45", "08:30") and times["early"] == ("10:00", "10:30")
    assert times["midday"] == ("12:30", "13:00") and times["closing"] == ("16:00", "17:30")
    text = TemplateWriter().write(snap("early"), "up")
    assert "⏰ 12/7(월) 경분이 오전 장 시황 (10:00 기준)" in text


def test_ai_red_down_arrow_is_replaced():
    assert "🔻" not in finalize("• 코스피 🔻-5.01%") and "🔽-5.01%" in finalize("• 코스피 🔻-5.01%")
