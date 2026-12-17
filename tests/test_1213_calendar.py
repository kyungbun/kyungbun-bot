"""12/13 주간 브리핑 피드백 [1]: 일정 데이터 라벨·예상=이전 경고·ECB·실적 EPS 이상치.

나스닥 행 값은 [실제: 나스닥 경제 캘린더 12/13 22:16 KST 조회, 12/15~12/18 일정],
ForexFactory 행은 [실제: ff_calendar_thisweek 12/13 22:1x 조회], MU EPS 는 [실제: 나스닥 실적 일정·서프라이즈 표 12/13 22:2x 조회].
그 밖의 값은 [임의] 로 표시."""
from datetime import date

from kyungbun import collect, releases, validate
from kyungbun.sources import econcal

Q = econcal.econ_query_day


def _row(t, c, n, cons, prev):
    return {"gmt": t, "country": c, "eventName": n, "consensus": cons, "previous": prev, "actual": "&nbsp;"}


PPI = [_row("08:30", "United States", "Core PPI", "0.2%", "0.3%"),          # [실제: 나스닥 12/13 조회]
       _row("08:30", "United States", "Core PPI", "", "5.0%"),
       _row("08:30", "United States", "PPI", "", "6.5%"),
       _row("08:30", "United States", "PPI", "-0.2%", "0.3%")]
RETAIL = [_row("08:30", "United States", "Core Retail Sales", "-0.1%", "0.6%"),   # [실제: 나스닥 12/13 조회]
          _row("08:30", "United States", "Retail Sales", "", "6.82%"),
          _row("08:30", "United States", "Retail Sales", "0.0%", "0.2%")]
ECB = [_row("08:15", "Euro Zone", "Deposit Facility Rate", "2.75%", "2.50%"),      # [실제: 나스닥 12/13 조회]
       _row("08:15", "Euro Zone", "ECB Marginal Lending Facility", "", "2.90%"),
       _row("08:15", "Euro Zone", "ECB Monetary Policy Statement", "", ""),
       _row("08:15", "Euro Zone", "ECB Interest Rate Decision", "2.90%", "2.65%")]
MICH = [_row("10:00", "United States", "Michigan Consumer Sentiment", "55.7", "55.7")]   # [실제: 나스닥 12/13 조회]
FF = [{"country": "USD", "title": "PPI m/m", "forecast": "-0.2%", "previous": "0.3%"},      # [실제: FF 12/13 조회]
      {"country": "USD", "title": "Core PPI m/m", "forecast": "0.2%", "previous": "0.3%"},
      {"country": "USD", "title": "Retail Sales m/m", "forecast": "0.0%", "previous": "0.2%"}]


def _items(rows, d, ff=()):
    items = econcal.parse_econ(rows, Q(d))
    releases.label_calendar(items, list(ff))
    return {i["name"]: i for i in items}


def test_ppi_retail_labels_per_row_with_and_without_ff():
    for ff in (FF, []):            # FF 가 없어도(주간 브리핑) 크기로 구분
        ppi = _items(PPI, date(2026, 12, 15), ff)
        assert ppi["미국 생산자물가지수(PPI)"]["text"] == \
            "22:30 🇺🇸 미국 생산자물가지수(PPI) (전년비 이전 6.5%, 전월비 예상 -0.2%·이전 0.3%)"
        assert ppi["미국 근원 생산자물가지수(PPI)"]["text"].endswith("(전년비 이전 5.0%, 전월비 예상 0.2%·이전 0.3%)")
        rs = _items(RETAIL, date(2026, 12, 16), ff)
        assert rs["미국 소매판매"]["text"].endswith("(전년비 이전 6.82%, 전월비 예상 0.0%·이전 0.2%)")
        assert rs["미국 근원 소매판매"]["text"].endswith("(예상 -0.1%, 이전 0.6%)")          # 한 줄 지표는 그대로
        for it in list(ppi.values()) + list(rs.values()):
            assert not validate.check_calendar_labels(it["text"])


def test_ecb_rows_labelled_by_event_name():
    it = _items(ECB, date(2026, 12, 17))["유럽중앙은행(ECB) 금리 결정"]
    assert it["text"] == "22:15 🇪🇺 유럽중앙은행(ECB) 금리 결정 (예금금리 예상 2.75%·이전 2.50%, 기준금리(재융자) 예상 2.90%·이전 2.65%)"
    # 이름 모르는 행이 섞이면 예금금리 한 값만 [임의 행 이름]
    rows = ECB[:1] + [dict(ECB[3], eventName="Interest Rate Decision")]
    it = _items(rows, date(2026, 12, 17))["유럽중앙은행(ECB) 금리 결정"]
    assert it["text"].endswith("(예금금리 예상 2.75%·이전 2.50%)")


def test_unknown_labels_drop_values_and_warn():
    rows = [_row("08:30", "United States", "PPI", "0.2%", "0.1%"),      # 둘 다 1% 미만 [임의]
            _row("08:30", "United States", "PPI", "0.4%", "0.3%")]
    it = _items(rows, date(2026, 12, 15))["미국 생산자물가지수(PPI)"]
    assert it["text"] == "22:30 🇺🇸 미국 생산자물가지수(PPI)"        # 12/17 [G]4: 이름·시각만
    assert collect.calendar_warnings([it]) == [it["calendar_warning"]]
    assert "0.2%" in it["calendar_warning"]                          # 관리자 경고에는 원본


def test_body_unlabeled_values_fail():
    # 12/13 주간 브리핑 실제 발송본 문구 [실제: 사용자 전달]
    for line in ("• 12/15(화) 22:30 🇺🇸 PPI (예상 -0.2%, 이전 6.5%·0.3%)",
                 "• 12/17(목) 22:15 🇪🇺 ECB (예상 2.75%·2.90%, 이전 2.50%·2.65%)"):
        assert validate.check_calendar_labels(line)


def test_same_forecast_previous_warning_for_weekly():
    it = _items(MICH, date(2026, 12, 18))["미국 미시간대 소비자심리"]
    assert collect.calendar_warnings([it]) == ["일정 예상치와 이전치가 같음(예상 55.7) → 본문엔 이전만: 00:00 🇺🇸 미국 미시간대 소비자심리 (이전 55.7)"]   # 12/14 [D]


def _earn(sym, fc, ly):
    return {"symbol": sym, "name": sym, "time": "time-after-hours", "epsForecast": fc, "lastYearEPS": ly,
            "lastYearRptDt": "12/17/2025", "marketCap": "$800,000,000,000"}


def test_eps_outlier():
    d = date(2026, 12, 17)
    # MU: 작년 같은 분기 4.61 대비 8배지만 직전 분기 실제 33.19 와 가까움 → 정상 [실제: 나스닥 12/13 조회]
    its = econcal.parse_earnings([_earn("MU", "$38.01", "$4.61")], d)
    econcal.check_eps(its, latest_of=lambda s: 33.19)
    assert "예상 EPS $38.01" in its[0]["text"] and "eps_warning" not in its[0]
    # 직전 분기와도 3배 넘게 다르면 본문에서 빼고 경고 [임의]
    its = econcal.parse_earnings([_earn("XYZ", "$38.01", "$4.61")], d)
    econcal.check_eps(its, latest_of=lambda s: 5.0)
    assert "EPS" not in its[0]["text"] and "이상치" in its[0]["eps_warning"]
    # 직전 분기를 못 받으면 EPS 는 두고 '확인 못 함' [임의]
    its = econcal.parse_earnings([_earn("XYZ", "$38.01", "$4.61")], d)
    econcal.check_eps(its, latest_of=lambda s: (_ for _ in ()).throw(ValueError("x")))
    assert "예상 EPS $38.01" in its[0]["text"] and "확인 못 함" in its[0]["eps_warning"]
    # 작년 대비 3배 안이면 조회하지 않음 [실제: ACN 3.90 / 3.94]
    its = econcal.parse_earnings([_earn("ACN", "$3.90", "$3.94")], d)
    econcal.check_eps(its, latest_of=lambda s: 1 / 0)
    assert "eps_warning" not in its[0]


def test_eps_small_values_use_gap_not_ratio():
    """예상·비교값 둘 다 $1 미만: 배수 대신 차이 $0.50 이상만 이상치. 값은 모두 [임의]."""
    assert not econcal._odd(0.36, 0.10)          # 3.6배지만 차이 0.26 → 정상
    assert not econcal._odd(-0.05, 0.12)         # 부호 달라도 차이 0.17 → 정상
    assert econcal._odd(0.90, 0.20)              # 차이 0.70 → 이상치
    assert econcal._odd(0.60, 0.10) and not econcal._odd(0.59, 0.10)   # 경계: 0.50 이상
    assert econcal._odd(3.90, 0.30)              # 한쪽이 $1 이상이면 기존 배수 기준 (13배)
    d = date(2026, 12, 17)
    its = econcal.parse_earnings([_earn("XYZ", "$0.36", "$0.10")], d)
    econcal.check_eps(its, latest_of=lambda s: 1 / 0)        # 작년 대비 정상 → 직전 분기 조회 안 함
    assert "예상 EPS $0.36" in its[0]["text"] and "eps_warning" not in its[0]
