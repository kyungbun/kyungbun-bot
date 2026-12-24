"""숫자의 쓰임 판정(numuse)과 그것을 쓰는 문장 검사: 맞는 문장은 확실한 판정 없음, 틀린 문장은 계속 ❌ 또는 ⚠️. 명령은 언제나 없음. 모의 테스트.
문장은 모두 [임의]. 사례 원문의 값(127.34·-0.05·9,831.26·-2.91·PER 3.5배·'거래일은 24일 하루'·'선물 12/21 07:45'·13:55)은 텔레그램 초안 12/21~12/24 에서 옴."""
from datetime import date

import pytest

from kyungbun import invariants, numuse, validate
from kyungbun.sources import experts
from tests.test_stabilize_cases import HM, US4, _fut, at, bare, us_row

D22, D23 = date(2026, 12, 22), date(2026, 12, 23)
CLOSES = {("EWY", D23): 127.34, ("EWY", D22): 124.61, ("^SOX", D23): 9831.26, ("^SOX", D22): 9662.63}
MORNING = {"global_markets": [us_row(*x) for x in US4 if x[0] in ("EWY", "^SOX")]}
FUT = {"us_futures": [_fut(at("2026-12-23", "15:50"))]}

# B 아침 등락률 · J 밸류에이션 · E 거래일 수 · K 시각
RIGHT = {
    "B": (
        "이번 주 필라델피아 반도체 +4.10% 상승", "지난주 EWY +4.10%", "올해 필라델피아 반도체 🔺+42.00%", "프리마켓 EWY +0.50%", "12/22(화) EWY 🔽-2.20%", "EWY는 이번 주 +4.10%",
        "필라델피아 반도체 이번 주 🔺+4.10%", "한 달간 필라델피아 반도체는 +12.30% 올랐습니다", "최근 3개월 EWY 수익률 +15.20%", "EWY +4.10%로 한 주를 마쳤습니다", "필라델피아 반도체 +4.10%(이번 주)",
        "이번 주 EWY +4.10%, 필라델피아 반도체 +5.20%", "12/18(금) 필라델피아 반도체는 -1.20%였습니다", "연초 이후 EWY는 +61.30%", "EWY 127.34달러(52주 고점 대비 -8.10%)",
        "전주 대비 EWY +3.30%", "11월 필라델피아 반도체 +9.80%", "EWY가 5거래일 동안 +6.20%", "필라델피아 반도체 +4.10% 주간 상승", "간밤 필라델피아 반도체 🔺+1.75% 마감", "아침 신호 EWY 🔺+2.19%",
        "개장 전 거래에서 EWY +0.30%", "지난 21일 EWY -1.90%", "12/21~12/23 필라델피아 반도체 +3.00%", "주간으로 EWY +4.10% 상승", "성탄절 이후 EWY +1.10%",
        "지난해 필라델피아 반도체 +38.00%", "EWY 5일 연속 상승, 이 기간 +6.10%", "사상 최고를 찍은 뒤 EWY +3.30%", "EWY는 엔비디아 +1.20%에 못 미쳤습니다",),
    "J": (
        "코스피 PER이 1년 새 1.5배로 뛰었다", "코스피 PER이 1.5배로 높아졌다", "코스피 PER이 2배로 늘었다", "코스피 PER이 과거 평균보다 1.2배 높다", "PER 기준 코스피는 미국의 0.5배",
        "코스피 PER은 10년 평균 대비 0.8배", "코스피 PER이 석 달 만에 1.3배로 불어났다", "코스피 PER은 10.2배", "코스피 PBR 0.9배", "코스닥 PER은 대형주 PER의 2배", "코스피 PER이 3년 전의 1.4배 수준",
        "코스피 PER은 낮고 거래대금은 3배 늘었다", "나스닥 PER은 S&P500의 1.3배", "코스피 PER이 1.4배가량 올라", "코스피 PER 상승률이 이익 증가율의 2배", "코스피 PER 12배, 이익은 3배 증가",
        "코스피 PER이 두 달 사이 1.2배 커졌다", "코스피 PER은 신흥국 평균에 비해 1.1배", "코스피 PER이 저점보다 1.6배 비싸졌다", "코스피 PER은 업계 평균 수준의 1.2배", "코스피 PER이 역사적 평균의 1.1배까지 올라왔다",
        "코스피 PER이 1.5배 상승했다",),
    "E": (
        "12월 거래일 21일 중 13일 상승했습니다", "한 달 거래일 20일 평균보다 거래대금이 많습니다", "거래일 하루 평균 거래대금은 10조원", "상장 후 거래일 3일 내내 올랐습니다", "거래일 기준 3일 만에 반등했습니다",
        "코스피가 5거래일 만에 올랐습니다", "거래일이라 29일에 수급이 몰릴 수 있습니다", "이달 거래일 15일 중 9일이 상승이었습니다", "최근 거래일 5일 가운데 4일 순매도", "오른 거래일은 3일이었습니다", "직전 거래일은 24일입니다",
        "다음 거래일은 28일입니다", "매 거래일 하루 1조원씩 샀습니다", "거래일마다 하루 평균 5천억원", "올해 남은 거래일은 4일", "이번 주 남은 거래일은 이틀입니다", "거래일로 따지면 사흘 만의 반등", "외국인은 12거래일 연속 순매도",
        "12월 거래일은 21일입니다", "거래일 20일 이동평균선을 회복했습니다", "하락한 거래일은 이틀뿐이었습니다", "지난 10거래일 중 하루만 올랐습니다", "배당락 전 거래일인 28일까지 사야 합니다", "거래일 하루에 1조원 넘게 거래됐습니다",
        "신용융자 상환은 거래일 이틀 뒤입니다", "결제는 거래일 기준 이틀 뒤에 이뤄집니다",),
    "K": (
        "22:30 지표 결과 전까지 나스닥100 선물은 보합권입니다", "나스닥100 선물은 밤 10:30 PCE 결과에 따라 움직일 수 있습니다", "나스닥100 선물은 오전 09:00 이후 오름폭을 키웠습니다",
        "22:30 PCE 발표를 앞두고 나스닥100 선물 보합", "나스닥100 선물 +0.38% (15:50 시세)", "15:50 나스닥100 선물 보합", "나스닥100 선물은 23:30 개장을 앞두고 보합",
        "나스닥100 선물은 13:00부터 오르기 시작했습니다", "나스닥100 선물이 10:20 저점을 찍고 반등했습니다", "나스닥100 선물, 22:30 실업수당 결과 대기", "오늘 밤 22:30 PCE가 나스닥100 선물의 관건입니다",
        "나스닥100 선물은 12:30 브리핑 때보다 올랐습니다", "나스닥100 선물은 장중 11:10까지 내렸습니다", "시장 반응(발표 직전 → 07:40): 나스닥100 선물 +0.50%(06:59까지)",
        "나스닥100 선물은 국내 마감 15:30 뒤 상승 전환", "04:00 FOMC 결과 뒤 나스닥100 선물 상승", "나스닥100 선물은 07:00~08:00 거래를 쉽니다", "S&P500 선물은 22:30 GDP 발표에 주목합니다",
        "나스닥100 선물이 09:00 국내 개장과 함께 밀렸습니다", "22:30에 나오는 GDP를 앞두고 나스닥100 선물 관망", "나스닥100 선물 26,500.00 🔺+0.38% · 22:30 근원 PCE",),
}
WRONG = {
    "B": (
        "필라델피아 반도체 9,831.26 🔽-2.91%", "간밤 필라델피아 반도체 -2.91%", "아침 필라델피아 반도체 -2.91%", "12/23 필라델피아 반도체 -2.91%",
        "아침 신호 EWY -0.05% · 필라델피아 반도체 -2.91% → 마감 코스피 +0.30%", "EWY 🔽-0.05%(하락 신호) → 코스피는 상승",
        "삼성전자 +0.72% (간밤 필라델피아 반도체 🔽-2.91%)", "간밤 급락한 필라델피아 반도체 -2.91%", "필라델피아 반도체가 -2.91% 내린 영향", "약세였던 필반 -2.91%", "간밤 필라델피아 반도체 -2.80%",
        "EWY 127.34달러 🔽-0.15%",),
    "J": (
        "코스피 12개월 선행 PER은 3.5배", "코스피 PER이 3.5배로 낮다", "코스피 PER은 3.5배다", "코스피 PER 3.5배 수준", "코스피의 12개월 선행 PER이 3.5배에 불과하다",
        "코스피 PER은 과거 평균보다 낮은 3.5배", "코스닥 PBR 12배", "PBR 0.2배까지 내려온 코스피", "코스피 PER은 3.5배로 저평가 상태", "코스피 PER 3.5배는 역사적 저점", "코스피 PER은 3.5배까지 떨어졌다",
        "코스피 PER은 현재 3.5배로 평가된다", "코스피 PER은 3.5배, 이익은 증가", "코스피 PER은 3.5배로 역사적 저점", "코스피 PER이 3.5배여서 싸다",),
    "E": (
        "두 지표 결과가 국내 장에 반영될 수 있는 거래일은 24일 하루입니다.", "거래일은 24일 하루", "남은 거래일은 이틀", "거래일이 2일밖에 남지 않았습니다", "남은 거래일은 24일까지 이틀입니다",
        "반영될 거래일은 12/24(목) 하루뿐입니다", "거래일이 이제 이틀 남았습니다", "하루뿐인 거래일입니다", "거래일 기준 3일 남았습니다", "25일 연말 휴장 전에 반영될 거래일은 24일 하루입니다.",
        "국내 장에 반영될 거래일은 24일 하루여서 변동성이 큽니다", "성탄절 전 거래일은 24일 하루입니다",),
    "K": (
        "나스닥100 선물 26,500.00 🔺+0.38% (13:55 시세)", "국장 출발 신호 (EWY 12/18 미국 종가 · 선물 12/21 07:45)", "16:00 나스닥100 선물 보합", "나스닥100 선물 13:55 26,500.00",
        "나스닥100 선물 16:00 -0.64% → 22:45 -1.41%", "나스닥100 선물 +0.38% (13:55)", "나스닥100 선물 13:55 시세, PCE 발표 앞두고 보합", "13:55 현재 나스닥100 선물은 +0.38%",
        "22:45 나스닥100 선물은 -1.41%입니다",),
}


def text(line, head="📰 재료"):
    return f"🔔 제목\n인사입니다.\n\n{head}\n• {line}"


def judge(cls, line, kind="closing"):
    """(쓰임이 확실하다고 본 사유, 명령) 그 검사만. 등급(❌/⚠️)은 checks 가 정하므로 여기서는 '확실하지 않음' 표시가 없는 것을 셈."""
    snap = bare(kind, "2026-12-23", **FUT)
    sure = lambda ws: [w for w in ws if "확실하지 않" not in w and "쓰임 모름" not in w]                      # noqa: E731
    if cls == "E":
        return sure(validate.check_day_scope(text(line))), []
    if cls == "K":
        return sure(validate.check_futures_times(text(line), snap) + validate.check_futures_times(text(line), snap, "warn")), []
    got = [f for f in invariants.check(text(line), bare(kind), closes=lambda s, d: CLOSES.get((s, d)), morning=MORNING) if f.cls == cls]
    return sure([f.why for f in got]), [f.command for f in got if f.command]


@pytest.mark.parametrize("cls,line", [(c, s) for c, v in RIGHT.items() for s in v])
def test_right_sentence_has_no_fail_and_no_command(cls, line):
    for kind in ("early", "midday", "closing"):
        assert judge(cls, line, kind) == ([], []), kind


@pytest.mark.parametrize("cls,line", [(c, s) for c, v in WRONG.items() for s in v])
def test_wrong_sentence_still_fails(cls, line):
    """❌ 또는 ⚠️ 로 검수 요청에 뜨고, 명령은 없음."""
    for kind in ("early", "midday", "closing"):
        why, cmds = judge(cls, line, kind)
        assert why and not cmds, kind


# ---------- 세 번째 검토의 남은 문제 1~4 (review3 원문). 값은 그 문장 속 값, 문장은 [임의] ----------
def everything(line, kind, cls, head="📰 재료"):
    """그 종류의 (❌, ⚠️, 명령) 전부. 데이터: 12/24 의 맞는 아침 값과 S&P500 줄."""
    spx = {**us_row(*US4[0]), "prev_close": 7318.07, "base_date": "2026-12-22", "change_pct": 0.82}
    snap = bare(kind, global_markets=[spx], us_futures=[_fut(at("2026-12-24", HM[kind]))])
    got = [f for f in invariants.check(text(line, head), snap, closes=lambda s, d: CLOSES.get((s, d)), morning=MORNING) + validate.text_findings(text(line, head), snap)
           if f.cls == cls]
    return [f.why for f in got if f.level == "fail"], [f.why for f in got if f.level == "warn"], [f.command for f in got if f.command]


LEFT1 = ("어제 아침 EWY +3.53%에 이어 이틀째 상승", "12/8 아침 EWY -2.65% 때와 닮았습니다", "아침 EWY -2.65%였던 12/8에도 코스피는 +2.00% 올랐습니다",
         "지난 금요일 아침 필라델피아 반도체 +3.10%", "전날 아침 EWY -2.20%와 달리", "지난주 화요일 아침 EWY -2.65%", "12/8 새벽 필라델피아 반도체 -3.96%",
         "간밤까지 이틀간 EWY +4.10%")
LEFT1_A = ("간밤까지 이틀간 S&P500 7,378.44 🔺+1.22%", "S&P500 7,378.44 🔺+1.22% (이틀 합계)")
LEFT3 = ("12/30 폐장까지 남은 거래일은 4일입니다", "연말 폐장까지 남은 거래일은 나흘입니다", "12월 남은 거래일은 4일입니다", "배당락 전까지 남은 거래일은 이틀입니다")
LEFT4 = (("K", "나스닥100 선물은 09:00 -0.20%에서 플러스로 돌아섰습니다"), ("K", "나스닥100 선물 09:00 → 지금 +0.10%"), ("J", "코스피 PER은 S&P500의 절반인 0.5배 수준"))


@pytest.mark.parametrize("cls,line", [("B", s) for s in LEFT1] + [("A", s) for s in LEFT1_A] + [("E", s) for s in LEFT3] + list(LEFT4))
def test_review3_right_sentences(cls, line):
    for kind in HM:
        fails, _, cmds = everything(line, kind, cls)
        assert (fails, cmds) == ([], []), (kind, fails, cmds)


@pytest.mark.parametrize("line", ["아침 EWY -0.05%였던 12/8에도", "12/8 아침 EWY -0.05%", "어제 아침 EWY -0.05%"])
def test_reused_value_does_not_override_other_day(line):
    """앞 브리핑의 틀린 값(-0.05)과 글자가 같아도, 다른 날을 말하면 확실하다고 하지 않음."""
    for kind in ("early", "midday", "closing"):
        fails, warns, cmds = everything(line, kind, "B")
        assert not fails and warns and not cmds


@pytest.mark.parametrize("cls,line", [("B", "이번 주 부진 속에 간밤 EWY -0.05%"), ("E", "두 지표 결과가 국내 장에 반영될 수 있는 거래일은 24일 하루입니다."),
                                      ("E", "남은 거래일은 24일까지 이틀입니다"), ("J", "코스피 선행 PER은 3.5배")])
def test_review3_wrong_sentences_still_warn(cls, line):
    for kind in ("early", "midday", "closing"):
        fails, warns, cmds = everything(line, kind, cls)
        assert (fails or warns) and not cmds, kind


def test_review3_only_the_date_is_never_fixed():
    """'(12/21(월) 종가 대비)'에서 날짜만 바꾸는 명령 없음: 등락률과 날짜가 함께 바뀌거나 명령이 없음 (문제 2)."""
    from kyungbun import quickedit
    line = "S&P500 7,378.44 🔺+0.40% (12/21(월) 종가 대비)"
    fails, _, cmds = everything(line, "morning", "A")
    assert fails and not cmds                                                            # 저장된 값은 맞고 글만 틀림: 사람이 고침
    bad = {**us_row(*US4[0]), "prev_close": 7349.16, "base_date": "2026-12-21", "vs": "12/21(월) 종가 대비"}
    snap, body = bare("morning", global_markets=[bad]), text(line)
    closes = lambda s, d: {D22: 7318.07, D23: 7378.44}.get(d) if s == "^GSPC" else None                      # noqa: E731
    got = [f for f in invariants.check(body, snap, closes=closes) if f.cls == "A"]
    cmds = invariants.commands(body, got)
    new, _, errs = quickedit.apply(body, cmds)
    assert got[0].id == "data.base_date" and not errs and "S&P500 7,378.44 🔺+0.82% (12/22(화) 종가 대비)" in new
    assert not [f for f in invariants.check(new, snap, closes=closes) if f.cls == "A"]


def test_enough_right_sentences():
    assert all(len(v) >= 20 for v in RIGHT.values())


@pytest.mark.parametrize("line", ["코스피 PER이 1년 새 1.5배로 뛰었다", "코스피 PER이 1.5배로 높아졌다", "코스피 PER이 2배로 늘었다"])
def test_growth_multiple_stays_in_collection(line):
    assert experts.valuation_problems(line, "지수") == []
    item = {"title": line, "description": "한지영 키움증권 연구원은 저평가라고 말했다", "originallink": "https://www.hankyung.com/a",
            "link": "https://www.hankyung.com/a", "pubDate": "Tue, 22 Dec 2026 09:00:00 +0900"}
    assert len(experts.parse_items({"items": [item]})) == 1


def test_unknown_use_warns_without_command():
    got = [f for f in invariants.check(text("사상 최고를 찍은 뒤 EWY +3.30%"), bare("closing"), closes=lambda s, d: CLOSES.get((s, d)), morning=MORNING) if f.cls == "B"]
    assert [(f.id, f.level, f.command) for f in got] == [("text.morning.wide", "warn", "")]
    snap = bare("closing", "2026-12-23", **FUT)
    line = text("나스닥100 선물이 10:20 저점을 찍고 반등했습니다")
    assert not validate.check_futures_times(line, snap) and validate.check_futures_times(line, snap, "warn")
    assert experts.valuation_checks("코스피 PER이 1.4배가량 올라")[0][0] == "쓰임 모름"


# ---------- 문장 검사는 쓰임이 확실할 때만 ❌, 명령은 언제나 없음 (A·C·E·I) ----------
def found(line, snap, head="📰 재료"):
    return [f for f in invariants.check(text(line, head), snap) if f.cls != "L"]


@pytest.mark.parametrize("line,bad", [("S&P500 7,378.44 🔺+0.40%", True), ("간밤 S&P500 7,378.44 🔺+0.40%", True), ("S&P500 7,378.44 🔺+0.82%", False),
                                      ("지난주 S&P500 7,378.44 🔺+4.10%", False), ("올해 S&P500 7,378.44 🔺+18.20%", False), ("S&P500 7,378.44 🔺+4.10%(이번 주)", False),
                                      ("12/18 종가 대비 S&P500 7,378.44 🔺+1.06%", False), ("사상 최고를 찍은 뒤 S&P500 7,378.44 🔺+3.10%", False)])
def test_A_fails_only_for_daily_value(line, bad):
    r = {**us_row(*US4[0]), "prev_close": 7318.07, "base_date": "2026-12-22", "change_pct": 0.82}
    got = [f for f in found(line, bare("morning", global_markets=[r])) if f.cls == "A"]
    assert any(f.level == "fail" for f in got) == bad and not any(f.command for f in got), got


@pytest.mark.parametrize("head,line,bad", [("💰 코스피 수급", "외국인 -1,000억", True), ("💰 코스피 수급 (이번 주 합계)", "외국인 -1,000억", False),
                                           ("💰 코스피 수급", "외국인 -1,000억 (12월 누적)", False), ("💰 코스피 수급", "외국인 -4,240억", False)])
def test_C_fails_only_for_daily_amount(head, line, bad):
    snap = bare("closing", investor_flows={"KOSPI": {"외국인(억원)": -4240}})
    got = [f for f in found(line, snap, head) if f.cls == "C"]
    assert bool(got) == bad and not any(f.command for f in got)


@pytest.mark.parametrize("line,fail", [("12/25(목) 뉴욕증시 휴장", True), ("12/29(수) 배당락", True), ("지난해 12/25(목) 성탄절 휴장", False),
                                       ("12/29(화) 배당락", False)])
def test_E_weekday_fails_only_when_year_is_sure(line, fail):
    got = [f for f in found(line, bare("closing")) if f.cls == "E"]
    assert bool(got) == fail and not any(f.command for f in got)


@pytest.mark.parametrize("line,bad", [("원/달러 환율 1,336.45", True), ("환율 부담에 코스닥 950.23 마감", False), ("원/달러 1,336.45원, 코스닥 950.23", False)])
def test_I_unit_only_for_its_owner(line, bad):
    got = [f for f in found(line, bare("closing")) if "'원' 단위" in f.why]
    assert bool(got) == bad and not any(f.command for f in got)


def test_real_right_sentences_have_no_command():
    from tests import real_sentences as rs
    for r in rs.load():
        if r["label"] != "맞음":
            continue
        for kind in [r["kind"]] if r.get("kind") else rs.HM:
            got = invariants.check(f"🔔 제목\n인사입니다.\n\n{r.get('head') or '📰 재료'}\n{r['text']}", rs.snap_for(r, kind),
                                   closes=lambda s, d: rs.CLOSES.get((s, d.isoformat())))
            assert not [f.command for f in got if f.command], r["text"]


def test_one_place_decides_use():
    """네 검사가 같은 모듈을 씀 (검사마다 따로 둔 예외 목록 없음)."""
    from pathlib import Path
    src = {p.name: p.read_text(encoding="utf-8") for p in Path(numuse.__file__).parent.rglob("*.py")}
    assert "numuse.percent" in src["invariants.py"] and "numuse.multiple" in src["experts.py"]
    assert "numuse.trading_days" in src["validate.py"] and "numuse.clock" in src["validate.py"]
