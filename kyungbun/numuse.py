"""글 속 숫자 하나의 쓰임 판정 (안정화: '숫자 모양만 보고 판단'하던 오탐을 한곳에서 막음, 사용자 지시 2026-12-24).

같은 '+4.10%'도 앞뒤 말에 따라 당일 등락률일 수도, 지난주 등락률일 수도 있다. 검사(A·B 등락률, C 수급, E 거래일 수, I 단위, J 밸류에이션, K 시각)는
숫자를 데이터와 대조하기 전에 여기서 쓰임을 먼저 정한다. 규칙은 하나다.
- 그 검사가 보는 쓰임(당일 등락률·지표 값·남은 거래일·시세 시각)이라고 **확실할 때만** 원래 검사 id (등급은 checks.CHECKS)
- 다른 쓰임(기간 등락률·배수·통계 일수·일정 시각)이라고 확실하면 보지 않음
- 어느 쪽인지 모르면(UNKNOWN) '….wide' (⚠️)
문장을 해석한 결과로는 수정 명령을 만들지 않는다 (사용자 지시 2026-12-25).
"""
from __future__ import annotations

import re
from datetime import date

DAILY, PERIOD, UNKNOWN = "당일 등락률", "기간 등락률", "모름"
VALUE, MULTIPLE = "지표 값", "배수"
DAYS_LEFT, STAT_DAYS = "남은 거래일", "통계 일수"
QUOTE_TIME, EVENT_TIME = "시세 시각", "일정 시각"

# ---------- 공통: 문장에서 때를 나타내는 말 ----------
WEEK = r"(?:이번|지난|다음|저번|최근|한|두|세|몇|\d+)\s?주(?!식|가|요|문|도|체|당|력|목)(?:간|일)?|전주|주간"
LONG = (r"(?:이번|지난|다음|저번)\s?(?:달|분기|해)|지난\s?\d+\s?(?:거래)?일|최근|(?<![\d.,])(?:한|두|세|석|네|넉|몇|\d+)\s?(?:달(?!러)|개월|분기|년(?!물))|월간|연간|분기|상반기|하반기|"
        r"연초|연말|올해|올\s?들어|작년|지난해|전년|전월|(?<!\d)\d{1,2}월(?!물)|누적|\d+\s?(?:거래)?일\s?(?:간|새|동안|내내)|동안|이후|이래|고점|저점|저가|고가|장중")
PRE = r"프리마켓|애프터마켓|시간\s?외|개장\s?전"
SPAN = re.compile(rf"(?P<week>{WEEK})|(?P<pre>{PRE})|(?P<long>{LONG})")
ANCHOR = re.compile(r"간밤|밤사이|아침|새벽|오늘|(?:직전|전날|어제|전일)\s?(?:미국|뉴욕)\s?(?:증시|시장|장)")
OTHER_DAY = (r"어제|그제|그저께|엊그제|전날|전일|지난\s?[월화수목금토일]요일(?!\()|(?<![가-힣])[월화수목금]요일(?!\()|(?<![가-힣])(?:이틀|사흘|나흘|닷새)|합계|합산|\d+\s?거래일\s?전|당시")
A_DAY_WORD = re.compile(OTHER_DAY)                 # 직전 거래일이 아닌 다른 날(또는 여러 날)일 수 있는 말 → 확실하지 않음
A_DATE = re.compile(r"(?<![\d/.])(\d{1,2})/(\d{1,2})(?:\([월화수목금토일]\))?(?![\d/])|(?<![\d/.,])(\d{1,2})일(?!\s?(?:연속|째|만|간|새|동안))")
AS_BASE = re.compile(r"\s?(?:(?:미국|뉴욕|서울|정규장|장)\s?)*(?:종가|마감)?\s?(?:대비|보다)")
RANGE = re.compile(r"\s?[~∼-]\s?\d{1,2}(?:/\d{1,2}|일)")
CLAUSE = re.compile(r"[,;→]|\s[·|–-]\s|(?<=%)|(?<=[다요])\.\s")


def _is_day(m: re.Match, days) -> bool:
    return any(d and ((m[1] and (int(m[1]), int(m[2])) == (d.month, d.day)) or (m[3] and int(m[3]) == d.day)) for d in days)


def _markers(s: str, days, bases) -> list[tuple[int, str]]:
    """때를 나타내는 말 [(자리, 'day'|'week'|'pre'|'long')]. days = 그 값의 거래일로 볼 날짜, bases = 맞는 비교 기준 날짜."""
    anchors = [m.span() for m in ANCHOR.finditer(s)]
    out = [(m.start(), m.lastgroup) for m in SPAN.finditer(s)] + [(a, "day") for a, _ in anchors]
    out += [(m.start(), "other") for m in A_DAY_WORD.finditer(s) if not any(a <= m.start() < b for a, b in anchors)
            and not AS_BASE.match(s[m.end():]) and not re.search(r"\($", s[: m.start()])]
    for m in A_DATE.finditer(s):
        rest = s[m.end():]
        if RANGE.match(rest):
            out.append((m.start(), "long"))
        elif AS_BASE.match(rest):
            if not _is_day(m, bases):
                out.append((m.start(), "long"))
        elif not re.search(r"[~∼-]\s?$", s[: m.start()]):
            out.append((m.start(), "day" if _is_day(m, days) else "long"))
    return sorted(out)


# 때를 말하지 않는 평범한 앞말·사잇말. 여기에 없는 말이 끼면 확실하지 않은 것으로 봄
_MOVE = r"(?:급등|급락|상승|하락|강세|약세|반등|부진|마감|보합)(?:한|했던|이던|였던|으로|로|해|하며|세)?|오른|내린"
_PLACE = r"한국|국내|미국|뉴욕|증시(?:에서|는|의)?|시장(?:에서|은|의)?|장(?:에서|은)?|ETF|신호|지수|종합|참고|반도체|환율|원자재|공포지수"
PLAIN_BEFORE = re.compile(rf"(?:[\s•·\-(:|]|{_MOVE}|{_PLACE})*")
_NUM = r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?(?!\d|\.\d|%)"
_BASE = (r"(?:(?:미국|뉴욕|서울|정규장|장|전일|전날|직전|전\s?거래일|지난\s?금요일|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?)\s?)*(?:종가|마감)?\s?(?:대비|기준|보다)|"
         r"종가(?:는|로)?|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?")
PLAIN_GAP = re.compile(rf"(?:(?<=\()[A-Z]{{2,5}}(?=\))|[\s()\[\]:,·🔺🔽➖]|{_NUM}|{_BASE}|{_MOVE}|달러|포인트|원|선|지수|종합|공포지수|{_PLACE}|은|는|이|가|도|에|의|으로|로|에서|간밤|아침|오늘|등락률|ETF)*")
THEN = re.compile(r"\s?(?:였던|이었던|이던|인|을\s기록한|를\s기록한|로\s마감한|로\s마친|오른|내린|올랐던|내렸던)\s(.*)")
AFTER_NOTE = re.compile(r"\s?\(((?:[^()]|\([^()]*\))*)\)")


def percent(line: str, name: tuple[int, int], pct: tuple[int, int], head: str = "", days=(), bases=(), names=(), reused: bool = False) -> tuple[str, str]:
    """등락률의 쓰임과 때: (당일 등락률|기간 등락률|모름, 'day'|'week'|'pre'|'long'|'').
    name·pct = 이름과 등락률의 자리, names = 앞에 와도 되는 다른 종목·지수 이름, reused = 앞 브리핑의 틀린 값과 글자까지 같음."""
    before, gap, after = line[: name[0]], line[name[1]: pct[0]], line[pct[1]:]
    cuts = [m.end() for m in CLAUSE.finditer(before)]
    clause = before[cuts[-1]:] if cuts else before
    note = AFTER_NOTE.match(after)
    here = _markers(clause, days, bases) + [(len(clause) + p, k) for p, k in _markers(gap, days, bases)]
    here.sort()
    kinds = [k for _, k in here]
    span = "pre" if "pre" in kinds else kinds[-1] if kinds else ""
    noted = [k for _, k in _markers(note[1], days, bases) if k != "day"] if note else []
    tail = after[note.end():] if note else after
    then = THEN.match(after)                                                # '-2.65%였던 12/8에도', '+3.10%였던 지난 금요일'
    behind = [k for p, k in _markers(then[1], days, bases) if p == 0 and k != "day"] if then else []
    if len(set(kinds)) > 1 or "other" in kinds + noted or behind:           # 때 표시가 섞였거나 다른 날일 수 있음 (reused 여도 확실하지 않음)
        return UNKNOWN, ""
    near = re.match(rf"\s?(?:로|의|으로)?\s?(?:{WEEK}|{LONG}|{PRE})", tail)
    if noted or (near and span != "day"):
        got = noted[0] if noted else SPAN.search(tail).lastgroup
        return PERIOD, got
    if span and span != "day":
        return PERIOD, span
    if not span:
        inherited = [k for _, k in _markers(before, days, bases)]
        if inherited and inherited[-1] != "day":                            # 앞 절에서 이어지는 '이번 주 A +1%, B +2%'
            return (DAILY, "day") if reused else (UNKNOWN, inherited[-1])
        top = SPAN.search(head)
        if top and top.lastgroup != "long" and not inherited:
            return PERIOD, top.lastgroup
        rest = re.split(r"[,;→]|\s·\s|(?<=[다요])\.\s", tail)[0]
        if SPAN.search(rest) and not re.match(r"\s?(?:에|였|지만|이)", rest) and not reused:
            return UNKNOWN, ""
    plain = clause
    for n in sorted(names, key=len, reverse=True):
        plain = re.sub(re.escape(n) + r"(?:은|는|이|가|도|와|과|의)?", " ", plain)
    clean = PLAIN_GAP.fullmatch(gap) and (span == "day" or PLAIN_BEFORE.fullmatch(plain))
    return (DAILY, "day") if clean or reused else (UNKNOWN, "")


def amount_is_daily(head: str, rest: str) -> bool:
    """수급 줄 '외국인 -4,240억 (12일 연속 …)'이 그날 금액이라고 확실한가. head = 섹션 제목, rest = 금액 뒤.
    '연속 … 누적'은 그날 금액 뒤에 붙는 정해진 꼴이라 때 표시로 보지 않음."""
    rest = re.sub(r"\d+\s?(?:거래)?일\s?(?:째\s?)?연속[^)\n]*", " ", rest)
    return not any(m.lastgroup != "pre" and m[0] != "장중" for m in SPAN.finditer(f"{head} | {rest}"))


# ---------- 배수: 밸류에이션 값인가 비교·증가 배수인가 ----------
_ABOUT = r"\s?(?:(?:약|무려|거의|고작|겨우|여전히|불과|최대|최소|대략|각각)\s?)?$"
COMPARED = re.compile(rf"(?:보다|대비|비해|비하면|비교해|견줘|(?P<of>[가-힣A-Z0-9]+)의){_ABOUT}")
OF_LEVEL = re.compile(r"(?:최저|최고|저점|고점|바닥|수준)$")
OTHER_SUBJECT = re.compile(rf"(?P<w>[가-힣A-Z]+)(?P<j>은|는|이|가|도){_ABOUT}")
ADJECTIVE = re.compile(r"(?:낮|높|같|적|작|많|좋|하|되|있|없|치|르|리|지|오|현재|지금|평균|수치|값|배수|수준)$")
OVER_TIME = re.compile(rf"(?:새|동안|사이|만에|[전후]){_ABOUT}")
GROWS = r"(?:뛰|뛴|늘|불어|확대|급등|증가|커졌|커진|높아졌|높아진|높아질)"
IS_MORE = re.compile(rf"(?:나|가량|정도)?\s?(?:높(?!지)|비싸(?!지)|비싼|상승|{GROWS})|(?:나|가량|정도)?(?:으)?로\s?(?:\S+\s)?{GROWS}|\s?(?:할증|차이|격차|웃돌|웃도)")
IS_VALUE = re.compile(r"\s?(?:$|[,.)\]·…”'\"’:;/(←~∼]|까지|수준|안팎|대(?![가-힣])|미만|이하|이상|정도|다(?![가-힣])|입니다|이다|였|이었|인(?=\s)|[은는을를](?=\s)|여서|라서|이라서|에\s?(?:불과|그|거래|머|해당)|밖에|"
                      r"(?:으)?로\s?(?:[가-힣]+\s)?(?:낮|떨어|내려|하락|저평가|집계|추정|평가|거래|나타|계산|산출|전망|예상|여전|역사|사상)|(?:으)?로(?=$|[\s,.)]*$)|\s(?=낮|[가-힣]+(?:이라|라)))")


def multiple(before: str, after: str) -> str:
    """'PER … N배'의 N 이 PER 값인가. before = 지표 이름 뒤 ~ 숫자 앞, after = '배' 뒤."""
    before = re.sub(r"\([^()]*\)", "", before)
    m = COMPARED.search(before)
    if m and not (m["of"] and OF_LEVEL.search(m["of"]) and not re.search(r"(?:평균|업계|시장|동종)\s?수준의" + _ABOUT, before)):
        return MULTIPLE
    if IS_MORE.match(after):
        return MULTIPLE
    s = OTHER_SUBJECT.search(before)
    if s and s.start() > 0 and not ADJECTIVE.search(s["w"]):                     # 'PER은 낮고 거래대금은 3배': 다른 것의 배수
        return MULTIPLE
    if OVER_TIME.search(before) or "," in before or ";" in before:
        return UNKNOWN
    return VALUE if IS_VALUE.match(after) else UNKNOWN


# ---------- 거래일 수 ----------
COUNT = r"(?:\d{1,2}\s?(?:거래)?일|하루|이틀|사흘|나흘|닷새|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?)"
_OVER = r"\s?(?:간|으로|로)?\s?(?:만에|만의|만이|연속|연달아|내리|째|전|뒤|후|동안|내내|평균|모두(?!\s?(?:남|합))|(?:중|가운데)(?:에|에서)?(?:\s?\d+\s?일|\s?" + COUNT + r")?)"
_DATE_USE = r"(?:에|부터|까지|\s?(?:종가|밤|새벽|오전|오후))"
_PAST = r"(?:(?<!가능)한|[른린던된난선친찍] ?|(?<!남)은)\s?"
STAT = re.compile(rf"(?<![\d/.]){COUNT}{_OVER}|\d+\s?거래일(?!\s?(?:이|만|밖에)?\s?(?:남|뿐))|거래일\s?(?:연속|만에|째|전|뒤|평균|마다|동안)|"
                  rf"(?:직전|이전|다음|첫|마지막|지난|매)\s?거래일|거래일\s?(?:은|이)?\s?{COUNT}?\s?평균|"
                  rf"(?:\d{{1,2}}월|한\s?달|월|분기|연간|(?:지난|이번)\s?(?:달|해)|지난해|작년|1년|월간)(?:의|에|간)?\s?(?:국내\s?|전체\s?|총\s?)?거래일|(?:[가-힣]{_PAST})거래일")
LEFT_WORD = r"(?:남은|남아\s?있는|반영[^.\n]{0,12}?|가능한|열리는)\s?(?:국내\s?|한국\s?|실제\s?)?"
_PAD = rf"(?:이제|단|딱|오직|사실상|앞으로|모두|총|겨우|고작|불과|{COUNT}(?:까지)?|,|와|과|및|·|\s)*"
_ONLY = r"\s?(?:\(\d{1,2}/\d{1,2}[^)]*\)+\s?)?(?:뿐|밖에|(?:만\s?|이\s?)?(?:안\s?)?남(?!짓)|입니다|이다|이에요|이고|이며|여서|라서|이라|인데|이니|이지만|로\s?(?:줄|짧)|만\s?열|[,.)]|\s*$)"
SURE_LEFT = re.compile(rf"{LEFT_WORD}거래일(?:은|이|도|수는)?\s?[^.\n]{{0,15}}?(?<!\d){COUNT}(?!{_DATE_USE})|"
                       rf"거래일(?:은|이|도)\s?{_PAD}(?<!\d){COUNT}{_ONLY}|거래일\s?[^.\n]{{0,10}}?(?<!\d){COUNT}\s?(?:뿐|밖에|(?:이\s?|만\s?)?남(?!짓))|"
                       r"(?:하루|이틀|사흘|나흘|닷새|\d일)(?:뿐인|밖에\s?(?:없는|안\s?남은)|\s?남은)\s?(?:국내\s?)?거래일")
MAYBE_LEFT = re.compile(rf"거래일(?!이라(?!고|야)|이어서|이므로|이지만|이자|이니|인데|마다)(?:은|이|도)?\s?[^.\n]{{0,15}}?(?<!\d){COUNT}(?!{_DATE_USE})")


def drop_stats(sent: str) -> str:
    """지난 기간·평균·'N일 중 M일' 같은 통계 일수를 지운 문장."""
    return STAT.sub(" ", sent)


def trading_days(sent: str) -> str:
    """문장이 말하는 거래일 수의 쓰임. 거래일 수를 말하지 않으면 ''."""
    rest = drop_stats(sent)
    if SURE_LEFT.search(rest):
        return DAYS_LEFT
    if rest != sent and not MAYBE_LEFT.search(rest):
        return STAT_DAYS
    return UNKNOWN if MAYBE_LEFT.search(rest) else ""


# ---------- 시각: 시세 시각인가 일정·구간 시각인가 ----------
HM = re.compile(r"(?<![\d/])(\d{1,2}):(\d{2})(?!\d)")
_FUT = r"(?:나스닥100|S&P500|다우|지수|미국(?:\s?지수)?)?\s?선물"
_STATE = r"(?:보합|상승|하락|강세|약세|오름|내림|혼조)"
_END = rf"\s?(?:$|[)\],·|(]|[🔺🔽➖]|[+-]?\d[\d,]*\.\d|[+-]\d|→|{_STATE})"
IS_QUOTE_AFTER = re.compile(r"\s?(?:시세|현재|대비|값)")
FROM_HERE = re.compile(r"\s?\(?[🔺🔽➖]?\s?(?:[+-]?\d[\d,]*(?:\.\d+)?%?\)?\s?)?(?:→|->|에서(?=\s)|부터)")
TO_FUT_AFTER = re.compile(rf"\s?{_FUT}(?:은|는|이|가)?{_END}")
FUT_BEFORE = re.compile(r"선물(?:은|는|이|가)?\s?\(?(?:휴장 전 마지막 시세\s)?(?:\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?\s)?$")
MOVE_BEFORE = re.compile(r"(?:%\)?|\d{1,2}:\d{2}[^→]*→)\s?[(·,]?\s?(?:\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?\s)?$")
IS_EVENT_AFTER = re.compile(r"\s?(?:이후|부터|까지|전|뒤|쯤|경)(?![가-힣]*\s?시세)|(?:에|엔|에는)?\s(?:[^\s·,()]+\s){0,3}?[^\s·,()]*(?:발표|공개|결과|연설|회견|발언|개장|마감|폐장|일정|지표|회의|이벤트|만기)")


def clock(line: str, m: re.Match) -> tuple[str, str]:
    """(쓰임, 'HH:MM'). m 은 HM 이 찾은 시각. '밤 10:30'은 22:30 으로."""
    h = int(m[1])
    before, after = line[: m.start()], line[m.end():]
    if h < 12 and re.search(r"(?:밤|오후|저녁)\s?$", before):
        h += 12
    hm = f"{h:02d}:{m[2]}"
    if re.match(r"\s?기준", after):                                             # 'HH:MM 기준'은 수집 시각
        return EVENT_TIME, hm
    if FROM_HERE.match(after):                                                  # '09:00 -0.20%에서 플러스로', '09:00 → 지금': 지난 시각일 수 있음
        return UNKNOWN, hm
    if IS_QUOTE_AFTER.match(after) or TO_FUT_AFTER.match(after):
        return QUOTE_TIME, hm
    if IS_EVENT_AFTER.match(after):
        return EVENT_TIME, hm
    end = re.match(_END, after)
    if end and (FUT_BEFORE.search(before) or MOVE_BEFORE.search(before)):
        return QUOTE_TIME, hm
    return UNKNOWN, hm


# ---------- 단위: 이 값의 주인이 누구인가 ----------
OWNER = re.compile(r"원/달러|달러/원|환율|코스피200|코스피|코스닥|S&P500|나스닥100|나스닥|다우|러셀2000|필라델피아\s?반도체|달러인덱스|WTI|유가|브렌트유?|(?<![가-힣])금(?![가-힣])|EWY|비트코인|선물")


def owner(line: str, start: int) -> str:
    """숫자 바로 앞에 나온 이름 ('환율 부담에 코스닥 950.23' → 코스닥)."""
    got = OWNER.findall(line[:start])
    return got[-1] if got else ""
