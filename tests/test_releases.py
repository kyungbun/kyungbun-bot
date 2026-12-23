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


def run_at(now, items, ff=(), bars=None, texts=None):
    def fake_parse(rows, qd):
        return [dict(i, rows=[dict(r) for r in i["rows"]]) for i in items]
    orig = econcal.parse_econ
    econcal.parse_econ = fake_parse
    try:
        return releases.collect(SETTINGS, now, [], get=lambda url, d: [], ff_fetch=lambda: list(ff),
                                bars_of=bars or (lambda s: []), texts_of=lambda qs: list(texts or []))
    finally:
        econcal.parse_econ = orig


@pytest.mark.parametrize("release,first_briefing", [
    (datetime(2026, 12, 10, 4, 0, tzinfo=KST), datetime(2026, 12, 10, 7, 45, tzinfo=KST)),     # FOMC → 아침
    (datetime(2026, 12, 9, 8, 0, tzinfo=KST), datetime(2026, 12, 9, 10, 0, tzinfo=KST)),       # 한국 GDP → 10:00
    (datetime(2026, 12, 9, 10, 30, tzinfo=KST), datetime(2026, 12, 9, 12, 30, tzinfo=KST)),    # 중국 CPI → 12:30
    (datetime(2026, 12, 10, 22, 30, tzinfo=KST), datetime(2026, 12, 11, 7, 45, tzinfo=KST)),   # 미국 CPI → 다음 날 아침
])
def test_first_briefing_after_release(release, first_briefing):
    # 발표 시각 [실제: 나스닥 일정 - FOMC 12/10 04:00, 한국 GDP 12/9 08:00, 중국 CPI 12/9 10:30(=20:30 ET), 미국 CPI 12/10 22:30]
    items = [_item("미국 실업률", release, [{"actual": "4.3%", "consensus": "4.2%", "previous": "4.2%"}])]   # [임의]
    slots = [datetime.combine(first_briefing.date(), t, tzinfo=KST) for t in (time(7, 45), time(10), time(12, 30), time(16))]
    hits = [s for s in slots if run_at(s, items)[0]]
    assert first_briefing in hits and all(s >= first_briefing for s in hits)
    nxt = [s for s in slots if s > first_briefing]
    if nxt:
        assert run_at(nxt[0], items)[0] == []


# 12/9 실제 값 [실제: 나스닥 일정 12/9 12:4x 조회 - 한국 GDP 1.1%·3.5% / 예상 1.0%·3.4% / 이전 0.6%·3.7%,
#  중국 CPI 0.6%·-0.2% / 예상 0.6%·-0.2% / 이전 0.7%·0.0%, FF 'CPI y/y' 예상 0.6%]
KR_GDP = _item("한국 GDP", datetime(2026, 12, 9, 8, 0, tzinfo=KST),
               [{"actual": "1.1%", "consensus": "1.0%", "previous": "0.6%"},
                {"actual": "3.5%", "consensus": "3.4%", "previous": "3.7%"}], flag="🇰🇷")
CN_CPI = _item("중국 소비자물가지수", datetime(2026, 12, 9, 10, 30, tzinfo=KST),
               [{"actual": "0.6%", "consensus": "0.6%", "previous": "0.7%"},
                {"actual": "-0.2%", "consensus": "-0.2%", "previous": "0.0%"}], flag="🇨🇳")
FF_CN = [{"country": "CNY", "title": "CPI y/y", "forecast": "0.6%", "previous": "0.7%"}]


def test_titles_and_merged_lines():
    assert releases.title("한국 GDP", KR_GDP["kst"]) == "한국 3분기 GDP 잠정"
    assert releases.title("중국 CPI", CN_CPI["kst"]) == "중국 11월 CPI"
    assert releases.title("한국 GDP", datetime(2027, 1, 22, 8, 0, tzinfo=KST)) == "한국 4분기 GDP 속보"
    lines, missing, _ = releases.lines_for(CN_CPI, FF_CN)
    assert lines == ["중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합"] and not missing
    lines, _, _ = releases.lines_for(KR_GDP, [])          # FF 에 한국 GDP 없음 → 예상치 절댓값 작은 쪽이 전기비
    assert lines == ["한국 3분기 GDP 잠정: 전기비 1.1%(예상 1.0%) · 전년비 3.5%(예상 3.4%) → 예상 상회"]


def test_missing_actual_dropped_with_warning():
    gdp = _item("한국 GDP", KR_GDP["kst"], [dict(r, actual="") for r in KR_GDP["rows"]], flag="🇰🇷")   # 10:00 상황
    rels, warns = run_at(datetime(2026, 12, 9, 10, 0, tzinfo=KST), [gdp])
    assert any("발표치 수집 실패: 한국 3분기 GDP 잠정" in w for w in warns)
    # 12/18 [H1]: 조용히 빼지 않고 '결과 확인 못 함(이유)' 한 줄
    assert [r["lines"] for r in rels] == [["한국 3분기 GDP 잠정: 결과 확인 못 함 (발표치 출처 2곳 확인 안 됨)"]]   # 12/23 [2] 중립 이유


def test_news_fallback_needs_two_sources():
    gdp = _item("한국 GDP", KR_GDP["kst"], [dict(r, actual="") for r in KR_GDP["rows"]], flag="🇰🇷")
    # 기사 문장 [임의: 형식만], 값은 12/9 실제 발표치와 같게
    two = [("연합뉴스", "3분기 GDP 잠정치 전기 대비 1.1% 성장…전년 동기 대비 3.5%"),
           ("뉴시스", "한국은행 3분기 실질 GDP 전기 대비 1.1% 성장, 전년 동기 대비 3.5%")]
    rels, warns = run_at(datetime(2026, 12, 9, 10, 0, tzinfo=KST), [gdp], texts=two)
    assert rels[0]["lines"][0] == "한국 3분기 GDP 잠정: 전기비 1.1%(예상 1.0%) · 전년비 3.5%(예상 3.4%) → 예상 상회"
    assert any("기사 2곳 일치" in w for w in warns)
    one = two[:1]
    assert all(r.get("unconfirmed") for r in run_at(datetime(2026, 12, 9, 10, 0, tzinfo=KST), [gdp], texts=one)[0])  # 1곳뿐 → 값 안 씀
    split = [("연합뉴스", "전기 대비 1.1%"), ("뉴시스", "전기 대비 1.1%"), ("한경", "전기 대비 1.2%"), ("매경", "전기 대비 1.2%")]
    assert releases.agreed(split, releases.LABEL_RX["전기비"]) is None                             # 값이 갈리면 안 씀


def test_reaction_only_core_or_surprise():
    bars = {"^TNX": [(0, 4.1)], "NQ=F": [(0, 26500.0)], "KRW=X": [(0, 1320.0)]}   # [임의]
    now = datetime(2026, 12, 9, 12, 30, tzinfo=KST)
    base = datetime(2026, 12, 9, 7, 0, tzinfo=KST).timestamp()
    t = lambda s: [(base + i * 300, bars[s][0][1] * (1 + i * 0.0001)) for i in range(70)]   # 07:00~12:45 5분봉 [임의]
    rels, _ = run_at(now, [CN_CPI], ff=FF_CN, bars=t)
    assert rels[0]["reaction"] == ""                                  # 중국 CPI 예상 부합 → 반응 줄 없음
    rels, _ = run_at(datetime(2026, 12, 9, 10, 0, tzinfo=KST), [KR_GDP], bars=t)
    assert rels[0]["reaction"].startswith("시장 반응")                # 예상 상회 → 붙임
    assert releases.wants_reaction(releases.FOMC, ["예상 부합"])       # FOMC 는 핵심


def test_fomc_line_and_dots():
    # 예상 4.25%·이전 4.00% [실제: 나스닥 12/9 FOMC], 발표 [임의]
    it = _item(releases.FOMC, datetime(2026, 12, 10, 4, 0, tzinfo=KST),
               [{"actual": "4.25%", "consensus": "4.25%", "previous": "4.00%"}])
    assert releases.lines_for(it, [])[0] == ["FOMC 기준금리 4.00~4.25%(상단 기준 0.25%p 인상) · 예상 4.00~4.25% · 이전 3.75~4.00% → 예상 부합"]
    texts = [("연합뉴스", "연준 점도표 내년 말 금리 중간값 3.75%로 제시"), ("뉴스1", "점도표상 내년 말 기준금리 3.75%")]   # [임의]
    assert releases.dots_from_news(texts) == ("점도표 내년 말 중간값 3.75%", "점도표: 기사 2곳 일치 (뉴스1, 연합뉴스)")


def test_reaction_facts_and_missing_before():
    rel = datetime(2026, 12, 10, 22, 30, tzinfo=KST)
    now = datetime(2026, 12, 11, 7, 45, tzinfo=KST)
    t0, t1 = rel.timestamp() - 300, now.timestamp() - 300
    bars = {"^TNX": [(t0, 4.10), (t1, 4.132)], "NQ=F": [(t0, 26500.0), (t1, 26579.5)],
            "KRW=X": [(t1, 1320.0)]}                      # [임의] 원/달러는 발표 직전 값 없음 → 생략
    r = releases.reaction(rel, now, lambda s: bars[s])
    assert r == "시장 반응(발표 직전 → 07:45): 나스닥100 선물 +0.30% · 미국 10년물 +3.2bp"
    assert releases.reaction(rel, rel, lambda s: bars[s]) == ""


def test_check_blocks_advice_numbers_arrows_and_pending_words():
    line = "중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합"
    snap = {"releases": [{"lines": [line], "time": "12/9 10:30", "reaction": ""}]}
    base = f"📢 발표 결과\n• {line} (12/9 10:30 발표)\n"
    assert releases.check(base, snap) == []
    assert releases.check(base + "• 코스피가 내릴 것으로 보입니다", snap)
    assert releases.check(base + "• 지금이 매수 기회입니다", snap)
    assert any("DATA 에 없는 숫자" in f for f in releases.check(base + "• 근원 CPI는 4.1%였습니다", snap))
    assert any("화살표" in f for f in releases.check(base.replace("전월비 -0.2%", "전월비 🔽-0.2%"), snap))
    assert any("수집 전" in f for f in releases.check("• 한국 GDP 발표치 수집 전 (예상 1.0%)", {}))


def test_arrows_not_added_to_release_values():
    from kyungbun.writer import finalize
    text = finalize("📢 발표 결과\n• 중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합\n"
                    "• 시장 반응(발표 직전 → 12:30): 나스닥100 선물 -0.02%\n\n📊 지수\n• 코스피 -1.02%")
    assert "전월비 -0.2%(예상 -0.2%)" in text and "🔽-0.02%" in text and "코스피 🔽-1.02%" in text


def test_template_section():
    snap = {"kind": "midday", "as_of": "2026-12-09 12:30 KST", "weekday": "수", "basis": {"live": "12/9 12:30 기준"},
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5274.0, "change_pct": -1.02}],   # -1.02 [실제: 사용자 전달], 가격 [임의]
            "releases": [{"lines": ["중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합"],
                          "time": "12/9 10:30", "reaction": ""}]}
    text = TemplateWriter().write(snap, "down")
    assert "📢 발표 결과\n• 중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합 (12/9 10:30 발표)" in text
    assert releases.check(text, snap) == [] and validate.check_cleanliness(text) == []


def test_news_fallback_real_headlines():
    # [실제: 12/9 12:4x 구글 뉴스 제목] 명목 GDP 29.7% 는 전년비 실질 성장률이 아님 → 버림
    texts = [("CEO스코어데일리", "3분기 명목 GDP 29.7% 증가…반도체 호황에 47년 만에 최고"),
             ("머니투데이", "3분기 명목GDP 전년 동기 대비 29.7% 늘어"),
             ("이데일리", "[속보]3분기 성장률 잠정치 1.1%…속보치보다 0.1%p 높아"),
             ("뉴스1", "3분기 실질 GDP 성장률 잠정치 1.1%")]                  # 뉴스1 제목 [임의: 2곳 일치 확인용]
    assert releases.agreed(texts, releases.LABEL_RX["전년비"], near=3.4) is None
    assert releases.agreed(texts, releases.LABEL_RX["전기비"], near=1.0) == ("1.1", ["뉴스1", "이데일리"])


def test_partial_fill_shows_confirmed_only():
    gdp = _item("한국 GDP", KR_GDP["kst"], [dict(r, actual="") for r in KR_GDP["rows"]], flag="🇰🇷")
    texts = [("이데일리", "[속보]3분기 성장률 잠정치 1.1%…속보치보다 0.1%p 높아"),
             ("이투데이", "3분기 성장률 잠정치 1.1%")]             # [실제: 12/9 기사 2곳 일치 결과, 이투데이 제목 형식은 임의]
    rels, warns = run_at(datetime(2026, 12, 9, 10, 0, tzinfo=KST), [gdp], texts=texts)
    assert rels[0]["lines"] == ["한국 3분기 GDP 잠정: 전기비 1.1%(예상 1.0%) → 예상 상회"]
    assert any("일부 수집 실패" in w for w in warns)


def test_fomc_reaction_keeps_last_value_after_close():
    # 12/10 04:00 FOMC: 10년물은 04:55, 나스닥100 선물은 06:59 가 마지막 봉, 07:40 작성 [실제: 야후 5분봉 12/10 07:5x 조회 시각 구조]
    # 값: 10년물 4.973→4.937, 달러인덱스 104.730→104.576 [실제: 야후], 선물·원/달러 [임의]
    rel = datetime(2026, 12, 10, 4, 0, tzinfo=KST)
    now = datetime(2026, 12, 10, 7, 40, tzinfo=KST)
    at = lambda h, m: datetime(2026, 12, 10, h, m, tzinfo=KST).timestamp()
    bars = {"NQ=F": [(at(3, 55), 26800.0), (at(6, 59), 26934.0)], "^TNX": [(at(3, 55), 4.973), (at(4, 55), 4.937)],
            "DX-Y.NYB": [(at(3, 55), 104.730), (at(7, 35), 104.576)], "KRW=X": [(at(3, 55), 1320.0), (at(7, 35), 1324.1)]}
    r = releases.reaction(rel, now, lambda s: bars[s])
    assert r == ("시장 반응(발표 직전 → 07:40): 나스닥100 선물 +0.50%(06:59까지) · 미국 10년물 -3.6bp(04:55까지) · "
                 "달러인덱스 -0.15% · 원/달러 +4.10원")


def test_dots_count_from_real_titles():
    # [실제: 구글 뉴스 12/10 07:5x 'FOMC 점도표' 검색 제목]
    texts = [("SBS Biz", "[증시전략] 점도표상 내년에 추가 두 차례 인상…고금리 이어지나?"),
             ("블루밍비트", "연준 점도표, 내년 두 차례 인상 시사…18명 중 17명 추가 긴축 전망"),
             ("뉴스1", "워시, 연준 '점도표' 개편 예고…14년 만에 폐지 가능성")]
    assert releases.dots_from_news(texts) == ("점도표: 내년 2차례 인상 시사", "점도표: 기사 2곳 일치 (SBS Biz, 블루밍비트)")
    assert releases.dots_from_news(texts[1:]) == ("", "")                     # 1곳뿐이면 안 씀


def test_calendar_cpi_labels_fixed_order():
    # 예상·이전 [실제: 나스닥·ForexFactory 12/9 조회], 나스닥 행 순서가 바뀌어도 전년비 먼저
    ff = [{"country": "USD", "title": "CPI m/m", "forecast": "-0.1%", "previous": "0.4%"},
          {"country": "USD", "title": "CPI y/y", "forecast": "3.7%", "previous": "3.7%"}]
    for rows in ([{"consensus": "-0.1%", "previous": "0.4%"}, {"consensus": "3.7%", "previous": "3.7%"}],
                 [{"consensus": "3.7%", "previous": "3.7%"}, {"consensus": "-0.1%", "previous": "0.4%"}]):
        it = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": datetime(2026, 12, 10, 22, 30, tzinfo=KST), "rows": rows,
              "text": "x"}
        releases.label_calendar([it], ff)
        assert it["text"] == "22:30 🇺🇸 미국 소비자물가지수(CPI) (전년비 예상 3.7%·이전 3.7%, 전월비 예상 -0.1%·이전 0.4%)"
    # ForexFactory 가 비어도 (12/10 22:30 원인) 크기로 구분: 예상·이전 모두 작은 쪽이 전월비 [실제 값]
    it = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": None, "rows": rows, "text": "x"}
    releases.label_calendar([it], [])
    assert "전년비 예상 3.7%·이전 3.7%, 전월비 예상 -0.1%·이전 0.4%" in it["text"]
    # 크기로도 못 가리면 합친 숫자를 쓰지 않고 '구분 확인 필요' + 검수 경고 (12/13 요청): 둘 다 1% 미만 [임의]
    low = [{"consensus": "0.2%", "previous": "0.1%"}, {"consensus": "0.4%", "previous": "0.3%"}]
    it = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": None, "rows": low, "text": "그대로"}
    releases.label_calendar([it], [])
    assert it["text"] == "🇺🇸 미국 소비자물가지수(CPI)"        # 12/17 [G]4: 이름만 (관리자 경고는 유지)
    assert "0.2%" not in it["text"] and "값 생략" in it["calendar_warning"]


# ---- 12/10 요청 4: 아침 브리핑은 자동 속보 ② 저장값 + 미국장 하루 반응(종가 기준) ----
FOMC_K = datetime(2026, 12, 10, 4, 0, tzinfo=KST)        # [실제: 나스닥 일정 FOMC 12/10 04:00 KST]
# ② 값 [실제: 관리자 DM 12/10 04:15 - 나스닥100 선물 -0.47% · 10년물 +0.8bp · 달러인덱스 +0.38%]
STORED = {"days": {"2026-12-10": {"events": {FOMC_K.isoformat(): {"reaction": {
    "text": "📊 미국 12월 FOMC 기준금리 발표 15분 뒤 시장 (발표 직전 04:00 → 04:15)\n"
            "• 나스닥100 선물 -0.47% · 미국 10년물 +0.8bp · 달러인덱스 +0.38%"}}}}}}


def test_stored_reaction_line():
    assert releases.stored_reaction(FOMC_K, STORED) == \
        "시장 반응(발표 직전 04:00 → 04:15, 자동 속보 기준): 나스닥100 선물 -0.47% · 미국 10년물 +0.8bp · 달러인덱스 +0.38%"
    assert releases.stored_reaction(FOMC_K, {"days": {}}) == ""


def test_session_reaction_close_based():
    # 일봉 종가 [임의]: S&P500 6000 → 6024 (+0.40%), 10년물 4.150 → 4.101 (-4.9bp)
    daily = {"^GSPC": [(datetime(2026, 12, 8).date(), 6000.0), (datetime(2026, 12, 9).date(), 6024.0)],
             "^TNX": [(datetime(2026, 12, 8).date(), 4.150), (datetime(2026, 12, 9).date(), 4.101)]}
    got = releases.session_reaction(FOMC_K, datetime(2026, 12, 10, 7, 40, tzinfo=KST), lambda s: daily[s])
    assert got == "미국장 하루 반응(12/09 종가, 12/08 종가 대비): S&P500 +0.40% · 미국 10년물 -4.9bp"   # 12/23 [11]: 전일 → 실제 날짜
    # 장 마감(06:00 KST) 전이면 없음
    assert releases.session_reaction(FOMC_K, datetime(2026, 12, 10, 5, 0, tzinfo=KST), lambda s: daily[s]) == ""
    # 그날 일봉이 아직 없으면 없음
    old = {k: v[:1] for k, v in daily.items()}
    assert releases.session_reaction(FOMC_K, datetime(2026, 12, 10, 7, 40, tzinfo=KST), lambda s: old[s]) == ""


def test_collect_uses_stored_reaction_and_session(monkeypatch):
    monkeypatch.setattr(releases, "_daily_closes", lambda s: {
        "^GSPC": [(datetime(2026, 12, 8).date(), 6000.0), (datetime(2026, 12, 9).date(), 6024.0)],
        "^TNX": [(datetime(2026, 12, 8).date(), 4.150), (datetime(2026, 12, 9).date(), 4.101)]}[s])   # [임의]
    from kyungbun import flash
    flash.save_state(STORED)
    items = [_item(releases.FOMC, FOMC_K, [{"actual": "4.25%", "consensus": "4.25%", "previous": "4.00%"}])]  # [실제: 나스닥 12/10]
    out, _ = run_at(datetime(2026, 12, 10, 7, 45, tzinfo=KST), items)
    assert out[0]["reaction"].startswith("시장 반응(발표 직전 04:00 → 04:15, 자동 속보 기준)")
    assert out[0]["session"].startswith("미국장 하루 반응(12/09 종가")
    lines = releases.section_lines(out)
    text = "📢 발표 결과\n" + "\n".join(lines)
    assert releases.check(text, {"releases": out}) == []
