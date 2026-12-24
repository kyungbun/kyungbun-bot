"""안정화 F·G·H·I: 문구 검사는 phrases.yaml 하나로 모든 줄에, 반복은 하루 장부로 (모의 테스트).
값 표시: [실제: 출처] / [임의]."""
import re
from datetime import date
from pathlib import Path

import pytest

from kyungbun import ledger, phrases, releases, state, writer

# 같은 문장을 어느 자리에 넣어도 잡혀야 함 (전엔 한마디만/체크포인트만 검사)
PLACES = {
    "헤드라인": "☀️ 제목\n{s}\n\n📊 지수\n• 코스피 5,000.00 🔺+1.00%",
    "본문 줄": "☀️ 제목\n인사입니다.\n\n📰 재료\n• {s}",
    "체크포인트": "☀️ 제목\n인사입니다.\n\n👀 오늘 체크포인트\n• {s}",
    "한마디": "☀️ 제목\n인사입니다.\n\n🐱 경분이 한마디: {s}",
}
REAL = [                                                          # 모두 [실제: 사용자 전달 발송본·초안 표현]
    ("G", "수급 흐름을 살펴볼 필요가 있습니다."), ("G", "환율과 함께 보는 편이 좋겠습니다."),
    ("G", "함께 보는 편이 정확합니다."), ("G", "삼성전자가 시가총액 1위답게 버텼습니다."),
    ("H", "등록된 주요 일정 없음 대신 아래 휴장 일정 확인"), ("H", "마감 분석 기사에서 상승 마감 확인"),
    ("H", "두 주체의 방향은 같습니다(기간은 서로 다름)"), ("H", "오늘은 이번 주 오늘 포함 남은 거래일 1일"),
    ("I", "기관이 12,983억 순매수"), ("I", "원/달러 1,309.50 🔽-0.21%"), ("I", "WTI 유가 84.52 🔺+0.10%"),
    ("I", "금 3,615.80 🔺+0.10%"), ("I", "나스닥100 선물 28,003 🔽-0.51%"),
    ("I", "미국 반도체 약세(하락 신호) → 하락 신호와 달리 상승"),
    ("J", "삼성바이오로직스 🔺+5%대"), ("J", "키움증권 한지영: 반등 (ziksir.com)")]


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("cls,s", REAL)
def test_every_phrase_caught_in_every_place(cls, s, place):
    hits = phrases.check(PLACES[place].format(s=s))
    assert any(h.cls == cls for h in hits), (place, s)


def test_label_leak_any_bullet():
    assert phrases.check("• 아침 체크포인트 반도체: 삼성전자 🔽-2.10%")                       # [실제: 사용자 전달 12/22]
    assert not phrases.check("👀 오늘 체크포인트\n• 반도체: 삼성전자 🔽-2.10%")


def test_reported_speech_and_normal_lines_pass():
    ok = ["• 키움증권 한지영: 환율을 지켜볼 필요가 있다고 설명 (연합뉴스)", "• 금 3,615.80달러 🔺+0.10%", "• 코스피 5,000선 회복",
          "• 원/달러 1,309.50원 🔽-0.21%", "• 비트코인(달러) 98,200.00 🔺+2.10%", "• 기관 +1조 2,983억 · 외국인 -4,240억",
          "외국인은 월초에 매수하는 편입니다.", "아름답게 마감했습니다."]                                    # [임의]
    assert phrases.check("\n".join(ok)) == []


def test_unconfirmed_result_line_survives_clean():
    """'확인 안 됨'(재료 문구 금지)이 '결과 확인 못 함 (발표치 출처 2곳 확인 안 됨)' 줄까지 지우던 문제."""
    for why in (releases.REASON_SOURCES, releases.REASON_DAY, releases.REASON_EARN_DAY):
        t = f"📢 발표 결과\n• 미국 11월 근원 PCE 물가: {releases.UNCONFIRMED} ({why})"
        assert writer.clean(t) == t
    assert "재료" not in writer.clean("🔥 특징주\n• 한진칼 -17.42% - 뚜렷한 재료 확인 안 됨\n• A +1.00% - 수주")


def test_banned_words_live_only_in_yaml():
    """새 금지 표현을 코드에 흩어 놓지 않음: 옛 목록 이름이 다시 생기면 실패."""
    root = Path(phrases.__file__).parent
    for f in root.glob("*.py"):
        assert not re.search(r"^(?:BANNED_PHRASES|TONE_BANNED|EVAL_WORDS|INTERNAL_CP|LABEL_LEAK) =", f.read_text(encoding="utf-8"), re.M), f
    assert {r.cls for r in phrases.rules().values()} >= {"G", "H", "I"}


# ---------- F: 하루 문장 장부 ----------
DAY = date(2026, 12, 22)
AM = "☀️ 제목\n이번 주 남은 거래일은 2일입니다.\n\n👀 오늘 체크포인트\n• 외국인이 12일 연속 순매도 중입니다"     # [실제: 12/22 발송본 표현]


@pytest.mark.parametrize("later", ["이번 주 거래일은 이틀 남았습니다.", "오늘이 이번 주 마지막 거래일입니다."])
@pytest.mark.parametrize("place", PLACES)
def test_same_fact_in_other_words_same_day(later, place):
    ledger.record(DAY, "morning", AM, "2026-12-22T07:50")
    got = ledger.check(PLACES[place].format(s=later), ledger.load(DAY, "closing"))
    assert any("이번 주 거래일 수" in g and "07:50" in g for g in got), got
    assert ledger.load(DAY, "us_pre") == []


def test_streak_fact_and_same_sentence():
    ledger.record(DAY, "morning", AM, "2026-12-22T07:50")
    led = ledger.load(DAY, "early")
    assert any("외국인 12일 연속" in g for g in ledger.check("제목\n외국인 순매도가 12거래일째입니다.", led))
    assert ledger.check("제목\n외국인은 순매수로 돌아섰습니다.", led) == []
    assert len(state.load(DAY)["ledger"]) == 1


def test_sections_and_remark_restating_flows():
    flow = "💰 코스피 수급\n• 기관 +1조 2,983억\n• 외국인 -4,240억"                                       # [실제: 12/21 마감 수급]
    t = f"🌙 제목\n코스피가 올랐습니다.\n\n{flow}\n\n🐱 경분이 한마디: 외국인은 -4,240억을 팔았습니다."
    assert any("수급 블록 숫자" in g for g in ledger.check(t))
    t = "☀️ 제목\n12/25(금)은 휴장입니다.\n\n👀 오늘 체크포인트\n• 12/25(금) 성탄절 휴장을 앞둔 날입니다"      # [실제: 휴장일] 문장 [임의]
    assert any("같은 글 안 반복" in g for g in ledger.check(t))
