"""12/9 12:30 초안 피드백 3·4·5번.
값 표시: EWY +1.65%, 코스피 -1.02%, 문장 '삼성전자와 SK하이닉스가 동반 약세를 보이며 코스피를 끌어내렸습니다',
NHN 등락률 없음 = [실제: 12/9 12:30 초안·사용자 피드백]. 그 밖의 숫자는 [임의]."""
from kyungbun import validate
from kyungbun.collect import morning_signal

MORNING = {"global_markets": [
    {"symbol": "EWY", "name": "EWY", "change_pct": 1.65, "section": "kr_open"},     # [실제: 12/9 아침]
    {"symbol": "NQ=F", "name": "나스닥100 선물", "change_pct": 0.20},                 # [임의]
    {"symbol": "^GSPC", "name": "S&P500", "change_pct": -0.5},                         # [임의] 신호 아님
]}
NOW = {"kr_indexes": [{"code": "KOSPI", "change_pct": -1.02}]}                         # [실제: 12/9 12:30]


def test_signal_disagree_real_case():
    s = morning_signal(MORNING, NOW)
    assert s["agree"] is False and s["direction"] == "상승"
    # 12/23 [15]: '(상승 신호) → 상승 신호와 달리' 겹침 대신 'EWY +1.65% → 코스피는 오히려 -1.02%'
    assert s["text"] == "아침 EWY +1.65% → 코스피는 오히려 -1.02%"
    assert "나스닥100 선물 +0.20%" in s["futures"]


def test_signal_agree_and_flat():
    assert morning_signal(MORNING, {"kr_indexes": [{"code": "KOSPI", "change_pct": 0.8}]})["agree"] is True   # [임의]
    flat = {"global_markets": [{"symbol": "EWY", "change_pct": 0.1}]}                                         # [임의]
    assert morning_signal(flat, NOW)["agree"] is None
    assert morning_signal({"global_markets": []}, NOW) is None


def _snap():
    return {"since_morning": {"signal": morning_signal(MORNING, NOW)}}


def test_since_morning_wording_check():
    bad = "🔄 아침 이후 달라진 점\n• 아침 신호가 가리켰던 대로 코스피는 약세입니다"
    assert any("아침 신호 해석 오류" in f for f in validate.check_since_morning(bad, _snap()))
    night = "🔄 아침 이후 달라진 점\n• 야간선물 상승과 달리 코스피는 하락했습니다"
    assert any("야간선물" in f for f in validate.check_since_morning(night, _snap()))
    ok = "🔄 아침 이후 달라진 점\n• 아침 국장 출발 신호 EWY +1.65%(상승 신호)와 달리 코스피 -1.02%"
    assert validate.check_since_morning(ok, _snap()) == []


def test_driver_stock_result_fails():
    t = "📰 오전장을 움직인 재료\n• 삼성전자와 SK하이닉스가 동반 약세를 보이며 코스피를 끌어내렸습니다 (연합뉴스)"
    assert any("종목 움직임" in f for f in validate.check_driver_lines(t))
    ok = "📰 오전장을 움직인 재료\n• 미국 반도체 수출 규제 강화 발표 (연합뉴스)"
    assert validate.check_driver_lines(ok) == []


def test_mover_without_pct_fails():
    t = "🧊 오전 약세 종목\n• NHN - 게임 신작 흥행 부진 우려 (한국경제)\n• 카카오 -2.1% - 규제 이슈 (연합뉴스)"   # 카카오 -2.1% [임의]
    fails = validate.check_mover_pcts(t)
    assert len(fails) == 1 and "NHN" in fails[0]
    assert validate.check_mover_pcts("🔥 오전 강세 종목\n• 한미반도체 +5.3% - 수주 공시 (머니투데이)") == []   # [임의]
