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
        out.append((alerts.stage(evs[0], hist, t), alerts.render(evs[0], hist, ctx_for(t), t)))
        alerts.record(DAY, {**evs[0], "time": t}, tmp_path)
    return out


def test_stages_for_real_sequence(tmp_path):
    (k1, s1), _ = _run(tmp_path)[0]
    res = _run(tmp_path / "b")
    kinds = [r[0][0] for r in res]
    sents = [r[0][1] for r in res]
    assert kinds == ["첫 속보", "반전", "확대·마감 직전"]
    assert sents[0] == "장중 2% 넘게 하락하고 있습니다."
    assert sents[1].startswith("오전 -2.41%(09:08)에서 반전해 상승 전환")
    assert sents[2] == "14:03 +2.16%에서 상승폭이 3%대로 확대됐습니다. 마감을 앞두고 3%대 상승을 유지하고 있습니다."
    for _, text in res:
        assert "차분하게 지켜보시길" not in text                  # 고정 당부 문장 삭제


def test_context_lines_only_when_data(tmp_path):
    ctx = {"range": {"prev_close": 707.27, "high": 722.95, "low": 690.22},    # [실제: 네이버 전일·저가, 야후 1분봉 고가]
           "other": {"name": "코스피", "change_pct": 1.35}}                  # [실제: 야후 ^KS11 14:02 봉 / 네이버 전일]
    res = _run(tmp_path, lambda t: ctx if t == "14:03" else {})
    t2 = res[1][1]
    assert "• 하루 변동폭: 저점 690.22(-2.41%) ↔ 고점 722.95(+2.22%), 4.63%p" in t2
    assert "• 코스피 🔺+1.35% (같은 방향)" in t2
    assert "수급" not in t2 and "주도" not in t2                       # 못 받은 줄은 생략
    assert "• " not in res[0][1]                                       # 맥락이 하나도 없으면 맥락 블록 없음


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
    ev = {"code": "KOSDAQ", "dir": 1}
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
