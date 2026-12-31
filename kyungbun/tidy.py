"""작성 직후 본문 다듬기 (AI 없음, 2027-01-01 정비 [C]). 규칙에 어긋난 줄은 경고로 두지 않고 지움. 지운 줄은 snap['tidy_notes'] → 검수 경고.
 1) 체크포인트: 앞으로의 항목(일정 이름·날짜, 확인할 데이터)이 없는 줄 삭제
 2) 일정 섹션: 일정 행이 아닌 줄 삭제, 모두 다른 날이면 제목 '오늘 일정' → '다가오는 일정'
 3) 같은 사실(주체+숫자)이 글에서 세 번째로 나오는 문장 삭제 (숫자 줄은 코드가 쓴 표라 그대로)
사람이 고친 글에는 돌리지 않음 (고친 줄을 다시 지우지 않게)."""
from __future__ import annotations

import re
from datetime import date

from . import remarks
from .sources.news import NIGHT_FUTURES

BULLET = ("•", "-", "·")
CP_HEAD = re.compile(r"체크포인트|포인트$")
SCHED_HEAD = re.compile(r"남은\s?일정|주요\s?일정|^[📅⏳👀]\s?(?:[^\n]*\s)?일정(?:\s?\(|$)|일정\s?\(")
WHEN = re.compile(r"\d{1,2}/\d{1,2}|\d{1,2}:\d{2}|D-\d")
SCHED_WORD = re.compile(r"\([월화수목금토일]\)|[월화수목금토일]요일|오늘\s?밤|내일|새벽|휴장|폐장|개장|거래일")
SCHED_NOTE = re.compile(r"불러오지\s?못했|일정이\s?없습니다")
SENTENCE = re.compile(r"(?:니다|어요|아요|죠)[.!]?$")
EVENT = re.compile(r"FOMC|CPI|PPI|PCE|GDP|ISM|PMI|JOLTS|ADP|고용(?:보고서|지표)?|실업수당|소매판매|금리\s?결정|금통위|의사록|기자회견|연설|청문회|"
                   r"만기|휴장|폐장|배당락|실적|상장|공모|입찰|선거|정상회담|리밸런싱|(?:지표|결과)\s?발표|발표\s?(?:예정|결과|일)")
DATA_NAME = re.compile(r"수급|외국인|기관|개인|기타법인|환율|원/달러|선물|금리|반도체|업종|대형주|중소형주|거래대금|거래량|유가|시가|종가|지수|코스피|코스닥|"
                       r"나스닥|S&P500|다우|러셀2000|ETF|변동성|VIX|프리마켓")
WATCH = re.compile(r"오늘|이번\s?주|다음\s?주|오후|장\s?초반|장\s?막판|개장|출발|이어질|이어지|지속|돌아설|돌아서는|전환|여부|는지|을지|ㄹ지|일지|할지|지켜|확인|관전|주목|"
                   r"살펴|관건|변수|볼\s|(?:수급|흐름|움직임|추이|변동|변동폭)$")


def is_bullet(line: str) -> bool:
    return line.strip().startswith(BULLET)


def forward_point(line: str, snap: dict) -> bool:
    """체크포인트 줄에 앞으로의 항목이 있는가: 일정(이름·날짜·시각) 또는 확인할 데이터 이름 + 앞을 보는 말."""
    from . import writer
    body = line.strip().lstrip("•-·🇰🇷 ").strip()
    if snap.get("kind") == "closing":                       # 마감: 내일 일정·내일 확인할 데이터만 (12/29 [J]7)
        return writer.tomorrow_point(body, snap)
    if WHEN.search(body) or EVENT.search(body) or writer.tomorrow_point(body, snap):
        return True
    from .validate import CP_GENERIC, _snap_names
    named = DATA_NAME.search(body) or any(n in body for n in _snap_names(snap) if len(n) >= 2 and n not in CP_GENERIC)
    return bool(named and WATCH.search(body))


def is_schedule_row(line: str) -> bool:
    body = line.strip().lstrip("•-· ").strip()
    if SCHED_NOTE.search(body) or WHEN.search(body):
        return True
    return bool(SCHED_WORD.search(body)) and not SENTENCE.search(body)


def _walk(text: str):
    """(줄 번호, 제목, 줄)"""
    head = ""
    for i, ln in enumerate(text.split("\n")):
        if ln.strip() and not is_bullet(ln):
            head = ln.strip()
        yield i, head, ln


def _is_sched(head: str) -> bool:
    return bool(SCHED_HEAD.search(head)) and "체크포인트" not in head and "주목" not in head


def _other_day(line: str, today: date) -> bool:
    body = line.strip().lstrip("•-· ").strip()
    m = re.match(r"(\d{1,2})/(\d{1,2})", body)
    return bool(m and (int(m[1]), int(m[2])) != (today.month, today.day)) or body.startswith("내일")


# ---------- 같은 사실 세 번 ----------
SUBJECT = ("코스피", "코스닥", "외국인", "기관", "개인", "기타법인", "S&P500", "나스닥", "다우", "러셀2000", "필라델피아 반도체", "원/달러", "EWY")
NUMBER = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?\s?(?:조(?:\s?[\d,]+억)?|억|%p|%|bp|원|달러|배|거래일)")


def pairs(line: str, names) -> set[tuple[str, str]]:
    """줄 안의 (주체, 숫자): 숫자 앞에서 가장 가까운 주체."""
    flat = re.sub(r"[🔺🔽➖]", "", line)
    at = [(m.start(), m.group()) for m in names.finditer(flat)]
    out = set()
    for m in NUMBER.finditer(flat):
        who = [n for p, n in at if p < m.start()]
        if who and len(re.sub(r"\D", "", m.group())) >= 2:
            out.add((who[-1], re.sub(r"[\s,+]", "", m.group())))
    return out


def _names(snap: dict):
    from .validate import _snap_names
    got = set(SUBJECT) | {n for n in _snap_names(snap or {}) if 2 <= len(n) <= 20}
    return re.compile("|".join(re.escape(n) for n in sorted(got, key=len, reverse=True)))


def _prose(head: str, line: str) -> bool:
    """AI 가 쓴 문장 줄 (코드가 쓴 표·종목 줄이 아닌 것)."""
    if remarks.MARK in line:
        return True
    return is_bullet(line) and (bool(CP_HEAD.search(head)) or "재료" in head and " - " not in line) and "프리마켓" not in head


def third_times(text: str, snap: dict) -> list[tuple[int, str, str]]:
    """세 번째 이후로 같은 사실만 되풀이하는 AI 문장 [(줄 번호, 문장, 사실)]."""
    from .repeat import split_sentences
    names, seen, out = _names(snap), {}, []
    for i, head, ln in _walk(text):
        if not ln.strip() or i == 0 or ln.startswith("⚠️"):
            continue
        if not _prose(head, ln):
            for p in pairs(ln, names):
                seen[p] = seen.get(p, 0) + 1
            continue
        body = ln.split(remarks.MARK, 1)[-1].strip().lstrip("•-· ").strip()
        for s in split_sentences(body) or [body]:
            got = pairs(s, names)
            if got and all(seen.get(p, 0) >= 2 for p in got):              # 새 사실이 함께 있는 문장은 둠
                out.append((i, s, " ".join(sorted(got)[0])))
                continue
            for p in got:
                seen[p] = seen.get(p, 0) + 1
    return out


def stale(sentence: str, body: str, snap: dict) -> bool:
    """이 문장을 끝에 더하면 세 번째 반복이 되는가 (한마디 후보를 고를 때)."""
    n = len(body.split("\n")) + 1
    return any(i == n for i, *_ in third_times(f"제목\n{body}\n{remarks.MARK} {sentence}", snap))


# ---------- 같은 종목은 한 섹션에만 (2027-01-01 [F]3) ----------
# 우선순위: 테마의 결말 > 아침 신호 > 특징주(강세·약세 종목) > 재료·이슈 > 대형주 흐름. 뒤 순위 섹션에서 뺌
RANK = ((re.compile(r"테마의 결말"), 0), (re.compile(r"아침 신호"), 1), (re.compile(r"특징주|강세\s?종목|약세\s?종목"), 2),
        (re.compile(r"^📰(?!.*(?:프리마켓|읽어볼)).*재료"), 3), (re.compile(r"대형주 흐름"), 4))
KINDS_ONCE = ("early", "midday", "closing")


def _rank(head: str) -> int | None:
    return next((n for rx, n in RANK if rx.search(head)), None)


def stock_once(text: str, snap: dict) -> tuple[dict[int, str | None], list[str]]:
    """({줄 번호: 고친 줄 | None(삭제)}, 알림)."""
    from . import slots
    from .validate import _name_pattern
    if (snap or {}).get("kind") not in KINDS_ONCE:
        return {}, []
    names = sorted(set(slots.stocks(snap)) | {"삼성전자", "SK하이닉스"}, key=len, reverse=True)
    rows = []
    for i, head, ln in _walk(text):
        r = _rank(head)
        if r is None or not ln.strip() or (not is_bullet(ln) and r != 1):
            continue
        part = re.split(r"\s[-–—]\s", ln, maxsplit=1)[0] if r == 2 else ln          # 특징주는 이유 문장 속 다른 회사 이름을 세지 않음
        rows.append((r, i, ln, {n for n in names if n in part and re.search(_name_pattern(n), part)}))
    fix, notes, used = {}, [], {}
    for r, i, ln, got in sorted(rows, key=lambda x: (x[0], x[1])):
        dup = {n for n in got if n in used and used[n] != r}
        if dup and r == 4:
            keep = [x for x in re.split(r"\s·\s", ln.strip().lstrip("•-· ")) if not any(re.search(_name_pattern(n), x) for n in dup)]
            fix[i] = "• " + " · ".join(keep) if keep else None
        elif dup and r in (2, 3):
            fix[i] = None
        if dup and r >= 2:
            notes.append(f"같은 종목이 앞선 섹션에 있어 뺌: {', '.join(sorted(dup))} ← '{ln.strip()[:50]}'")
            got = got - dup if r == 4 else set()
        for n in got:
            used.setdefault(n, r)
    return fix, notes


YEAR_WORD = re.compile(r"이번\s?주\s?(?:국내\s?(?:증시\s?)?)?마지막\s?(?:국내\s?)?거래일")


def year_edge_word(text: str, snap: dict) -> str:
    """폐장일에는 '이번 주 마지막 거래일' 대신 '올해 마지막 거래일(폐장일)' [실제: 12/30]."""
    from .sources.econcal import YEAR_LAST
    return YEAR_WORD.sub(YEAR_LAST, text, count=1) if (snap or {}).get("year_edge") == YEAR_LAST and YEAR_LAST not in text else text


def run(text: str, snap: dict) -> tuple[str, list[str]]:
    from .writer import drop_empty_sections
    text = year_edge_word(text, snap)
    notes, lines = [], text.split("\n")
    drop: set[int] = set()
    sched: dict[str, list[int]] = {}
    for i, head, ln in _walk(text):
        if not is_bullet(ln):
            if _is_sched(ln.strip()):
                sched[f"{i}"] = []
                cur = f"{i}"
            continue
        if NIGHT_FUTURES.search(ln):                          # [E]4: 코스피200 야간선물 수치는 쓰지 않음
            drop.add(i)
            notes.append(f"야간선물 수치 줄 뺌: '{ln.strip()[:60]}'")
        elif CP_HEAD.search(head) and not forward_point(ln, snap):
            drop.add(i)
            notes.append(f"체크포인트에서 뺀 줄(앞으로의 일정·확인할 데이터 없음): '{ln.strip()[:60]}'")
        elif _is_sched(head):
            if not is_schedule_row(ln):
                drop.add(i)
                notes.append(f"일정 섹션에서 뺀 줄(일정 아님): '{ln.strip()[:60]}'")
            else:
                sched[cur].append(i)
    try:
        today = date.fromisoformat(str(snap.get("as_of", ""))[:10])
    except ValueError:
        today = None
    for h, rows in sched.items():
        if today and rows and "오늘 일정" in lines[int(h)] and all(_other_day(lines[r], today) for r in rows):
            lines[int(h)] = lines[int(h)].replace("오늘 일정", "다가오는 일정")
    fixed, more = stock_once(text, snap)
    notes += more
    for i, new in fixed.items():
        if i not in drop:
            lines[i] = new
    for i in drop:
        lines[i] = None
    blank = "\n".join("" if x is None else x for x in lines)          # 줄 번호를 지키며 다음 검사로
    for i, s, fact in third_times(blank, snap):
        lines[i] = lines[i].replace(s, "").rstrip()
        notes.append(f"같은 사실 세 번째라 뺀 문장({fact}): '{s[:60]}'")
        if not lines[i].strip().lstrip("•-· ") :
            lines[i] = None
    out = "\n".join(x for x in lines if x is not None)
    return re.sub(r"\n{3,}", "\n\n", drop_empty_sections(out)).strip() if notes else out, notes
