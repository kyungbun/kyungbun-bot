"""12/28 검토 [I] 1~7 (모의 테스트). 문장은 사용자가 전달한 12/28 07:45·10:00·16:00 초안 그대로 [실제: 사용자 전달],
숫자·종목 등 나머지 값은 [임의]. 종류는 docs/error_catalog.md (C·E·F·H·I·J)."""
from kyungbun import phrases, usnews, validate, writer
from kyungbun.sources import news
from kyungbun.writer import TemplateWriter

HEAD = "☀️ 12/28 경분이 아침 브리핑\n인사입니다.\n\n"


# ---------- [I]1 큰 사건 2곳 규칙: 지정학 (J) ----------
def test_J_geopolitics_needs_two_sources():
    one = [{"title": "[오늘 증시 전망] 백악관 '대만 공격 불가피' 경고에 5,200선 시험대", "source": "연합뉴스"},    # 제목 [실제: 12/28 구글 뉴스], 매체 [임의]
           {"title": "코스피 외국인 순매도", "source": "뉴스1"}]                                                     # [임의]
    keep, dropped, warns = usnews.confirm_big_events(one)
    assert len(dropped) == 1 and "지정학" in warns[0]
    two = one + [{"title": "트럼프 \"중국 대만 공격 불가피\" 경고…반도체 수출통제법", "source": "한국경제"}]          # [실제: 12/28 구글 뉴스 제목 취지]
    keep, dropped, _ = usnews.confirm_big_events(two)
    assert not dropped
    assert usnews._big("사이버공격으로 개인정보 유출") == set() and usnews._big("공격적인 투자") == set()            # [임의]
    snap = {"big_event_dropped": [one[0]]}
    assert usnews.check_big_events("• 백악관의 '대만 공격 불가피' 경고 (톱뉴스)", snap)                            # [실제: 12/28 아침 초안]


def test_J_topnews_excluded_source():
    # 톱뉴스 = seoultopnews.kr: 드라마 시청률·날씨·구청 보도자료를 함께 내는 종합 매체 [실제: 12/28 구글 뉴스 검색]
    assert news.excluded_source("톱뉴스", "https://www.seoultopnews.kr/news/1")
    assert news.excluded_source("호주 톱뉴스", "https://www.topdigital.com.au/x")
    assert news.excluded_source("톱스타뉴스")
    assert not news.excluded_source("연합뉴스", "https://www.yna.co.kr/x")
    assert any("제외 매체 인용: (톱뉴스)" in f for f in validate.check_night_futures(HEAD + "👀 오늘 체크포인트\n• 대만 공격 경고 (톱뉴스)", {}))


# ---------- [I]2 규칙 설명 메타 문장 (H) ----------
def test_H_meta_sentences_fail_everywhere():
    bad = [
        "🐱 경분이 한마디: 두 숫자는 기준 시점이 달라 방향을 맞붙여 보기 어렵고, 오늘 코스피 시가는 별도로 확인되는 값이 더 정확합니다.",  # [실제: 12/28 아침]
        "• 미국 선물과 EWY 는 기준이 달라 비교하기 어렵습니다.",                                                          # [임의 문장]
        "• 반도체 강세가 이어질지는 별도 확인이 필요합니다.",                                                            # [임의 문장]
    ]
    for ln in bad:
        assert any(h.rule == "meta_compare" for h in phrases.check(ln)), ln
    ok = ["• 한 연구원은 \"방향을 단정하기 어렵다\"고 말했습니다 (연합뉴스)", "• 코스피 🔺+0.30% (12/24(목) 서울 종가 대비)"]   # [임의]
    for ln in ok:
        assert not phrases.check(ln, ("meta_compare",)), ln


# ---------- [I]3 체크포인트 줄마다 숫자·일정·종목 (J) ----------
def test_J_checkpoint_line_needs_info():
    snap = {"kr_movers": [{"name": "셀트리온", "change_pct": 2.1}]}                                                     # [임의]
    t = HEAD + "🇰🇷 오늘 국장 체크포인트\n• 오늘은 이번 주 거래일 범위 밖의 일정도 함께 보입니다.\n" \
               "• 22:30 미국 GDP 발표\n• 셀트리온 수급 흐름\n• 원/달러 1,440원 위에서 외국인 수급"                       # 첫 줄 [실제: 12/28 아침], 나머지 [임의]
    got = validate.check_checkpoint_info(t, snap)
    assert len(got) == 1 and "범위 밖의 일정" in got[0]


# ---------- [I]4 기타법인(추정) 자동 (C) ----------
def test_C_other_estimate_fixed_automatically():
    snap = {"kind": "early", "investor_flows_intraday": {"KOSPI": {"외국인(억원)": -500, "기관(억원)": 300, "개인(억원)": 200,
                                                                   "기타법인(억원)": None}}}                               # [임의]
    t = "⏰ 12/28 경분이 오전 장 시황 (10:00 기준)\n인사\n\n🐱 경분이 한마디: 기타법인 +120억 순매수가 눈에 띕니다."         # [임의]
    assert validate.check_other_estimate(t, snap)
    fixed = writer.finalize(t, snap)
    assert "기타법인(추정) +120억" in fixed and not validate.check_other_estimate(fixed, snap)
    real = {"kind": "early", "investor_flows_intraday": {"KOSPI": {"기타법인(억원)": 120}}}                                 # [임의] 실제 값 있으면 그대로
    assert "기타법인 +120억" in writer.finalize(t, real)


# ---------- [I]5 마감 '이번 주 남은 일정' (E) ----------
def _closing(**kw):
    return {"kind": "closing", "as_of": "2026-12-28 16:00 KST", "weekday": "월",
            "kr_indexes": [{"code": "KOSPI", "name": "코스피", "price": 5200.0, "change_pct": 0.5}],                      # [임의]
            "checkpoint_title": "이번 주 남은 일정", "upcoming_key": ["12/31(목) 연말 휴장 D-3"], **kw}                  # [실제: 12/31 휴장], D-3 [임의 표기]


def test_E_week_rest_section_omitted_when_only_holiday_or_dup():
    slots_ = {"checkpoints": ["반도체 규제 해석이 엇갈렸습니다.", "장중 흐름은 오후에 약해졌습니다.", "환율과 선물은 그대로입니다."]}  # [실제: 12/28 마감 취지]
    assert writer.week_rest_lines(_closing()) == []
    assert writer.week_rest_lines(_closing(week_rest_events=["12/31(목) 연말 휴장"])) == []
    assert writer.week_rest_lines(_closing(week_rest_events=["12/31(목) 연말 휴장 D-3", "12/30(수) 22:30 🇺🇸 실업수당"])) \
        == ["12/30(수) 22:30 🇺🇸 실업수당"]                                                                            # [임의]
    t = TemplateWriter().write(_closing(), "flat")
    assert "이번 주 남은 일정" not in t and "반도체 규제" not in t
    _ = slots_


def test_E_schedule_section_rejects_non_schedule_lines():
    bad = "🔔 마감\n인사\n\n👀 이번 주 남은 일정\n• 반도체 규제 해석이 엇갈렸습니다.\n• 12/30(수) 22:30 실업수당"             # 첫 줄 [실제 취지], 둘째 [임의]
    got = validate.check_schedule_lines(bad)
    assert len(got) == 1 and "반도체 규제" in got[0]
    ok = "🔔 마감\n인사\n\n⏳ 다가오는 주요 일정\n• 12/31(목) 연말 휴장\n\n📅 다음 주 주요 일정\n• 확인된 주요 일정이 없습니다"
    assert validate.check_schedule_lines(ok) == []
    assert validate.check_schedule_lines("🔔 마감\n인사\n\n👀 내일 체크포인트\n• 반도체 규제 해석") == []          # 체크포인트는 다른 검사


# ---------- [I]6 괄호 (I) ----------
def test_I_parens_fixed_and_checked():
    a = "• 지난 거래일(지난 목요일(12/24)) 코스피는 5,100선이었습니다."                                                 # 괄호 [실제: 12/28 아침], 숫자 [임의]
    b = "• 원/달러 1,440.50원 🔺+0.20% (12/24(목) 서울 종가 대비) (12/28 16:00 기준)"                                    # 괄호 [실제: 12/28 마감], 숫자 [임의]
    assert {h.rule for h in phrases.check(a)} >= {"paren_nest"} and {h.rule for h in phrases.check(b)} >= {"paren_double"}
    fa, fb = writer.fix_parens(a), writer.fix_parens(b)
    assert "지난 목요일(12/24) 코스피" in fa and "거래일(" not in fa
    assert fb.endswith("(12/24(목) 서울 종가 대비 · 12/28 16:00 기준)")
    assert not phrases.check(fa, ("paren_nest", "paren_double")) and not phrases.check(fb, ("paren_nest", "paren_double"))
    keep = "• 삼성전자 🔺+2.58% (지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%)"                                         # 코드가 만드는 기준 문구 [임의 값]
    assert writer.fix_parens(keep) == keep and not phrases.check(keep, ("paren_nest", "paren_double"))


# ---------- [I]7 특징주 (F·J) ----------
def test_F_feature_dup_with_morning_signal_dropped():
    t = ("🔔 마감\n인사\n\n🌅 아침 신호 대비\n• 삼성전자 🔺+1.20% · SK하이닉스 🔺+2.10%\n\n"
         "🔥 오늘의 특징주\n• 삼성전자 🔺+1.20% - 반도체 수출통제 완화 기대 (연합뉴스)\n• SK하이닉스 🔺+2.10% - HBM 공급 기대 (뉴스1)\n"
         "• HMM 🔺+3.20% - 운임 상승 기대 (한국경제)")                                                                 # 종목 [실제: 12/28 마감], 숫자·이유 [임의]
    out = writer.drop_feature_dups(t)
    feat = out.split("특징주")[1]
    assert "삼성전자" not in feat and "SK하이닉스" not in feat and "HMM" in feat
    assert "삼성전자 🔺+1.20% ·" in out


def test_J_price_only_reason_dropped():
    assert writer.feature_line_problem("• 셀트리온 🔺+3.26% - 22만2000원을 기록 (머니투데이)") == "가격 서술"           # 이유 [실제: 12/28 마감], 등락 [임의]
    assert writer.feature_line_problem("• 셀트리온 🔺+3.26% - 장중 22만 2,000원까지 올라 (머니투데이)") == "가격 서술"
    assert writer.feature_line_problem("• 셀트리온 🔺+3.26% - 미국 바이오시밀러 허가 기대 (머니투데이)") == ""            # [임의]
    t = "🔔 마감\n인사\n\n🔥 오늘의 특징주\n• 셀트리온 🔺+3.26% - 22만2000원을 기록 (머니투데이)\n• HMM 🔺+3.20% - 운임 상승 기대 (한국경제)"
    assert "셀트리온" not in writer.drop_bad_features(t)
