"""아침 브리핑 전문가 코멘트 관련성 필터 (요청 5).

오늘 시장과 관련된 코멘트만 남깁니다. '관련'의 기준:
 - 지수·증시 전반 (코스피·코스닥·S&P·나스닥·증시·외국인 수급·환율·금리 등)
 - 업종 (반도체·2차전지·자동차 … + 그날 데이터에 나온 업종·종목 이름)
 - 이번 주(또는 오늘) 일정에 있는 이벤트 (FOMC·소비자물가·어도비 실적 …)
위 단어가 원문 발언(quote)·기사 제목에 하나도 없으면 제외하고 사유를 남깁니다.
(부동산·연금·개별 소형주 추천·가상자산 상품 홍보 같은 코멘트가 빠집니다)
"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger(__name__)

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
    items += list(snap.get("today_events") or []) + list(snap.get("tomorrow_events") or []) + list(snap.get("upcoming_key") or [])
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
    from .sources.news import excluded_source
    why = excluded_source(view.get("source", ""), view.get("link", ""), view.get("headline", ""))
    if why:
        return why                       # 12/17 [G]3: 전문가 시각에도 기사와 같은 제외 매체 목록
    text = f"{view.get('quote') or ''} {view.get('headline') or ''}"
    for w in words:
        if re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])" if w.isascii() else re.escape(w), text):
            return None
    return "오늘 시장(지수·업종·이번 주 일정)과 관련된 내용이 없음"


def market_context(snap: dict) -> str:
    """Claude 관련성 판정에 줄 '오늘 시장' 요약 (지수 움직임·이번 주 일정·주요 뉴스 제목)."""
    def rows(key):
        return ", ".join(f"{r.get('name')} {r.get('change_pct'):+.2f}%" for r in snap.get(key) or []
                         if isinstance(r, dict) and r.get("change_pct") is not None)
    events = ([i for d in snap.get("this_week_events") or [] for i in d.get("items") or []] + list(snap.get("today_events") or [])
              + list(snap.get("tomorrow_events") or []) + list(snap.get("upcoming_key") or []))
    news = [n.get("title", "") for n in snap.get("news") or []][:8]
    return "\n".join([f"해외 시장: {rows('global_markets')}", f"국내 지수: {rows('kr_previous_close') or rows('kr_indexes')}",
                      f"일정: {'; '.join(events[:14])}", f"주요 뉴스: {' / '.join(news)}"])


def _drop_line(v: dict, reason: str) -> str:
    return (f"전문가 코멘트 제외(관련성): {v.get('firm', '')} {v.get('name', '')} - {reason} "
            f"[{(v.get('headline') or '')[:40]}]")


def filter_views(views: list[dict], snap: dict, limit: int | None = None, judge=None) -> tuple[list[dict], list[str]]:
    """1차 단어 규칙 → 2차 Claude 판정(judge 가 있으면). 돌려주는 두 번째 값은 점검 기록(요약 한 줄 + 제외 사유).

    단어 규칙만으로는 '코스닥 상장 공모주 IPO 풍선효과' 같은 코멘트가 '코스닥' 때문에 통과하므로,
    API 키가 있으면 Claude 가 오늘 시장 요약과 비교해 판정합니다. 판정 실패 시 단어 규칙 결과를 씁니다.
    """
    words = keywords(snap)
    kept, audit = [], []
    for v in views:
        reason = why_unrelated(v, words)
        if reason:
            audit.append(_drop_line(v, reason))
        else:
            kept.append(v)
    method = "단어 규칙"
    if kept and judge:
        try:
            verdicts = judge(kept, market_context(snap))
            method = "단어 규칙 + Claude 판정"
            passed = []
            for i, v in enumerate(kept):
                vd = verdicts.get(i) or {}
                if vd.get("relevant", True):
                    passed.append(v)
                else:
                    audit.append(_drop_line(v, f"Claude 판정: {vd.get('reason', '오늘 시장과 무관')}"))
            kept = passed
        except Exception as e:  # noqa: BLE001
            method = f"단어 규칙 (Claude 판정 실패: {type(e).__name__})"
    final = kept[:limit] if limit else kept
    summary = f"전문가 관련성 필터: 후보 {len(views)}명 → 통과 {len(final)}명 ({method})"
    log.info(summary)
    for a in audit:
        log.info(a)
    return final, [summary] + audit
