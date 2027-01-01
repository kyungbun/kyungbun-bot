"""검사 등록부: 어떤 검사가 있고, ❌ 로 막을지 ⚠️ 로 알릴지, 자동 수정 명령을 낼 수 있는지를 정하는 유일한 곳 (사용자 지시 2026-12-25).

- 데이터 검사(data): 저장된 값·기준값·기준 날짜·시세 시각만 서로 비교. 글에서는 코드가 만든 조각이 글자 그대로 있는지만 본다.
  ❌ 로 막고, 다시 계산한 값으로 '답장 명령'을 만들 수 있다.
- 문장 검사(text): 사람·AI 가 쓴 문장을 해석(numuse 등). 명령은 만들지 않는다. 새로 넣거나 넓힌 것(origin new·wide)은 ⚠️ 로만 알린다.
검사 함수는 id 만 고르고 등급은 여기서만 읽는다. ⚠️ → ❌ 승격은 관리자가 승인할 때 이 표의 level 을 고치는 것뿐이고, 코드가 스스로 올리지 않는다.
판정 규칙을 바꾸면 새 id 를 쓰거나 since(관찰 시작일)를 고친다.
"""
from __future__ import annotations

from dataclasses import dataclass

FAIL, WARN = "fail", "warn"
SINCE = "2026-12-28"                  # ⚠️ 문장 검사 관찰 시작: 배포 뒤 첫 거래일 (배포가 밀리면 실제 첫 거래일로)
KR_LIVE, RESULTS = ("early", "midday", "closing"), ("morning", "us_close", "us_pre")


@dataclass(frozen=True)
class Check:
    id: str
    cls: str                          # docs/error_catalog.md 의 종류
    group: str                        # data | text
    level: str
    origin: str                       # main(12/24 배포본에 있던 규칙) | new(새로) | wide(원래 규칙을 넓힌 부분)
    what: str
    since: str = ""
    kinds: tuple[str, ...] = ()       # 적용되는 브리핑 (비우면 전부)
    replaces: str = ""                # 이 데이터 검사가 대신하는 main 문장 검사


def _data(id_, cls, what, level=FAIL, origin="new", **kw):
    return Check(id_, cls, "data", level, origin, what, **kw)


def _text(id_, cls, what, level=FAIL, origin="main", **kw):
    return Check(id_, cls, "text", level, origin, what, since=SINCE if level == WARN else "", **kw)


_DATA = [
    _data("data.base_date", "A", "기준 날짜 ≠ 직전 거래일", origin="main"),
    _data("data.pct", "A", "저장된 등락률 ≠ 값 ÷ 기준값", origin="main"),
    _data("data.remark", "A", "한마디 사실 후보가 틀린 저장값으로 계산됨"),
    _data("data.undated", "A", "기준 날짜 모름"),
    _data("data.undated.old", "A", "기준 날짜 모름 (12/24 전 자료)", WARN),
    _data("data.week_close", "A", "지난주 성적표의 국내 지수가 마지막 거래일 종가가 아님"),
    _data("data.week_base", "A", "주간 등락의 기준일 ≠ 지난주 마지막 거래일, 또는 그날 종가를 못 받음"),
    _data("data.vs", "A", "저장된 기준 문구 날짜 ≠ 기준 날짜"),
    _data("data.morning", "B", "옮겨 온 아침 값 ≠ 맞는 아침 값", replaces="text.morning"),
    _data("data.morning_unknown", "B", "옮겨 온 아침 값의 기준 확인 못 함"),
    _data("data.morning_unknown.old", "B", "옮겨 온 아침 값의 기준 확인 못 함 (12/24 전 자료)", WARN),
    _data("data.flow_sum", "C", "수급 합계 ≠ 0", origin="main"),
    _data("data.run_days", "C", "연속 일수·누적·전환 전 일수 ≠ 전날 마감 기록 + 오늘", replaces="text.flow"),
    _data("data.run_unknown", "C", "중간 마감 기록이 없어 연속 일수를 모름"),
    _data("data.release_size", "D", "실제·예상·이전 크기가 3배 넘게 차이 (수준 지표)", replaces="text.release_size"),
    _data("data.release_missing", "D", "일정에 있던 핵심 지표 결과가 없음", replaces="text.release_missing"),
    _data("data.past_event", "E", "이미 지난 일정", replaces="text.past"),
    _data("data.stale", "K", "30분 넘게 오래된 시세", origin="main"),
    _data("data.stale.premarket", "K", "30분 넘게 오래된 프리마켓 시세"),
    _data("data.quote_time", "K", "표기한 시각 ≠ 시세 시각"),
    _data("data.no_ts", "K", "시세 시각 모름", WARN),
    _data("coverage.collect", "L", "수집 실패·받은 자료 없어짐"),
    _data("coverage.said", "L", "수집 실패를 글이 밝힘", WARN),
    _data("coverage.unknown", "L", "수집 상태 기록 없음", WARN),
    _data("validate.flow_blocks", "C", "수급 블록 줄이 데이터 그대로 있나", origin="main"),
    _data("releases.structure", "D", "발표 결과 항목·라벨·숫자가 구조화 결과와 같은가 (releases.check)", origin="main"),
    _data("validate.week_vs_day", "A", "주간 값과 일간 값이 섞임", origin="main"),
    _data("validate.news_age", "J", "오래된 기사", origin="main"),
    _data("snap.warnings", "A", "수집 때 남긴 기준가·수급 경고", origin="main"),
    _data("releases.result_warnings", "D", "수집 때 남긴 발표 결과 경고", WARN, "main"),
    _data("snap.price_warnings", "K", "수집 때 남긴 시세 경고", WARN, "main"),
    _data("snap.source_warnings", "K", "수집 때 남긴 출처 경고", WARN, "main"),
]
# 저장된 값은 틀렸는데 글은 사람·AI 가 고쳐 쓴 줄: 글자가 달라 무엇이 맞는지 코드가 모름 → ⚠️, 명령 없음
REWORDED = ".reworded"
_FRAGMENT = ("data.base_date", "data.pct", "data.vs", "data.morning", "data.morning_unknown", "data.run_days", "data.run_unknown", "data.release_size",
             "data.release_missing", "data.past_event", "data.stale", "data.stale.premarket", "data.quote_time")
_DATA += [_data(c.id + REWORDED, c.cls, c.what + " (고쳐 쓴 줄은 직접 확인)", WARN) for c in _DATA if c.id in _FRAGMENT]

_TEXT = [
    _text("text.base", "A", "이름+가격+등락률"),
    _text("text.base.wide", "A", "이름+가격+등락률 (쓰임이 확실하지 않음)", WARN, "wide"),
    _text("text.label", "A", "'(…종가 대비)' 날짜"),
    _text("text.session_day", "A", "미국장 제목의 요일 ≠ 그 세션 날짜의 요일", WARN, "new", kinds=("morning", "weekly")),
    _text("text.morning", "B", "아침 EWY·반도체"),
    _text("text.morning.wide", "B", "아침 EWY·반도체 (넓힌 문장 꼴)", WARN, "wide", kinds=KR_LIVE),
    _text("text.flow", "C", "수급 줄 금액·일수·누적"),
    _text("text.flow.wide", "C", "수급 줄 일수·누적 (기록 시작부터 이어짐·중간 기록 없음)", WARN, "wide", kinds=KR_LIVE),
    _text("text.release_size", "D", "결과 줄 3배 차이", WARN, kinds=RESULTS),
    _text("text.release_size.wide", "D", "결과 줄 3배 차이 (괄호·한 줄 두 지표)", WARN, "wide", kinds=RESULTS),
    _text("text.release_actual", "D", "결과 줄에 실제치 없음"),
    _text("text.release_missing", "D", "일정에 있던 핵심 지표 이름이 글에 없음", WARN, kinds=RESULTS),
    _text("text.release_missing.wide", "D", "일정에 있던 핵심 지표 이름이 글에 없음 (이름을 정확히 비교)", WARN, "wide", kinds=RESULTS),
    _text("text.weekday", "E", "날짜와 요일"),
    _text("text.dday", "E", "D-N"),
    _text("text.past", "E", "일정 섹션의 지난 시각"),
    _text("text.past.wide", "E", "이번 주·다음 주 일정에서 날짜 없는 지난 시각", WARN, "wide", kinds=("morning", "closing", "weekly", "us_close", "us_weekly")),
    _text("text.day_scope", "E", "거래일 수에 기간이 없음", WARN, "new"),
    _text("text.futures_time", "K", "프리뷰 선물 줄의 시각 ≠ 시세 시각"),
    _text("text.futures_time.wide", "K", "선물 줄의 시각 ≠ 시세 시각 (다른 종류·날짜·쓰임이 확실하지 않음)", WARN, "wide", kinds=("morning", "closing", "us_pre")),
    _text("text.valuation", "J", "PER·PBR 이 보통 범위 밖", WARN),
    _text("text.valuation.wide", "J", "PER·PBR 이 보통 범위 밖 (지수 범위·쓰임 모름)", WARN, "wide"),
    _text("text.expert_direction", "J", "전문가 방향이 지금 코스피와 반대", WARN, kinds=("early", "midday")),
    _text("text.headline", "I", "헤드라인 두 문장 초과"),
    _text("text.sector_sign", "I", "'오른·내린 업종' 제목과 등락률 부호가 반대", WARN, "new"),
    _text("text.sector_strong", "I", "'강한 업종'에 내린 업종, '약한 업종'에 오른 업종", WARN, "new"),
    _text("text.undated_time", "E", "오늘이 아닌 일정 줄에 날짜가 없음", WARN, "new", kinds=("morning", "closing", "weekly")),
    _text("text.closure_day", "E", "요일로 말한 휴장 이름 ≠ 휴장 일정", WARN, "new"),
    _text("text.kor_run", "C", "연속 일수·배수를 우리말로 씀 (코드 계산 값 아님)", WARN, "new"),
    _text("text.rate_base", "A", "금리 변동폭(bp) 줄에 비교 기준이 없음", WARN, "new"),
    _text("ledger.repeat", "F", "하루 문장·사실 반복", WARN),
    _text("repeat.trading_days", "F", "앞선 발송본이 말한 거래일 수를 또 씀"),
    _text("repeat.trading_days.wide", "F", "앞선 발송본이 말한 이번 주 마지막 거래일을 또 씀", WARN, "wide"),
    _text("coverage.text", "L", "자료가 있는데 글에 없음", WARN, "new"),
]
_PHRASE = {"G": "advice emotion forecast forecast_tail evaluative", "H": "banned_line label_leak instruction article_meta rule_leak meta_compare source_state", "J": "domain rough_pct level_claim",
           "I": "jo decimals signal_dup arrow_sign fx_unit usd_unit paren_nest paren_double"}
_TEXT += [_text(f"phrase.{r}", k, "문구 규칙 (phrases.yaml)") for k, rs in _PHRASE.items() for r in rs.split()]
_TEXT += [_text("phrase.fx_unit.wide", "I", "'달러/원' 값에 '원' 없음", WARN, "wide"),
          _text("phrase.usd_unit_plain", "I", "달러 단위 (화살표 없는 문장)", WARN, "new"),
          _text("phrase.rate_unit", "I", "금리 값에 '%' 없음", WARN, "new"),
          _text("phrase.usd_unit_name", "I", "달러 단위 (국제유가·금값·천연가스, 조사 붙은 이름)", WARN, "new"),
          _text("phrase.forecast_bare", "G", "주어 없는 전망 ('내일도 더 오를 것으로 예상됩니다')", WARN, "new"),
          _text("phrase.advice_soft", "G", "돌려 말한 권유 ('확인해 두면 좋겠습니다')", WARN, "new")]

# validate.py 의 나머지 검사: 판정과 등급은 그 함수가 부르는 자리(check·warnings) 그대로, 여기서는 이름과 종류만 등록
_FAILS = {
    "A": "check_numbers check_block_basis check_morning_basis check_basis_dates check_ewy_price check_range_claims check_article_prices check_mover_pcts "
         "check_us_intraday check_us_pre_paths",
    "B": "check_core_theme check_since_morning",
    "C": "check_flow_lead check_flow_changes check_turn_claims check_other_estimate check_flow_causal",
    "D": "check_forecast_arrows usnews.check_big_events",
    "E": "check_calendar_labels check_calendar_failed check_ahead_events check_upcoming_kept check_checkpoint_events check_released_in_today check_trading_days "
         "check_holiday_claims check_dates check_remark_events check_schedule_lines",
    "F": "check_closing_dups check_same_article check_repeats check_bigcap_dups usnews.check_prev_morning sentlog.check _repeat.cross_repeat",
    "G": "check_remark_tone check_headline_rules check_time_words check_break_words",
    "H": "check_cleanliness check_repro_block",
    "I": "check_role check_live_title check_rate_decimals check_price_decimals check_checkpoint_numbers check_tonight_preview check_us josa.problems",
    "J": "check_stock_reasons stockflow.check check_driver_lines check_theme_outcome check_materials check_night_futures check_weekly_kr_point "
         "check_remark_facts check_sp_agency check_bond_drivers check_feature_quality check_mover_threshold check_fact_sources check_experts "
         "attribution.check usnews.check_moves check_checkpoint_info check_index_character check_remark_fact",
    "K": "",
    "L": "check_week_review check_week_wrap_numbers check_us_failures check_us_pre_movers check_remark_week",
}
_WARNS = {"A": "check_us_close_base", "C": "check_flow_turn", "D": "forecast_previous_warnings", "F": "repeat.check repeat.self_check",
          "G": "remark_ending_warnings", "I": "check_headline_index", "J": "core_theme_warnings person_warnings valuation_warnings"}
ELSEWHERE = {"check_flow_blocks": "validate.flow_blocks", "releases.check": "releases.structure", "check_week_vs_day": "validate.week_vs_day",
             "check_news_age": "validate.news_age", "check_day_scope": "text.day_scope", "check_futures_times": "text.futures_time", "ledger.check": "ledger.repeat"}
_NAMED = [Check(f"validate.{n}", k, "text", lv, "main", "예전부터 있던 검사 (validate)")
          for lv, table in ((FAIL, _FAILS), (WARN, _WARNS)) for k, ns in table.items() for n in ns.split()]

CHECKS: dict[str, Check] = {c.id: c for c in [*_DATA, *_TEXT, *_NAMED]}
assert len(CHECKS) == len(_DATA) + len(_TEXT) + len(_NAMED), "검사 id 중복"


# ---------- 마감 자동 발송 (사용자 승인 2027-01-01) ----------
# ❌ 는 모두 막는다. ⚠️ 는 틀린 정보가 채널에 나갈 수 있으면 막고(기본), 아래 표에 있는 것만 통과시킨다.
# 새 ⚠️ 검사는 적지 않으면 저절로 '막음'이다. 통과 목록에 넣으려면 왜 틀린 정보가 아닌지 이유를 함께 적는다.
HOLD, PASS = "hold", "pass"
AUTO_PASS = {
    "coverage.said": "본문이 '일정을 불러오지 못했습니다'라고 밝힘",
    "releases.result_warnings": "수집 메모: 본문에 쓴 값인지는 validate.note_holds 가 글로 나눔",
    "snap.price_warnings": "수집 메모: validate.note_holds",
    "snap.source_warnings": "수집 메모: validate.note_holds",
    "text.release_missing": "빠진 것이지 틀린 것이 아님 (확인 못 한 결과는 본문에 쓰지 않는 규칙)",
    "text.release_missing.wide": "위와 같음",
    "text.expert_direction": "전문가 의견이 시장과 다른 것은 오류가 아님",
    "ledger.repeat": "반복 (틀린 정보 아님)",
    "repeat.trading_days.wide": "반복 (틀린 정보 아님)",
    "phrase.fx_unit.wide": "단위 표기 (숫자는 맞음)",
    "phrase.usd_unit_plain": "단위 표기 (숫자는 맞음)",
    "phrase.usd_unit_name": "단위 표기 (숫자는 맞음)",
    "phrase.rate_unit": "단위 표기 (숫자는 맞음)",
    "validate.check_flow_turn": "첫 문장 구성",
    "validate.repeat.check": "앞선 발송본과 표현 반복",
    "validate.repeat.self_check": "글 안의 표현 반복",
    "validate.remark_ending_warnings": "한마디 끝맺음 반복",
    "validate.check_headline_index": "첫 문장 구성",
    "validate.core_theme_warnings": "시세를 못 받은 종목은 등락률 없이 나감",
}


def auto(check_id: str) -> str:
    """마감 자동 발송에서 이 검사에 걸린 글을 막는가."""
    return PASS if CHECKS[check_id].level == WARN and check_id in AUTO_PASS else HOLD


def registered(name: str) -> str | None:
    """validate 가 부르는 검사 함수 이름 → 등록부 id."""
    got = ELSEWHERE.get(name) or f"validate.{name}"
    return got if got in CHECKS else None


def watched() -> list[Check]:
    """audit 이 [경고, 의심]을 세는 문장 검사: 지금 ⚠️ 이고 따로 셀 수 있는 것."""
    return [c for c in CHECKS.values() if c.group == "text" and c.level == WARN and c.since]
