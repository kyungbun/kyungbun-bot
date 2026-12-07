"""아침 브리핑 전문가 코멘트 관련성 필터 (요청 5).

오늘 시장과 관련된 코멘트만 남깁니다. '관련'의 기준:
 - 지수·증시 전반 (코스피·코스닥·S&P·나스닥·증시·외국인 수급·환율·금리 등)
 - 업종 (반도체·2차전지·자동차 … + 그날 데이터에 나온 업종·종목 이름)
 - 이번 주(또는 오늘) 일정에 있는 이벤트 (FOMC·소비자물가·어도비 실적 …)
위 단어가 원문 발언(quote)·기사 제목에 하나도 없으면 제외하고 사유를 남깁니다.
(부동산·연금·개별 소형주 추천·가상자산 상품 홍보 같은 코멘트가 빠집니다)
"""
from __future__ import annotations

import re

MARKET_WORDS = [
    "코스피", "코스닥", "KOSPI", "KOSDAQ", "S&P", "나스닥", "다우", "필라델피아", "증시", "주식시장", "국내 시장",
    "미국 시장", "글로벌 시장", "지수", "외국인", "기관", "수급", "매수세", "매도세", "환율", "원/달러", "원·달러",
    "달러", "금리", "국채", "채권", "연준", "Fed", "FOMC", "기준금리", "금통위", "한국은행", "물가", "CPI", "PCE",
    "고용", "경기", "실적", "밸류에이션", "PER", "주가", "랠리", "변동성", "VIX", "유가", "엔화", "위안",
]
SECTOR_WORDS = [
    "반도체", "메모리", "HBM", "2차전지", "이차전지", "배터리", "바이오", "제약", "헬스케어", "자동차", "조선", "방산",
    "은행", "금융주", "증권주", "보험", "인터넷", "플랫폼", "AI", "인공지능", "원전", "전력", "화장품", "건설",
    "철강", "화학", "정유", "에너지", "게임", "엔터", "통신", "유통", "기술주", "빅테크", "성장주", "가치주",
    "배당주", "소비재", "운송", "항공", "해운",
]
# 일정 문자열에서 뽑은 낱말 중 너무 흔해서 관련성 판단에 쓰지 않는 것
_GENERIC = {"발표", "실적", "미국", "한국", "중국", "일본", "유로존", "국내", "전월비", "전년비", "예상", "잠정",
            "확정", "속보", "지수", "회의", "결과", "만기일", "동시", "선물", "옵션", "장전", "장후", "개장", "전"}


def _event_words(snap: dict) -> set[str]:
    items = [i for d in snap.get("this_week_events") or [] for i in d.get("items") or []]
    items += list(snap.get("today_events") or [])
    words = set()
    for it in items:
        it = re.sub(r"\d{1,2}:\d{2}|[^\w\s·&/]", " ", str(it))
        for w in re.split(r"[\s·()/]+", it):
            if len(w) >= 2 and w not in _GENERIC and not w.isdigit():
                words.add(w)
    return words


def _data_names(snap: dict) -> set[str]:
    us = snap.get("us_last_session") or {}
    rows = list(us.get("sectors") or []) + list(us.get("bigtech") or [])
    rows += [r for rs in (snap.get("rankings") or {}).values() for r in rs]
    return {re.sub(r"\(.*?\)", "", str(r.get("name", ""))).strip() for r in rows if isinstance(r, dict)} - {""}


def keywords(snap: dict) -> list[str]:
    return sorted(set(MARKET_WORDS) | set(SECTOR_WORDS) | _event_words(snap) | _data_names(snap), key=len, reverse=True)


def why_unrelated(view: dict, words: list[str]) -> str | None:
    """관련 있으면 None, 없으면 제외 사유."""
    text = f"{view.get('quote') or ''} {view.get('headline') or ''}"
    for w in words:
        if re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])" if w.isascii() else re.escape(w), text):
            return None
    return "오늘 시장(지수·업종·이번 주 일정)과 관련된 내용이 없음"


def filter_views(views: list[dict], snap: dict, limit: int | None = None) -> tuple[list[dict], list[str]]:
    words = keywords(snap)
    kept, dropped = [], []
    for v in views:
        reason = why_unrelated(v, words)
        if reason:
            dropped.append(f"전문가 코멘트 제외(관련성): {v.get('firm', '')} {v.get('name', '')} - {reason} "
                           f"[{(v.get('headline') or '')[:40]}]")
        else:
            kept.append(v)
    return (kept[:limit] if limit else kept), dropped
