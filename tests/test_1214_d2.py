"""12/14 [D] 5~8 (모의 테스트). 값 출처는 줄마다 [실제]/[임의]."""
from datetime import date

from kyungbun import closingctx as cc, remarks, validate
from kyungbun.closingctx import bar_extremes as REAL_BAR_EXTREMES     # conftest 가 막기 전 원본
from kyungbun.writer import one_paren

DAY = date(2026, 12, 14)


# 5) 기타법인 추정 표시, '큰' 삭제
def test_other_streak_estimated_label():
    today = {"KOSPI": {"개인(억원)": -6000.0, "외국인(억원)": -3000.0, "기관(억원)": 1000.0}}          # [임의] 기타법인 없음 → 추정
    prev = {"KOSPI": {"개인(억원)": -5000.0, "외국인(억원)": -2000.0, "기관(억원)": 500.0}}            # [임의]
    flip = {"KOSPI": {"개인(억원)": 5000.0, "외국인(억원)": 2000.0, "기관(억원)": -500.0}}             # [임의] 그 앞날은 반대 방향 (비면 일수를 못 정함)
    out = cc.other_streak(DAY, today, load={date(2026, 12, 11): prev, date(2026, 12, 10): flip}.get)
    t = out["KOSPI"]["text"]
    assert t.startswith("코스피 기타법인(추정) 2거래일 연속 순매수") and "큰" not in t and out["KOSPI"]["estimated"]


def test_flow_runs_and_turns_estimated_label():
    today = {"KOSPI": {"개인(억원)": -1200.0, "외국인(억원)": 300.0, "기관(억원)": 100.0}}             # [임의] 기타법인 추정 +800
    prev = {"KOSPI": {"개인(억원)": -900.0, "외국인(억원)": 200.0, "기관(억원)": 100.0}}               # [임의]
    runs = cc.flow_runs(DAY, today, load=lambda d: prev)
    assert any(r["text"].startswith("코스피 기타법인(추정) ") for r in runs)
    real = {"KOSPI": dict(today["KOSPI"], **{"기타법인(억원)": 800.0})}
    real_prev = {"KOSPI": dict(prev["KOSPI"], **{"기타법인(억원)": 600.0})}
    runs = cc.flow_runs(DAY, real, load=lambda d: real_prev)
    assert any(r["text"].startswith("코스피 기타법인 ") for r in runs) and not any("추정" in r["text"] for r in runs)


def test_validate_other_estimate():
    snap = {"investor_flows_intraday": {"KOSPI": {"개인(억원)": -1200.0, "외국인(억원)": 300.0, "기관(억원)": 100.0}}}   # [임의]
    assert validate.check_other_estimate("• 코스피 기타법인 3거래일 연속 순매수 흐름 (오늘 장중 +800억 잠정)", snap)
    assert validate.check_other_estimate("• 코스피 기타법인(추정) 3거래일 연속 순매수 흐름 (오늘 장중 +800억 잠정)", snap) == []
    assert validate.check_other_estimate("• 코스피 기타법인(추정) 6거래일 연속 큰 순매수", snap)          # [실제 문구: 12/14 마감 초안 '연속 큰 순매수']
    real = {"investor_flows": {"KOSPI": {"기타법인(억원)": 800.0}}}
    assert validate.check_other_estimate("• 코스피 기타법인 +800억", real) == []


# 6) 한마디 본문 중복 의심 (관찰용)
def test_body_overlap_report():
    body = "🏛 코스피 기타법인(추정) 6거래일 연속 순매수, 누적 +3조 (…)\n"                               # [임의 숫자]
    rows = [{"date": "2026-12-14", "kind": "closing", "remark": "기타법인 6거래일 연속 매수가 이어진 하루였습니다.", "body": body},  # [임의]
            {"date": "2026-12-14", "kind": "early", "remark": "업종별 차이가 큰 오전이었습니다.", "body": body}]                  # [임의]
    rep = remarks.check_report(rows)
    assert "본문 중복 의심 1" in rep.splitlines()[0] and "본문 중복 의심(관찰용, 검증 아님): 기타법인 + 6거래일" in rep


# 7) 재료·종목 중복, 재료 종목 등락률, 괄호 한 번
def test_materials_checks():
    snap = {"rankings": {"KOSDAQ 상승률 상위": [{"name": "엔키화이트햇", "change_pct": 18.2}],          # 종목 [실제: 12/14 12:30 초안], 값 [임의]
                         "KOSPI 하락률 상위": [{"name": "HMM", "change_pct": -3.2}]}}                    # 종목 [실제], 값 [임의]
    text = ("📰 오전장을 움직인 재료\n• 엔키화이트햇이 보안 수주 소식에 강세 (연합뉴스)\n• 해운 운임 하락에 HMM이 하락 (한국경제)\n\n"
            "🔥 오전 강세 종목\n• 엔키화이트햇 🔺+18.20% - 보안 수주 (연합뉴스)")                              # 문장 [임의]
    f = validate.check_materials(text, snap)
    assert any("중복: 엔키화이트햇" in x for x in f) and any("등락률 없음: HMM" in x for x in f)
    ok = "📰 오전장을 움직인 재료\n• 해운 운임 하락에 HMM 🔽-3.20% (한국경제)\n\n🔥 오전 강세 종목\n• 엔키화이트햇 🔺+18.20% - 보안 수주 (연합뉴스)"
    assert validate.check_materials(ok, snap) == []


def test_one_paren():
    s = "• 원/달러 1,330.20 (🔽-0.51%) (12/11(금) 서울 종가 대비)"        # 꼴 [실제: 12/14 12:30 초안], 1,330.20 [임의]
    assert one_paren(s) == "• 원/달러 1,330.20 🔽-0.51% (12/11(금) 서울 종가 대비)"
    week = "📊 지난주 코스피 5,064.32 (🔽-3.38%) · 코스닥 707.88 (🔽-0.49%)"   # 다른 괄호가 뒤따르지 않으면 그대로
    assert one_paren(week) == week


# 8) 장중 고저 시각: 5분봉으로 채움, 하나라도 없으면 전부 생략
def test_bar_extremes_and_all_or_none():
    # 고저·전일 종가 [실제: 12/14 네이버 integration], 5분봉 저점·고점·봉 시각 [실제: 12/14 야후 ^KS11·^KQ11 5분봉]
    ranges = {"KOSPI": {"prev_close": 5064.32, "high": 5192.72, "low": 5115.62},
              "KOSDAQ": {"prev_close": 707.88, "high": 736.87, "low": 720.87}}
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ts = lambda h, m: datetime(2026, 12, 14, h, m, tzinfo=ZoneInfo("Asia/Seoul")).timestamp()   # noqa: E731
    bars = {"^KS11": [(ts(10, 5), 5150.0, 5192.72), (ts(14, 40), 5115.62, 5130.0)],                 # 그 밖 값 [임의]
            "^KQ11": [(ts(9, 15), 720.87, 725.0), (ts(13, 5), 730.0, 736.87)]}
    ex = REAL_BAR_EXTREMES(ranges, bars_of=bars.get)
    assert ex["KOSPI"]["low"]["time"] == "14:40~14:45" and ex["KOSPI"]["high"]["time"] == "10:05~10:10"
    idx = [{"code": "KOSPI", "change_pct": 1.5}, {"code": "KOSDAQ", "change_pct": 3.2}]               # [임의]
    out = cc.intraday_path(DAY, idx, ranges, {}, {}, ex)
    assert "(14:40~14:45)" in out["KOSPI"]["text"] and "(13:05~13:10)" in out["KOSDAQ"]["text"]
    # 코스피 시각을 못 구하면(5분봉 없음) 코스닥 시각도 생략
    out = cc.intraday_path(DAY, idx, ranges, {"KOSDAQ": ex["KOSDAQ"]}, {}, {})
    assert "~" not in out["KOSPI"]["text"] + out["KOSDAQ"]["text"]
    # 5분봉 고저가 네이버와 다르면 시각 안 씀
    assert "KOSPI" not in REAL_BAR_EXTREMES({"KOSPI": ranges["KOSPI"]}, bars_of=lambda s: [(ts(9, 0), 5000.0, 5100.0)])


def test_morning_prev_close_preopen():
    from kyungbun import state
    # 금요일 종가·등락폭 [실제: 12/14 네이버 일별 시세 12/11 5,064.32, -286.77], 시세 날짜 빈 경우 [임의: 원인 가설]
    rows = [{"code": "KOSPI", "price": 5064.32, "change": -286.77, "traded_at": None}]
    assert state.prev_close_from_indexes(rows, date(2026, 12, 14)) == {"KOSPI": 5351.09}          # 예전 동작(목요일 값)
    assert state.prev_close_from_indexes(rows, date(2026, 12, 14), preopen=True) == {"KOSPI": 5064.32}
