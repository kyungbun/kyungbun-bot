"""있어야 할 섹션이 조용히 빠졌는지 (안정화 L, 사례 15).

[실제: 텔레그램 초안, 12/22 미국장 프리뷰에 급락 이유·금리·선물 변화·국내 연결·다음 날 밤 지표가 모두 없었음]
writer 는 자료가 비면 섹션을 말없이 생략한다. 그래서 수집 단계가 섹션마다 snap["coverage"][키] = {state, why} 를 남기고
(ok 받음 / fail 수집 실패 / none 해당 없음), 발송 전에 이 표로 글과 대조한다.
- 수집 실패 → 실패, 자료가 있는데 글에 제목이 없음 → 실패, 해당 없음 → 통과
- 자료가 없는데 상태 기록도 없음(예전 스냅샷) → 경고 '확인 못 함'
- 받았던 자료가 뒤에 없어짐 → 실패
섹션 안에서도 꼭 있어야 할 줄(지수·금리·달러·환율·선물, rows_for)을 하나씩 본다: 금리만 있고 달러인덱스가 없는 것도 실패.
제목은 writer.py 의 문자열 그대로다 (tests/test_stabilize_cases.py 의 test_L_table_matches_writer 가 대조).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import NamedTuple

OK, FAILED, NONE = "ok", "fail", "none"
# 일정 수집 실패는 본문이 '일정을 불러오지 못했습니다'라고 밝히면(12/14 요청, validate.check_calendar_failed 가 강제) 조용히 빠진 것이 아님 → 경고
SAID = {("us_pre", "tonight"), ("weekly", "next_week"), ("us_weekly", "next_week")}
SAID_LINE = "일정을 불러오지 못했습니다"


class Section(NamedTuple):
    key: str
    label: str
    have: Callable[[dict], bool]
    head: str


def _rows(key: str) -> Callable[[dict], bool]:
    return lambda s: bool(s.get(key))


def _priced(key: str) -> Callable[[dict], bool]:
    return lambda s: any(r.get("price") is not None for r in s.get(key) or [])


def _world(live: bool | None) -> Callable[[dict], bool]:
    """아침 해외 시세 블록: 미국 종가(False) / 실시간(True) / 국장 출발 신호(None)."""
    def have(s):
        rows = s.get("global_markets") or []
        if live is None:
            return any(r.get("section") == "kr_open" for r in rows)
        return any(r.get("section") != "kr_open" and (r.get("basis") == "실시간") == live for r in rows)
    return have


def _futures(s: dict) -> bool:
    from .writer import futures_line
    return bool(futures_line(s.get("us_futures")))


KR_INDEX = Section("kr_indexes", "국내 지수", _rows("kr_indexes"), r"^📊 국내 지수")
FLOWS = Section("flows", "투자자별 수급", _rows("flow_blocks"), r"^💰 ")
FX = Section("fx", "원/달러", _rows("fx"), r"원/달러")
TABLE: dict[str, list[Section]] = {
    "morning": [Section("us_market", "미국장", _world(False), r"^(?:🇺🇸 .*(?:미국장|미국 장중)|🌎 해외 시장)"),
                Section("kr_prev", "직전 국내 지수", _rows("kr_previous_close"), r"^🇰🇷 .*국내 지수"),
                Section("live", "환율·원자재", _world(True), r"^💱 환율"),
                Section("kr_open", "국장 출발 신호", _world(None), r"^🇰🇷 국장 출발 신호")],
    "early": [KR_INDEX, FLOWS, FX],
    "midday": [KR_INDEX, FLOWS, FX,
               Section("since_morning", "아침 이후 달라진 점", lambda s: bool((s.get("since_morning") or {}).get("fx")), r"^🔄 아침 이후 달라진 점")],
    "closing": [KR_INDEX, FLOWS,
                Section("morning_signal", "아침 신호", _rows("morning_vs_close"), r"^🌅 .*아침 신호"),
                Section("tonight", "오늘 밤 미국장 미리보기", lambda s: _futures(s) or bool(s.get("tonight_us")), r"^🌙 오늘 밤 미국장 미리보기")],
    "weekly": [Section("us_market", "금요일 미국장", lambda s: bool((s.get("us_last_session") or {}).get("indexes")), r"^🇺🇸 금요일 미국장"),
               Section("last_week", "지난주 성적표", _rows("last_week"), r"^📊 지난주 성적표"),
               Section("next_week", "다음 주 일정", _rows("next_week_events"), r"^📅 다음 주 주요 일정")],
    "us_close": [Section("indexes", "미국 지수", _rows("us_indexes"), r"^🇺🇸 .*장 마감"),
                 Section("watch", "빅테크·관심주", _rows("us_watch_top"), r"^💎 "),
                 Section("sectors", "업종", lambda s: len(s.get("us_sectors") or []) >= 4, r"^🏢 업종"),
                 Section("macro", "금리·달러·원자재", _priced("us_macro"), r"^💵 금리·달러")],
    "us_pre": [Section("futures", "지수 선물", _futures, r"^📈 지수 선물"),
               Section("since_closing", "국내 마감 때 대비 선물 변화", _rows("futures_since_closing"), r"^🔄 국내 마감 때 대비"),
               Section("premarket", "프리마켓", _rows("us_premarket"), r"^🌅 프리마켓"),
               Section("movers", "프리마켓 재료", _rows("us_premarket_movers"), r"^📰 프리마켓 재료"),
               Section("macro", "금리·달러", _priced("us_macro"), r"^💵 금리·달러"),
               Section("kr_link", "오늘 국내 장과 연결", lambda s: bool((s.get("kr_link") or {}).get("text")), r"^🇰🇷 오늘 국내 장과 연결"),
               Section("tonight", "오늘 밤 일정", _rows("tonight_events"), r"^📅 오늘 밤 일정"),
               Section("next_night", "내일 밤 일정", _rows("next_night_events"), r"^📅 내일 밤 일정")],
    "us_weekly": [Section("indexes", "주간 지수", _rows("us_week_indexes"), r"^🇺🇸 .*주간 지수"),
                  Section("sectors", "업종 주간", lambda s: len(s.get("us_week_sectors") or []) >= 4, r"^🏢 업종 주간"),
                  Section("macro", "금리·달러·원자재 주간", _priced("us_week_macro"), r"^💵 금리·달러·원자재 주간"),
                  Section("next_week", "다음 주 미국 일정", _rows("next_week_events"), r"^📅 다음 주 미국 일정")],
}


class Rows(NamedTuple):
    key: str
    section: str | None                        # TABLE 의 키 (그 섹션이 해당 없음·실패면 줄은 보지 않음)
    want: list[tuple[str, str]]                # (심볼·코드, 이름)
    get: Callable[[dict], list[dict]]


def rows_for(kind: str) -> list[Rows]:
    """종류마다 꼭 있어야 할 줄. 심볼 목록은 수집이 쓰는 상수 그대로 (여기에 새로 적지 않음).
    프리마켓·기사 속 종목·업종은 값이 없으면 줄을 생략하는 것이 정해진 동작이라 넣지 않는다."""
    from . import collect, us_collect as uc
    from .closingctx import INDEX_NAME
    from .sources import yahoo
    of = lambda *keys: lambda s: [r for k in keys for r in s.get(k) or []]                               # noqa: E731
    kr = [Rows("kr_indexes", "kr_indexes", [(c, INDEX_NAME[c]) for c in collect.KR_INDEXES], of("kr_indexes")),
          Rows("fx", None if kind == "closing" else "fx", [yahoo.FX_SYMBOL], of("fx"))]
    return {
        "morning": [Rows("global_markets", None, yahoo.MORNING_SYMBOLS, of("global_markets"))],
        "early": kr, "midday": kr, "closing": [*kr, Rows("us_futures", "tonight", yahoo.FUTURES, of("us_futures"))],
        "weekly": [Rows("us_indexes", "us_market", yahoo.US_INDEX_SYMBOLS, lambda s: (s.get("us_last_session") or {}).get("indexes") or []),
                   Rows("last_week", "last_week", yahoo.WEEKLY_SYMBOLS, of("last_week", "last_week_live"))],
        "us_close": [Rows("us_indexes", "indexes", uc.US_INDEXES, of("us_indexes")), Rows("us_macro", "macro", uc.US_MACRO, of("us_macro"))],
        "us_pre": [Rows("us_futures", "futures", yahoo.FUTURES, of("us_futures")), Rows("us_macro", "macro", uc.PRE_MACRO, of("us_macro"))],
        "us_weekly": [Rows("us_week_indexes", "indexes", uc.US_INDEXES, of("us_week_indexes")),
                      Rows("us_week_macro", "macro", uc.WEEK_MACRO, of("us_week_macro"))],
    }.get(kind, [])


def _present(t: Rows, snap: dict) -> dict[str, dict]:
    """{심볼: 줄} 가격이 있는 줄만 (등락률만 빈 줄은 정상: 기준 날짜를 모를 때)."""
    return {r.get("symbol") or r.get("code"): r for r in t.get(snap) if r.get("price") is not None}


def _shown(text: str, name: str, prices: set[str]) -> bool:
    """이름 바로 뒤에 가격이 있는가. 사람이 '코스피: 5,200.00', '코스피 지수는 5,200.00으로'처럼 고쳐 써도 빠진 것이 아님. 이름은 괄호 안 약칭도."""
    names = {name, *re.findall(r"\(([A-Z]{2,})\)", name), re.sub(r"\s*\(.*?\)|\s?환율", "", name).strip()} - {""}
    rx = (rf"(?<![가-힣A-Za-z])(?:{'|'.join(map(re.escape, sorted(names, key=len, reverse=True)))})(?:\s?(?:지수|환율))?(?:\([^)\n]*\))?"
          rf"(?:은|는|이|가|도)?:?\s*(?:{'|'.join(map(re.escape, prices))})(?!\d)")
    return bool(re.search(rx, text))


def _row_problems(snap: dict, text: str | None, quiet: set[str]) -> list[tuple[str, str]]:
    """줄 단위. quiet: 섹션 통째로 이미 말한 것. 줄 기록이 없는 예전 스냅샷은 보지 않음."""
    from .writer import _fmt_level, price_text
    marks, out = snap.get("coverage_rows") or {}, []
    for t in rows_for(snap.get("kind")):
        if t.key not in marks or t.section in quiet:
            continue
        have, missed = _present(t, snap), marks[t.key]
        lost = [n for sym, n in t.want if sym not in have and n not in missed]
        if missed:
            out.append(("coverage.collect", f"수집 실패로 빠진 줄: {', '.join(missed)}"))
        if lost:
            out.append(("coverage.collect", f"받은 자료가 없어짐: {', '.join(lost)}"))
        if text is not None:
            cut = [n for sym, n in t.want if (r := have.get(sym))
                   and not _shown(text, r["name"], {price_text(r), _fmt_level(r["price"])})]
            if cut:
                out.append(("coverage.text", f"자료가 있는데 글에 없음: {', '.join(cut)}"))
    return out


def record(snap: dict, known: dict[str, tuple[str, str]] | None = None, skip=()) -> None:
    """수집이 끝난 뒤 섹션마다 상태를 남김. known: 수집 쪽이 아는 상태(해당 없음·실패와 이유), skip: 수집을 시도하지 않은 것.
    아무 설명 없이 비어 있으면 실패로 본다."""
    known, out = known or {}, {}
    for s in TABLE.get(snap.get("kind"), []):
        if s.key in skip:
            continue
        have = s.have(snap)
        state, why = known.get(s.key) or ((OK, "") if have else (FAILED, "값을 못 받음"))
        if have and state == NONE:
            state, why = OK, ""
        out[s.key] = {"state": state, "why": why}
    snap["coverage"] = out
    snap["coverage_rows"] = {}                 # {자료: [가격을 못 받은 줄 이름]}
    for t in rows_for(snap.get("kind")):
        if t.section in skip or known.get(t.section, ("",))[0] == NONE:
            continue
        have = _present(t, snap)
        snap["coverage_rows"][t.key] = [n for sym, n in t.want if sym not in have]


def problems(snap: dict, text: str | None = None) -> list[tuple[str, str]]:
    """[(검사 id, 사유)]. 등급은 checks: 저장된 상태(coverage.collect)는 ❌, 글에서 제목·줄을 찾는 것(coverage.text)은 ⚠️. text 가 없으면 저장된 상태만."""
    marks, out, unknown = snap.get("coverage") or {}, [], []
    lines = [ln.strip() for ln in (text or "").splitlines()]
    quiet: set[str] = set()                    # 섹션 통째로 말한 것 → 줄마다 되풀이하지 않음
    for s in TABLE.get(snap.get("kind"), []):
        got, have = marks.get(s.key) or {}, s.have(snap)
        if got.get("state") == FAILED:
            said = (snap["kind"], s.key) in SAID and SAID_LINE in (text or "")
            out.append(("coverage.said" if said else "coverage.collect", f"수집 실패로 빠진 내용: {s.label} ({got.get('why') or '이유 모름'})"))
            quiet.add(s.key)
        elif text is not None and have and not any(re.search(s.head, ln) for ln in lines[1:]):
            out.append(("coverage.text", f"자료가 있는데 글에 없음: {s.label}"))
            quiet.add(s.key)
        elif not have and got.get("state") == OK:
            out.append(("coverage.collect", f"받은 자료가 없어짐: {s.label}"))
            quiet.add(s.key)
        elif not have and got.get("state") == NONE:
            quiet.add(s.key)
        elif not have and not got:
            unknown.append(s.label)
    out += _row_problems(snap, text, quiet)
    if unknown:
        out.append(("coverage.unknown", f"빠진 내용 확인 못 함 (수집 상태 기록 없음): {', '.join(unknown)}"))
    return out
