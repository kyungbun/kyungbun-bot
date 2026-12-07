"""뉴스·전문가 코멘트 신선도/정합성 필터 (개선요청 0-5).

- 48시간보다 오래된 기사, 발행 시각을 알 수 없는 기사는 뺍니다.
- '이번 주/다음 주/지난주/오늘/내일' 같은 상대 표현은 기사가 나온 날 기준이라,
  지금과 주(週)나 날짜가 다르면 뜻이 달라지므로 뺍니다.
- 전문가 코멘트가 말하는 방향(상승/하락)이 실제 지수 움직임과 반대로 보이면 경고만 남깁니다 (자동 제외 안 함).
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
MAX_AGE_HOURS = 48
WEEK_WORDS = re.compile(r"이번\s?주|금주|다음\s?주|내주|지난\s?주|전주")
DAY_WORDS = re.compile(r"오늘|금일|내일|명일|어제|전일")
UP = re.compile(r"상승|반등|강세|오름|오를|올라|회복|랠리|상승\s?출발")
DOWN = re.compile(r"하락|약세|내림|내릴|떨어|조정|급락|하락\s?출발|밀릴")


def too_old(ts: float | None, now_ts: float, max_age_hours: float = MAX_AGE_HOURS) -> bool:
    return ts is None or now_ts - ts > min(max_age_hours, MAX_AGE_HOURS) * 3600


def relative_mismatch(text: str, ts: float | None, now_ts: float) -> bool:
    if ts is None:
        return False
    pub, now = datetime.fromtimestamp(ts, KST), datetime.fromtimestamp(now_ts, KST)
    if WEEK_WORDS.search(text) and pub.isocalendar()[:2] != now.isocalendar()[:2]:
        return True
    return bool(DAY_WORDS.search(text) and pub.date() != now.date())


def keep(item: dict, now_ts: float, max_age_hours: float = MAX_AGE_HOURS) -> bool:
    text = " ".join(str(item.get(k) or "") for k in ("title", "headline", "summary"))
    ts = item.get("published_ts")
    return not too_old(ts, now_ts, max_age_hours) and not relative_mismatch(text, ts, now_ts)


# 방향 단어 바로 뒤에서 뜻을 뒤집는 표현: '하락 우려 축소'(→상승 쪽), '상승 폭 둔화'(→하락 쪽)
_RISK = r"(?:에\s?대한\s?)?(?:우려|가능성|위험|리스크|압력|압박|폭|부담|공포|여지|전망|베팅|심리)"
_SHRINK = r"(?:축소|완화|감소|줄|해소|진정|둔화|낮아|약화|후퇴|제한|사라|꺾|반납|일단락)"
FLIP = re.compile(rf"\S{{0,2}}\s?{_RISK}\S{{0,2}}\s?(?:[이가은는도]\s)?{_SHRINK}")
# 뜻을 없애는 표현: '하락하지 않', '조정은 제한적', '하락세 멈춰', '하락 없'
CANCEL = re.compile(r"\S{0,3}\s?(?:[은는이가도]\s)?(?:하지\s?않|되지\s?않|않|없|제한적|멈추|멈췄|멈출|그칠|마무리|끝나|끝났)")
NEG_BEFORE = re.compile(r"(?:우려|걱정|공포)\S{0,3}\s?$")


def _signed_hits(text: str, rx: re.Pattern, sign: int) -> int:
    total = 0
    for m in rx.finditer(text):
        after = text[m.end(): m.end() + 16]
        if FLIP.match(after):
            total -= sign                       # '하락 우려 축소' = 상승 쪽 신호
        elif CANCEL.match(after):
            continue                            # '하락하지 않을 것' = 방향 없음
        else:
            total += sign
    return total


def direction(text: str) -> int:
    """상승(+1)·하락(-1)·불명(0). 부정어·축소 표현이 붙으면 뒤집거나 없앱니다.
    예) '하락 우려 축소' → +1, '상승 폭 둔화' → -1, '하락하지 않을 것' → 0."""
    score = _signed_hits(text, UP, 1) + _signed_hits(text, DOWN, -1)
    return 1 if score > 0 else -1 if score < 0 else 0


def direction_warnings(views: list[dict], market_pct: float | None, threshold: float = 0.5) -> list[str]:
    """지수가 threshold% 넘게 움직였는데 코멘트가 반대 방향 단어를 쓰면 '경고만' 남깁니다.

    단어 매칭은 '상승 폭 축소'처럼 틀리기 쉬워서 자동으로 빼지 않고, 검수자가 보고 판단합니다.
    """
    if market_pct is None or abs(market_pct) < threshold:
        return []
    actual = 1 if market_pct > 0 else -1
    out = []
    for v in views:
        said = direction(v.get("quote") or f"{v.get('headline', '')} {v.get('summary', '')}")
        if said and said != actual:
            out.append(f"전문가 코멘트 방향 확인 필요: {v.get('firm')} {v.get('name')} "
                       f"('{'상승' if said > 0 else '하락'}' 쪽 표현, 실제 코스피 {market_pct:+.2f}%)")
    return out
