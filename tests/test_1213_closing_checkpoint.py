"""12/13 [3]: 마감시황 체크포인트 제목 — 다음 거래일이 다음 주면 '다음 주 체크포인트'.
날짜는 달력 기준 [실제: 2026년 달력·한국 공휴일(holidays 패키지)], 공휴일 추가(extra_holidays)·본문은 [임의]."""
from datetime import date

from kyungbun import validate
from kyungbun.collect import checkpoint_title
from kyungbun.market_calendar import next_trading_day


def _t(d, extra=None):
    return checkpoint_title(d, next_trading_day(d, extra))


def test_titles():
    assert _t(date(2026, 12, 11)) == "다음 주 체크포인트"                 # 금 → 월
    assert _t(date(2026, 12, 10)) == "내일 체크포인트"                    # 목 → 금
    assert _t(date(2026, 12, 24)) == "다음 주 체크포인트"                 # 목, 12/25 성탄절 휴장 → 12/28(월)
    assert _t(date(2026, 12, 30)) == "다음 주 체크포인트"                 # 수, 12/31 휴장·1/1 → 2027-01-04(월)
    assert _t(date(2026, 12, 15), ["2026-12-16"]) == "내일 체크포인트"    # 화, 수요일 임시 휴장 → 목(같은 주) [임의 휴장]


PREVIEW = "🌙 오늘 밤 미국장 미리보기 (16:00 기준)\n• 나스닥100 선물 26,533 🔺+0.16% · FOMC 금리 결정 12/17(목) 04:00\n"   # [임의]


def test_validate_title_and_dups():
    snap = {"kind": "closing", "checkpoint_title": "다음 주 체크포인트", "tonight_us": []}
    wrong = PREVIEW + "👀 내일 체크포인트\n• 다음 거래일(12/14(월)) 일정: 옵션만기\n"
    assert any("체크포인트 제목" in f for f in validate.check_closing_dups(wrong, snap))
    ok = PREVIEW + "👀 다음 주 체크포인트\n• 다음 거래일(12/14(월)) 일정: 옵션만기\n"
    assert validate.check_closing_dups(ok, snap) == []
    dup = PREVIEW + "👀 다음 주 체크포인트\n• 🇺🇸 FOMC 금리 결정 결과\n"           # 미리보기 반복 검사도 '다음 주'에서 동작
    assert any("미국장 미리보기 이벤트를 반복" in f for f in validate.check_closing_dups(dup, snap))
    old = dict(snap, checkpoint_title="내일 체크포인트")
    assert validate.check_closing_dups(PREVIEW + "👀 내일 체크포인트\n• 옵션만기\n", old) == []
