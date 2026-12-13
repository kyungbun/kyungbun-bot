"""12/13 [B] P1-3 한마디 구조 검사.
실제 문장: 12/7~12/13 발송본 18개 전문은 이 작업 환경에 없음 (서버 data/drafts.json) → 배포 뒤 점검 'remarks … --check' 로 서버에서 적용.
여기서는 사용자가 전달한 실제 구절만 [실제: 사용자 전달 구절] 로 쓰고, 나머지 문장은 [임의]."""
import json
from datetime import date

from kyungbun import postcheck, remarks, validate

# 끝 구절('마음에 남으셨을 것 같습니다', '쉬셔도 좋겠습니다', '살펴보셔도/확인하셔도/보셔도 괜찮겠습니다')은
# [실제: 사용자 전달 구절, 12/13 주간 발송본·12/10 이후 변형], 앞에 붙인 말('계좌 화면이' 제외: 실제)·'오늘은'·'흐름만'·'일정만'·'결과는' 은 [임의]
REAL_FRAGMENTS = [
    "계좌 화면이 마음에 남으셨을 것 같습니다.",
    "오늘은 쉬셔도 좋겠습니다.",
    "흐름만 살펴보셔도 괜찮겠습니다.",
    "일정만 확인하셔도 괜찮겠습니다.",
    "결과는 보셔도 괜찮겠습니다.",
]


def test_real_fragments_all_caught():
    caught = [f for f in REAL_FRAGMENTS if remarks.tone_problems(f)]
    assert caught == REAL_FRAGMENTS
    assert remarks.tone_problems(REAL_FRAGMENTS[0])[0].startswith("감정 짐작")
    assert all(remarks.tone_problems(f)[0].startswith("권유 어미") for f in REAL_FRAGMENTS[1:])


def test_variants_caught_structurally():                # [임의] 문장: 문구가 달라도 같은 구조면 걸림
    for s in ("차트를 잠시 덮어두셔도 좋겠습니다.", "한 발 물러서는 것도 방법입니다.", "오늘은 쉬어 가는 편이 낫겠습니다.",
              "숨 한번 고르고 가시면 어떨까요.", "편안한 저녁 보내시길 바랍니다.", "답답한 마음이 드실 수 있습니다."):
        assert remarks.tone_problems(s), s


def test_facts_pass():                                  # [임의] 사실 관점 문장
    for s in ("외국인은 사흘째 순매도였지만 하루 규모는 매일 줄었습니다.",
              "CPI 발표가 같은 주에 PPI·소매판매와 이어서 나옵니다.",
              "코스닥은 내렸어도 상승 종목 수는 하락 종목보다 많았습니다."):
        assert remarks.tone_problems(s) == [], s
    assert all(remarks.tone_problems(p) == [] for p in sum(remarks.POOL.values(), []))   # AI 없는 비상 문장도 통과


def test_same_ending_as_recent_five():                  # [임의]
    recent = ["외국인 매도는 사흘째 이어지고 있습니다.", "다음 주 일정이 많이 몰려 있습니다."]
    assert any("같은 끝맺음" in p for p in remarks.tone_problems("반도체 비중이 다시 커지고 있습니다.", recent))
    assert remarks.tone_problems("반도체 비중이 다시 커졌습니다.", recent) == []
    old = ["a는 이어지고 있습니다."] + ["b입니다."] * 5          # 6번째 전 것은 비교 안 함
    assert remarks.tone_problems("c가 늘고 있습니다.", old) == []


def test_validate_uses_tone_check():
    text = "본문\n\n🐱 경분이 한마디: 오늘은 흐름만 살펴보셔도 괜찮겠습니다.\n\n⚠️ 면책"   # [실제 구절] + [임의 본문]
    assert any(f.startswith("한마디 톤: 권유 어미") for f in validate.check_remark_tone(text, {"recent_sent_remarks": []}))


def test_remarks_check_report(tmp_path):
    f = tmp_path / "drafts.json"
    rows = {str(i): {"kind": "closing", "status": "published", "created_at": f"2026-12-{8 + i:02d}T16:05:00+09:00",
                     "mood": "down", "text": f"🐱 경분이 한마디: {t}\n\n⚠️ 면책"}
            for i, t in enumerate(REAL_FRAGMENTS[1:] + ["외국인 매도 규모는 매일 줄었습니다."])}   # [실제 구절] + [임의] 1개
    f.write_text(json.dumps(rows), encoding="utf-8")
    rep = remarks.check_report(remarks.sent_between(date(2026, 12, 7), date(2026, 12, 13), f))
    assert rep.startswith("[구조 검사] 5개 중 4개 걸림(검증 실패) · 경고만 0개 · 감정 짐작 0 · 권유 어미 4 · 같은 끝맺음 2")
    assert postcheck.parse("remarks 2026-12-07 2026-12-13 --check")[0][-1] == "--check"
