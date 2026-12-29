"""12/21 regen 보고서(국내)·12/21 22:45 미국 프리뷰 초안 검수 반영 (K1~K7, U1~U4) - 모의 테스트.

값 표시 (CLAUDE.md 검증 원칙):
- [실제: 12/21 regen 보고서] = 사용자가 전달한 12/21 regen 보고서(아침·10:00·12:30·마감 수정 후)의 문장·숫자
- [실제: 12/21 us_pre 초안] = 사용자가 전달한 12/21 22:45 미국 프리뷰 초안의 문장·숫자
- [실제: 달력] = 2026-12 국내 휴장일(holidays.KR + 12/31) 계산 값
- [임의] = 테스트용으로 정한 값 (실제 시세 아님)
"""
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from kyungbun import closingctx, collect, regen, us_collect, validate, writer
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
FIX = Path(__file__).parent / "fixtures"
MON = date(2026, 12, 21)                                                   # 월요일 [실제: 달력]


def _fixture(kind):
    return json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))   # 픽스처 값 [임의]


# ---------- 국내 4종: 템플릿 초안이 새 검사에 걸리지 않음 (오탐 없음) ----------
def test_template_drafts_pass_new_checks_all_kr_kinds():
    for kind in ("morning", "early", "midday", "closing"):
        snap = _fixture(kind)
        snap.update(collect.trading_context(date(2026, 12, 7), kind=kind))
        text = TemplateWriter().write(snap, "flat")
        assert validate.check(text, snap) == [], kind


# ---------- K1 이번 주 거래일 ----------
def test_k1_trading_days_by_kind():
    m = collect.trading_context(MON, kind="morning")
    assert m["trading_days_this_week"]["days"] == ["12/21(월)", "12/22(화)", "12/23(수)", "12/24(목)"]   # [실제: 달력]
    assert m["trading_days_say"]["text"] == "이번 주 국내 거래일 4일 (12/21(월), 12/22(화), 12/23(수), 12/24(목))"
    assert collect.trading_context(MON, kind="early")["trading_days_say"]["key"] == "trading_days_this_week"
    for k in ("midday", "closing"):
        c = collect.trading_context(MON, kind=k)
        assert c["trading_days_say"]["text"] == "이번 주 남은 거래일 3일 (12/22(화), 12/23(수), 12/24(목))"
    wed = collect.trading_context(date(2026, 12, 23), kind="morning")
    assert wed["trading_days_say"]["text"] == "이번 주 오늘 포함 남은 거래일 2일 (12/23(수), 12/24(목))"


def test_k1_trading_days_text_vs_data():
    bad = "👀 오늘 국장 체크포인트\n• 이번 주 국내 거래일은 12/22(화), 12/23(수), 12/24(목) 3일입니다."   # [실제: 12/21 regen 보고서 아침]
    for kind in ("morning", "early"):
        snap = {"kind": kind, **collect.trading_context(MON, kind=kind)}
        assert any("4일" in f for f in validate.check_trading_days(bad, snap)), kind
        assert not validate.check_trading_days(
            "• 이번 주 국내 거래일은 12/21(월), 12/22(화), 12/23(수), 12/24(목) 4일입니다.", snap)
        assert not validate.check_trading_days("• 이번 주 남은 거래일은 내일부터 3일입니다.", snap)   # '내일부터' → 남은 목록
    for kind in ("midday", "closing"):
        snap = {"kind": kind, **collect.trading_context(MON, kind=kind)}
        assert not validate.check_trading_days(bad, snap)
        assert validate.check_trading_days("• 이번 주 남은 거래일은 나흘입니다.", snap)
    assert not validate.check_trading_days("• 외국인 5거래일 연속 순매도 (이번 주 누적)", {"kind": "closing",
                                           **collect.trading_context(MON, kind="closing")})


def test_k1_holiday_runs_and_remark_holiday():
    snap = {"kind": "morning", **collect.trading_context(MON, kind="morning")}
    t = "🐱 경분이 한마디: 12/25 성탄절에 이어 연말까지 휴장일이 연달아 있습니다."          # [실제: 12/21 regen 보고서 아침 한마디 취지]
    fails = validate.check_holiday_claims(t, snap)
    assert any("12/28, 12/29, 12/30" in f for f in fails)
    # 본문·DATA 에 없는 휴장일 (DATA 에 12/25 만 있는 경우) [임의 구성]
    only25 = {"kind": "morning", "kr_market_closures": snap["kr_market_closures"][:1]}
    rm = "🐱 경분이 한마디: 12/31 연말 휴장 전까지 거래일이 남아 있습니다."
    assert any("12/31" in f and "규칙 20" in f for f in validate.check_holiday_claims(rm, only25))
    assert not validate.check_holiday_claims("📅 12/31(목) 연말 휴장\n\n" + rm, only25)      # 본문에 있으면 통과
    assert not validate.check_holiday_claims(rm, snap)                                     # DATA 에 있으면 통과


# ---------- K2 12:30 아침 이후 달라진 점: 아침 값 ----------
def test_k2_since_morning_value_not_flagged():
    snap = {"kind": "midday", "fx": [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1338.10}],          # 지금 [임의]
            "since_morning": {"fx": {"morning": 1344.27, "now": 1338.10}}}                            # 아침 [실제: 12/21 regen 보고서 12:30]
    text = "🔄 아침 이후 달라진 점\n• 원/달러 아침 1,344.27원 → 지금 1,338.10원 (-6.17원)"
    assert validate.check_article_prices(text, snap) == []
    assert validate.check_article_prices(text.replace("1,344.27", "1,350.00"), snap)
    assert validate.check_article_prices("📊 오전장 지수\n• 환율 1,344.27원 돌파", snap)           # 다른 섹션은 그대로 대조


# ---------- K3 수급↔지수 인과 단정 ----------
def test_k3_flow_causal_whole_text():
    bad = "오전 상승은 기관 순매수 +9,934억이 이끌고 있습니다."                                  # [실제: 12/21 regen 보고서 12:30]
    for kind in ("early", "midday", "closing", "morning"):
        assert validate.check_flow_causal(f"🕧 제목\n🙂 {bad}", {"kind": kind}), kind
        assert validate.check_flow_causal(f"👀 체크포인트\n• 외국인 -4,240억 순매도 여파로 반도체 약세", {"kind": kind})
    ok = "코스피는 🔺+1.20%, 기관은 +9,934억 순매수입니다.\n💰 코스피 수급 (장중 잠정)\n• 기관 +9,934억 (3일 연속 순매수 흐름)"
    assert validate.check_flow_causal(ok, {"kind": "midday"}) == []
    assert validate.check_flow_causal("기관 순매수가 이끌었습니다.", {"kind": "us_pre"}) == []   # 미국 종류는 해당 없음


# ---------- K4 오전장 재료: 사건 없는 줄·기사 등락 숫자 ----------
def test_k4_driver_lines():
    line = "• SK 🔺+2.45%, LG이노텍 장중 4%대 강세 (재경일보)"                                  # [실제: 12/21 regen 보고서 12:30]
    text = f"📰 오전장을 움직인 재료\n{line}\n• 정부 반도체 지원책 발표 (연합뉴스)"
    fails = validate.check_driver_lines(text)
    assert len(fails) == 1 and "기사 속 등락 숫자" in fails[0]
    fails = validate.check_driver_lines("📰 오전장을 움직인 재료\n• SK 🔺+2.45%, LG이노텍 🔺+4.10% 강세 (재경일보)")  # [임의 4.10]
    assert fails and "사건 없이" in fails[0]
    out = writer.finalize(text)
    assert "LG이노텍" not in out and "정부 반도체 지원책 발표" in out                        # 발송 전 자동으로 줄 삭제
    assert validate.check_driver_lines("📰 오전장을 움직인 재료\n• HMM 🔽-3.20% - 운임 하락 (매일경제)") == []   # [임의]


# ---------- K5 마감 대형주 흐름: 다른 섹션 종목 반복 ----------
def test_k5_bigcap_excludes_other_sections():
    snap = {"kind": "closing",
            "morning_vs_close": {"semis": {"삼성전자": 2.10, "SK하이닉스": 1.50}, "text": "…"},          # [임의]
            "theme_outcome": {"names": ["LG에너지솔루션"], "lines": ["2차전지: LG에너지솔루션 마감 +3.00%"]},
            "rankings": {"KOSPI 시가총액 상위": [{"name": n, "change_pct": p} for n, p in
                                               [("삼성전자", 2.10), ("SK하이닉스", 1.50), ("LG에너지솔루션", 3.0),
                                                ("현대차", -0.80), ("셀트리온", 0.40)]]}}
    pool = closingctx.bigcap_pool(snap)
    assert pool["exclude"] == ["삼성전자", "SK하이닉스", "LG에너지솔루션"]
    assert [c["name"] for c in pool["candidates"]] == ["현대차", "셀트리온"]
    snap["bigcap"] = pool
    dup = ("🌅 아침 신호 EWY +1.00% → 마감 코스피 +1.20%, 삼성전자 +2.10%, SK하이닉스 +1.50%\n\n"
           "🏢 대형주 흐름\n• 삼성전자 🔺+2.10% · SK하이닉스 🔺+1.50%")                      # [실제 형태: 12/21 regen 보고서 마감]
    assert any("삼성전자" in f and "SK하이닉스" in f for f in validate.check_bigcap_dups(dup, snap))
    ok = dup.replace("• 삼성전자 🔺+2.10% · SK하이닉스 🔺+1.50%", "• 현대차 🔽-0.80% · 셀트리온 🔺+0.40%")
    assert validate.check_bigcap_dups(ok, snap) == []


# ---------- K6 전문가 대조 실패 → 그 사람 줄만 빼고 다시 검증 ----------
def _expert_snap():
    return {"kind": "morning", "expert_views": [
        {"firm": "A증권", "name": "이상현", "quote": "코스피는 상승 흐름을 이어갈 것으로 본다.", "source": "가신문"},  # 이름 [실제: 12/21 regen 보고서], 문장 [임의]
        {"firm": "B증권", "name": "강진혁", "quote": "반도체 업종 강세가 예상된다.", "source": "나신문"},
        {"firm": "C증권", "name": "한지영", "quote": "지수는 박스권 흐름을 보일 것이다.", "source": "다신문"}]}


def test_k6_drop_failed_expert_lines():
    snap = _expert_snap()
    text = ("☀️ 제목\n🙂 인사\n\n🎙 전문가 시각\n• A증권 이상현: 코스피 3% 상승 전망 (가신문)\n"
            "• B증권 강진혁: 반도체 업종 강세 예상 (나신문)\n• C증권 한지영: 지수는 박스권 흐름 (다신문)\n\n"
            "🐱 경분이 한마디: 문장입니다.")
    assert any("이상현" in f for f in validate.check_experts(text, snap))
    new, notes, _ = validate.drop_failed_experts(text, snap)
    assert "이상현" not in new and "강진혁" in new and "🎙 전문가 시각" in new
    assert notes == ["전문가 줄 자동 제외: 이상현 (원문에 없는 숫자 3)"]
    assert validate.check_experts(new, snap) == []
    # Claude 판정이 두 사람을 실패로 보면 둘 다 빼고, 남은 사람이 0명이면 섹션째 생략 (판정은 한 번만 호출)
    calls = []

    def judge(pairs):
        calls.append([p["name"] for p in pairs])
        return {p["name"]: {"same": False, "reason": "뜻이 다름"} for p in pairs}
    only2 = text.replace("• C증권 한지영: 지수는 박스권 흐름 (다신문)\n", "").replace("코스피 3% 상승 전망", "코스피 상승 흐름")
    new, notes, cj = validate.drop_failed_experts(only2, snap, judge)
    assert "🎙" not in new and "전문가" not in new and notes[-1] == "전문가 시각: 남은 인원 0명 → 섹션 생략"
    assert [n.split(" (")[0] for n in notes[:2]] == ["전문가 줄 자동 제외: 이상현", "전문가 줄 자동 제외: 강진혁"]
    assert validate.check_experts(new, snap, cj) == [] and len(calls) == 1


# ---------- K7 표기 ----------
def test_k7_bitcoin_basis_dated_and_matched():
    now = datetime(2026, 12, 21, 7, 45, tzinfo=KST)                      # [실제: 12/21 아침 시각]
    assert collect.btc_utc0_label(now) == "12/20 09:00 대비"              # UTC 12/20 22:45 → UTC 0시 = 12/20 09:00 KST
    snap = {"kind": "morning", "global_markets": [{"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 1.0,
                                                   "change_pct": -1.0, "vs": "12/20 09:00 대비"}]}       # [임의 가격]
    assert not validate.check_morning_basis("• 비트코인 1.00 🔽-1.00% (12/20 09:00 대비)", snap)
    assert any("DATA 와 다름" in f for f in validate.check_morning_basis(
        "• 비트코인 1.00 🔽-1.00% (한국 09:00(UTC 0시) 대비)", snap))
    old = {"kind": "morning", "as_of": "2026-12-21 07:45 KST", "global_markets": [
        {"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 1.0, "vs": "한국 09:00(UTC 0시) 대비"}]}
    regen._upgrade_1221(old, SimpleNamespace(extra_holidays=[], tz=KST), now, None)
    assert old["global_markets"][0]["vs"] == "12/20 09:00 대비"


def test_k7_ewy_dollar_and_futures_time_once():
    rows = [{"symbol": "EWY", "name": "한국 ETF(EWY)", "price": 125.38, "change_pct": 1.20, "section": "kr_open"},  # 125.38 [실제: 수정 전], 등락 [임의]
            {"symbol": "NQ=F", "name": "나스닥100 선물", "price": 26500.0, "change_pct": 0.38, "section": "kr_open",
             "vs": "휴장 전 마지막 시세 12/19(토) 06:59, 지난 금요일(12/18) 미국 정규장 마감 이후"}]      # [실제: 12/21 아침 형식]
    collect.kr_open_line_vs(rows)
    assert rows[1]["vs"] == "지난 금요일(12/18) 미국 정규장 마감 이후" and "06:59" in rows[1]["quote_note"]
    snap = {"kind": "morning", "as_of": "2026-12-21 07:45 KST", "weekday": "월", "global_markets": rows,
            "basis": {"kr_open": "EWY 12/18(금) 미국 종가 · 선물 휴장 전 마지막 시세 12/19(토) 06:59"}}
    text = TemplateWriter().write(snap, "flat")
    assert "• 한국 ETF(EWY) 125.38달러 🔺+1.20%" in text
    assert "• 나스닥100 선물 26,500.00 🔺+0.38% (지난 금요일(12/18) 미국 정규장 마감 이후)" in text
    assert validate.check_morning_basis(text, snap) == []
    head = "🇰🇷 국장 출발 신호 (EWY 12/18(금) 미국 종가 · 선물 휴장 전 마지막 시세 12/19(토) 06:59)\n"
    no_usd = head + "• 한국 ETF(EWY) 125.38 🔺+1.20%"
    assert any("달러" in f for f in validate.check_kr_open_block(no_usd, snap))
    twice = head + "• 나스닥100 선물 26,500 🔺+0.38% (휴장 전 마지막 시세 12/19(토) 06:59, 지난 금요일(12/18) 미국 정규장 마감 이후)"
    assert any("시각 중복" in f for f in validate.check_kr_open_block(twice, snap))
    weekday = ("🇰🇷 국장 출발 신호 (EWY 12/21(월) 미국 종가 · 선물 12/22 07:35)\n"
               "• 나스닥100 선물 1 🔺+0.10% (미국 정규장 마감 06:00 이후)")                       # [임의]
    assert validate.check_kr_open_block(weekday, snap) == []


def test_k7_early_semis_comparison_required():
    snap = {"kind": "early", "as_of": "2026-12-21 10:00 KST", "weekday": "월", "morning_followup": {"semis": {"sox_change_pct": 3.1, "stocks": ["삼성전자", "SK하이닉스"],
                                                            "failed": [], "session_label": "지난 금요일(12/18)"}},   # [임의 3.1]
            "watch_stocks": [{"name": "삼성전자", "change_pct": 2.58}, {"name": "SK하이닉스", "change_pct": 1.9}]}  # 2.58 [실제: 12/21 전달], 1.9 [임의]
    with_cmp = "• 삼성전자 🔺+2.58% · SK하이닉스 🔺+1.90% (지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%)"
    assert validate.check_core_theme(with_cmp, snap) == []
    fails = validate.check_core_theme("• 삼성전자 🔺+2.58% · SK하이닉스 🔺+1.90%", snap)
    assert fails and "지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%" in fails[0]
    assert with_cmp in TemplateWriter().write(snap, "flat")


def test_k7_closing_restores_same_day_us_events_from_morning(tmp_path):
    folder = tmp_path / "snapshots"
    folder.mkdir()
    morning = {"kind": "morning", "as_of": "2026-12-21 07:45 KST", "this_week_events": [     # [실제: 12/20 주간·12/21 아침 일정 형태]
        {"date": "2026-12-23", "weekday": "수", "items": ["00:00 🇺🇸 미국 소비자신뢰지수", "22:30 🇺🇸 미국 근원 PCE 물가",
                                                          "22:30 🇺🇸 미국 GDP"]},
        {"date": "2026-12-25", "weekday": "금", "items": ["🇰🇷 국내 증시 휴장 (성탄절)"]}]}
    (folder / "2026-12-21_0745_morning.json").write_text(json.dumps(morning, ensure_ascii=False), encoding="utf-8")
    snap = {"kind": "closing", "as_of": "2026-12-21 16:00 KST", "checkpoint_title": "이번 주 남은 일정",
            "tomorrow_events": [], "upcoming_key": ["12/23(수) 22:30 🇺🇸 미국 근원 PCE 물가 (D-2)"]}   # 예전 마감 스냅샷 형태
    s = SimpleNamespace(extra_holidays=[], briefings={}, tz=KST)
    regen._restore_closing_events(snap, s, MON, folder)
    assert snap["upcoming_key"] == ["12/23(수) 22:30 🇺🇸 미국 근원 PCE 물가 (D-2)", "12/23(수) 22:30 🇺🇸 미국 GDP (D-2)"]
    assert snap["tomorrow_events"] == ["12/23(수) 00:00 🇺🇸 미국 소비자신뢰지수"]
    assert snap["checkpoint_title"] == "내일 체크포인트"
    assert any("GDP" in n for n in snap["review_notes"])


# ---------- U1 미국: 일정 자체를 못 받은 '결과 확인 못 함'은 본문에 안 씀 ----------
def test_u1_unnamed_unconfirmed_goes_to_dm_only():
    from kyungbun import releases
    gen = releases.unconfirmed("실적", "미국 12/21(현지) 대형주 실적", "", "나스닥 실적 일정 응답 없음", earnings=True)  # [실제: 12/21 us_pre 초안]
    named = releases.unconfirmed("NVDA", "엔비디아 실적", "12/22 06:05경", "EPS 실제치 없음", earnings=True)          # [임의]
    keep, warns = us_collect.drop_unnamed_unconfirmed(
        [gen, named], ["실적 결과 일정 2026-12-21 응답 없음 → 본문엔 '결과 확인 못 함'"])     # [실제: 작업 환경 preview 12/22 00:27 경고]
    assert keep == [named] and "미국 12/21(현지) 대형주 실적" in warns[1]
    assert warns[0] == "실적 결과 일정 2026-12-21 응답 없음 → 미국 채널 본문엔 안 씀"
    snap = {"kind": "us_pre", "releases": [], "us_open": {"text": "23:30 개장"}}
    bad = "📢 오늘 발표\n• 미국 12/21(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음)"
    assert any("수집 실패 문구" in f for f in validate.check_us_failures(bad, snap))


# ---------- U2 미국 일정 실패: ForexFactory 재시도 → 그래도 실패면 '📅 일정 / 일정을 불러오지 못했습니다' ----------
def _cal(failed_dates=(), earn_failed=(), items=()):
    def f(settings, errors, start, end, st):
        st.update({"failed": False, "failed_dates": list(failed_dates), "earnings_failed_dates": list(earn_failed)})
        return list(items), []
    return f


def test_u2_tonight_failure_and_retry():
    now = datetime(2026, 12, 21, 22, 45, tzinfo=KST)                      # [실제: us_pre 시각]
    # 지표는 ForexFactory 가 '그날 대상 지표 없음', 실적 일정 실패 → 남은 일정 0건 [실제: 12/21 us_pre 상황]
    # 12/23 저녁 [3]: 지표 일정은 받았으므로 '일정을 불러오지 못했습니다'가 아니라 섹션 생략, 실적 실패는 DM 경고로만
    ev, failed, warns = us_collect._tonight(None, now, [], calendar_items=_cal(earn_failed=["2026-12-21"]))
    assert ev == [] and not failed and any("실적 일정" in w for w in warns)
    # 지표 실패 + ForexFactory 재시도 성공 → 실패 아님
    item = {"name": "미국 신규 실업수당", "text": "22:30 🇺🇸 미국 신규 실업수당", "flag": "🇺🇸",
            "kst": datetime(2026, 12, 21, 23, 30, tzinfo=KST), "kst_date": MON}                     # [임의]
    ev, failed, warns = us_collect._tonight(None, now, [], calendar_items=_cal(failed_dates=["2026-12-21"]),
                                            retry=lambda d: [item])
    assert ev == ["22:30 🇺🇸 미국 신규 실업수당"] and not failed and "ForexFactory 로 다시" in warns[0]
    ev, failed, _ = us_collect._tonight(None, now, [], calendar_items=_cal(failed_dates=["2026-12-21"]),
                                        retry=lambda d: None)
    assert failed
    nxt = {"name": "미국 소비자신뢰지수", "text": "00:00 🇺🇸 미국 소비자신뢰지수", "flag": "🇺🇸",           # [실제: 12/23 00:00 일정]
           "kst": datetime(2026, 12, 23, 0, 0, tzinfo=KST), "kst_date": date(2026, 12, 23)}
    assert us_collect.tonight_items([nxt], datetime(2026, 12, 22, 0, 27, tzinfo=KST)) == ["12/23(수) 00:00 🇺🇸 미국 소비자신뢰지수"]


def _us_pre_snap(events, failed):
    return {"kind": "us_pre", "as_of": "2026-12-21 22:45 KST", "weekday": "월",
            "us_open": {"text": "23:30 개장", "open_kst": "23:30", "closed": False},
            "basis": {"live": "12/21 22:45 기준", "premarket": "12/21 22:45 기준, 12/18(금) 종가 대비"},
            "us_futures": [], "us_premarket": [], "us_premarket_top": [], "releases": [],
            "tonight_events": events, "calendar_failed": failed}


def test_u2_us_pre_schedule_section():
    failed = TemplateWriter().write(_us_pre_snap([], True), "flat")
    assert "📅 일정\n• 일정을 불러오지 못했습니다" in failed and "23:30 개장" not in failed.split("\n", 1)[1]
    assert validate.check_us_failures(failed, _us_pre_snap([], True)) == []
    empty = TemplateWriter().write(_us_pre_snap([], False), "flat")
    assert "📅" not in empty                                             # 개장 시각은 제목에만
    has = TemplateWriter().write(_us_pre_snap(["12/22(화) 00:00 🇺🇸 미국 소비자신뢰지수"], False), "flat")  # [임의]
    assert "📅 오늘 밤 일정 (한국 시간, 발표 전인 것만)\n• 23:30 미국 정규장 개장\n• 12/22(화) 00:00 🇺🇸 미국 소비자신뢰지수" in has
    only_open = "🌙 제목 (개장 23:30)\n🙂 인사\n\n📅 오늘 밤 일정\n• 23:30 미국 정규장 개장"                  # [실제: 12/21 us_pre 초안 형태]
    assert any("개장 줄만" in f for f in validate.check_us_failures(only_open, _us_pre_snap([], False)))


def test_u2_us_close_keeps_open_line_with_failure():
    snap = {"kind": "us_close", "as_of": "2026-12-22 06:30 KST", "weekday": "화", "us_open": {"text": "23:30 개장"},
            "us_session": {"label": "간밤", "date": "12/21(월)"}, "basis": {}, "tonight_events": [], "calendar_failed": True}
    text = TemplateWriter().write(snap, "flat")
    assert "📅 오늘 밤 일정 (한국 시간)\n• 23:30 미국 정규장 개장\n• 일정을 불러오지 못했습니다" in text


# ---------- U3 범위 표현 ----------
def test_u3_range_claims_us_and_kr():
    pre = [("테슬라", 5.92), ("팔란티어", 5.57), ("알파벳", 4.62), ("엔비디아", 2.77)]          # [실제: 12/21 us_pre 초안 숫자]
    snap = {"kind": "us_pre", "us_premarket": [{"name": n, "change_pct": v} for n, v in pre]}
    bad = "🌙 빅테크 대부분이 2~6%대 강세입니다."                                              # [실제: 12/21 us_pre 초안 첫 인사]
    assert any("2~6%대" in f for f in validate.check_range_claims(bad, snap))
    assert validate.check_range_claims("🌙 빅테크 대부분이 2~5%대 강세입니다.", snap) == []
    assert validate.check_range_claims("테슬라가 5% 넘게 올랐습니다.", snap) == []
    assert validate.check_range_claims("엔비디아가 3% 넘게 올랐습니다.", snap)
    us_close = {"kind": "us_close", "us_watch": [{"name": "엔비디아", "change_pct": 4.65}]}           # [임의]
    assert validate.check_range_claims("엔비디아는 4%대 상승", us_close) == []
    assert validate.check_range_claims("엔비디아는 5%대 상승", us_close)
    kr = {"kind": "midday", "watch_stocks": [{"name": "삼성전자", "change_pct": 2.58}]}           # [실제: 12/21 전달]
    assert validate.check_range_claims("삼성전자가 3%대 상승했습니다.", kr)
    assert validate.check_range_claims("삼성전자가 2%대 상승했습니다.", kr) == []
    assert validate.check_range_claims("• 키움증권 한지영: 금리 4%대 유지 전망 (한국경제)", kr) == []   # 전문가·금리 수준은 대상 아님


# ---------- U4 프리마켓 기준 표기 ----------
def test_u4_premarket_basis():
    rows = [{"base_date": "2026-12-18"}, {"base_date": "2026-12-18"}]                      # 12/18(금) [실제: 12/21 us_pre 기준]
    assert us_collect.premarket_basis(rows, "12/21 22:45 기준") == "12/21 22:45 기준, 12/18(금) 종가 대비"
    notes = []
    assert us_collect.premarket_basis(rows + [{}], "12/21 22:45 기준", notes) == "12/21 22:45 기준, 직전 종가 대비"
    assert notes
    snap = _us_pre_snap([], False)
    assert any("프리마켓 기준" in f for f in validate.check_us_failures(
        "🌅 프리마켓 (프리마켓 12/21 22:45 기준)\n• 테슬라 398.29달러 🔺+1.26%", snap))           # [실제: 12/21 us_pre 초안 형식]
    assert validate.check_us_failures("🌅 프리마켓 (12/21 22:45 기준, 12/18(금) 종가 대비)\n• 테슬라 398.29달러 🔺+1.26%",
                                      snap) == []


def test_us_pre_and_close_template_pass_validation_with_new_checks():
    from tests.test_us_channel import DEPS, make_settings, quotes_at, _k
    for kind, now in (("us_close", _k(2026, 12, 18, 6, 30)), ("us_pre", _k(2026, 12, 21, 22, 45))):
        snap = us_collect.build(kind, make_settings(), now, {**DEPS, "quotes": quotes_at(now)})
        text = TemplateWriter().write(snap, "flat")
        assert validate.check(text, snap) == [], (kind, validate.check(text, snap))
    snap = us_collect.build("us_pre", make_settings(), _k(2026, 12, 21, 22, 45), DEPS)
    assert snap["basis"]["premarket"].startswith("12/21 22:45 기준, ")


def test_regen_us_pre_upgrade_applies_u1_u4_without_inventing_dates():
    from kyungbun import releases
    gen = releases.unconfirmed("실적", "미국 12/21(현지) 대형주 실적", "", "나스닥 실적 일정 응답 없음", earnings=True)  # [실제: 12/21 us_pre 초안]
    old = {"kind": "us_pre", "as_of": "2026-12-21 22:45 KST", "releases": [gen], "release_warnings": [],
           "basis": {"premarket": "프리마켓 12/21 22:45 기준"},                                     # [실제: 12/21 us_pre 초안 제목]
           "us_premarket": [{"name": "테슬라", "price": 398.29, "change_pct": 5.92}]}             # [실제: 12/21 us_pre 초안]
    now = datetime(2026, 12, 21, 22, 45, tzinfo=KST)
    regen._upgrade_1221(old, SimpleNamespace(extra_holidays=[], tz=KST), now, None)
    assert old["releases"] == [] and any("본문엔 안 씀" in w for w in old["release_warnings"])
    assert old["basis"]["premarket"] == "12/21 22:45 기준" and "기준 종가 날짜" in old["missing_values"][0]
    assert "trading_days_say" not in old                                                    # 국내 전용 값은 넣지 않음
