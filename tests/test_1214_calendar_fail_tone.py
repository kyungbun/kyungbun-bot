"""12/14 결정 1·2·[B] 보완 (모의 테스트).
- 일정 수집 실패 → '일정을 불러오지 못했습니다' (0건일 때만 '확인된 주요 일정이 없습니다')
- 한마디 '최근 5개와 같은 끝맺음' → 검수 경고 (감정 짐작·권유 어미는 검증 실패 유지)
- 감정 짐작 추가: '~시겠지만'·'~으시겠', '마음이 덜/더 + 동사'
스냅샷 픽스처는 테스트용 가짜 데이터 [임의]. 12/11 early 구절만 [실제: 사용자 전달, remarks --check DM]."""
import json
from datetime import date
from pathlib import Path

from kyungbun import collect, remarks, validate
from kyungbun.sources import econcal
from kyungbun.writer import TemplateWriter, drop_empty_sections

FIX = Path(__file__).parent / "fixtures"


def _load(kind):
    return json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))


# ── 결정 2: 일정 실패 표시 ─────────────────────────────────────────

def test_weekly_failed_vs_zero_events():
    snap = _load("weekly")
    failed = dict(snap, next_week_events=[], next_week_events_failed=True)
    text = TemplateWriter().write(failed, "flat")
    assert "• 일정을 불러오지 못했습니다" in text and "확인된 주요 일정이 없습니다" not in text
    assert validate.check_calendar_failed(text, failed) == []

    zero = dict(snap, next_week_events=[], next_week_events_failed=False)
    text0 = TemplateWriter().write(zero, "flat")
    assert "일정을 불러오지 못했습니다" not in text0
    assert validate.check_calendar_failed(text0, zero) == []


def test_validate_flags_wrong_calendar_text():
    snap = dict(_load("weekly"), next_week_events=[], next_week_events_failed=True)
    bad = "📅 다음 주 주요 일정\n• 확인된 주요 일정이 없습니다"
    probs = validate.check_calendar_failed(bad, snap)
    assert any("확인된 주요 일정이 없습니다" in p for p in probs) and any("표시 없음" in p for p in probs)
    ok_snap = dict(snap, next_week_events_failed=False)
    assert validate.check_calendar_failed("• 일정을 불러오지 못했습니다", ok_snap)


def test_morning_and_closing_failed_section():
    for kind in ("morning", "closing"):
        snap = dict(_load(kind), calendar_failed=True, today_events=[], tomorrow_events=[], upcoming_events=[])
        text = TemplateWriter().write(snap, "flat")
        assert "📅 일정\n• 일정을 불러오지 못했습니다" in text, kind
        assert validate.check_calendar_failed(text, snap) == [], kind
        assert "📅 일정\n• 일정을 불러오지 못했습니다" in drop_empty_sections(text), kind   # 빈 섹션 정리에 안 지워짐


def test_calendar_items_status_failed(monkeypatch):
    class S:
        raw = {"calendar": {"auto": True}}
        extra_holidays = []
    monkeypatch.setattr(collect.fed, "decision_days", lambda: set())
    monkeypatch.setattr(collect.events, "between", lambda a, b: [])
    monkeypatch.setattr(econcal, "collect", lambda *a, **k: ([], [econcal.CALENDAR_FAILED]))
    from kyungbun.sources import ffcal
    monkeypatch.setattr(ffcal, "fetch", lambda: [])
    st, errs = {}, []
    collect._calendar_items(S(), errs, date(2026, 12, 14), date(2026, 12, 18), status=st)
    assert st.get("failed") is True

    monkeypatch.setattr(econcal, "collect", lambda *a, **k: ([], []))     # 수집은 됐는데 0건
    st = {}
    collect._calendar_items(S(), [], date(2026, 12, 14), date(2026, 12, 18), status=st)
    assert not st.get("failed")

    def boom(*a, **k):
        raise TimeoutError("x")
    monkeypatch.setattr(econcal, "collect", boom)                           # 예외도 실패로
    st = {}
    collect._calendar_items(S(), [], date(2026, 12, 14), date(2026, 12, 18), status=st)
    assert st.get("failed") is True


# ── 결정 1: 같은 끝맺음은 경고 ───────────────────────────────────────

REM = "본문\n\n🐱 경분이 한마디: 반도체 비중이 다시 커지고 있습니다.\n\n⚠️ 면책"          # [임의]
RECENT = ["외국인 매도는 사흘째 이어지고 있습니다."]                                       # [임의]


def test_same_ending_is_warning_not_fail():
    snap = {"recent_sent_remarks": RECENT}
    assert validate.check_remark_tone(REM, snap) == []
    assert any("같은 끝맺음" in w for w in validate.remark_ending_warnings(REM, snap))
    assert any("같은 끝맺음" in w for w in validate.warnings(REM, dict(_load("morning"), **snap)))


def test_emotion_and_advice_still_fail():
    for s in ("오늘은 흐름만 살펴보셔도 괜찮겠습니다.",                # [실제: 12/13 사용자 전달 구절, 앞말 '오늘은 흐름만' 임의]
              "화면 보기가 쉽지 않으시겠지만 일정만 보면 마음이 덜 흔들립니다."):   # 아래 테스트 참고
        text = f"본문\n\n🐱 경분이 한마디: {s}\n\n⚠️ 면책"
        assert validate.check_remark_tone(text, {"recent_sent_remarks": []}), s


# ── [B] 보완: 독자 상태 짐작 ─────────────────────────────────────────

def test_1211_early_now_caught():
    # 앞뒤 구절 [실제: 12/11 early, 사용자 전달], 가운데 '일정만 보면' 은 [임의] (원문 '…' 부분)
    s = "화면 보기가 쉽지 않으시겠지만 일정만 보면 마음이 덜 흔들립니다."
    probs = remarks.tone_problems(s, [])
    assert any(p.startswith("감정 짐작") for p in probs)
    assert remarks.EMOTION_GUESS.search("일정만 보면 마음이 덜 흔들립니다.")      # 뒤 구절만으로도 걸림
    assert remarks.EMOTION_GUESS.search("화면 보기가 쉽지 않으시겠지만 일정은 그대로입니다.")


def test_variants_caught():                                     # [임의]
    for s in ("바쁘시겠지만 일정은 확인해 둘 만합니다.", "많이 놀라셨겠지만 지수는 제자리입니다.",
              "마음이 더 급해지는 날입니다.", "마음이 한결 가벼워지는 숫자입니다.", "피곤하시겠죠."):
        assert remarks.EMOTION_GUESS.search(s), s


def test_no_false_positive_on_normal_sentences():
    # 정상 표현: 인사·사실 문장 [임의] — 아래 실제 문장 검사와 함께 봄
    for s in ("주말 잘 보내셨나요?", "한 주 동안 수고 많으셨습니다.", "마음에 드는 종목이 많은 날입니다.",
              "외국인은 사흘째 순매도입니다.", "환율은 1주 전보다 내렸습니다.", "다음 주에는 FOMC 가 있습니다."):
        assert not remarks.EMOTION_GUESS.search(s), s
    # 템플릿 한마디 문장 전부 통과 (--no-ai·AI 실패 때 나가는 문장)
    for pool in remarks.POOL.values():
        for p in pool:
            assert remarks.tone_problems(p, []) == [], p


def test_no_false_positive_on_real_sentences_in_repo():
    """저장소에 '[실제' 표시와 함께 인용된 실제 발송본·실제 문구 전부에 새 감정 짐작 규칙을 돌려 오탐 0건."""
    import re
    root = Path(__file__).parent
    n, hits = 0, []
    for f in sorted(root.glob("test_*.py")) + [root.parent / "docs" / "verification_log.md"]:
        if f.name == Path(__file__).name:
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            if "실제" not in line:
                continue
            for s in re.findall(r"['\"“‘]([^'\"”’]{6,})['\"”’]", line):
                if re.search(r"[가-힣]", s):
                    n += 1
                    if remarks.EMOTION_GUESS.search(s) and "감정 짐작" not in line \
                            and "쉽지 않으시겠지만" not in s:     # 걸려야 하는 실제 예시(12/11 early)는 제외
                        hits.append(s)
    assert n > 100 and hits == []


def test_check_report_marks_ending_only_as_warning():
    rows = [{"date": "2026-12-08", "kind": "early", "remark": "외국인 매도는 사흘째 이어지고 있습니다."},      # [임의]
            {"date": "2026-12-09", "kind": "early", "remark": "반도체 비중이 다시 커지고 있습니다."}]       # [임의]
    rep = remarks.check_report(rows)
    assert rep.startswith("[구조 검사] 2개 중 0개 걸림(검증 실패) · 경고만 1개")
    assert "⚠️ 2026-12-09 early" in rep and "✅ 2026-12-08 early" in rep
