"""12/11 요청 A(1~9): 12/10 22:30 CPI·실업수당 자동 속보 수정 - 실제 값으로 고정.

값 표시:
- 나스닥 행(예상·이전·발표치) [실제: 나스닥 경제지표 일정 12/11 10:1x 조회]
- BLS 지수 (9월 값 포함) [실제: BLS API v1 12/11 10:1x 조회]  CUUR0000SA0 2026-11 336.040 / 2026-10 337.511 / 2025-11 324.122,
  CUSR0000SA0 337.196 / 337.476, CUUR0000SA0L1E 339.968 / 339.921 / 330.425, CUSR0000SA0L1E 340.732 / 339.900
- 기사 제목·언론사·발행 시각 [실제: 구글 뉴스 12/11 10:4x 조회]
- 노동부 193K [실제: 관리자 DM #0e98cd09], 노동부 계속 청구 문장은 [임의] (노동부 PDF 형식대로 지은 문장, 이 환경에서 403)
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from kyungbun import flash, releases

KST = ZoneInfo("Asia/Seoul")
T = datetime(2026, 12, 10, 22, 30, tzinfo=KST)                     # [실제: 나스닥 08:30 ET]
C = flash.cfg(None)


def nasdaq_raw(actual=True):
    """[실제] 12/10 미국 08:30 행 (발표치는 22:47 조회 때처럼 비울 수 있음 - 그때 비어 있었음 [실제])."""
    rows = [("Continuing Jobless Claims", "1,661K", "1,720K", "1,712K"), ("Core CPI", "0.2%", "0.2%", "0.3%"),
            ("Core CPI", "2.9%", "2.9%", "2.6%"), ("CPI", "-0.1%", "-0.1%", "0.4%"), ("CPI", "3.7%", "3.7%", "3.7%"),
            ("Initial Jobless Claims", "193K", "192K", "181K")]
    return [{"gmt": "08:30", "country": "United States", "eventName": e, "actual": a if actual else "&nbsp;",
             "consensus": c, "previous": p, "description": ""} for e, a, c, p in rows]


def group(monkeypatch, actual=True):
    monkeypatch.setattr(flash.econcal, "_get", lambda url, d: nasdaq_raw(actual))
    return {it["name"]: it for it in flash.schedule(T + timedelta(minutes=5)) if it["kst"] == T}


def bls_res():
    def series(sid, cur, prev, year_ago, sep):
        return {"seriesID": sid, "data": [{"year": "2026", "period": "M11", "value": cur},
                                          {"year": "2026", "period": "M10", "value": prev},
                                          {"year": "2026", "period": "M09", "value": sep},
                                          {"year": "2025", "period": "M11", "value": year_ago}]}
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
        series("CUUR0000SA0", "336.040", "337.511", "324.122", "336.940"),
        series("CUSR0000SA0", "337.196", "337.476", "325.063", "336.298"),
        series("CUUR0000SA0L1E", "339.968", "339.921", "330.425", "339.287"),
        series("CUSR0000SA0L1E", "340.732", "339.900", "331.043", "338.896")]}}


def art(src, title, hhmm):
    h, m = map(int, hhmm.split(":"))
    return {"source": src, "title": title, "summary": "", "published_ts": T.replace(hour=h, minute=m).timestamp()}


ARTS = [art("뉴스핌", "[속보] 미국 11월 CPI 전월비 -0.1%, 전년비 3.7%로 '예상 부합'", "22:31"),
        art("블루밍비트", "美 신규 실업수당 청구 19만3000건…예상치 소폭 상회", "22:31"),
        art("한국경제", "[속보] 美 11월 CPI 0.1% 하락…연율 3.7%상승", "22:33"),
        art("Investing.com 한국어", "미국 11월 소비자물가 전월 대비 0.1% 하락…휘발유값 급락 영향", "22:35"),
        art("머니투데이", "[속보] 미국 11월 CPI 전년비 3.7% 상승…근원 CPI 2.9% 상승", "22:35"),
        art("포쓰저널", "美 11월 소비자물가 전월비 0.1% ↓..휘발유값 급락", "22:36"),
        art("토큰포스트", "美 계속실업수당 청구 166만1000건, 예상 하회", "23:05"),
        art("서울경제", "美 신규 실업수당 청구 19만3000건…시장 전망치 소폭 상회", "22:59")]


# ---- 1) BLS 지수로 직접 계산 + 라벨 ----
def test_bls_index_calc_matches_morning_brief(monkeypatch):
    g = group(monkeypatch)
    cpi = flash.bls_source(g["미국 소비자물가지수(CPI)"], res=bls_res())
    core = flash.bls_source(g["미국 근원 소비자물가지수(CPI)"], res=bls_res())
    # 12/11 아침 발송본 [실제]: 전월비 -0.1%·전년비 3.7%, 근원 0.2%·2.9%
    assert cpi["values"] == {"전년비": "3.7%", "전월비": "-0.1%"}
    assert core["values"] == {"전년비": "2.9%", "전월비": "0.2%"}
    assert cpi["prev_values"] == {"전월비": "0.4%"} and core["prev_values"] == {"전월비": "0.3%"}   # 전달 전월비 = 나스닥 이전치


def test_labels_without_forexfactory(monkeypatch):
    """12/10 22:30 원인: ForexFactory 빈 응답 → 라벨 '' → BLS 값이 안 채워지고 G3 실패, 같은 이름 두 줄."""
    g = group(monkeypatch, actual=False)
    off = [flash.bls_source(g["미국 소비자물가지수(CPI)"], res=bls_res())]
    rows, ok = flash.rows_of(g["미국 소비자물가지수(CPI)"], [], off)
    assert ok and [r["label"] for r in rows] == ["전년비", "전월비"] and rows[0]["label_src"] == "BLS 전달 값"
    rows, ok = flash.rows_of(g["미국 근원 소비자물가지수(CPI)"], [], [])
    assert ok and [r["label"] for r in rows] == ["전년비", "전월비"] and rows[0]["label_src"].startswith("크기 추정")


# ---- 2) 기사 숫자: 발표 뒤·같은 기간·라벨 표현·부호 ----
def test_article_values_sign_and_label(monkeypatch):
    it = group(monkeypatch)["미국 소비자물가지수(CPI)"]
    assert flash.article_values(it, "전월비", "미국 11월 소비자물가 전월 대비 0.1% 하락") == ["-0.1%"]
    assert flash.article_values(it, "전월비", "美 11월 소비자물가 전월비 0.1% ↓..휘발유값 급락") == ["-0.1%"]
    assert flash.article_values(it, "전년비", "[속보] 美 11월 CPI 0.1% 하락…연율 3.7%상승") == ["3.7%"]
    assert flash.article_values(it, "전월비", "[속보] 美 11월 CPI 0.1% 하락…연율 3.7%상승") == []      # 라벨 없으면 안 씀
    core = group(monkeypatch)["미국 근원 소비자물가지수(CPI)"]
    assert flash.article_values(core, "전년비", "미국 11월 CPI 전년비 3.7% 상승…근원 CPI 2.9% 상승") == []


def test_last_year_article_not_used(monkeypatch):
    g = group(monkeypatch, actual=False)
    old = dict(ARTS[0], published_ts=(T - timedelta(days=365)).timestamp())          # [임의] 작년 같은 제목
    rows, _ = flash.rows_of(g["미국 소비자물가지수(CPI)"], [], [])
    flash.fill_from_articles(g["미국 소비자물가지수(CPI)"], rows, [old, dict(old, source="다른곳")])
    assert not any(r["actual"] for r in rows)


# ---- 3) 같은 이름 두 줄 중복 ----
def test_no_duplicate_names_when_labels_unknown(monkeypatch):
    g = group(monkeypatch, actual=False)
    it = dict(g["미국 소비자물가지수(CPI)"], rows=[{"consensus": "0.2%", "previous": "0.1%", "actual": ""},
                                                {"consensus": "0.4%", "previous": "0.3%", "actual": ""}])   # [임의] 크기로 못 가림
    res = flash.evaluate([it], T + timedelta(minutes=7), C, [], [])
    g1 = dict((g, why) for g, ok, why in res["gates"])["G1"]
    assert g1.count("미국 CPI(구분 모름, 예상 0.2%)") == 1 and g1.count("미국 CPI(구분 모름, 예상 0.4%)") == 1


# ---- 4) 실업수당 두 번째 출처 ----
def test_claims_dol_plus_one_article(monkeypatch):
    g = group(monkeypatch, actual=False)
    dol = {"source": "미국 노동부", "official": True, "indicator": flash.CLAIMS, "published_ts": T.timestamp(),
           "values": {"": "193K"}}
    res = flash.evaluate([g[flash.CLAIMS]], T + timedelta(minutes=2), C, [], [dol, ARTS[1]])
    assert res["ok"], res["gates"]
    assert "미국 신규 실업수당 청구건수 193K: 미국 노동부 + 블루밍비트" in res["gates"][0][2]


def test_claims_two_articles_without_nasdaq_or_dol(monkeypatch):
    g = group(monkeypatch, actual=False)
    res = flash.evaluate([g[flash.CLAIMS]], T + timedelta(minutes=30), C, [], [ARTS[1], ARTS[7]])
    assert res["ok"], res["gates"]
    assert res["text"].startswith("🚨 미국 신규 실업수당 청구건수(12월 5일 주간) 19만 3천 건 · 예상 19만 2천 건 · 이전 18만 1천 건 → 예상 부합")


def test_claims_article_parse():
    it = {"name": flash.CLAIMS}
    assert flash.article_values(it, "", "美 신규 실업수당 청구 19만3000건…예상치 소폭 상회") == ["193K"]
    assert flash.article_values(it, "", "지난주 미국 신규 실업수당 청구 건수 19만 3,000건으로 증가") == []   # '19만 3,000' 은 안 읽음
    assert flash.article_values(it, "", "美 신규 실업수당 19만3천건…전주보다 1만2천건 증가") == ["193K"]
    assert flash.article_values(it, flash.CONT, "美 계속실업수당 청구 166만1000건, 예상 하회") == ["1661K"]
    assert flash.article_values(it, "", "美 계속실업수당 청구 166만1000건, 예상 하회") == []


# ---- 5) 서프라이즈 허용 범위 ----
def test_surprise_tolerance():
    assert releases.surprise("193K", "192K", "미국 신규 실업수당 청구건수") == "예상 부합"      # [실제: 검수 초안]
    assert releases.surprise("193K", "194K", "미국 신규 실업수당 청구건수") == "예상 부합"      # [실제: 다른 채널 예상치]
    assert releases.surprise("199K", "192K", "미국 신규 실업수당 청구건수") == "예상 상회"      # [임의]
    assert releases.surprise("64K", "50K", "미국 비농업 고용") == "예상 부합"                   # [임의] 2만 명 안
    assert releases.surprise("75K", "50K", "미국 비농업 고용") == "예상 상회"                   # [임의]
    assert releases.surprise("3.70%", "3.7%", "미국 CPI") == "예상 부합"
    assert releases.surprise("3.8%", "3.7%", "미국 CPI") == "예상 상회"                         # [임의]
    assert releases.surprise("1,661K", "1,720K", "미국 계속 실업수당 청구건수") == "예상 하회"


def test_tolerance_from_config():
    from types import SimpleNamespace
    old = dict(releases.TOLERANCE)
    try:
        flash.cfg(SimpleNamespace(raw={"release_flash": {"surprise_tolerance": {"미국 신규 실업수당 청구건수": 0}}}))
        assert releases.surprise("193K", "192K", "미국 신규 실업수당 청구건수") == "예상 상회"
    finally:
        releases.TOLERANCE.clear()
        releases.TOLERANCE.update(old)


# ---- 6·7) 계속 청구, 기준 주간, 한국식 단위 ----
def test_continuing_claims_row_week_and_units(monkeypatch):
    g = group(monkeypatch)
    it = g[flash.CLAIMS]
    assert [r.get("event") for r in it["rows"]][-1] == "Continuing Jobless Claims"
    dol = {"source": "미국 노동부", "official": True, "indicator": flash.CLAIMS, "published_ts": T.timestamp(),
           "values": {"": "193K", flash.CONT: "1,661K"}}
    res = flash.evaluate([it], T + timedelta(minutes=2), C, [], [dol])
    assert res["ok"], res["gates"]
    assert res["text"].splitlines()[:2] == [
        "🚨 미국 신규 실업수당 청구건수(12월 5일 주간) 19만 3천 건 · 예상 19만 2천 건 · 이전 18만 1천 건 → 예상 부합",
        "🚨 미국 계속 실업수당 청구건수(11월 28일 주간) 166만 1천 건 · 예상 172만 건 · 이전 171만 2천 건 → 예상 하회"]


def test_continuing_without_second_source_does_not_block(monkeypatch):
    g = group(monkeypatch, actual=False)
    dol = {"source": "미국 노동부", "official": True, "indicator": flash.CLAIMS, "published_ts": T.timestamp(),
           "values": {"": "193K"}}
    res = flash.evaluate([g[flash.CLAIMS]], T + timedelta(minutes=2), C, [], [dol, ARTS[1]])
    assert res["ok"] and "계속" not in res["text"]
    assert "계속 청구 발표치 없음 → 본문에서 뺌" in dict((g, w) for g, _, w in res["gates"])["G2"]


def test_kr_count_and_week():
    assert flash.kr_count("193K") == "19만 3천 건" and flash.kr_count("1,661K") == "166만 1천 건"
    assert flash.kr_count("1,720K") == "172만 건" and flash.kr_count("181K") == "18만 1천 건"
    assert flash.claims_week(T) == T.date().replace(day=5) and flash.claims_week(T, flash.CONT).isoformat() == "2026-11-28"


def test_dol_continuing_regex():
    txt = ("In the week ending December 5, the advance figure for seasonally adjusted initial claims was 193,000, "
           "an increase of 12,000. The advance number for seasonally adjusted insured unemployment during the week "
           "ending November 28 was 1,661,000, a decrease of 51,000")            # [임의] 노동부 문장 형식
    assert flash.dol_claims(txt) == ("December 5", 193000)
    assert flash.dol_continuing(txt) == ("November 28", 1661000)


# ---- 8) 예상치 출처 ----
def test_consensus_source_and_warning(monkeypatch):
    g = group(monkeypatch)
    ff = [{"country": "USD", "title": "Unemployment Claims", "forecast": "192K"}]          # [실제: FF 12/10 22:50]
    res = flash.evaluate([g[flash.CLAIMS]], T + timedelta(minutes=2), C, ff, [])
    assert "미국 신규 실업수당 청구건수 나스닥 192K = ForexFactory" in res["consensus"] and not res["consensus_warn"]
    ff2 = [{"country": "USD", "title": "Unemployment Claims", "forecast": "194K"}]         # [실제: 다른 채널 예상치]
    res = flash.evaluate([g[flash.CLAIMS]], T + timedelta(minutes=2), C, ff2, [])
    assert res["consensus_warn"] and "⚠️ 미국 신규 실업수당 청구건수 나스닥 192K ≠ ForexFactory 194K" in res["consensus"]


# ---- 10) 재현: 나스닥 비고 ForexFactory 빈 응답, BLS + 노동부 + 실제 기사 ----
def test_replay_1210_with_bls_and_dol(monkeypatch):
    g = group(monkeypatch, actual=False)
    items = [g["미국 소비자물가지수(CPI)"], g["미국 근원 소비자물가지수(CPI)"], g[flash.CLAIMS]]
    off = [flash.bls_source(items[0], res=bls_res()), flash.bls_source(items[1], res=bls_res()),
           {"source": "미국 노동부", "official": True, "indicator": flash.CLAIMS, "published_ts": T.timestamp(),
            "values": {"": "193K"}}]
    res = flash.evaluate(items, T + timedelta(minutes=6), C, [], off + ARTS)
    g1 = dict((g, (ok, w)) for g, ok, w in res["gates"])["G1"]
    # 6분 안: 근원 전월비 0.2% 를 쓴 기사가 없음 (실제 기사 중 첫 '근원 0.2%' 는 22:49) → 검수 요청
    assert not g1[0] and g1[1] == "미국 근원 CPI 전월비 0.2%: 두 번째 출처(공식·기사) 없음 (BLS 1곳뿐)"
    assert "🚨 미국 11월 CPI(전월비) -0.1% · 예상 -0.1% · 이전 0.4% → 예상 부합" in res["text"]
    late = ARTS + [art("네이버 프리미엄콘텐츠", "미국 11월 소비자물가 근원 0.2%, 예상과 같았다", "22:49")]
    assert flash.evaluate(items, T + timedelta(minutes=19), C, [], off + late)["ok"]


# ---- B 11) 아침 발표 결과: 전년비·전월비 라벨 필수 ----
def test_morning_release_line_has_labels_without_ff():
    it = {"name": "미국 소비자물가지수(CPI)", "flag": "🇺🇸", "kst": T,
          "rows": [{"consensus": "-0.1%", "previous": "0.4%", "actual": "-0.1%"},
                   {"consensus": "3.7%", "previous": "3.7%", "actual": "3.7%"}]}          # [실제: 나스닥]
    lines, missing, _ = releases.lines_for(it, [], T)                                       # ForexFactory 빈 응답
    assert not missing and lines == ["미국 11월 CPI: 전년비 3.7%(예상 3.7%) · 전월비 -0.1%(예상 -0.1%) → 예상 부합"]


def test_morning_check_fails_unlabeled_values():
    rels = [{"display": "미국 CPI", "title": "미국 11월 CPI", "actuals": ["-0.1%", "3.7%"],
             "lines": ["미국 11월 CPI: 전년비 3.7%(예상 3.7%) · 전월비 -0.1%(예상 -0.1%) → 예상 부합"], "time": "12/10 22:30"}]
    bad = "📢 발표 결과\n• 미국 11월 CPI -0.1% · 3.7% (예상 부합)"                     # [실제: 12/11 아침 초안 꼴]
    assert any("라벨 없음" in f for f in releases.check(bad, {"releases": rels}))
    good = "📢 발표 결과\n• 미국 11월 CPI: 전년비 3.7% · 전월비 -0.1% → 예상 부합"
    assert not any("라벨 없음" in f for f in releases.check(good, {"releases": rels}))


# ---- B 12) 전문가 요약의 통화정책 표현 바뀜: Claude 판정이 '같음'이어도 실패 ----
def test_expert_policy_term_swap_always_checked():
    from kyungbun import validate
    snap = {"expert_views": [{"name": "서상영", "quote": "금리 인하 기대가 약화되며 기술주 중심으로 크게 하락했다"}]}  # [임의] 원문 꼴
    text = "• 미래에셋증권 서상영: 연준 긴축 기대 약화로 크게 하락했다 (뉴시스)"                    # [실제: 12/11 아침 초안 표현]
    fails = validate.check_experts(text, snap, judge=lambda pairs: {p["name"]: {"same": True} for p in pairs})
    assert any("원문에 없는 통화정책 표현(긴축)" in f for f in fails)


# ---- B 13) 같은 전문가·같은 요지 3일간 반복 금지 (문장은 [임의], 사람·날짜는 [실제: 사용자 지적 12/10 12:30 → 12/11 아침]) ----
def test_expert_same_gist_across_days():
    from datetime import date
    from kyungbun import sentlog, state, validate
    old_line = "• 키움증권 한지영: 반도체 업종 차익실현 압력이 커지며 지수 상단이 제한될 수 있다 (조선일보)"   # [임의]
    state.update(date(2026, 12, 10), sent={**sentlog.empty(), "expert_notes": [
        {"name": "한지영", "firm": "키움증권", "kind": "midday", "quote": "반도체 업종 차익실현 압력이 커지며 지수 상단이 제한될 수 있다",
         "line": old_line}]})
    recent = sentlog.recent_experts(date(2026, 12, 11))
    assert recent and recent[0]["day"] == "2026-12-10"
    snap = {"recent_experts": recent, "expert_views": [
        {"name": "한지영", "firm": "키움증권", "quote": "반도체 업종 차익실현 압력에 지수 상단이 제한될 수 있다고 말했다"},   # [임의] 같은 요지
        {"name": "이경민", "firm": "대신증권", "quote": "금리 인상 이후 외국인 수급이 관건"}]}                         # [임의]
    notes = sentlog.filter_snapshot(snap, sentlog.empty())
    assert [v["name"] for v in snap["expert_views"]] == ["이경민"] and "12-10에 같은 요지" in notes[0]
    text = "• 키움증권 한지영: 반도체 차익실현 압력에 지수 상단 제한 가능 (뉴스1)"
    assert any("같은 요지 반복" in f for f in validate.check_repeats(text, {"recent_experts": recent}))
    other = "• 키움증권 한지영: 원/달러 환율 1,500원 돌파 시 외국인 매도 확대 (뉴스1)"                          # [임의] 다른 요지
    assert not validate.check_repeats(other, {"recent_experts": recent})


# ---- B 15) 빈 섹션 생략 ----
def test_empty_section_dropped():
    from kyungbun import writer
    text = ("📅 오늘 일정\n• 등록된 일정 없음\n\n📅 내일 일정 (12/12(금))\n• 22:30 🇺🇸 미국 PPI\n• 예정된 일정 없음\n\n"
            "🗓 다가오는 주요 일정\n• 등록된 일정 없음")                                                          # [임의]
    out = writer.drop_empty_sections(text)
    assert out == "📅 내일 일정 (12/12(금))\n• 22:30 🇺🇸 미국 PPI"


# ---- C 16·17) 사이드카: 한마디 근거 검증, 발동 시 지수 블록 한 줄 ----
HALT_ROWS = [  # [실제: 구글 뉴스 12/11 10:2x 조회] 제목·언론사·시각
    ("연합뉴스", "[속보] 코스피 급락에 매도 사이드카 발동", "09:07"),
    ("Chosunbiz", "코스피, 4% 폭락 출발해 5100선…개장 7분 만에 ‘매도 사이드카’", "09:17"),
    ("자본시장뉴스", "[개장시황] 코스피 4.29% 급락…개장 7분 만에 매도 사이드카", "09:40"),
    ("메트로신문", "[속보] 코스피, 개장 7분 만에 매도 사이드카…美 ‘AI 자금난’ 충격", "08:47"),   # 장 전 시각 표기 → 제외
]


def _halt_search(q, h):
    out = []
    for src, title, hm in HALT_ROWS:
        hh, mm = map(int, hm.split(":"))
        out.append({"source": src, "title": title, "published_ts": datetime(2026, 12, 11, hh, mm, tzinfo=KST).timestamp()})
    return out if "사이드카" in q else []


def test_halts_detect_real_titles():
    from kyungbun.sources import halts
    import importlib
    real = importlib.reload(halts)                    # conftest 의 가짜 detect 대신 실제 함수
    got = real.detect(datetime(2026, 12, 11, 10, 0, tzinfo=KST), _halt_search)
    assert [h["text"] for h in got] == ["코스피 매도 사이드카 발동 (09:07)"] and "기사 3곳" in got[0]["basis"]
    one = real.detect(datetime(2026, 12, 11, 10, 0, tzinfo=KST), lambda q, h: _halt_search(q, h)[:1])
    assert one == []                                  # 1곳뿐이면 안 씀


def test_remark_event_terms_need_basis():
    from kyungbun import validate
    text = "📊 국내 지수 (10:00 기준)\n• 코스피 5,150.20 🔽-3.95%\n\n🐱 경분이 한마디: 사이드카까지 나온 아침이지만 숨 고르기 하셔도 됩니다."  # [실제: 12/11 10:00 한마디 표현, 지수는 임의]
    assert any("한마디 사건 용어 '사이드카'" in f for f in validate.check_remark_events(text, {}))
    halts_ = [{"market": "코스피", "kind": "매도 사이드카", "time": "09:07", "text": "코스피 매도 사이드카 발동 (09:07)"}]
    fails = validate.check_remark_events(text, {"market_halts": halts_})
    assert fails == ["시장 조치 누락: 코스피 매도 사이드카 발동 (09:07) (수집 데이터에 있음, 지수 블록에 한 줄)"]
    ok = text.replace("🔽-3.95%\n", "🔽-3.95%\n• 코스피 매도 사이드카 발동 (09:07)\n")
    assert validate.check_remark_events(ok, {"market_halts": halts_}) == []


def test_alert_context_has_halt_line():
    from kyungbun import alerts
    ev = {"code": "KOSPI", "dir": -1, "name": "코스피", "change_pct": -4.1, "price": 5150.0}              # [임의] 지수
    lines = alerts.context_lines(ev, {"halts": [{"market": "코스피", "text": "코스피 매도 사이드카 발동 (09:07)"},
                                                {"market": "코스닥", "text": "코스닥 매도 사이드카 발동 (09:20)"}]})  # 코스닥 줄 [임의]
    assert lines == ["• 코스피 매도 사이드카 발동 (09:07)"]


# ---- C 18) 장중 'N거래일 연속 흐름' ----
def test_flow_runs_intraday():
    from datetime import date
    from kyungbun import closingctx
    # 전 거래일 마감 외국인 [실제: 12/7~12/10 마감시황 값], 오늘 장중 값 [임의]
    closes = {date(2026, 12, 10): -4628, date(2026, 12, 9): -9219, date(2026, 12, 8): -10048, date(2026, 12, 7): -5863}
    load = lambda d: {"KOSPI": {"외국인(억원)": closes[d], "기관(억원)": 100, "개인(억원)": 100}} if d in closes else {}  # noqa: E731
    runs = closingctx.flow_runs(date(2026, 12, 11), {"KOSPI": {"외국인(억원)": -2345, "기관(억원)": 50, "개인(억원)": 2300}},
                                load=load)
    fr = [r for r in runs if r["actor"] == "외국인"]
    assert fr and fr[0]["text"] == "코스피 외국인 5거래일 연속 순매도 흐름 (오늘 장중 -2,345억 잠정, 확정은 마감 기준)"
    flip = closingctx.flow_runs(date(2026, 12, 11), {"KOSPI": {"외국인(억원)": 661, "기관(억원)": 0, "개인(억원)": 0}}, load=load)
    assert not [r for r in flip if r["actor"] == "외국인"]          # 방향이 바뀌면 flow_turns 몫
