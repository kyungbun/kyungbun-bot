"""10:00 핵심 테마 한 줄, 특징주 이유, 전날 같은 시간대 반복 검사 (2026-12-08 요청 1~3).

값 표시: 시세 숫자는 모두 [임의] (테스트용). 반복 문장만 [실제: 12/8 10:00 발송본 첫 문장, 사용자 전달].
"""
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import collect, regen, repeat, validate

KST = ZoneInfo("Asia/Seoul")
DAY = date(2026, 12, 8)


def _morning_snap(tmp_path, sox_pct):
    p = tmp_path / "morning.json"
    p.write_text(json.dumps({"basis": {"us_close": "12/7(월) 미국 종가 기준"},
                             "global_markets": [{"symbol": "^SOX", "name": "필라델피아 반도체",
                                                 "change_pct": sox_pct}]}), encoding="utf-8")   # [임의]
    return p


def _quote(code):
    return {"005930": {"price": 55000.0, "change_pct": -1.1, "change": -600.0},      # [임의]
            "000660": {"price": 180000.0, "change_pct": -2.3, "change": -4200.0},    # [임의]
            "042700": {"price": 90000.0, "change_pct": 3.4, "change": 2950.0}}[code]  # [임의]


def _drafts(tmp_path, items):
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps({str(i): d for i, d in enumerate(items)}, ensure_ascii=False), encoding="utf-8")
    return p


MORNING_TEXT = """☀️ 12/8(화) 경분이 아침 브리핑
😐 인사

🇰🇷 오늘 국장 체크포인트
• 한미반도체 등 반도체 장비주 흐름
• 은행주 배당 기대

🐱 경분이 한마디: 차분하게 보겠습니다."""


def test_semis_line_when_sox_moved_2pct(tmp_path, monkeypatch):
    monkeypatch.setattr(regen, "find_snapshot", lambda *a, **k: _morning_snap(tmp_path, -2.65))   # [임의]
    dp = _drafts(tmp_path, [{"kind": "morning", "status": "published", "created_at": "2026-12-08T07:46:00+09:00",
                             "text": MORNING_TEXT}])
    out = collect.morning_followup(DAY, None, [], drafts_file=dp, quote=_quote)
    assert out["semis"]["stocks"] == ["삼성전자", "SK하이닉스"]
    assert out["semis"]["sox_change_pct"] == -2.65
    assert {w["name"] for w in out["watch"]} == {"삼성전자", "SK하이닉스", "한미반도체"}   # 체크포인트 종목도
    assert out["checkpoints"][0].startswith("한미반도체")


def test_no_semis_line_when_sox_small(tmp_path, monkeypatch):
    monkeypatch.setattr(regen, "find_snapshot", lambda *a, **k: _morning_snap(tmp_path, -1.2))    # [임의]
    out = collect.morning_followup(DAY, None, [], drafts_file=tmp_path / "none.json", quote=_quote)
    assert out is None


def _early_snap():
    return {"kind": "early", "as_of": "2026-12-08 10:00 KST",
            "morning_followup": {"semis": {"sox_change_pct": -2.65, "stocks": ["삼성전자", "SK하이닉스"]}},
            "watch_stocks": [{"name": "삼성전자", "price": 55000.0, "change_pct": -1.1},          # [임의]
                             {"name": "SK하이닉스", "price": 180000.0, "change_pct": -2.3}]}    # [임의]


def test_core_theme_required():
    snap = _early_snap()
    bad = "⏰ 제목\n📊 지수\n• 코스피 2,500.00 🔽-0.59%\n"
    assert any("핵심 테마 줄 빠짐" in f for f in validate.check_core_theme(bad, snap))
    good = bad + "• 삼성전자 🔽-1.10% · SK하이닉스 🔽-2.30% (간밤 필라델피아 반도체 🔽-2.65%)\n"
    assert validate.check_core_theme(good, snap) == []
    # 숫자 대조: 종목 등락률이 데이터와 다르면 실패
    wrong = bad + "• 삼성전자 🔽-1.50% · SK하이닉스 🔽-2.30%\n"
    assert any("삼성전자" in f for f in validate.check_numbers(wrong, snap))


def test_template_writer_has_semis_line():
    from kyungbun.writer import TemplateWriter
    snap = _early_snap() | {"weekday": "화", "basis": {"live": "12/8 10:00 기준"},
                            "kr_indexes": [{"name": "코스피", "price": 2500.0, "change_pct": -0.59}]}   # [임의]
    text = TemplateWriter().write(snap, "down")
    assert "삼성전자 🔽-1.10% · SK하이닉스 🔽-2.30% (간밤 필라델피아 반도체 🔽-2.65%)" in text


def test_stock_reason_tautology():
    text = """🔥 특징주
• 우리금융지주 🔺+3.10% - 은행 테마 상승세 (한국경제)
• 한미반도체 🔺+3.40% - 엔비디아向 장비 공급 계약 공시 (연합뉴스)
• 카카오 🔽-2.00% - 강세 지속
• 에코프로 🔺+4.00% - 2차전지 관련주 급등에 동참 (머니투데이)
• 현대차 🔺+1.00% - 외국인 매수세 유입
• HMM 🔽-1.00% - 운임 지수 하락 (서울경제)"""
    fails = validate.check_stock_reasons(text)
    hit = " ".join(fails)
    for n in ("우리금융지주", "카카오", "에코프로", "현대차"):
        assert n in hit
    for n in ("한미반도체", "HMM"):           # 구체적인 사건(계약 공시, 운임 지수)은 통과
        assert n not in hit


# [실제: 12/8 10:00 발송본 첫 문장, 사용자 전달] - 12/7 10:00 과 글자 그대로 같았음
REAL = "장 초반 수치는 빠르게 바뀔 수 있어 남은 장은 조심스럽게 지켜보겠습니다."


def _early_text(first, remark="오늘은 숫자보다 흐름을 보겠습니다."):
    return f"⏰ 12/8(화) 경분이 오전 장 시황 (10:00 기준)\n😐 {first}\n\n🐱 경분이 한마디: {remark}\n"


def test_same_slot_yesterday_and_today_previous(tmp_path):
    dp = _drafts(tmp_path, [
        {"kind": "early", "status": "published", "created_at": "2026-12-07T10:01:00+09:00",
         "text": _early_text("코스피가 소폭 내린 채 출발했습니다. " + REAL, "급할수록 원칙을 떠올려 봅니다.")},
        {"kind": "morning", "status": "published", "created_at": "2026-12-08T07:46:00+09:00", "text": MORNING_TEXT},
        {"kind": "closing", "status": "published", "created_at": "2026-12-07T16:05:00+09:00", "text": "x\ny"},
    ])
    now = datetime(2026, 12, 8, 10, 0, tzinfo=KST)
    prev = repeat.previous_sent("early", now.date(), dp)
    today = repeat.previous_sent_today("early", now, dp)
    assert prev["date"] == "2026-12-07" and prev["kind"] == "early"
    assert today["kind"] == "morning"                       # 오늘 직전 발송본 = 07:45 아침
    snap = {"previous_sent": prev, "previous_sent_today": today}
    warns = repeat.check(_early_text("외국인 매도에 코스피가 밀렸습니다. " + REAL), snap)
    assert any("전날 같은 시간대 발송본" in w and "글자 그대로" in w for w in warns)
    assert repeat.check(_early_text("외국인 매도에 코스피가 밀리며 출발했습니다."), snap) == []


def test_quote_failure_is_warning_not_block(tmp_path, monkeypatch):
    """삼성전자·SK하이닉스 시세 수집 실패 → 검증 실패 아님, 경고만 (2026-12-08 요청)."""
    monkeypatch.setattr(regen, "find_snapshot", lambda *a, **k: _morning_snap(tmp_path, 2.4))     # [임의]

    def broken(code):
        if code == "000660":
            raise TimeoutError("naver")
        return _quote(code)
    errors = []
    out = collect.morning_followup(DAY, None, errors, drafts_file=tmp_path / "none.json", quote=broken)
    assert out["semis"]["stocks"] == ["삼성전자"] and out["semis"]["failed"] == ["SK하이닉스"]
    snap = {"kind": "early", "morning_followup": out, "watch_stocks": out["watch"]}
    text = "⏰ 제목\n📊 지수\n• 삼성전자 🔽-1.10% (간밤 필라델피아 반도체 🔺+2.40%)\n"
    assert validate.check_core_theme(text, snap) == []                          # 받은 종목은 들어 있음
    assert any("SK하이닉스 시세 수집 실패" in w for w in validate.warnings(text, snap))
    # 둘 다 실패: 차단 없음, 경고만
    out2 = collect.morning_followup(DAY, None, [], drafts_file=tmp_path / "none.json",
                                    quote=lambda c: (_ for _ in ()).throw(TimeoutError("naver")))
    snap2 = {"kind": "early", "morning_followup": out2}
    assert validate.check_core_theme("⏰ 제목\n", snap2) == []
    assert any("삼성전자, SK하이닉스 시세 수집 실패" in w for w in validate.warnings("⏰ 제목\n", snap2))
    # 받은 종목이 글에서 빠지면 여전히 실패
    assert validate.check_core_theme("⏰ 제목\n", snap)


def test_driver_section_rejects_index_moves():
    """12:30 재료 섹션: 지수 움직임(결과)은 실패, 원인 사건은 통과. 첫 줄은 [실제: 12/8 12:30 발송본, 사용자 전달]"""
    text = """📰 오전장을 움직인 재료
• 코스피, 2%대 하락 딛고 상승 전환 (연합뉴스)
• 정부, 반도체 보조금 확대 발표 (한국경제)
• 국내 증시 낙폭 만회
🔥 오전 강세 종목
• 코스피 상장 한미반도체 🔺+3.40% - 장비 공급 계약 공시 (연합뉴스)"""
    fails = validate.check_driver_lines(text)
    assert len(fails) == 2 and "2%대 하락 딛고" in fails[0] and "낙폭 만회" in fails[1]


def test_no_fixed_sentence_instructions():
    """지시문에 그대로 옮길 수 있는 고정 맺음 문장을 '넣어라'로 주지 않음 (12/7·12/8 10:00, 12:30 반복의 원인)."""
    from kyungbun import slots, writer
    allp = writer.SYSTEM_PROMPT + slots.SLOT_RULES + str(slots.SPEC)
    assert "(예: '오늘은 조심스럽게 장을 지켜보겠습니다'" not in allp
    assert "자연스럽게 넣는다" not in allp
