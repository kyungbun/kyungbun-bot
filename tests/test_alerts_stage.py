"""장중 속보 문구 (2026-12-08 요청). 지수 값은 [실제: 텔레그램 12/8 속보 3건], 맥락 값은 표시한 대로."""
from datetime import date

from kyungbun import alerts

CFG = {"index_move_pct": 2.0, "max_per_day": 3}
DAY = date(2026, 12, 8)
REAL = [("09:08", 690.22, -2.41), ("14:03", 722.58, 2.16), ("15:23", 728.67, 3.03)]   # [실제: 12/8 코스닥 속보]


def _run(tmp_path, ctx_for=lambda t: {}):
    st = alerts.load_state(DAY.isoformat(), tmp_path / "s.json")
    out = []
    for t, price, pct in REAL:
        evs = alerts.decide(st, [{"code": "KOSDAQ", "price": price, "change_pct": pct}], None, CFG)
        assert len(evs) == 1
        hist = alerts.history(DAY, tmp_path)
        out.append((alerts.stage(evs[0], hist, t, ctx_for(t)), alerts.render(evs[0], hist, ctx_for(t), t)))
        alerts.record(DAY, {**evs[0], "time": t}, tmp_path)
    return out


# 오늘 장중 저점: 네이버 저가 690.22 [실제: 네이버 integration], 5분 점검 기록의 최저 -2.41% 09:08 [실제: 09:08 속보 값]
LOW_CTX = {"range": {"prev_close": 707.27, "high": 722.95, "low": 690.22},       # 고가 722.95 [실제: 야후 1분봉 ~14:02]
           "observed": {"low": {"pct": -2.41, "time": "09:08"}}}


def test_stages_for_real_sequence(tmp_path):
    res = _run(tmp_path, lambda t: LOW_CTX if t != "09:08" else {})
    kinds = [r[0][0] for r in res]
    sents = [r[0][1] for r in res]
    assert kinds == ["첫 속보", "반전", "확대·마감 직전"]
    assert sents[0] == "장중 2% 넘게 하락하고 있습니다."
    assert sents[1] == "장중 저점 -2.41%(09:08)에서 반전해 상승 전환, 2% 넘게 상승하고 있습니다."
    assert sents[2] == "마감을 앞두고 상승폭이 3%대로 커졌습니다 (14:03 +2.16%)."      # 한 문장, '유지' 없음
    for _, text in res:
        assert "차분하게 지켜보시길" not in text                  # 고정 당부 문장 삭제


def test_reversal_uses_intraday_low_not_alert_value():
    """속보(-2.41%, 09:08) 뒤 더 빠졌다가 반등한 날: 기준점은 장중 저점. 값은 모두 [임의]."""
    ev = {"type": "index", "code": "KOSDAQ", "dir": 1, "level": 2.0, "change_pct": 2.1, "price": 722.0}
    hist = [{"type": "index", "code": "KOSDAQ", "dir": -1, "level": 2.0, "change_pct": -2.41, "time": "09:08"}]
    ctx = {"range": {"prev_close": 700.0, "high": 715.0, "low": 678.3},              # 저점 -3.10%
           "observed": {"low": {"pct": -3.08, "time": "10:15"}}}
    assert alerts.stage(ev, hist, "13:40", ctx)[1].startswith("장중 저점 -3.10%(10:15)에서 반전해 상승 전환")
    # 점검 사이에 찍힌 저점(기록과 0.05%p 넘게 다름) → 시각 생략
    ctx["observed"]["low"] = {"pct": -2.90, "time": "10:15"}
    assert alerts.stage(ev, hist, "13:40", ctx)[1].startswith("장중 저점 -3.10%에서 반전해")
    # 저점·고점을 못 받으면 앞선 속보 기준
    assert alerts.stage(ev, hist, "13:40", {})[1].startswith("앞선 속보 -2.41%(09:08)에서 반전해")
    # 15:00 이후 반전: 앞에 '마감을 앞두고'
    assert alerts.stage(ev, hist, "15:10", {})[1].startswith("마감을 앞두고 앞선 속보")


def test_hold_only_when_same_level_after_15():
    ev = {"type": "index", "code": "KOSDAQ", "dir": 1, "level": 3.0, "change_pct": 3.1, "price": 729.0}   # [임의]
    hist = [{"type": "index", "code": "KOSDAQ", "dir": 1, "level": 3.0, "change_pct": 3.03, "time": "15:23"}]
    assert alerts.stage(ev, hist, "15:28") == ("유지·마감 직전", "마감을 앞두고 3%대 상승을 유지하고 있습니다.")


def test_observe_tracks_extremes():
    st = {"levels": {}, "count": 0}
    for t, p in (("09:05", -1.9), ("09:10", -2.41), ("09:15", -2.0), ("14:05", 2.16)):    # [임의] 시각·값
        alerts.observe(st, [{"code": "KOSDAQ", "change_pct": p}], t)
    assert st["extremes"]["KOSDAQ"] == {"low": {"pct": -2.41, "time": "09:10"}, "high": {"pct": 2.16, "time": "14:05"}}


def test_context_lines_only_when_data(tmp_path):
    ctx = dict(LOW_CTX, other={"name": "코스피", "change_pct": 1.35})               # [실제: 야후 ^KS11 14:02 봉 / 네이버 전일]
    res = _run(tmp_path, lambda t: ctx if t == "14:03" else {})
    t2 = res[1][1]
    assert "• 하루 변동폭: 저점 690.22(-2.41%) ↔ 고점 722.95(+2.22%), 4.63%p" in t2
    assert "• 코스피 🔺+1.35% (같은 방향)" in t2
    assert "수급" not in t2 and "주도" not in t2                       # 못 받은 줄은 생략
    assert "• " not in res[0][1]                                       # 맥락이 하나도 없으면 맥락 블록 없음


def test_range_line_only_for_reversal_expansion_or_wide():
    ev = {"type": "index", "code": "KOSDAQ", "dir": -1, "level": 2.0, "change_pct": -2.41, "price": 690.22}
    narrow = {"range": {"prev_close": 707.27, "high": 695.84, "low": 690.22}}      # [실제: 09:08 시점, 0.79%p]
    assert not any("변동폭" in l for l in alerts.context_lines(ev, narrow, "첫 속보"))
    wide = {"range": {"prev_close": 700.0, "high": 707.0, "low": 683.0}}            # [임의] 3.43%p
    assert any("변동폭" in l for l in alerts.context_lines(ev, wide, "첫 속보"))
    assert any("변동폭" in l for l in alerts.context_lines(ev, narrow, "확대"))


def test_fetch_context_skips_failures():
    class Fake:
        @staticmethod
        def index_range(code):
            raise TimeoutError("x")

        @staticmethod
        def index_trend(code):
            return {"date": "2026-12-07", "외국인(억원)": -1.0, "기관(억원)": 1.0}   # [임의] 전일 날짜 → 버림

        @staticmethod
        def ranking(kind, market, size):
            return [{"name": "A", "change_pct": 5.0}, {"name": "B", "change_pct": -1.0},
                    {"name": "C", "change_pct": 2.0}, {"name": "D", "change_pct": 9.0}]   # [임의]
    errs = []
    ev = {"code": "KOSDAQ", "dir": 1}   # 이 아래 값은 [임의]
    ctx = alerts.fetch_context(ev, [{"code": "KOSPI", "change_pct": -0.5}], "2026-12-08", errs, naver_mod=Fake)
    assert "range" not in ctx and "flows" not in ctx and errs and errs[0].startswith("range")
    assert [x["name"] for x in ctx["leaders"]] == ["D", "A"]
    assert alerts.context_lines(ev, ctx)[-1] == "• 코스피 🔽-0.50% (반대 방향)"


def test_naver_range_parse():
    from kyungbun.sources import naver
    d = {"totalInfos": [{"code": "lastClosePrice", "value": "707.27"}, {"code": "highPrice", "value": "728.71"},
                        {"code": "lowPrice", "value": "690.22"}]}           # [실제: 네이버 integration 12/8 15:3x 조회]
    assert naver.parse_index_range(d) == {"prev_close": 707.27, "high": 728.71, "low": 690.22}
    assert naver.parse_index_range({"totalInfos": []}) is None
