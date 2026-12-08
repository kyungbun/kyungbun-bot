"""직전 발송본과 같은 표현 반복 (모의 테스트).
반복 구절 '부담을 안고 출발할 가능성', '세워 둔 원칙': [실제: 12/7·12/8 아침 발송본, 사용자 보고] / 나머지 문장: [임의]"""
import json
from datetime import date

from kyungbun import repeat, validate

PREV = ("☀️ 12/7(월) 경분이 아침 브리핑\n😿📉 국내 증시는 미국 약세 부담을 안고 출발할 가능성이 큽니다.\n\n본문\n\n"
        "🐱 경분이 한마디: 흔들릴수록 처음 세워 둔 원칙을 떠올려 보시면 좋겠습니다.\n\n⚠️ 정보 제공 목적이며 투자 권유가 아닙니다.")
TODAY_BAD = ("☀️ 12/8(화) 경분이 아침 브리핑\n😿📉 오늘도 국내 증시는 반도체 약세 부담을 안고 출발할 가능성이 있습니다.\n\n본문\n\n"
             "🐱 경분이 한마디: 이런 날일수록 세워둔 원칙을 다시 꺼내 보시죠.\n\n⚠️ 정보 제공 목적이며 투자 권유가 아닙니다.")
TODAY_OK = ("☀️ 12/8(화) 경분이 아침 브리핑\n😿📉 반도체 약세가 이어지며 국내 증시도 조심스러운 출발이 예상됩니다.\n\n본문\n\n"
            "🐱 경분이 한마디: 숫자보다 내 계좌의 비중을 한 번 점검해 보는 아침이면 충분합니다.\n\n⚠️ 정보 제공 목적이며 투자 권유가 아닙니다.")


def drafts(tmp_path):
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps({
        "a": {"kind": "morning", "status": "published", "created_at": "2026-12-07T07:46:00+09:00", "text": PREV},
        "b": {"kind": "morning", "status": "cancelled", "created_at": "2026-12-07T23:23:00+09:00", "text": "취소된 초안"},
        "c": {"kind": "closing", "status": "published", "created_at": "2026-12-07T16:05:00+09:00", "text": "마감"},
    }, ensure_ascii=False), encoding="utf-8")
    return p


def test_previous_sent_is_last_published_same_kind(tmp_path):
    prev = repeat.previous_sent("morning", date(2026, 12, 8), drafts(tmp_path))
    assert prev["date"] == "2026-12-07"
    assert prev["opening"] == "국내 증시는 미국 약세 부담을 안고 출발할 가능성이 큽니다."
    assert prev["remark"].startswith("흔들릴수록 처음 세워 둔 원칙")
    assert repeat.previous_sent("morning", date(2026, 12, 7), drafts(tmp_path)) is None   # 같은 날은 제외


def test_repeat_flagged_and_fresh_text_passes(tmp_path):
    snap = {"previous_sent": repeat.previous_sent("morning", date(2026, 12, 8), drafts(tmp_path))}
    warns = repeat.check(TODAY_BAD, snap)
    print(warns)
    assert any("첫 문장" in w and "부담을안고출발할가능성" in w for w in warns)
    assert any("한마디" in w and "세워둔원칙" in w for w in warns)
    assert repeat.check(TODAY_OK, snap) == []


def test_market_phrases_and_cross_sentence_are_not_repeats():
    """가짜 경보 2건: 구절 '변동성이 이어질', 'FOMC를 앞', 문장 경계를 넘은 '실수있FOMC' [실제: 12/8 08:14 초안, 사용자 보고]
    / 앞뒤 문장 [임의]"""
    snap = {"previous_sent": {"date": "2026-12-07",
                              "opening": "변동성이 이어질 수 있어 신중한 접근이 필요합니다.",
                              "remark": "조급함이 가장 비싼 실수일 수 있습니다. FOMC를 앞두고 비중을 점검해 보세요."}}
    today = ("☀️ 12/8(화) 경분이 아침 브리핑\n😿📉 반도체 약세 속에 변동성이 이어질 것으로 보입니다.\n\n본문\n\n"
             "🐱 경분이 한마디: 서두르면 놓치는 것이 많을 수 있습니다. FOMC를 앞둔 주에는 숨을 고르시죠.\n\n⚠️ 정보 제공 목적이며 투자 권유가 아닙니다.")
    assert repeat.check(today, snap) == []
    assert repeat.common_phrases("실수일 수 있습니다", "FOMC를 앞두고") == []


def test_repeat_is_warning_not_block(tmp_path):
    snap = {"kind": "morning", "as_of": "2026-12-08 07:45 KST",
            "previous_sent": repeat.previous_sent("morning", date(2026, 12, 8), drafts(tmp_path))}
    assert not any("반복" in f for f in validate.check(TODAY_BAD, snap))
    assert any("전날 같은 시간대 발송본(2026-12-07)과 같은 표현 반복" in w for w in validate.warnings(TODAY_BAD, snap))
