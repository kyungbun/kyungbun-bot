"""12/29 검토 [J] 1~7 (모의 테스트). 문장은 사용자가 전달한 12/29 초안 그대로 [실제: 사용자 전달], 숫자·종목 등 나머지는 [임의]
(값마다 표시). 종류는 docs/error_catalog.md (A·E·I·J)."""
from datetime import date

from kyungbun import josa, phrases, usnews, validate, writer
from kyungbun.sources import econcal, ffcal, yahoo
from kyungbun.writer import TemplateWriter
from kyungbun import us_collect


# ---------- [J]1 일정 응답 실패 = 확인 못 함 (E) ----------
def test_E_nasdaq_timeout_is_unconfirmed_not_empty(monkeypatch):
    def timeout(url, day, **k):
        raise TimeoutError("ReadTimeout")                                           # [실제: 12/29 07:18 나스닥 ReadTimeout]
    monkeypatch.setattr(econcal, "_get", timeout)
    ff = [{"title": "German Prelim CPI m/m", "country": "EUR", "date": "2026-12-29T08:00:00-05:00", "impact": "High"}]   # [임의] 그날 미국 지표 없음
    monkeypatch.setattr(ffcal, "fetch", lambda: ff)
    items, errs = econcal.collect(date(2026, 12, 29), date(2026, 12, 29), lambda d: True)
    assert any(e.startswith(econcal.DAY_FAILED) for e in errs) or econcal.CALENDAR_FAILED in errs
    assert not any("지표 없음으로 봄" in e for e in errs)
    assert us_collect.ff_retry(date(2026, 12, 29), fetch=lambda: ff) is None       # 보조 캘린더 0건도 '없음'이 아님


def test_E_open_line_named():
    snap = {"kind": "us_close", "as_of": "2026-12-29 07:18 KST", "weekday": "화", "us_open": {"text": "23:30 개장"},   # 옛 스냅샷 형태 [실제]
            "us_session": {"label": "간밤", "date": "12/28(월)"}, "basis": {}, "tonight_events": [], "calendar_failed": True}
    t = TemplateWriter().write(snap, "flat")
    assert "• 23:30 미국 정규장 개장\n• 일정을 불러오지 못했습니다" in t
    assert "• 23:30 개장\n" not in t


# ---------- [J]2 지수 성격 비교·수준 판단 (J) ----------
def _us(**pct):
    sym = {"spx": "^GSPC", "dji": "^DJI", "rut": "^RUT", "sox": "^SOX"}
    return {"kind": "us_close", "us_indexes": [{"symbol": sym[k], "change_pct": v} for k, v in pct.items()]}


def test_J_index_character_only_same_kind():
    snap = _us(spx=-0.30, dji=-0.20, rut=-0.80, sox=1.20)                              # 방향 [실제: 12/29 사용자 전달 'S&P500 도 하락'], 값 [임의]
    t = "🐱 경분이 한마디: 대형주와 중소형주 사이 흐름이 달랐고, 투자자들은 업종별로 움직였습니다."                   # [실제: 12/29 미국장 마감 한마디 앞부분]
    assert any("방향이 같음" in f for f in validate.check_index_character(t, snap))
    t2 = "🐱 경분이 한마디: 필라델피아 반도체는 올랐지만 러셀2000 은 내려 대형주와 중소형주가 엇갈렸습니다."          # [임의 문장]
    assert any("업종 지수" in f for f in validate.check_index_character(t2, snap))
    ok = _us(spx=0.40, dji=0.30, rut=-0.80)                                                                       # [임의]
    assert validate.check_index_character(t, ok) == []


def test_J_level_claim_banned():
    assert any(h.rule == "level_claim" for h in phrases.check("🐱 경분이 한마디: VIX 수준이 높지 않은 구간에서 매물이 나왔습니다."))   # [실제: 12/29 표현]
    assert not phrases.check("• VIX 15.43 🔺+3.10%", ("level_claim",))                                          # [임의]


# ---------- [J]3 지정학 사건은 주요 매체 1곳 이상 (J) ----------
def test_J_geopolitics_needs_major_source():
    rows = [{"title": "미국, 쿠바 공습 단행…카리브해 군사 긴장", "source": "오피니언뉴스"},                     # 매체 [실제: 12/29 아침], 제목 [임의 취지]
            {"title": "미국 쿠바 공습 단행, 군사 긴장 고조", "source": "theconnectmoney.com"}]               # [실제 매체]
    major = usnews.major_sources()
    assert "한국경제" in major and "연합뉴스" in major
    keep, dropped, warns = usnews.confirm_big_events(rows, major)
    assert len(dropped) == 2 and "주요 매체 없음" in warns[0]
    keep, dropped, _ = usnews.confirm_big_events(rows + [{"title": "미국 쿠바 공습…군사 긴장", "source": "한국경제"}], major)  # [실제: 12/29 12:30 한국경제 보도]
    assert not dropped
    # 2027-01-01 [E]3: 계약·소송 같은 지정학 밖 큰 사건도 주요 매체 1곳이 있어야 통과
    k2, d2, _ = usnews.confirm_big_events([{"title": "가나 인수 협상 결렬", "source": "오피니언뉴스"},
                                           {"title": "가나 인수 협상 결렬 공식화", "source": "뉴스로드"}], major)   # [임의]
    assert len(d2) == 2 and "주요 매체 없음" in _[0]
    assert not usnews.confirm_big_events(d2[:1] + [{**d2[1], "source": "한국경제"}], major)[1]
    snap = {"big_event_dropped": rows}
    t = "☀️ 제목\n인사\n\n📰 간밤 이슈\n• 미국의 쿠바 공습으로 군사 긴장 (오피니언뉴스)\n• 코스피 외국인 순매도 (연합뉴스)"         # 첫 줄 [실제 취지]
    out = writer.drop_unconfirmed_big(t, snap)
    assert "쿠바" not in out and "코스피 외국인" in out


# ---------- [J]4 금리 bp 는 반올림 전 값, 기준 표기 (A) ----------
def test_A_rate_bp_from_raw_value(monkeypatch):
    from kyungbun import basis
    bars = {date(2026, 12, 24): (5.0279998779296875, 5.0279998779296875)}          # [실제: 12/29 야후 ^TNX 일봉 12/24]
    r = {"symbol": "^TNX", "name": "미국 10년물 금리", "price": 5.04, "price_raw": 5.035999774932861,       # [실제: 12/28 종가 5.036, 표시 5.04]
         "market_time": 1798487993}                                                                             # [실제: 12/29 야후 시세 시각]
    basis.rebase_live([r], {"^TNX"}, lambda s: bars, rates={"^TNX"})
    assert r["change_bp"] == 0.8 and r["base_date"] == "2026-12-24"                 # 아침 +0.8bp 와 같음 (전엔 +1.2bp)
    assert writer._fmt_row(r) == "5.04% (🔺+0.8bp · 12/24(목) 미국 종가 대비)"


# ---------- [J]5 숫자 뒤 조사 (I) ----------
def test_I_particle_after_number():
    cases = {"코스피는 5,183.64을 기록": "코스피는 5,183.64를 기록",              # [실제: 12/29 초안]
             "VIX 는 15.43로 올랐습니다": "VIX 는 15.43으로 올랐습니다",           # [실제: 12/29 초안]
             "5,200을 넘었습니다": "5,200을 넘었습니다", "0.8%을 넘어": "0.8%를 넘어", "17로 마감": "17로 마감",
             "12/29을 앞두고": "12/29을 앞두고", "23:30을 지나": "23:30을 지나", "5가지 요인": "5가지 요인", "-0.5%은": "-0.5%는"}  # [임의]
    for a, b in cases.items():
        assert josa.fix(a) == b, a
    assert josa.problems("• 코스피는 5,183.64을 기록")
    assert "5,183.64를" in writer.clean("☀️ 제목\n인사\n\n🐱 경분이 한마디: 코스피는 5,183.64을 기록했습니다.")


# ---------- [J]6 특징주 이유 (J) ----------
def test_J_reason_pct_and_mention_only():
    a = "• HD현대에너지솔루션 🔺+28.60% - 태양광 수주 기대에 15% 안팎으로 상승 (한국경제)"                         # [실제: 12/29 12:30], 매체 [임의]
    assert writer.fix_reason_pcts(a) == "• HD현대에너지솔루션 🔺+28.60% - 태양광 수주 기대에 상승 (한국경제)"
    same = "• HMM 🔺+3.20% - 운임 3.20% 상승 기대 (한국경제)"                                                      # [임의]
    assert writer.fix_reason_pcts(same) == same
    b = "• LG에너지솔루션 🔺+2.10% - 마감 기사에서 강세 종목으로 언급됐습니다 (뉴스1)"                             # 이유 [실제: 12/29 마감], 숫자 [임의]
    assert writer.feature_line_problem(b) == "언급만"
    t = "🔔 마감\n인사\n\n🔥 오늘의 특징주\n" + b + "\n" + a
    out = writer.drop_bad_features(t)
    assert "LG에너지솔루션" not in out and "15%" not in out and "HD현대에너지솔루션 🔺+28.60%" in out


# ---------- [J]7 마감 내일 체크포인트 (J) ----------
def test_J_closing_checkpoint_needs_tomorrow_info():
    base = {"kind": "closing", "as_of": "2026-12-29 16:00 KST", "weekday": "화", "checkpoint_title": "내일 체크포인트",
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5183.64, "change_pct": -0.4}],              # [임의]
            "tomorrow_events": ["22:30 🇺🇸 미국 신규 실업수당 청구건수"]}                                         # [임의]
    rep = ["외국인 매도가 이어진 흐름", "장중 낙폭이 줄어든 흐름", "환율 1,440원대"]                              # [실제: 12/29 마감 세 줄 취지], 숫자 [임의]
    t = TemplateWriter().write(base, "flat", {"checkpoints": rep[:2]})
    assert "내일 체크포인트" not in t                                               # 섹션째 생략
    keep = TemplateWriter().write(base, "flat", {"checkpoints": rep[:2] + ["미국 신규 실업수당 청구건수 발표 뒤 외국인 수급"]})
    assert "👀 내일 체크포인트\n• 미국 신규 실업수당 청구건수 발표 뒤 외국인 수급" in keep and "장중 낙폭" not in keep
    bad = "🔔 마감\n인사\n\n👀 내일 체크포인트\n• 외국인 매도가 이어진 흐름\n• 22:30 미국 실업수당"
    got = validate.check_checkpoint_info(bad, base)
    assert len(got) == 1 and "외국인 매도" in got[0]
