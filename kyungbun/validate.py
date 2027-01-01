"""발송 전 검증 체크리스트 (개선요청서 '발송 전 검증 체크리스트').

check(text, snap) -> 실패 항목 문구 목록. 비어 있으면 통과.
하나라도 실패하면 자동 발송하지 않고, 검수 요청 DM에 실패 항목을 보여줍니다 (bot.py).
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import josa, numuse, phrases, tidy, writer
from .sources import yahoo
from .freshness import MAX_AGE_HOURS

# 등락률: 화살표(🔺🔼=양수, 🔽🔻=음수)와 부호를 함께 읽습니다. 소수점 있는 값만 ('2% 넘게' 같은 어림수 제외)
PCT = re.compile(r"(🔺|🔼|🔽|🔻)?\s*\(?\s*([+\-−]?)\s*(\d+\.\d+)\s*%(?!p)")
PRICE = re.compile(r"(?<![\d/.$+-])((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?![\d%/]|\s*%)")
DATE_WD = re.compile(r"(\d{1,2})/(\d{1,2})\(([월화수목금토일])\)")
WEEKDAYS = "월화수목금토일"
KST = ZoneInfo("Asia/Seoul")
UP_ARROWS, DOWN_ARROWS = ("🔺", "🔼"), ("🔽", "🔻")
WEEK_HEAD = re.compile(r"지난주|지난 주|주간|1주|한 주 성적")
STOCK_HEAD = re.compile(r"특징주|대형주|종목|상승률|하락률|공시|빅테크|시가총액|시총")


def _short(name: str) -> str:
    """'비트코인(달러)' -> '비트코인'. 메시지에서는 괄호 설명을 빼고 쓰는 경우가 많아서."""
    return re.sub(r"\(.*?\)", "", str(name)).strip()


def _registry(snap: dict) -> dict[str, dict[str, dict]]:
    """항목별 키로 1:1 대조하기 위한 표: {"daily": {이름: 행}, "weekly": {...}, "stock": {...}}.

    같은 이름이라도 일간(코스피 -5.01%)과 주간(코스피 +6.63%)은 다른 항목입니다.
    """
    reg: dict[str, dict[str, dict]] = {"daily": {}, "weekly": {}, "stock": {}}
    us = snap.get("us_last_session") or {}
    groups = {"daily": [snap.get(k) or [] for k in ("global_markets", "kr_previous_close", "kr_indexes", "fx", "us_futures")]
                       + [us.get("indexes") or [], us.get("sectors") or []]
                       + [snap.get(k) or [] for k in ("us_indexes", "us_sectors", "us_macro")],    # 미국 채널 (12/19)
              "weekly": [snap.get("last_week") or [], snap.get("last_week_kr") or []]
                        + [snap.get(k) or [] for k in ("us_week_indexes", "us_week_sectors", "us_week_macro")],   # 미국 주간 (2단계)
              "stock": [us.get("bigtech") or [], snap.get("watch_stocks") or []]
                       + list((snap.get("rankings") or {}).values())
                       + [snap.get(k) or [] for k in ("us_watch", "us_movers", "us_premarket", "us_week_watch")]}
    for g, lists in groups.items():
        for rows in lists:
            for r in rows:
                if isinstance(r, dict) and r.get("name"):
                    reg[g].setdefault(_short(r["name"]), r)
    return reg


def _signed_pcts(seg: str) -> list[tuple[float, bool, str | None]]:
    """[(값, 부호를 알 수 있나, 오류)]  예: '🔽0.34%' → -0.34, '🔽+0.34%' → 부호 충돌 오류."""
    out = []
    for arrow, sign, num in PCT.findall(seg):
        v = float(num)
        a = 1 if arrow in UP_ARROWS else -1 if arrow in DOWN_ARROWS else 0
        sg = 1 if sign == "+" else -1 if sign in ("-", "−") else 0
        err = f"화살표({arrow})와 부호({sign})가 반대" if a and sg and a != sg else None
        direction = sg or a
        out.append((v * direction if direction else v, bool(direction), err))
    return out


def _name_pattern(n: str) -> str:
    if len(n) == 1:   # '(금)' 요일 표기, '금리'와 구분: 앞뒤가 띄어쓰기·글머리표일 때만
        return rf"(?:^|(?<=[\s•·])){re.escape(n)}(?=\s|$)"
    return rf"(?<![가-힣A-Za-z]){re.escape(n)}"


# 마감시황 P1-4 섹션 제목 (시세로 확인되는 사실, 여러 시점 값을 잇는 줄)
PATH_HEAD = re.compile(r"장중 흐름|테마의 결말|아침 신호|속보 결말|^🚨|발표 결과|마감 때 대비|국내 장과 연결")   # 12/23: 프리뷰 두 섹션은 check_us_pre_paths   # 발표 결과는 releases.check 로 따로 대조


# [실제: 2027-01-01 autofixcheck DM] 12/30 마감 '코스닥은 장중 🔽-0.41%에서 출발해 마감 🔺+2.27%까지', 12/30 아침 '필라델피아 반도체 🔽-1.94%로 …였습니다. 원/달러는 1,330.81원' 을 거짓 ❌ 로 막던 것
SEG_END = re.compile(r"(?<=[가-힣)])\.\s|원/달러|환율")
FROM_PCT = re.compile(r"^[^%]*%\s?에서(?=\s)")


def check_numbers(text: str, snap: dict) -> list[str]:
    """[1] 메시지 숫자를 데이터 항목과 1:1로 대조.

    - 줄을 '항목 이름' 위치로 나눠, 이름 바로 뒤 첫 가격·첫 등락률만 그 항목 값과 비교
    - 섹션 제목에 '지난주/주간'이 있으면 주간 값, 아니면 일간 값과 비교 (서로 섞이지 않음)
    - 종목명이 들어간 줄(또는 특징주·대형주 섹션)은 지수 값과 비교하지 않음
    """
    reg = _registry(snap)
    stock_names = set(reg["stock"])
    names = sorted(set(reg["daily"]) | set(reg["weekly"]) | stock_names, key=len, reverse=True)
    fails, section = [], "daily"
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith(("•", "-", "·")) and PATH_HEAD.search(stripped):
            section = "path"            # 장중 흐름·테마의 결말·아침 신호·속보 결말: 시점이 다른 값을 잇는 줄 → 대조 안 함
            continue
        if section == "path" and stripped.startswith(("•", "-", "·")):
            continue
        if (snap or {}).get("week_wrap") and "이번 주" in stripped and "경분이 한마디" in stripped:
            continue                    # 12/24 [10]: 주간 정리 한마디 숫자는 check_week_wrap_numbers 로 대조
        if not stripped.startswith(("•", "-", "·")) and "%" not in stripped:     # 섹션 제목·문단
            section = "weekly" if WEEK_HEAD.search(stripped) else "stock" if STOCK_HEAD.search(stripped) else "daily"
            continue
        # 이름 위치 찾기 (긴 이름 우선, 겹치면 건너뜀)
        spans: list[tuple[int, int, str]] = []
        for n in names:
            for m in re.finditer(_name_pattern(n), line):
                if not any(m.start() < e and s0 < m.end() for s0, e, _ in spans):
                    spans.append((m.start(), m.end(), n))
        spans.sort()
        has_stock = section == "stock" or any(n in stock_names for _, _, n in spans)
        for i, (_, end, n) in enumerate(spans):
            seg = line[end: spans[i + 1][0] if i + 1 < len(spans) else len(line)]
            if n in stock_names:
                row, label = reg["stock"][n], n
            elif has_stock:
                continue                                    # 종목 줄의 지수 언급은 비교 안 함
            else:
                # 섹션이 주간이거나, 줄 자체가 '지난주 코스피 …' 같은 주간 한 줄이면 주간 값과 비교
                grp = "weekly" if section == "weekly" or WEEK_HEAD.search(stripped) else "daily"
                row = reg[grp].get(n)
                label = f"{n}({'주간' if grp == 'weekly' else '일간'})"
                if row is None:
                    continue
            seg = SEG_END.split(seg, maxsplit=1)[0]          # 다음 문장·원/달러 값은 이 항목 값이 아님
            m = FROM_PCT.search(seg)                         # '장중 🔽-0.41%에서 출발해 마감 🔺+2.27%': 앞의 것은 출발한 곳
            pcts = _signed_pcts(seg[m.end():] if m else seg)
            if yahoo.is_rate(row):            # 금리: '%' 숫자는 금리 수준
                if pcts and row.get("price") is not None and abs(abs(pcts[0][0]) - row["price"]) > 0.006:
                    fails.append(f"숫자 불일치: {label} {abs(pcts[0][0]):.2f}% ≠ 데이터 {row['price']:.2f}%")
                continue
            if pcts and row.get("change_pct") is not None:
                v, signed, err = pcts[0]
                want = round(row["change_pct"], 2)
                if err:
                    fails.append(f"부호 오류: {label} {err}")
                elif abs((v if signed else abs(v)) - (want if signed else abs(want))) > 0.011:
                    fails.append(f"숫자 불일치: {label} {v:+.2f}% ≠ 데이터 {want:+.2f}%")
            prices = PRICE.findall(seg)
            if prices and row.get("price") is not None:
                v = float(prices[0].replace(",", ""))
                okv = [row["price"]] + ([abs(row["change"])] if row.get("change") is not None else [])
                if not any(abs(v - x) <= 0.006 for x in okv):
                    fails.append(f"숫자 불일치: {label} {v:,.2f} ≠ 데이터 {row['price']:,.2f}")
    return sorted(set(fails))


CLOSE_HEAD = re.compile(r"종가(?: 기준|,)")


def _live_names(snap: dict) -> set[str]:
    rows = [r for k in ("global_markets", "fx", "last_week_live", "us_indexes", "us_macro") for r in snap.get(k) or []]
    us = snap.get("us_last_session") or {}
    rows += list(us.get("indexes") or []) + list(us.get("sectors") or [])
    return {_short(r["name"]) for r in rows
            if isinstance(r, dict) and r.get("name") and "실시간" in str(r.get("basis", ""))}


def check_block_basis(text: str, snap: dict) -> list[str]:
    """[시점] '…종가 기준' 블록 안에 실시간 값(VIX·10년물·환율·비트코인 등)이 들어가면 실패."""
    live = sorted(_live_names(snap), key=len, reverse=True)
    if not live:
        return []
    fails, head = [], None
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if not s.startswith(("•", "-", "·")) and "%" not in s:
            head = s if CLOSE_HEAD.search(s) and "실시간" not in s else None
            continue
        if head:
            for n in live:
                if re.search(_name_pattern(n), s):
                    fails.append(f"시점 섞임: '{head}' 블록에 실시간 값 {n}")
                    break
    return fails


def check_week_vs_day(snap: dict) -> list[str]:
    """[3] 주간 등락의 끝 값이 같은 날 일간 값과 같은가 (서로 다른 시점 숫자가 섞이지 않았는지)."""
    fails = []
    daily = {r.get("symbol"): r for r in (snap.get("global_markets") or []) + (snap.get("kr_previous_close") or [])
             if r.get("symbol") or r.get("code")}
    for w in snap.get("last_week") or []:
        d = daily.get(w.get("symbol"))
        if not d or d.get("price") is None or w.get("price") is None or "실시간" not in str(w.get("basis", "")):
            continue
        if abs(d["price"] - w["price"]) > 0.005:   # 같은 스냅샷 값을 써야 하므로 완전히 같아야 함
            fails.append(f"주간/일간 모순: {w['name']} 주간표 {w['price']:,.2f} vs 시세 {d['price']:,.2f}")
    return fails


def _as_of_ts(snap: dict) -> float | None:
    try:
        return datetime.strptime(str(snap.get("as_of"))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def check_news_age(snap: dict, now_ts: float | None = None) -> list[str]:
    """[5] 모든 기사·코멘트가 48시간 이내인가."""
    now_ts = now_ts or snap.get("as_of_ts") or _as_of_ts(snap) or time.time()
    old = [r for key in ("news", "expert_views") for r in snap.get(key) or []
           if not r.get("published_ts") or now_ts - r["published_ts"] > MAX_AGE_HOURS * 3600]
    return [f"오래되었거나 날짜 모르는 기사 {len(old)}건: " + " / ".join(r.get("title") or r.get("headline", "")
                                                           for r in old[:3])] if old else []


def check_dates(text: str, year: int, month: int = 6) -> list[str]:
    """[6] 메시지에 쓴 'M/D(요일)'의 요일이 실제 달력과 맞는가 (KST 변환 오류 탐지)."""
    fails = []
    for m, d, wd in DATE_WD.findall(text):
        y = year
        if month == 12 and int(m) <= 2:       # 12월에 쓴 1/4 는 다음 해
            y = year + 1
        elif month == 1 and int(m) == 12:     # 1월에 쓴 12/30 은 지난해
            y = year - 1
        try:
            real = WEEKDAYS[date(y, int(m), int(d)).weekday()]
        except ValueError:
            continue
        if real != wd:
            fails.append(f"날짜/요일 불일치: {m}/{d}({wd}) → 실제 {real}요일")
    return fails


FORECAST_ARROW = re.compile(r"(?:예상|이전|컨센서스|전망치)\s*[^,)\n]*[🔽🔺🔻🔼]")


def check_forecast_arrows(text: str) -> list[str]:
    """경제 일정의 예상치·이전치에 등락 화살표가 붙으면 실패 (예: 'CPI 예상 🔽-0.1%')."""
    return [f"일정 예상치·이전치에 화살표: {line.strip()[:60]}" for line in text.splitlines() if FORECAST_ARROW.search(line)]


def _with_morning_values(snap: dict) -> dict:
    """'🔄 아침 이후 달라진 점' 섹션의 '아침' 값은 아침 스냅샷 값(DATA since_morning)과 대조 (12/21 regen [K2]
    [실제: 12:30 수정 후 '원/달러 아침 1,344.27원'이 '데이터와 다른 시세 숫자'로 오탐])."""
    fx = (snap.get("since_morning") or {}).get("fx") or {}
    extra = [{"symbol": "KRW=X", "name": "원/달러 환율(아침)", "price": fx[k]} for k in ("morning", "now")
             if fx.get(k) is not None]
    return {**snap, "fx": list(snap.get("fx") or []) + extra} if extra else snap


def check_article_prices(text: str, snap: dict) -> list[str]:
    """[요청 7] 글 속 환율·지수 숫자(원/포인트 단위)가 데이터와 다르면 실패 (기사 숫자를 그대로 옮긴 경우)."""
    from .newsclean import price_mismatches
    fails, morning_sec = [], False
    snap_m = _with_morning_values(snap)
    for line in text.splitlines():
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            morning_sec = "아침 이후" in st
        for name, num in price_mismatches(line, snap_m if morning_sec else snap):
            fails.append(f"데이터와 다른 시세 숫자: {name} '{num}' ({line.strip()[:40]})")
    return fails


def check_cleanliness(text: str) -> list[str]:
    """[7] 빈 섹션·내부 문구가 없는가. (테스트 재현 초안의 첫 줄 '🧪 스냅샷 재현: …' 표시는 제외)"""
    text = "\n".join(l for l in text.splitlines() if not l.startswith("🧪 스냅샷 재현"))
    fails = phrases.fails(text)                 # 말투·내부 문구·형식 (phrases.yaml, 모든 줄)
    if writer.drop_empty_sections(text) != re.sub(r"\n\s*\n", "\n\n", text).strip():
        fails.append("내용 없는 섹션 제목이 남아 있음")
    return fails


def check_flow_turn(text: str, snap: dict) -> list[str]:
    """연속 기록이 깨진 주체(DATA flow_turns)가 첫 문장(인사)에 나오는가 (12/10 요청 2)."""
    turns = snap.get("flow_turns") or []
    if not turns:
        return []
    body = [l.strip() for l in text.splitlines() if l.strip()]
    first = " ".join(body[1:2])            # 제목 다음 줄 = 첫 인사
    missing = [t for t in turns if t["actor"] not in first]
    return [f"첫 문장에 수급 전환이 없음: {t['text']}" for t in missing[:1]]


def valuation_warnings(text: str, snap: dict) -> list[str]:
    """12/22 [10]: 본문에 상식 범위를 벗어난 밸류에이션 숫자(PER 3.5배 등) → 검수 경고. 수집 단계 경고(expert_views)도 함께."""
    from .sources import experts as _ex
    out = [f"밸류에이션 숫자 확인 필요: {p} → 빼거나 원문 확인" for p in _ex.valuation_problems(text)]
    for v in snap.get("expert_views") or []:
        for p in v.get("valuation_warnings") or []:
            out.append(f"전문가 기사 밸류에이션 숫자 확인 필요({v.get('firm', '')} {v.get('name', '')}): {p}")
    return list(dict.fromkeys(out))


FIRST_ACTOR = re.compile(r"외국인|기관|개인|기타법인|연기금|금융투자")


HEADLINE_MAX_SENTENCES = 2
HEADLINE_MIN_EOK = 200          # 12/23 [13]: ±200억 미만 수급은 헤드라인에 안 씀 [실제: 사용자 전달 12/23 마감 '코스닥 기타법인 +104억']
LONG_TURN_DAYS = 10             # 12/23 [12]: 10거래일 이상 연속 기록이 끊기면 헤드라인 우선 [실제: 12/23 10:00 외국인 12일 만의 순매수 전환 빠짐]
_EOK = re.compile(r"(?<!조\s)(?<![\d,조])([+-]?)(\d{1,3}(?:,\d{3})*|\d+)\s?억")


def check_headline_rules(text: str, snap: dict) -> list[str]:
    from . import repeat
    if (snap or {}).get("kind") not in ("morning", "early", "midday", "closing"):
        return []
    first = repeat.opening(text)
    if not first:
        return []
    out = []
    sents = [x for x in re.split(r"(?<=[.!?])\s+", first.strip()) if x.strip()]
    if len(sents) > HEADLINE_MAX_SENTENCES:
        out.append(f"헤드라인이 {len(sents)}문장 → {HEADLINE_MAX_SENTENCES}문장 이내")
    for m in _EOK.finditer(first):
        v = int(m.group(2).replace(",", ""))
        if v < HEADLINE_MIN_EOK:
            out.append(f"헤드라인에 작은 수급 금액: '{m.group(0)}' (±{HEADLINE_MIN_EOK}억 미만은 헤드라인에 쓰지 않음)")
    if snap.get("kind") in ("early", "midday", "closing"):
        for t in snap.get("flow_turns") or []:
            if (t.get("days") or 0) >= LONG_TURN_DAYS and not (t.get("actor", "") in first
                                                             and re.search(r"전환|돌아|만에|끊", first)):
                out.append(f"헤드라인에 긴 연속 기록 전환 없음: {t.get('text', '')[:50]} ({LONG_TURN_DAYS}거래일 이상은 헤드라인 우선)")
    return out


def check_headline_index(text: str, snap: dict) -> list[str]:
    """12/22 [6]: 장중·마감 첫 인사는 지수 등락을 먼저, 수급 전환은 그 뒤
    [실제: 사용자 전달 12/22 10:00 헤드라인이 기관 전환만 말하고 코스피 -1.53% 빠뜨림]."""
    if snap.get("kind") not in ("early", "midday", "closing"):
        return []
    kospi = next((r for r in snap.get("kr_indexes") or [] if r.get("name") == "코스피"
                  and r.get("change_pct") is not None), None)
    if not kospi:
        return []
    body = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("🧪 스냅샷 재현")]
    first = body[1] if len(body) > 1 else ""
    m = re.search(r"코스피[^.\n]{0,25}?\d+\.\d+%", first)
    a = FIRST_ACTOR.search(first)
    if not a and not snap.get("flow_turns"):          # 수급을 말하지 않는 인사(비상용 초안 등)는 그대로
        return []
    if not m:
        return [f"첫 인사에 코스피 등락률 없음: '{first[:40]}' → 지수 등락(코스피 {kospi['change_pct']:+.2f}%)을 먼저"]
    if a and a.start() < m.start():
        return [f"첫 인사가 수급을 지수 등락보다 먼저 씀: '{first[:40]}' → 지수 등락 먼저, 수급 전환은 그 뒤"]
    return []


TURN_WORDS = re.compile(r"(?P<a1>외국인|기관|개인|기타법인)[^.\n]{0,20}?(?P<s1>순매수|순매도|매수|매도)\s?(?:우위)?로\s?(?:돌아|전환)|"
                        r"(?P<s2>순매수|순매도|매수|매도)\s?(?:우위)?로\s?(?:돌아선|돌아섰던|전환한|전환된)\s?(?P<a2>외국인|기관|개인|기타법인)")


def check_turn_claims(text: str, snap: dict) -> list[str]:
    """마감시황: '오늘 순매도로 돌아선 외국인'처럼 전환 표현은 하루 확정치 기준 전환(DATA flow_turns)이 있을 때만 (12/10)."""
    if snap.get("kind") != "closing":
        return []
    ok = {(t["actor"], t["side"]) for t in snap.get("flow_turns") or []}
    fails = []
    for m in TURN_WORDS.finditer(text):
        actor, word = m["a1"] or m["a2"], m["s1"] or m["s2"]
        side = "순매수" if "수" in word else "순매도"
        if (actor, side) not in ok:
            fails.append(f"수급 전환 표현이 하루 확정치와 다름: '{m.group(0)[:40]}' (마감 기준 연속 기록·전환은 DATA flow_streaks·flow_turns 만)")
    return fails


def check_repeats(text: str, snap: dict) -> list[str]:
    """[8] 오늘 이미 보낸 종목·전문가를 반복하지 않았는가 (snap['already_sent'] 기준)."""
    sent = snap.get("already_sent") or {}
    from .sentlog import mentions_expert
    firms = dict(sent.get("expert_firms") or {})
    for v in snap.get("expert_views") or []:
        firms.setdefault(v.get("name", ""), v.get("firm", ""))
    # 전문가 섹션의 '증권사 이름' 형식만 (외국인·기관 같은 투자자 주체, 증권사를 모르는 옛 기록은 제외)
    out = [f"오늘 이미 소개한 전문가 반복: {firms[n]} {n}" for n in sent.get("experts", [])
           if mentions_expert(text, firms.get(n, ""), n)]
    from .sentlog import same_gist
    for line in text.splitlines():                     # 12/11: 날짜를 넘어 3일간 같은 전문가·같은 요지 금지
        m = EXPERT_LINE.match(line)
        if not m:
            continue
        for r in snap.get("recent_experts") or []:
            if r.get("name") == m["name"] and same_gist(m["body"], r.get("line") or r.get("quote", "")):
                out.append(f"전문가 같은 요지 반복: {m['firm']} {m['name']} ({r.get('day')} 소개와 같은 요지)")
                break
    return out


# 조건·가정·가능성 표현: '~면', '~ㄹ 경우', '가능', '~수 있', '여부', '변수' 등
COND = re.compile(r"[가-힣]면(?=[\s,.\"”']|$)|경우|조건|전제|가능|여부|불확실|변수|우려|리스크|수 있")
NUM = re.compile(r"\d+(?:[.,]\d+)*")
EXPERT_LINE = re.compile(r"^\s*[•·-]\s*(?P<firm>\S+)\s+(?P<name>[가-힣]{2,4})\s*[:：]\s*(?P<body>.+)$")


def _nums(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUM.findall(text)}


REMARK_HEAD = re.compile(r"^\s*🐱\s*경분이\s*한마디")


def remark_of(text: str) -> tuple[str, str]:
    """(한마디, 나머지 본문)."""
    lines, rem, out, inside = text.splitlines(), [], [], False
    for ln in lines:
        if REMARK_HEAD.match(ln):
            inside = True
        elif inside and not ln.strip():
            inside = False
        (rem if inside else out).append(ln)
    return "\n".join(rem), "\n".join(out)


def check_remark_tone(text: str, snap: dict) -> list[str]:
    """한마디 구조 검사 (12/13 P1-3): 감정 짐작·권유 어미면 실패. 같은 끝맺음은 remark_ending_warnings(경고).
    헤드라인·체크포인트 등 다른 모든 줄의 말투는 phrases.check (안정화 G)."""
    from . import remarks
    rem = remarks.extract(text)
    out = [f"한마디 톤: {p}" for p in remarks.tone_problems(rem, [])] if rem else []
    return out


def check_remark_fact(text: str, snap: dict) -> list[str]:
    """2027-01-01 [B]4: 한마디가 근거로 삼은 사실 후보(snap['remark_fact'])와 숫자·주체·기간·방향이 같은가.
    관리자가 답장으로 아예 다른 문장으로 바꿨으면(70% 미만 비슷) 대조할 후보가 없으므로 말투·숫자 검사만."""
    import difflib

    from . import facts, remarks
    f = (snap or {}).get("remark_fact")
    rem = remarks.extract(text)
    if not f or not rem:
        return []
    fact = facts.Fact(**{k: tuple(v) if isinstance(v, list) else v for k, v in f.items() if k not in ("remark", "by_code")})
    if difflib.SequenceMatcher(None, rem, f.get("remark") or "").ratio() < 0.7:
        return []
    out = facts.problems(rem, fact)
    if out and any(not facts.problems(rem, c) for c in facts.candidates(_corrected(text, snap))):     # 고침 명령대로 다시 계산한 문장
        return []
    return [f"한마디 사실 대조: {p}" for p in out]


def remark_ending_warnings(text: str, snap: dict | None) -> list[str]:
    """검수 경고: 최근 발송 한마디 5개와 같은 끝맺음 (12/14 결정: 실패 → 경고, 1주일 관찰)."""
    from . import remarks
    rem = remarks.extract(text)
    if not rem:
        return []
    snap = snap or {}
    from .config import market_of
    us = market_of(snap.get("kind", "")) == "us"
    recent = (snap.get("recent_sent_remarks") if "recent_sent_remarks" in snap
              else remarks.sent_recent(5, market="us") if us else remarks.sent_recent(5))
    return [f"한마디 톤: {p}" for p in remarks.same_ending(rem, recent or []) + remarks.frame_repeat(rem, recent or [])]


def check_remark_events(text: str, snap: dict) -> list[str]:
    """[12/11] 한마디에만 있는 사건 용어(사이드카·서킷브레이커·상한가 등): 본문·수집 데이터에 없으면 실패.
    수집 데이터에 사이드카 발동(market_halts)이 있는데 본문 지수 블록에 없으면 실패."""
    from .sources.halts import EVENT_TERMS
    import json as _json
    rem, body = remark_of(text)
    data = _json.dumps({k: v for k, v in snap.items() if k not in ("recent_remarks", "previous_sent", "previous_sent_today",
                                                              "sent_today_points")},
                       ensure_ascii=False, default=str)
    fails = []
    for t in sorted(set(m.group() for m in EVENT_TERMS.finditer(rem))):
        key = re.sub(r"\s", "", t)
        if key not in re.sub(r"\s", "", body) and key not in re.sub(r"\s", "", data):
            fails.append(f"한마디 사건 용어 '{t}': 본문·수집 데이터에 근거 없음")
    for h in snap.get("market_halts") or []:
        word = "사이드카" if "사이드카" in h.get("kind", "") else "서킷브레이커"
        if word not in re.sub(r"\s", "", body):
            fails.append(f"시장 조치 누락: {h.get('text')} (수집 데이터에 있음, 지수 블록에 한 줄)")
    return fails


POLICY = re.compile(r"긴축|완화|인상|인하|매파|비둘기|동결|피벗")


def check_experts(text: str, snap: dict, judge=None) -> list[str]:
    """[7] 전문가 코멘트를 기사 원문 문장(quote)과 대조: 숫자·방향·조건·시간 표현이 달라지면 실패.

    방향(뜻) 판정: judge(Claude)가 있으면 원문과 요약을 Claude 가 비교해 판정하고,
    없거나 실패하면 부정어를 구분하는 단어 규칙(freshness.direction)으로 판정합니다.
    숫자·조건·시간 표현은 항상 규칙으로도 검사합니다.
    """
    from .freshness import DAY_WORDS, WEEK_WORDS, direction

    views = {v.get("name"): v for v in snap.get("expert_views") or [] if v.get("name")}
    fails, pairs = [], []
    for line in text.splitlines():
        m = EXPERT_LINE.match(line)
        if not m or not re.search(r"(증권|투자|자산운용|리서치|연구소|금융)", m["firm"]):
            continue
        name, body = m["name"], re.sub(r"\s*\([^()]*\)\s*$", "", m["body"]).strip()   # 끝의 (언론사) 제외
        v = views.get(name)
        if not v:
            fails.append(f"전문가 대조: {m['firm']} {name} - 수집된 기사에 없는 사람")
            continue
        src = v.get("quote") or ""
        if not src:
            fails.append(f"전문가 대조: {name} - 원문 문장이 없어 확인 불가")
            continue
        extra = _nums(body) - _nums(src)
        if extra:
            fails.append(f"전문가 대조: {name} - 원문에 없는 숫자 {', '.join(sorted(extra))}")
        pairs.append({"name": name, "quote": src, "summary": body})
        swapped = sorted(set(POLICY.findall(body)) - set(POLICY.findall(src)))      # 12/11: '인하 기대 약화'→'긴축 기대 약화'
        if swapped:
            fails.append(f"전문가 대조: {name} - 원문에 없는 통화정책 표현({', '.join(swapped)}) (Claude 판정과 별개로 항상 검사)")
        if COND.search(src) and not COND.search(body):
            fails.append(f"전문가 대조: {name} - 원문의 조건·가능성 표현이 빠짐")
        for rx, label in ((WEEK_WORDS, "주"), (DAY_WORDS, "날짜")):
            src_t, out_t = set(rx.findall(src)), set(rx.findall(body))
            if src_t and not out_t:
                fails.append(f"전문가 대조: {name} - 원문의 시간 표현({', '.join(sorted(src_t))})이 빠짐")
            elif out_t - src_t:
                fails.append(f"전문가 대조: {name} - 원문에 없는 시간 표현({', '.join(sorted(out_t - src_t))})")
    verdicts = None
    if pairs and judge:
        try:
            verdicts = judge(pairs)
        except Exception as e:  # noqa: BLE001 - 판정 실패 시 단어 규칙으로
            fails.append(f"전문가 대조: Claude 판정 실패({type(e).__name__}) → 단어 규칙으로 검사함 (참고)")
    for p in pairs:
        if verdicts is not None:
            v = verdicts.get(p["name"]) or {}
            if not v.get("same", True):
                fails.append(f"전문가 대조: {p['name']} - 뜻이 원문과 다름 (Claude 판정: {v.get('reason', '')})")
            continue
        d_out, d_src = direction(p["summary"]), direction(p["quote"])
        if d_out and d_out != d_src:
            fails.append(f"전문가 대조: {p['name']} - 방향이 원문과 다름 (요약 {'상승' if d_out > 0 else '하락'}, "
                         f"원문 {'상승' if d_src > 0 else '하락' if d_src < 0 else '방향 없음'})")
    return fails


class CachedJudge:
    """전문가 뜻 판정(Claude) 결과를 (이름, 요약, 원문)별로 기억: 줄을 빼고 다시 검증할 때 같은 줄을 다시 묻지 않음."""

    def __init__(self, judge):
        self.judge, self.memo = judge, {}

    def __call__(self, pairs):
        key = lambda p: (p["name"], p["summary"], p["quote"])  # noqa: E731
        todo = [p for p in pairs if key(p) not in self.memo]
        if todo:
            got = self.judge(todo) or {}
            for p in todo:
                self.memo[key(p)] = got.get(p["name"]) or {}
        return {p["name"]: self.memo[key(p)] for p in pairs}


def drop_failed_experts(text: str, snap: dict | None, judge=None) -> tuple[str, list[str], object]:
    """12/21 regen [K6]: 전문가 대조에 실패한 사람 줄만 빼고(남은 인원이 0명이면 섹션째) 돌려줌 → 호출한 쪽이 다시 검증.
    [실제: 12/21 아침 수정 후 이상현·강진혁 2건 때문에 초안 전체가 검증 실패]
    반환: (고친 글, ['전문가 줄 자동 제외: 이름 (사유)'], 다시 검증할 때 쓸 판정 함수(같은 판정 재사용))."""
    cj = CachedJudge(judge) if judge else None
    if not snap:
        return text, [], cj
    fails = [f for f in check_experts(text, snap, cj) if f.startswith("전문가 대조: ") and " - " in f]
    lines = text.splitlines()
    bad: dict[str, list[str]] = {}
    for ln in lines:
        m = EXPERT_LINE.match(ln)
        if not m or not re.search(r"(증권|투자|자산운용|리서치|연구소|금융)", m["firm"]):
            continue
        why = [f.split(" - ", 1)[1] for f in fails
               if f.startswith((f"전문가 대조: {m['name']} - ", f"전문가 대조: {m['firm']} {m['name']} - "))]
        if why:
            bad[m["name"]] = why
    if not bad:
        return text, [], cj
    out = [ln for ln in lines if not ((m := EXPERT_LINE.match(ln)) and m["name"] in bad)]
    left = any(EXPERT_LINE.match(ln) for ln in out)
    if not left:          # 남은 인원 0명 → 섹션 제목째 생략
        out = [ln for ln in out if not ln.strip().startswith("🎙")]
    new = re.sub(r"\n{3,}", "\n\n", "\n".join(out))
    notes = [f"전문가 줄 자동 제외: {n} ({'; '.join(w)})" for n, w in bad.items()]
    if not left:
        notes.append("전문가 시각: 남은 인원 0명 → 섹션 생략")
    return new, notes, cj


def check_time_words(text: str, kind: str | None) -> list[str]:
    """[9] 발송 시간대에 맞지 않는 표현 (16시에 '출근길' 등). 일정·숫자 목록(• 줄)은 제외."""
    if kind not in writer.TIME_SLOT:
        return []
    banned = writer.TIME_SLOT[kind][1]
    prose = "\n".join(x for x in text.splitlines() if not x.strip().startswith(("•", "-", "·")))
    return [f"시간대에 맞지 않는 표현: '{w}' ({writer.TIME_SLOT[kind][0]} 발송분)" for w in banned if w in prose]


def check_us_intraday(text: str, snap: dict) -> list[str]:
    """미국 장중에 만든 초안: 미국 블록을 '종가'·'마감'으로 쓰면 실패."""
    if not (snap.get("us_session") or {}).get("intraday"):
        return []
    fails = []
    if "미국 종가" in text:
        fails.append("미국 장중 데이터인데 '미국 종가'로 표시")
    block = next((b for b in text.split("\n\n") if b.lstrip().startswith("🇺🇸")), "")
    if block and not block.lstrip().startswith("🇺🇸 미국 장중"):
        fails.append("미국 장중 데이터인데 블록 제목이 '🇺🇸 미국 장중 (HH:MM 기준)'이 아님")
    if re.search(r"마감|종가|마쳤", block):
        fails.append("미국 장중 데이터인데 미국 블록에 '마감/종가' 표현")
    return fails


# 시간대별 역할: 이 시간대에 넣지 않는 섹션 (제목 이모지 → 이름)
ROLE_BANNED = {
    "early": {"🎙": "전문가 시각", "🏢": "대형주 흐름", "📅": "일정", "⏳": "일정", "🇺🇸": "미국장 정리"},
    "midday": {"🇺🇸": "미국장 정리(아침에 다룸)", "📅": "일정", "⏳": "일정", "💱": "환율·원자재 블록(아침에 다룸)"},
}
ROLE_MAX_CHARS = {"early": 1300}


def check_role(text: str, kind: str | None) -> list[str]:
    banned = ROLE_BANNED.get(kind or "", {})
    heads = [l.strip() for l in text.splitlines() if l.strip()]
    found = {name for emoji, name in banned.items() if any(h.startswith(emoji) for h in heads)}
    label = {"early": "10:00 속보", "midday": "12:30 오전장 해석"}.get(kind or "", kind)
    return [f"{label}에 넣지 않는 섹션: {name}" for name in sorted(found)]


def core_theme_warnings(snap: dict) -> list[str]:
    """10:00: 반도체 대형주 시세 수집 실패 → 차단하지 않고 경고만."""
    if snap.get("kind") != "early":
        return []
    semis = (snap.get("morning_followup") or {}).get("semis") or {}
    if not semis.get("failed"):
        return []
    return [f"10:00 핵심 테마: 간밤 필라델피아 반도체 {semis.get('sox_change_pct', 0):+.2f}%인데 "
            f"{', '.join(semis['failed'])} 시세 수집 실패 → 그 종목 등락률 없이 작성됨 (확인 필요)"]


def check_core_theme(text: str, snap: dict) -> list[str]:
    """10:00: 간밤 필라델피아 반도체가 ±2% 넘게 움직였으면 반도체 대형주 등락률 한 줄이 꼭 있어야 함.
    시세를 정상으로 받은 종목(semis.stocks)이 글에서 빠졌을 때만 실패. 수집 실패(semis.failed)는 경고(core_theme_warnings)."""
    if snap.get("kind") != "early":
        return []
    semis = (snap.get("morning_followup") or {}).get("semis") or {}
    missing = [n for n in semis.get("stocks") or [] if n not in text]
    if not missing:
        # 12/21 regen [K7]④: 반도체 줄의 '(지난 금요일(12/18) 필라델피아 반도체 ±x%)' 비교가 빠지면 실패 [실제: 10:00 수정 후 빠짐]
        stocks = semis.get("stocks") or []
        line = next((ln for ln in text.splitlines() if stocks and all(n in ln for n in stocks)), "")
        sox = semis.get("sox_change_pct")
        if stocks and sox is not None and not ("필라델피아 반도체" in line and f"{abs(sox):.2f}%" in line):
            label = semis.get("session_label") or "간밤"
            return [f"10:00 반도체 줄에 필라델피아 반도체 비교 없음 → '({label} 필라델피아 반도체 "
                    f"{'🔺' if sox > 0 else '🔽' if sox < 0 else ''}{sox:+.2f}%)'"]
        return []
    return [f"10:00 핵심 테마 줄 빠짐: 간밤 필라델피아 반도체 {semis.get('sox_change_pct', 0):+.2f}%인데 "
            f"{', '.join(missing)} 등락률이 없음"]


# 특징주 이유가 '오른·내린 사실'의 반복인 경우 (예: '은행 테마 상승세', '강세 지속', '매수세 유입')
MOVE_WORDS = r"(?:상승세|하락세|강세|약세|상승|하락|급등|급락|반등|랠리|오름세|내림세|매수세(?:\s*유입)?|매도세|수급\s*유입|순매수|순매도)"
TAUTOLOGY = re.compile(
    rf"^(?:\S+\s*)?(?:테마|업종|섹터|관련주|종목|주가|동반)?\s*(?:의\s*)?{MOVE_WORDS}"
    r"(?:\s*(?:지속|이어|이어짐|이어져|확대|흐름|영향|에\s*동참|동참|속|중|분위기))*$")
REASON_SPLIT = re.compile(r"\s[-–—]\s")
SOURCE_TAIL = re.compile(r"\s*\([^()]*\)\s*$")


def check_stock_reasons(text: str) -> list[str]:
    """특징주·강세/약세 종목 줄: ' - ' 뒤 이유가 구체적인 사건이 아니라 등락 사실의 반복이면 실패."""
    fails, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith("•"):
            inside = bool(STOCK_HEAD.search(st))
            continue
        if not inside:
            continue
        parts = REASON_SPLIT.split(st, maxsplit=1)
        if len(parts) < 2:
            continue
        reason = SOURCE_TAIL.sub("", parts[1]).strip().rstrip(".")
        if reason and TAUTOLOGY.match(reason):
            fails.append(f"특징주 이유가 등락 사실 반복(구체적인 사건 아님): {st.lstrip('• ')[:40]} → 이유가 없으면 그 종목 빼기")
    return fails


DRIVER_HEAD = re.compile(r"^(?!.*프리마켓 재료).*(?:재료|움직인)")   # 12/23 [1]: 미국 프리뷰 '📰 프리마켓 재료'는 이유 없으면 숫자만 (사건 없음 삭제 제외)
INDEX_SUBJECT = re.compile(r"^(?:코스피|코스닥|국내\s*증시|국내증시|증시|지수|양대\s*지수|코스피·코스닥|코스피\s*·\s*코스닥)(?:[\s,·]|$)")
INDEX_MOVE = re.compile(r"상승|하락|반등|전환|급락|급등|약세|강세|보합|오름|내림|출발|마감|만회|낙폭|상승폭|하락폭|돌파|회복|\d+%대")


def check_driver_lines(text: str) -> list[str]:
    """'오전장을 움직인 재료'(재료·~을 움직인 ~ 섹션)에 지수 움직임 자체(결과)를 쓴 줄 → 실패. 원인이 되는 사건만."""
    fails, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith("•"):
            inside = bool(DRIVER_HEAD.search(st))
            continue
        body = SOURCE_TAIL.sub("", st.lstrip("• ")).strip()
        prob = writer.driver_line_problem(st) if inside and not INDEX_SUBJECT.match(body) else ""
        if prob == "기사 등락 숫자":     # 12/21 regen [K4]: '장중 4%대 강세' 같은 기사 속 등락 숫자는 DATA 값이 아님
            fails.append(f"재료 섹션에 기사 속 등락 숫자(DATA 값 아님): {body[:40]} → DATA 등락률(🔺+0.00%)만, 사건이 없으면 줄 빼기")
        elif prob:                       # 규칙 2 '이유 아님': 사건 없이 종목 등락만
            fails.append(f"재료 섹션에 사건 없이 종목 등락만: {body[:40]} → 사건(계약·실적·정책 등)이 없으면 줄 빼기")
        if inside and INDEX_SUBJECT.match(body) and INDEX_MOVE.search(body):
            fails.append(f"재료 섹션에 지수 움직임(결과)을 씀: {body[:40]} → 원인이 되는 사건만")
        elif inside and STOCK_RESULT.search(body):
            fails.append(f"재료 섹션에 종목 움직임(결과)을 씀: {body[:40]} → 원인이 되는 사건만")
    return fails


# 종목이 오르내려 지수를 움직였다는 서술 = 결과 (예: '삼성전자와 SK하이닉스가 동반 약세를 보이며 코스피를 끌어내렸습니다')
STOCK_RESULT = re.compile(r"(?:동반\s*)?(?:약세|강세|하락|상승|급락|급등|부진|매도세|매수세)[^.\n]{0,20}?"
                          r"(?:코스피|코스닥|지수|증시)[를을가이]?\s*(?:끌어내|끌어올|견인|끌어|짓누|짓눌|발목|압박|이끌|밀어|떠받)")


BUY_WORDS = re.compile(r"매수|받쳤|받친|받치|사들|떠받|힘입|주도|끌어올")


MOVER_HEAD = re.compile(r"강세|약세|특징주|상승\s?종목|하락\s?종목")
MOVER_WORD = re.compile(r"약세|강세|상승|하락|급등|급락|올랐|내렸|떨어|반등|밀렸")


def check_mover_pcts(text: str) -> list[str]:
    """강세·약세 종목 섹션: 종목마다 등락률 필수 (예: 'NHN도 약세' 처럼 숫자 없는 종목은 빼야 함).
    특징주 섹션에 업종('부동산주' 등)이 종목처럼 들어가도 실패 (12/10 마감시황)."""
    fails = [f"특징주에 업종이 들어감: '{l.strip().lstrip('•-· ')[:30]}' → 업종 섹션으로"
             for l in _feature_lines(text) if writer.feature_line_problem(l) == "업종"]
    inside = False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith(("•", "-", "·")):
            inside = bool(MOVER_HEAD.search(st))
            continue
        if not inside:
            continue
        head = REASON_SPLIT.split(SOURCE_TAIL.sub("", st.lstrip("•-· ")), maxsplit=1)[0]   # '종목 등락률 - 이유' 의 앞쪽
        for seg in re.split(r"[,·/]|\s와\s|\s과\s", head):
            seg = seg.strip()
            if seg and not re.search(r"\d+(?:\.\d+)?\s*%", seg) and (MOVER_WORD.search(seg) or seg == head.strip()):
                fails.append(f"등락률 없는 종목: '{seg[:30]}' → 등락률을 쓰거나 빼기")
    return fails


GAINER_MIN_PCT = 3.0       # 12/22 [11]: 🔥 오전 강세 종목 최소 등락률 [실제: 사용자 전달 12/22 12:30 현대차 +0.48% 포함]


def check_mover_threshold(text: str) -> list[str]:
    """'🔥 오전 강세 종목' 섹션 종목은 +3% 이상."""
    fails, side = [], None
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith(("•", "-", "·")):
            side = "up" if re.search(r"오전\s?강세\s?종목", st) else None
            continue
        if not side:
            continue
        head = REASON_SPLIT.split(SOURCE_TAIL.sub("", st.lstrip("•-· ")), maxsplit=1)[0]
        for m in re.finditer(r"(?P<name>[^\s,·]+)\s*(?:🔺|🔽)?\s*(?P<pct>[+-]?\d+(?:\.\d+)?)\s*%", head):
            v = float(m["pct"])
            if v < GAINER_MIN_PCT:
                fails.append(f"강세 종목 기준 미달: '{m['name']} {m['pct']}%' (+{GAINER_MIN_PCT:.0f}% 이상만)")
    return fails


def _feature_lines(text: str) -> list[str]:
    out, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = bool(writer.FEATURE_HEAD.search(st))
        elif inside and st:
            out.append(st)
    return out


SIGNAL_AGREE = re.compile(r"가리킨\s?대로|가리켰던\s?대로|예상대로|신호대로|예고한\s?대로|전망대로|시사한\s?대로|예고했던\s?대로")


def check_since_morning(text: str, snap: dict) -> list[str]:
    """12:30 '아침 이후 달라진 점': 아침 신호는 아침 브리핑의 국장 출발 신호(EWY·선물) 기준.
    신호와 실제가 반대인데 '가리킨 대로'라고 쓰거나, 전문가 코멘트 속 지표(야간선물)를 신호로 쓰면 실패."""
    sig = (snap.get("since_morning") or {}).get("signal")
    fails, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith(("•", "-", "·")):
            inside = "아침 이후" in st
            continue
        if not inside:
            continue
        if "야간선물" in st:
            fails.append("아침 이후 달라진 점: 아침 신호는 국장 출발 신호(EWY·선물) 기준 - 야간선물(전문가 코멘트 속 지표) 쓰지 않기")
        if re.search(r"신호\)\s?→[^\n]{0,15}신호(?:와\s?달리|대로)", st):     # 12/23 [15]
            fails.append(f"아침 신호 줄에 같은 말 겹침: '{st[:40]}' → 'EWY -2.20% → 코스피는 오히려 +0.21%' 형식")
        if sig and not sig.get("agree") and SIGNAL_AGREE.search(st):
            fails.append(f"아침 신호 해석 오류: {sig['text']} 인데 '{SIGNAL_AGREE.search(st).group()}'라고 씀")
    return sorted(set(fails))


def check_flow_lead(text: str, snap: dict) -> list[str]:
    """10:00·12:30·마감 첫 인사: 순매수 1위가 아닌 주체를 '지수를 받친 주인공'으로 쓰면 실패 (예: 기타법인 +9,143억인데 '기관 매수가 받친 하루')."""
    if snap.get("kind") not in ("early", "midday", "closing"):
        return []
    lead = (snap.get("flow_lead") or {}).get("KOSPI") or next(iter((snap.get("flow_lead") or {}).values()), None)
    if not lead:
        return []
    from . import repeat
    first = repeat.opening(text)
    fails = []
    for actor in ("기관", "외국인", "개인"):
        if actor == lead["lead"] or actor not in first:
            continue
        near = re.compile(rf"{actor}[^,.·]{{0,8}}?(?:{BUY_WORDS.pattern})")   # 주체 바로 뒤의 매수·받침 표현만
        for sent in repeat.split_sentences(first):
            if near.search(sent) and lead["lead"] not in sent:
                fails.append(f"수급 해석 오류: 첫 문장이 '{actor}' 중심인데 순매수 1위는 {lead['text']}")
                break
    return fails


def _sections(text: str) -> dict[str, list[str]]:
    """제목 줄(• 로 시작하지 않는 줄) → 그 아래 • 줄들."""
    out, head = {}, ""
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if st.startswith(("•", "-", "·")):
            out.setdefault(head, []).append(st)
        else:
            head = st
            out.setdefault(head, [])
    return out


def check_theme_outcome(text: str, snap: dict) -> list[str]:
    """마감시황: 테마의 결말 첫 줄(변화 폭 1위) 종목이 빠지면 실패, 테마의 결말 종목이 대형주 섹션에 또 나오면 실패."""
    to = snap.get("theme_outcome") or {}
    if snap.get("kind") != "closing" or not to.get("lines"):
        return []
    secs = _sections(text)
    theme_body = "\n".join(sum((b + [h] for h, b in secs.items() if "테마의 결말" in h), []))
    big_body = "\n".join(sum((b for h, b in secs.items() if "대형주" in h), []))
    fails = []
    top = to["lines"][0]
    top_names = [n for n in to.get("names") or [] if n in top]
    if top_names and top_names[0] not in theme_body:
        fails.append(f"테마의 결말 누락: 변화 폭 1위 '{top}' 이 빠짐")
    dup = [n for n in to.get("names") or [] if n in theme_body and n in big_body]
    if dup:
        fails.append(f"테마의 결말과 대형주 흐름 중복: {', '.join(dup)} (대형주 섹션에서 빼기)")
    return fails


EVENT_WORDS = ("FOMC", "연준 의장", "파월", "CPI", "소비자물가", "PCE", "고용보고서", "비농업", "금통위", "점도표", "기준금리")


def check_closing_dups(text: str, snap: dict) -> list[str]:
    """마감시황: 12:30(·10:00)에 다룬 종목·테마의 결말 종목이 특징주로 따로 나오면 실패,
    '오늘 밤 미국장 미리보기'에 있는 이벤트(FOMC 등)를 '내일(다음 주) 체크포인트'에서 또 쓰면 실패,
    체크포인트 제목이 DATA checkpoint_title 과 다르면 실패(금요일 → '다음 주 체크포인트')."""
    if snap.get("kind") != "closing":
        return []
    secs = _sections(text)
    fails = []
    feat = "\n".join(sum((b for h, b in secs.items() if "특징주" in h), []))
    sent = (snap.get("already_sent") or {}).get("stocks") or {}
    earlier = {n for n, v in sent.items() if v.get("kind") in ("early", "midday")}
    earlier |= set((snap.get("theme_outcome") or {}).get("names") or [])
    dup = sorted(n for n in earlier if n and n in feat)
    if dup:
        fails.append(f"특징주에 오늘 앞서 다룬 종목: {', '.join(dup)} (테마의 결말에서만)")
    preview = " ".join(sum(([h] + b for h, b in secs.items() if "오늘 밤 미국장" in h), []))
    preview += " " + " ".join(snap.get("tonight_us") or [])
    cp = [h for h in secs if "체크포인트" in h and ("내일" in h or "다음 주" in h)]
    want = snap.get("checkpoint_title")
    if want and cp and not any(want in h for h in cp):
        fails.append(f"체크포인트 제목: '{cp[0].strip()[:30]}' → '{want}' (다음 거래일 기준)")
    tomorrow = sum((secs[h] for h in cp), [])
    again = sorted({w for w in EVENT_WORDS for b in tomorrow if w in b and w in preview
                    and (w in ("FOMC", "연준 의장", "파월", "점도표") or "미국" in b or "🇺🇸" in b)})
    if again:
        fails.append(f"{want or '내일 체크포인트'}가 미국장 미리보기 이벤트를 반복: {', '.join(again)} (미리보기에만)")
    return fails


US_CALL = re.compile(r"(?:상승|하락|강세|약세|반등|오름세|내림세)[^.,·]{0,8}?(?:예상|전망|점쳐|기대)|"
                     r"(?:오를|내릴|상승할|하락할|반등할)\s*(?:것|전망|가능성이\s*크)")


def check_tonight_preview(text: str) -> list[str]:
    """마감시황 '오늘 밤 미국장 미리보기': 선물로 미국장 방향을 단정하면 실패 ('상승 예상', '오를 전망' 등)."""
    secs = _sections(text)
    body = [h for h in secs if "오늘 밤 미국장" in h]
    lines = sum(([h] + secs[h] for h in body), [])
    bad = [l for l in lines if US_CALL.search(l)]
    return [f"미국장 방향 단정 금지: '{bad[0][:50]}'"] if bad else []


REPRO_MARK = "재현에 쓸 그날 값이 없는 항목"


def check_repro_block(text: str, snap: dict) -> list[str]:
    """'⚠️ 재현에 쓸 그날 값이 없는 항목'·'[실제 값 없음]'은 regen·테스트 재현 전용 → 실제 발송 초안에 있으면 실패."""
    if snap.get("reproduction") or snap.get("replay_of"):
        return []
    if REPRO_MARK in text or "[실제 값 없음]" in text:
        return ["재현 전용 블록('[실제 값 없음]')이 실제 발송 초안에 들어 있음"]
    return []


FACT_HEAD = re.compile(r"장중 흐름|테마의 결말|아침 신호|속보 결말|대형주")
SOURCE_ONLY = re.compile(r"\(([^()\d%]*[가-힣A-Za-z][^()\d%]*)\)\s*$")


def check_fact_sources(text: str) -> list[str]:
    """시세로 확인되는 사실(장중 흐름·테마의 결말·아침 신호·속보 결말·대형주) 줄에 언론 출처를 붙이면 실패."""
    fails, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith("•"):
            inside = bool(FACT_HEAD.search(st))
            if inside and SOURCE_ONLY.search(st) and "%" in st:      # 제목 줄 자체가 내용인 경우(🌅·🚨 한 줄)
                fails.append(f"시세 사실에 언론 출처: {st[:40]}")
            continue
        m = SOURCE_ONLY.search(st)
        if inside and m and not re.search(r"기준|추정|대비|잠정", m.group(1)):
            fails.append(f"시세 사실에 언론 출처: {st.lstrip('• ')[:40]} → 출처 빼기")
    return fails


CAL_FAILED_TEXT = "일정을 불러오지 못했습니다"
NO_EVENTS_TEXT = "확인된 주요 일정이 없습니다"


CHECKPOINT_INDEX = re.compile(r"(?:코스피|코스닥|KOSPI|KOSDAQ)\s*\(?\s*\d{1,2},?\d{3}\.\d{2}")


def check_checkpoint_numbers(text: str, snap: dict) -> list[str]:
    """체크포인트에는 판단 포인트만 - 지수 숫자 줄 금지 (12/14 [D] [실제: 12/14 07:45 아침 초안 '코스피 5,064.32 (🔽-5.36%) · 코스닥 …'])."""
    out = []
    for head, lines in _sections(text).items():
        if "체크포인트" not in head:
            continue
        for ln in lines:
            if CHECKPOINT_INDEX.search(ln):
                out.append(f"체크포인트에 지수 숫자 줄: '{ln[:40]}' → 지수 값은 국내 지수 블록에만, 체크포인트는 판단 포인트만")
    return out


# 12/16 [F]4: 첫 문장·체크포인트의 '~를 앞둔/앞두고' 일정 언급은 DATA 오늘·내일 일정에 있는 것만
# [실제: 12/16 07:45 아침 초안 '미국 물가·소비 지표를 앞둔' - PPI 는 12/15 22:30 에 이미 발표]
AHEAD = re.compile(r"앞둔|앞두고|앞둬|대기하는|기다리는")
AHEAD_TOPICS = {
    "물가": r"CPI|PPI|PCE|물가",
    "소비": r"소매판매|소비|PCE|미시간",
    "고용": r"고용|실업|JOLTS|ADP",
    "금리": r"FOMC|금리|기자회견|연준|ECB|일본은행|한국은행",
    "통화정책": r"FOMC|금리|기자회견|연준|ECB|일본은행|한국은행",
    "FOMC": r"FOMC|기자회견",
    "GDP": r"GDP",
    "성장률": r"GDP",
    "PMI": r"PMI|ISM",
    "제조업": r"PMI|ISM|제조업|엠파이어",
    "수출": r"수출|무역",
    "무역": r"수출|무역",
    "CPI": r"CPI",
    "PPI": r"PPI",
    "PCE": r"PCE",
    "실업수당": r"실업수당",
}


def _near_events(snap: dict) -> list[str] | None:
    """DATA 오늘·내일 일정 문장들. 일정 키가 없거나 수집 실패면 None(판단 안 함)."""
    keys = ("today_events", "tomorrow_events", "this_week_events", "tonight_us")
    if snap.get("calendar_failed") or not any(k in snap for k in keys):
        return None
    out = [str(x) for k in ("today_events", "tomorrow_events", "tonight_us") for x in snap.get(k) or []]
    try:
        today = date.fromisoformat(str(snap.get("as_of", ""))[:10])
    except ValueError:
        today = None
    for d in snap.get("this_week_events") or []:
        if today and d.get("date") in (today.isoformat(), (today + timedelta(days=1)).isoformat()):
            out += [str(x) for x in d.get("items") or []]
    return out


def check_ahead_events(text: str, snap: dict) -> list[str]:
    events = _near_events(snap)
    if events is None:
        return []
    pool = " ".join(events)
    body = [l.strip() for l in text.splitlines() if l.strip()]
    targets = [("첫 문장", " ".join(body[1:2]))]
    targets += [("체크포인트", ln) for head, lines in _sections(text).items() if "체크포인트" in head for ln in lines]
    fails = []
    for where, line in targets:
        for sent in re.split(r"(?<=[.!?])\s+|\n", line):
            for m in AHEAD.finditer(sent):
                clause = sent[max(0, m.start() - 30):m.start()]
                for word, rx in AHEAD_TOPICS.items():
                    if word in clause and not re.search(rx, pool):
                        fails.append(f"{where}의 '{clause.strip()[-20:]}{m.group()}': '{word}' 일정이 DATA 오늘·내일 일정에 없음 "
                                     f"(이미 발표된 지표면 '앞둔' 대신 결과로, 아니면 빼기)")
    return list(dict.fromkeys(fails))


PCT_TOKEN = re.compile(r"[🔺🔽]?\s?[-+]?\d[\d,]*(?:\.\d+)?\s?%")


def check_upcoming_kept(text: str, snap: dict) -> list[str]:
    """12/18 [H3]3: 마감 '다음 주 체크포인트'에는 DATA upcoming_key(다음 주 주요 일정 D-N)를 빠짐없이."""
    # 12/21 [11]: 마감 체크포인트 전체로 넓힘 (내일·이번 주 남은 일정도 DATA tomorrow_events·upcoming_key 를 빠짐없이)
    # 12/22 [4]: 아침 '⏳ 다가오는 주요 일정'도 DATA upcoming_key(이번 주 남은 경제지표 포함)를 빠짐없이
    if snap.get("kind") == "morning":
        title, todo = "다가오는 주요 일정", list(snap.get("upcoming_key") or [])
    elif snap.get("kind") == "closing":
        title = str(snap.get("checkpoint_title") or "체크포인트")
        todo = list(snap.get("tomorrow_events") or []) + list(snap.get("upcoming_key") or [])
    else:
        return []
    out = []
    flat = re.sub(r"\s", "", text)
    for u in todo:
        u = u if isinstance(u, str) else str(u.get("text") or "")
        name = re.sub(r"^(?:(?:내일|\d{1,2}/\d{1,2})\([월화수목금토일]\)\s*)?(?:\d{1,2}:\d{2}\s*)?(?:\S+\s)?", "", u).split(" (")[0]
        if name and re.sub(r"\s", "", name) not in flat:
            out.append(f"{title}에 주요 일정 빠짐: '{u[:40]}' (DATA 그대로)")
    return out


def check_ewy_price(text: str, snap: dict) -> list[str]:
    """12/16 [F]5: 국장 출발 신호 EWY 줄에 가격 필수 [실제: 12/16 07:45 아침 초안 '한국 ETF(EWY) 🔽-3.30%'].
    가격이 없으면 '가격 확인 못 함'(시세 시각과 함께)이어야 통과."""
    if not any(r.get("symbol") == "EWY" for r in snap.get("global_markets") or []):
        return []
    out = []
    for head, lines in _sections(text).items():
        if "국장 출발" not in head:
            continue
        for ln in lines:
            if "EWY" not in ln or "가격 확인 못 함" in ln:
                continue
            rest = PCT_TOKEN.sub("", ln.replace("EWY", ""))
            if not re.search(r"\d", rest):
                out.append(f"EWY 줄에 가격 없음: '{ln[:40]}' → 가격과 등락률 (가격이 없으면 '가격 확인 못 함'과 시세 시각)")
    return out


COMMODITY_SYMBOLS = {"CL=F", "BZ=F", "GC=F", "SI=F", "HG=F", "NG=F"}
COMMODITY_WORDS = re.compile(r"WTI|유가|브렌트|원유|(?:^|\s)금\s|은\s|구리|천연가스")


def check_live_title(text: str, snap: dict) -> list[str]:
    """'💱 환율·원자재' 제목인데 원자재 줄이 없으면 실패 (12/14 [D] [실제: 12/14 07:45 아침 초안, 유가 급락 기사는 있는데 원자재 줄 없음]).
    원자재 값이 DATA 에 있으면 WTI 줄을 쓰고, 없으면 제목을 '💱 환율'로."""
    names = {r.get("name") for r in (snap or {}).get("global_markets") or [] if r.get("symbol") in COMMODITY_SYMBOLS}
    out = []
    for head, lines in _sections(text).items():
        if not head.startswith("💱") or "원자재" not in head:
            continue
        if not any(COMMODITY_WORDS.search(ln) or any(n and n in ln for n in names) for ln in lines):
            out.append("'💱 환율·원자재' 제목인데 원자재 줄 없음 → WTI 유가 줄을 쓰거나(데이터에 있으면) 제목을 '💱 환율'로")
    return out


RATE_3DEC = re.compile(r"(?:10년물|2년물|국채|금리)[^\n%]{0,20}?\d+\.\d{3,}\s?%")


def check_rate_decimals(text: str, snap: dict) -> list[str]:
    """금리 수준은 소수 둘째 자리 (12/14 [D] [실제: 12/14 아침 '미국 10년물 4.883%', 주간은 4.88%])."""
    return [f"금리 소수 자리: '{m.group(0)[-12:].strip()}' → 소수 둘째 자리(예: 4.88%)" for m in RATE_3DEC.finditer(text)]


OTHER_AMOUNT = re.compile(r"기타법인(?!\s?\(추정\))[^\n]{0,40}?(?:[+-]?\d[\d,]*\s?억|조|\d+\s?거래일|연속)")
BIG_STREAK = re.compile(r"연속\s?(?:큰|대규모|대량)\s?순(?:매수|매도)")


def check_other_estimate(text: str, snap: dict) -> list[str]:
    """기타법인 값이 추정(3주체 합의 반대)이면 값·연속 기록 줄에 '(추정)' 필수, '연속 큰 순매수'의 '큰' 금지
    (12/14 [D] [실제: 12/14 10:00·12:30·16:00 초안 '(추정)' 누락, 마감 '6거래일 연속 큰 순매수'])."""
    snap = snap or {}
    flows = list((snap.get("investor_flows") or {}).values()) + list((snap.get("investor_flows_intraday") or {}).values())
    est = any(isinstance(f, dict) and f.get("기타법인(억원)") is None for f in flows) or any(
        (v or {}).get("estimated") for v in (snap.get("other_streak") or {}).values())
    out = []
    for ln in text.splitlines():
        if est and "추정" not in ln and OTHER_AMOUNT.search(ln):
            out.append(f"기타법인 추정 값인데 '(추정)' 표시 없음: '{ln.strip()[:40]}'")
        if BIG_STREAK.search(ln):
            out.append(f"기준 없는 수식어 '{BIG_STREAK.search(ln).group(0)}' → '연속 순매수/순매도'")
    return out


_SRC_TAIL = re.compile(r"\(([^()]{2,15})\)\s*$")
_GENERIC = {"하락", "상승", "급락", "급등", "약세", "강세", "종목", "오전", "오후", "주가", "영향", "소식", "기대", "우려",
            "전망", "발표", "이후", "관련", "가운데", "속에", "따른", "보도", "기사"}


def _topic_words(line: str) -> set[str]:
    body = _SRC_TAIL.sub("", line)
    body = re.sub(r"[🔺🔽]?[+-]?\d[\d,.]*%?", " ", body)
    words = {re.sub(r"(?:이|가|은|는|을|를|에|의|과|와|로|으로|에서|에도)$", "", w) for w in re.findall(r"[가-힣A-Za-z]{2,}", body)}
    return {w for w in words if len(w) >= 2 and w not in _GENERIC}


def check_same_article(text: str) -> list[str]:
    """같은 기사가 '재료'와 강세·약세 종목 섹션에 같이 쓰이면 실패 (12/15 [E] [실제: 12/15 12:30 초안 재료 '시장금리 하락 → 은행주 급락'과
    약세 종목 하나금융·신한지주가 같은 기사]). 같은 언론사 + 주제 낱말 2개 이상 겹침으로 판단."""
    secs = _sections(text)
    mats = [ln for h, ls in secs.items() if "재료" in h for ln in ls]
    stocks = [ln for h, ls in secs.items() if re.search(r"강세|약세|특징주", h) for ln in ls]
    out = []
    for m in mats:
        ms = _SRC_TAIL.search(m.strip())
        if not ms:
            continue
        mw = _topic_words(m)
        for st in stocks:
            ss = _SRC_TAIL.search(st.strip())
            if ss and ss.group(1).strip() == ms.group(1).strip():
                common = mw & _topic_words(st)
                if len(common) >= 2:
                    out.append(f"같은 기사가 재료·종목 섹션에 중복({ms.group(1)}: {', '.join(sorted(common)[:3])}) → 한 섹션에만")
                    break
    return out


def check_materials(text: str, snap: dict) -> list[str]:
    """12:30 등 '재료' 섹션 (12/14 [D] [실제: 12/14 12:30 초안 엔키화이트햇 재료·강세 중복, 'HMM이 하락' 등락률 없음]):
    강세·약세 종목 섹션에 쓴 종목은 재료에 쓰지 않고, 재료 줄의 종목엔 그 줄에 등락률(%)이 있어야 함."""
    stocks = set(_registry(snap or {})["stock"])
    if not stocks:
        return []
    secs = _sections(text)
    listed = {n for h, ls in secs.items() if re.search(r"강세|약세", h) for ln in ls for n in stocks
              if re.search(_name_pattern(n), ln)}
    out = []
    for h, ls in secs.items():
        if "재료" not in h:
            continue
        for ln in ls:
            for n in stocks:
                if not re.search(_name_pattern(n) + r"(?!\s?그룹)", ln):      # '에코프로그룹주'는 그룹 이야기 [실제: 12/30 12:30 발송본]
                    continue
                if n in listed:
                    out.append(f"재료·종목 섹션 중복: {n} → 종목 섹션에 있으니 재료에서 빼기")
                elif "%" not in ln:
                    out.append(f"재료 줄 종목 등락률 없음: {n} → 수집 등락률을 붙이거나 종목명 빼기")
    return out


from .sources.news import NIGHT_FUTURES  # noqa: E402


def check_night_futures(text: str, snap: dict) -> list[str]:
    """코스피200 야간선물 수치 인용 금지 (CLAUDE.md 결정 2026-12-08: 쓸 수 있는 출처 없음, 국장 출발 신호는 EWY).
    [실제: 12/15 아침 체크포인트 '야간선물이 0.94% 하락했다는 보도 (톱스타뉴스)']. 비경제 매체 인용도 실패."""
    from .sources.news import excluded_source
    out = []
    for ln in text.splitlines():
        if NIGHT_FUTURES.search(ln):
            out.append(f"야간선물 수치 인용 금지(출처 없음, EWY 로 대신): '{ln.strip()[:40]}'")
        for m in re.finditer(r"\(([^()]{2,20})\)\s*$", ln.strip()):
            for src in re.split(r"\s?[,·]\s?", m.group(1)):
                if why := excluded_source(src, "", ln):
                    out.append(f"제외 매체 인용: ({m.group(1)}) - {why}")
    return out


def check_calendar_failed(text: str, snap: dict) -> list[str]:
    """일정 수집 실패와 '일정 0건'을 구분 (12/14 요청): 실패면 '일정을 불러오지 못했습니다', 0건 문구 금지."""
    failed = bool((snap or {}).get("next_week_events_failed") if (snap or {}).get("kind") == "weekly"
                  else (snap or {}).get("calendar_failed"))
    out = []
    if failed and NO_EVENTS_TEXT in text:
        out.append(f"일정 수집 실패인데 '{NO_EVENTS_TEXT}' → '{CAL_FAILED_TEXT}'")
    if failed and CAL_FAILED_TEXT not in text:
        out.append(f"일정 수집 실패 표시 없음 → '• {CAL_FAILED_TEXT}'")
    part = (snap or {}).get("next_week_failed_days") or [] if (snap or {}).get("kind") == "weekly" else []
    for span in part:                         # 12/16 [F]10: 일부 날짜만 실패
        if not any(span in ln and CAL_FAILED_TEXT in ln for ln in text.splitlines()):
            out.append(f"다음 주 일정 {span} 수집 실패 표시 없음 → '• {span} 경제지표: {CAL_FAILED_TEXT}'")
    if part and NO_EVENTS_TEXT in text:
        out.append(f"일부 날짜 일정 수집 실패인데 '{NO_EVENTS_TEXT}'")
    if not failed and not part and CAL_FAILED_TEXT in text:
        out.append(f"일정 수집은 됐는데 '{CAL_FAILED_TEXT}' 문구가 있음")
    return out


KR_POINT = re.compile(r"🇰🇷|코스피|코스닥|국내|한국|외국인|기관|개인|옵션만기|원/달러")


def check_weekly_kr_point(text: str, snap: dict) -> list[str]:
    """주간 브리핑 '다음 주 … 주목하는 포인트'에 한국 시장 한 줄 필수 (12/13 요청)."""
    if snap.get("kind") != "weekly":
        return []
    secs = _sections(text)
    heads = [h for h in secs if "주목" in h and "포인트" in h]
    if not heads:
        return []
    if not any(KR_POINT.search(b) for h in heads for b in secs[h]):
        return ["다음 주 주목 포인트에 한국 시장 줄 없음 → '🇰🇷' 한 줄(국내 일정·주간 수급·코스피·코스닥 근거)"]
    return []


def check_week_review(text: str, snap: dict) -> list[str]:
    """주간 브리핑: DATA week_review 가 있으면 '지난주 돌아보기' 섹션 필수, 수급·시장 조치 문구는 DATA 그대로."""
    wr = (snap or {}).get("week_review") or {}
    if snap.get("kind") != "weekly" or not wr:
        return []
    if "지난주 돌아보기" not in text:
        return ["'🔁 지난주 돌아보기' 섹션 없음 (DATA week_review 있음)"]
    flat = text.replace("  ", " ")
    miss = [x["text"] for x in (wr.get("halts") or []) + (wr.get("flows") or []) if x["text"] not in flat]
    return [f"지난주 돌아보기에 DATA 문구 그대로 없음: '{m[:40]}'" for m in miss]


UNLABELED_PAIR = re.compile(r"(?:예상|이전)\s?[-+]?\$?\d[\d.,]*\s?[%KMB]?\s?·\s?[-+]?\$?\d")


def check_calendar_labels(text: str) -> list[str]:
    """일정 줄에 기준 없는 값 두 개('예상 -0.2%, 이전 6.5%·0.3%')가 나오면 실패 (12/13 주간 브리핑 PPI·소매판매·ECB).
    행마다 '전년비 예상 X·이전 Y, 전월비 …' 처럼 기준을 붙이거나, 모르면 값을 빼야 함."""
    out = []
    for line in text.splitlines():
        if UNLABELED_PAIR.search(line):
            out.append(f"일정 값에 기준(전년비·전월비 등) 없이 두 값: '{line.strip()[:60]}' → 수집 일정 문구 그대로")
    return out


FORECAST_PREV = re.compile(r"예상\s*([^,()\n]+?)\s*,\s*이전\s*([^,()\n]+?)\s*\)")


def forecast_previous_warnings(text: str, snap: dict) -> list[str]:
    """일정의 예상치와 이전치가 완전히 같으면 경고 (예: '예상 1.0%·3.4%, 이전 1.0%·3.4%' - 수집 칸이 섞였을 수 있음)."""
    out = list(snap.get("calendar_warnings") or [])
    for line in text.splitlines():
        for m in FORECAST_PREV.finditer(line):
            a, b = (sorted(x.strip() for x in g.split("·")) for g in m.groups())
            if a == b:
                w = f"일정 예상치와 이전치가 같음: {line.strip()[:60]}"
                if not any(m.group(0) in o for o in out):
                    out.append(w)
    return out


OLD_FED_CHAIRS = ("파월", "Powell")


def person_warnings(text: str, snap: dict | None) -> list[str]:
    """예전 연준 의장 이름(파월)이 본문에 나오면 경고 (12/10: 의장 교체 뒤 '파월 의장 기자회견'이 나감)."""
    chair = str(((snap or {}).get("people") or {}).get("fed_chair") or "")
    hits = [n for n in OLD_FED_CHAIRS if n in text and n not in chair]
    if not hits:
        return []
    return [f"본문에 '{hits[0]}'이 있음: 현재 연준 의장은 {chair or 'config people.fed_chair 미설정'} → '연준 의장'으로 바꾸기"]


def warnings(text: str, snap: dict | None) -> list[str]:
    """발송을 막지 않는 경고 (검수 요청에 ⚠️ 로만 표시)."""
    if not snap:
        return []
    from . import repeat, sentlog
    out = repeat.check(text, snap) + repeat.self_check(text, snap) + sentlog.check(text, snap)[1]
    out += core_theme_warnings(snap)
    out += person_warnings(text, snap)
    out += check_flow_turn(text, snap)
    out += check_headline_index(text, snap)
    from . import ledger
    told = ledger.check(text, snap.get("ledger"))     # 안정화 F: 하루 문장 장부 + 섹션끼리
    if (snap.get("remark_fact") or {}).get("type") == "two_markets":     # [B]: 두 시장을 맞댄 새 사실은 수급 블록 되풀이가 아님
        told = [w for w in told if not w.startswith("한마디가 수급 블록 숫자를")]
    out += told
    out += valuation_warnings(text, snap)
    out += check_day_scope(text) + check_futures_times(text, snap, "warn") + repeat.week_end_repeat(text, snap)      # 새로 넣거나 넓힌 문장 검사 (⚠️ 만)
    out += check_us_close_base(text, snap)            # 12/24 긴급 [1]
    out += invariant_messages(text, snap, "warn")     # 안정화 3단계 (오래된 시세·발표 결과 이상 등)
    out += check_remark_week(text, snap)[1]           # 12/24 [10]
    from . import usnews
    out += usnews.check_moves(text, snap)[1]
    out += snap.get("release_warnings") or []
    out += (snap.get("slot_notes") or []) + (snap.get("tidy_notes") or [])
    out += [f"같은 사실이 세 번 이상({f}): '{s[:40]}' → 빼기" for _, s, f in tidy.third_times(text, snap)]     # [C]4 (고친 글)
    out += snap.get("price_warnings") or []
    out += snap.get("source_warnings") or []
    out += forecast_previous_warnings(text, snap)
    out += remark_ending_warnings(text, snap)
    miss = (snap.get("theme_outcome") or {}).get("missing") or []
    if miss:
        out.append(f"테마의 결말: 마감 등락률을 못 구해 빠진 종목 - {', '.join(miss)}")
    limit = ROLE_MAX_CHARS.get(snap.get("kind", ""))
    body = len(text.replace("⚠️ 정보 제공 목적이며 투자 권유가 아닙니다.", "").strip()) if limit else 0
    if limit and body > limit:
        out.append(f"분량: {body}자 (이 시간대 목표 {limit}자 이내)")
    return out


US_BANNED = (("코스피", "국내 지수"), ("코스닥", "국내 지수"), ("EWY", "EWY"), ("사이드카", "사이드카"),
             ("외국인 순매", "국내 수급"), ("기관 순매", "국내 수급"), ("개인 순매", "국내 수급"))


# ---- 12/21 검토 반영 ----
DAILY_LIST = re.compile(r"\d{1,2}/\d{1,2}\s?[+-][\d,]+(?:조(?:\s[\d,]+억)?|억)\s?·\s?\d{1,2}/\d{1,2}")
INTRADAY_DUP = re.compile(r"오늘 장중[^)\n]*잠정,?\s?확정은 마감 기준")
BREAK_WORDS = re.compile(r"간밤|전일|전날|어젯밤")


def check_flow_blocks(text: str, snap: dict) -> list[str]:
    """12/21 [16]: DATA flow_blocks(시장별 💰 수급 블록)의 제목·주체 줄(금액·연속 일수·누적)이 본문에 그대로 있어야 함.
    연속 흐름 일별 내역 나열·장중 '(오늘 장중 …잠정, 확정은 마감 기준)' 중복 문구는 실패."""
    out = []
    blocks = (snap or {}).get("flow_blocks") or {}
    for b in blocks.values():
        if b["title"] not in text:
            out.append(f"수급 블록 제목 없음: '{b['title']}' (DATA flow_blocks 그대로)")
            continue
        for ln in b["lines"]:
            if ln.lstrip("• ").strip() not in text:
                out.append(f"수급 블록 줄이 DATA 와 다름/빠짐: '{ln}' (금액·연속 일수·누적은 DATA flow_blocks 그대로)")
    for ln in text.splitlines():
        if DAILY_LIST.search(ln):
            out.append(f"수급 일별 내역 나열은 채널 본문에 쓰지 않음 (관리자 메시지에만): '{ln.strip()[:50]}'")
        if INTRADAY_DUP.search(ln):
            out.append(f"장중 잠정 중복 문구: '{INTRADAY_DUP.search(ln).group(0)}' → 블록 제목 '(장중 잠정)'으로 충분")
    return out


def check_break_words(text: str, snap: dict) -> list[str]:
    """12/21 [5]: 월요일·휴장 다음 날(DATA after_break)에는 '간밤'·'전일'·'전날'·'어젯밤' 대신 실제 날짜."""
    ab = (snap or {}).get("after_break")
    if not ab:
        return []
    found = sorted(set(BREAK_WORDS.findall(text)))
    return [f"휴장 다음 날인데 '{w}' 사용 → '{ab.get('prev_day', '실제 날짜')}'처럼 날짜로" for w in found]


WEEK_VS = re.compile(r"1주 전 대비|\d{1,2}/\d{1,2}\([월화수목금토일]\)\s?(?:종가\s?)?대비")


def check_morning_basis(text: str, snap: dict) -> list[str]:
    """12/21 [1][3][4]: 아침 선물 휴장 전 시세 표기, 지난주 코스피·코스닥의 기준('12/18(금) 종가 대비'), 비트코인 등락 기준."""
    if (snap or {}).get("kind") != "morning":
        return []
    out = []
    rows = snap.get("global_markets") or []
    btc = next((r for r in rows if r.get("symbol") == "BTC-USD" and r.get("vs")), None)     # 12/21 전 스냅샷엔 기준 없음
    if any("휴장 전 마지막 시세" in str(r.get("vs", "")) + str(r.get("quote_note", "")) for r in rows) \
            and "휴장 전 마지막 시세" not in text:
        out.append("선물이 휴장 중(재개 08:00 전)인데 '휴장 전 마지막 시세' 표기 없음 (DATA basis.kr_open 그대로)")
    for ln in text.splitlines():
        if ln.startswith("📊 지난주") and "%" in ln and not WEEK_VS.search(ln):
            out.append("지난주 코스피·코스닥 줄에 기준('12/18(금) 종가 대비' 꼴) 없음")
        if btc and "비트코인" in ln and "%" in ln and "대비" not in ln:
            out.append(f"비트코인 등락률 기준 없음: '{ln.strip()[:40]}' → DATA vs('{btc['vs']}')")
        elif btc and "비트코인" in ln and "%" in ln and btc["vs"] not in ln:
            # 12/21 regen [K7]①: 기준은 DATA vs 그대로 ('12/20 09:00 대비' - 데이터 기준 시각과 일치해야 함)
            out.append(f"비트코인 기준이 DATA 와 다름: '{ln.strip()[:50]}' → '({btc['vs']})'")
    out += check_kr_open_block(text, snap)
    return out


EWY_PRICE = re.compile(r"EWY[^\d\n]{0,15}?(\d{1,3}(?:,\d{3})*\.\d{2})(?!\d)(\s?달러)?")
HM = re.compile(r"(?<!\d)(\d{1,2}:\d{2})(?!\d)")


def check_kr_open_block(text: str, snap: dict) -> list[str]:
    """12/21 regen [K7]②③ 국장 출발 신호: EWY 가격 뒤 '달러' [실제: 수정 전 '125.38달러', 수정 후 빠짐],
    선물 시세 시각은 제목 한 번만 (제목과 선물 줄 괄호에 같은 시각 두 번 [실제: 12/21 아침 수정 후])."""
    out = []
    for head, lines in _sections(text).items():
        if "국장 출발" not in head:
            continue
        head_times = set(HM.findall(head))
        for ln in lines:
            m = EWY_PRICE.search(ln)
            if m and not m.group(2):
                out.append(f"EWY 가격에 '달러' 없음: '{m.group(1)}' → '{m.group(1)}달러'")
            if "선물" in ln and head_times & set(HM.findall(ln)):
                out.append(f"선물 시세 시각 중복: 제목에 있는 {', '.join(sorted(head_times & set(HM.findall(ln))))} 를 선물 줄에 또 씀 → 제목 한 번만")
    return out


HOLIDAY_WORD = re.compile(r"(연말|연초|성탄절|크리스마스|신정|연휴|설|추석)\s?(?:연휴\s?)?휴장")
DAY_REF = re.compile(r"(\d{1,2})/(\d{1,2})|(\d{1,2})일")
SIMPLE_DIFF = re.compile(r"차이(?:는|가)?\s?[+-]?\d[\d,]*\s?억|[+-]?\d[\d,]*\s?억\s?(?:가량\s?)?차이")
CAP_RANK = re.compile(r"시총\s?상위|시가총액\s?상위")


def check_remark_facts(text: str, snap: dict) -> list[str]:
    """12/21 [12]~[15] [실제: 12/21 발송본 한마디]:
    휴장 이름·날짜는 DATA kr_market_closures 그대로, 두 수치 단순 차이 금지, '시총 상위'는 시가총액 순위 데이터 있을 때만,
    '시가총액 1위답게' 같은 평가형 표현 금지."""
    out = []
    closures = (snap or {}).get("kr_market_closures")
    by_day = {(int(c["date"][5:7]), int(c["date"][8:10])): c["name"] for c in closures or []}
    names = set(by_day.values())
    for ln in text.splitlines():
        for m in HOLIDAY_WORD.finditer(ln):
            word = m.group(1)
            if closures is None:
                continue
            before = DAY_REF.findall(ln[max(0, m.start() - 20): m.start()])
            refs = before[-1:] or DAY_REF.findall(ln[m.end(): m.end() + 8])[:1]       # 가장 가까운 날짜 하나
            days = [(int(a), int(b)) if a else (None, int(c)) for a, b, c in refs]
            named = [by_day.get(d) or next((n for (mm, dd), n in by_day.items() if dd == d[1]), None) for d in days]
            if any(n and word not in n for n in named):
                out.append(f"휴장 이름이 실제와 다름: '{m.group(0)}' → {', '.join(c['text'] for c in closures)}")
            elif not days and not any(word in n for n in names):
                out.append(f"휴장 이름이 DATA 에 없음: '{m.group(0)}' → {', '.join(c['text'] for c in closures) or '앞으로 2주 휴장 없음'}")
    from . import remarks
    rm = remarks.extract(text) or ""
    if SIMPLE_DIFF.search(rm):
        out.append(f"한마디에 두 수치 단순 차이: '{SIMPLE_DIFF.search(rm).group(0)}' → 연속 흐름·지수 대비 특이점으로")
    has_cap = any("시가총액" in k or "시총" in k for k in ((snap or {}).get("rankings") or {}))
    if CAP_RANK.search(text) and not has_cap:
        out.append(f"'{CAP_RANK.search(text).group(0)}': 시가총액 순위 데이터 없음 → 쓰지 않음")
    return out


# ---- 12/21 regen 보고서·12/21 22:45 us_pre 검수 반영 (K1~K7, U1~U4) ----
COUNT_WORDS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5}
DAY_COUNT = re.compile(r"(?<![\d/.])([1-5])\s?(?:거래)?일(?!\s?연속)(?=[간이은만뿐,\s)]|$|입|로|으)|(하루|이틀|사흘|나흘|닷새)")
MD = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)")


def _sentences(text: str) -> list[str]:
    from .repeat import split_sentences
    return split_sentences(text)


DAY_SCOPE = re.compile(r"이번\s?주|다음\s?주|이번\s?달|이달|올해|연말까지|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?\s?[~∼-]\s?\d{1,2}/\d{1,2}")


DAYS_LEFT_SAID = re.compile(r"(?:거래|개장일|장)(?:은|는|이|가|도)\s[^.\n]{0,8}?(?:하루|이틀|사흘|나흘|닷새|\d\s?일)(?:만|밖에|뿐)?\s?(?:남|안\s?남)")


def check_day_scope(text: str) -> list[str]:
    """⚠️ (checks 의 text.day_scope): 남은 거래일 수·날짜를 말하면서 기간(이번 주 등)을 밝히지 않은 문장 → 그 뒤 거래일이 없는 것처럼 읽힘 (안정화 사례 14)
    [실제: 12/21 아침 한마디 '두 지표 결과가 국내 장에 반영될 수 있는 거래일은 24일 하루' - 12/28~30 도 거래일].
    '3일 만에'·'21일 중 13일' 같은 통계 일수는 보지 않음 (numuse.trading_days)."""
    out = []
    for sent in _sentences(text):
        if "거래일" not in sent and DAYS_LEFT_SAID.search(sent) and not DAY_SCOPE.search(sent):      # '거래는 이제 하루 남았습니다'
            out.append(f"남은 거래 일수에 기간이 없음: '{sent.strip()[:60]}' → '이번 주 남은 거래일은 …'처럼 범위를 밝히거나 빼기")
            continue
        use = numuse.trading_days(sent) if "거래일" in sent and not DAY_SCOPE.search(sent) else ""
        if use in (numuse.DAYS_LEFT, numuse.UNKNOWN):
            out.append(f"거래일 수에 기간이 없음: '{sent.strip()[:60]}' → '이번 주 남은 거래일은 …'처럼 범위를 밝히거나 빼기"
                       + ("" if use == numuse.DAYS_LEFT else " (남은 거래일을 말하는지 확실하지 않음)"))
    return out


def check_trading_days(text: str, snap: dict) -> list[str]:
    """[K1] 글에 쓴 '이번 주 거래일' 일수·날짜를 DATA 와 대조. 아침·10:00 은 오늘 포함(trading_days_this_week),
    12:30·마감은 남은 거래일(trading_days_left_this_week). '오늘 포함'·'내일부터' 같은 말이 있으면 그 목록과 대조.
    [실제: 12/21(월) 아침 수정 후 '이번 주 국내 거래일은 12/22(화), 12/23(수), 12/24(목) 3일' - 오늘(12/21) 포함 4일]"""
    say = (snap or {}).get("trading_days_say")
    if not say:
        return []
    lists = {"this": (snap.get("trading_days_this_week") or {}),
             "left": (snap.get("trading_days_left_this_week") or {})}
    default = "this" if say.get("key") == "trading_days_this_week" else "left"
    out = []
    for sent in _sentences(text):
        if "거래일" not in sent or not re.search(r"이번\s?주", sent) or "연속" in sent:
            continue
        which = ("this" if re.search(r"오늘\s?(?:을\s?)?포함|오늘까지", sent)
                 else "left" if re.search(r"내일부터|오늘\s?이후|오늘을\s?빼|오늘\s?제외", sent) else default)
        want = lists[which]
        days = want.get("days") or []
        want_md = {tuple(int(x) for x in d.split("(")[0].split("/")) for d in days}
        counts = [int(a) if a else COUNT_WORDS[b] for a, b in DAY_COUNT.findall(numuse.drop_stats(sent))]
        mds = {(int(a), int(b)) for a, b in MD.findall(sent)}
        bad = any(c != len(days) for c in counts) or bool(mds - want_md) or (len(mds) >= 2 and mds != want_md)
        if bad:
            out.append(f"이번 주 거래일이 DATA 와 다름: '{sent[:60]}' → '{want.get('text', '')}'")
    return out


RUN_WORDS = re.compile(r"(?:휴장|연휴|쉬는\s?날|휴일)[^.\n]{0,15}?(?:연달아|연이어|줄줄이|잇따라|연속)|"
                       r"(?:연달아|연이어|줄줄이|잇따라)[^.\n]{0,15}?(?:휴장|연휴|쉬는\s?날|휴일|쉬어)")
HOLIDAY_NEAR = re.compile(r"휴장|연휴|휴일|쉬는\s?날|쉬어")


def check_holiday_claims(text: str, snap: dict) -> list[str]:
    """[K1] ① 휴장일 사이에 개장일이 있는데 '연달아'·'연이어' [실제: 12/21 아침 한마디 '연말까지 휴장일이 연달아' - 12/28~30 개장]
    ② 한마디에 본문·DATA kr_market_closures 에 없는 휴장일 (규칙 20) [실제: 같은 한마디 12/31]."""
    closures = (snap or {}).get("kr_market_closures")
    if closures is None:
        return []
    from datetime import date as _date

    from .basis import is_trading_day
    out = []
    days = sorted(_date.fromisoformat(c["date"]) for c in closures)
    gaps = []
    for a, b in zip(days, days[1:]):
        open_days = [a + timedelta(days=k) for k in range(1, (b - a).days) if is_trading_day(a + timedelta(days=k))]
        if open_days:
            gaps.append(f"{a.month}/{a.day}~{b.month}/{b.day} 사이 개장일 "
                        + ", ".join(f"{d.month}/{d.day}" for d in open_days))
    for ln in text.splitlines():
        m = RUN_WORDS.search(ln)
        if m and gaps:
            out.append(f"휴장일이 '연달아'가 아님: '{m.group(0)}' → {'; '.join(gaps)}")
    from . import remarks
    rm = remarks.extract(text) or ""
    if not rm:
        return out
    body = text.replace(rm, "")
    have = {(d.month, d.day) for d in days}
    for m in HOLIDAY_NEAR.finditer(rm):
        seg = rm[max(0, m.start() - 15): m.end() + 10]
        for a, b, c in DAY_REF.findall(seg):
            mo, dd = (int(a), int(b)) if a else (None, int(c))
            in_data = any(dd == d and (mo is None or mo == mm) for mm, d in have)
            in_body = (f"{mo}/{dd}" in body) if mo else (f"/{dd}(" in body or f"{dd}일" in body)
            if not in_data and not in_body:
                out.append(f"한마디의 휴장일 {(str(mo) + '/') if mo else ''}{dd}{'' if mo else '일'}: 본문·DATA kr_market_closures 에 없음 (규칙 20)")
    return sorted(set(out))


FLOW_ACTOR = re.compile(r"외국인|기관|개인|기타법인|연기금")
FLOW_AMOUNT = re.compile(r"[+-]?\d[\d,]*\s?(?:조(?:\s?\d[\d,]*억)?|억)|순매수|순매도|매수세|매도세|사들|팔아|내다\s?팔")
CAUSAL = re.compile(r"이끌|이끈|받쳐|받치|받쳤|받친|끌어올|끌어내|견인|주도|힘입|덕분|덕에|때문|여파|탓|떠받")


def check_flow_causal(text: str, snap: dict) -> list[str]:
    """[K3] 수급 주체·금액과 지수 방향의 인과 단정 (규칙 9(아)·26, 본문 전체)
    [실제: 12/21 12:30 수정 후 첫 인사 '오전 상승은 기관 순매수 +9,934억이 이끌고 있습니다' 통과]."""
    if (snap or {}).get("kind") in ("us_close", "us_pre", "us_weekly"):
        return []
    out = []
    for sent in _sentences(text):
        if FLOW_ACTOR.search(sent) and FLOW_AMOUNT.search(sent) and CAUSAL.search(sent):
            out.append(f"수급↔지수 인과 단정: '{sent.strip()[:60]}' ('{CAUSAL.search(sent).group(0)}') → 사실을 나란히")
    return out


def check_bigcap_dups(text: str, snap: dict) -> list[str]:
    """[K5] 마감 '🏢 대형주 흐름'에 같은 글 다른 섹션에 이미 나온 종목 [실제: 12/21 마감 수정 후 🌅 아침 신호 대비의
    삼성전자·SK하이닉스를 같은 숫자로 반복]."""
    if (snap or {}).get("kind") != "closing":
        return []
    secs = _sections(text)
    big = [h for h in secs if "대형주" in h]
    if not big:
        return []
    other = "\n".join("\n".join([h] + b) for h, b in secs.items() if h not in big)
    names = set(_registry(snap)["stock"]) | set(((snap.get("bigcap") or {}).get("exclude")) or [])
    names |= {"삼성전자", "SK하이닉스"}
    big_body = "\n".join(sum((secs[h] for h in big), []))
    dup = sorted(n for n in names if n and re.search(_name_pattern(n), big_body) and re.search(_name_pattern(n), other))
    dup = [n for n in dup if not any(n != m and n in m and m in dup for m in dup)]   # 'SK' ⊂ 'SK하이닉스'
    return [f"대형주 흐름이 같은 글 다른 섹션 종목 반복: {', '.join(dup)} → DATA bigcap.candidates 에서 다른 종목"] if dup else []


RANGE_CLAIM = re.compile(r"(?<![\d.])(\d+)\s?(?:%\s?)?~\s?(\d+)\s?%\s?대|(?<![\d.~])(\d+)\s?%\s?대(?!비)|"
                         r"(?<![\d.~])(\d+(?:\.\d+)?)\s?%\s?(?:넘게|이상|를\s?넘|을\s?넘|넘는)")
MACRO_WORDS = re.compile(r"금리|물가|성장률|CPI|PCE|GDP|실업률|bp|예상|이전|컨센서스|전년비|전월비")
GROUP_WORDS = re.compile(r"빅테크|관심주|대형주|기술주|반도체주|종목들|종목 대부분|대부분")
UP_W = re.compile(r"강세|상승|오름|올랐|오르|급등|뛰")
DOWN_W = re.compile(r"약세|하락|내림|내렸|내리|급락|밀렸|빠졌|떨어")


def _group_values(snap: dict) -> list[float]:
    for k in ("us_premarket", "us_watch", "us_week_watch", "watch_stocks"):
        rows = snap.get(k) or []
        vals = [r["change_pct"] for r in rows if r.get("change_pct") is not None]
        if snap.get("kind") == "us_pre" and k != "us_premarket":
            continue
        if vals:
            return vals
    return []


def check_range_claims(text: str, snap: dict) -> list[str]:
    """[U3] 'N~M%대'·'N%대'·'N% 넘게'를 DATA 의 해당 종목(이름이 없으면 같은 글의 종목 묶음) 값과 대조.
    N~M%대: 가장 작은 값이 N%대, 가장 큰 값이 M%대여야 함 [실제: 12/21 22:45 us_pre '빅테크 대부분이 2~6%대 강세',
    실제 범위 +2.77~+5.92% → 2~5%대]. 국내·미국 공통."""
    reg = _registry(snap)
    stocks = reg["stock"]
    names = sorted(set(stocks) | set(reg["daily"]), key=len, reverse=True)
    out = []
    for sent in _sentences(text):
        claims = list(RANGE_CLAIM.finditer(sent))
        if not claims or EXPERT_LINE.match(sent) or MACRO_WORDS.search(sent):
            continue                     # 전문가 원문 요약·금리·물가 수준은 등락률이 아님
        sign = 1 if UP_W.search(sent) and not DOWN_W.search(sent) else -1 if DOWN_W.search(sent) and not UP_W.search(sent) else 0
        named, used = [], []
        for n in names:
            if re.search(_name_pattern(n), sent) and not any(n in u for u in used):
                used.append(n)
                row = stocks.get(n) or reg["daily"].get(n)
                if row and row.get("change_pct") is not None:
                    named.append(row["change_pct"])
        if not named and not GROUP_WORDS.search(sent):
            continue                     # 대조할 DATA 항목을 특정할 수 없음 (재료 섹션은 check_driver_lines 가 따로 막음)
        vals = named or _group_values(snap)
        if sign:
            vals = [v for v in vals if v * sign > 0]
        vals = [abs(v) for v in vals]
        group = not named
        for m in claims:
            if m.group(1):
                lo, hi = int(m.group(1)), int(m.group(2))
                ok = bool(vals) and int(min(vals)) == lo and int(max(vals)) == hi if not group else \
                    bool(vals) and any(int(v) == lo for v in vals) and int(max(vals)) == hi
                want = f"{min(vals):.2f}~{max(vals):.2f}%" if vals else "해당 값 없음"
            elif m.group(3):
                n = int(m.group(3))
                ok = bool(vals) and (all(int(v) == n for v in vals) if not group else any(int(v) == n for v in vals))
                want = ", ".join(f"{v:.2f}%" for v in vals[:6]) if vals else "해당 값 없음"
            else:
                n = float(m.group(4))
                ok = bool(vals) and (all(v >= n for v in vals) if not group else any(v >= n for v in vals))
                want = ", ".join(f"{v:.2f}%" for v in vals[:6]) if vals else "해당 값 없음"
            if not ok:
                out.append(f"범위 표현이 DATA 와 다름: '{m.group(0)}' ({sent.strip()[:40]}) → DATA {want}")
    return out


US_FAIL_WORDS = re.compile(r"응답 없음|수집 실패|확인 못 함|불러오지 못")


def check_us_failures(text: str, snap: dict) -> list[str]:
    """[U1][U2][U4] 미국 종류: ① 수집 실패 문구가 본문에 (DATA releases 줄에 그대로 있는 것과 '일정을 불러오지 못했습니다'는 제외)
    ② us_pre 일정 섹션에 개장 줄 한 줄만 (일정이 없는 것처럼 보임) ③ 프리마켓 제목 기준이 DATA basis.premarket 과 다름."""
    out = []
    allowed = " ".join(l for r in snap.get("releases") or [] for l in r.get("lines") or [])
    for ln in text.splitlines():
        m = US_FAIL_WORDS.search(ln)
        if m and CAL_FAILED_TEXT not in ln and ln.strip().lstrip("• ") not in allowed:
            out.append(f"수집 실패 문구가 본문에: '{ln.strip()[:60]}' → 검수 DM 에만")
    if snap.get("kind") == "us_pre":
        op = (snap.get("us_open") or {}).get("text") or ""
        for head, lines in _sections(text).items():
            if head.startswith("📅") and lines and all((op and op in ln) or re.match(r"^•\s?\d{1,2}:\d{2}\s(?:미국\s?정규장\s)?개장", ln)
                                                       for ln in lines):
                out.append("일정 섹션에 개장 줄만: 일정이 없는 것처럼 보임 → 일정이 없으면 섹션 생략, 수집 실패면 '📅 일정 / • 일정을 불러오지 못했습니다'")
        if snap.get("calendar_failed") and CAL_FAILED_TEXT in text:
            sec = next((h for h, b in _sections(text).items() if any(CAL_FAILED_TEXT in x for x in b)), "")
            if not sec.startswith("📅"):
                out.append("일정 수집 실패 문구는 '📅 일정' 제목 아래에")
        pb = (snap.get("basis") or {}).get("premarket")
        for head in _sections(text):
            if head.startswith("🌅") and "프리마켓" in head and pb and pb not in head:
                out.append(f"프리마켓 기준 표기: '{head[:50]}' → '🌅 프리마켓 ({pb})'")
    return out


BASIS_YESTERDAY = re.compile(r"전일\s?서울\s?종가|전일\s?미국\s?정규장|전일\s?종가\s?대비")   # 12/23 [11]: 장중 헤드라인 '전일 종가 대비'



def check_basis_dates(text: str) -> list[str]:
    """12/22 [2]: 원/달러·미국 선물 기준은 요일과 상관없이 실제 날짜 ('12/21(월) 서울 종가 대비')."""
    return [f"기준에 '전일' 사용: '{m.group(0)}' → DATA vs 의 날짜 그대로" for m in BASIS_YESTERDAY.finditer(text)]


def check_price_decimals(text: str, snap: dict) -> list[str]:
    """12/22 [5]: 시세 가격(지수·선물·원자재·환율·비트코인)은 소수 둘째 자리 [실제: 사용자 전달 12/22 '금 3,634.6',
    '나스닥100 선물 28,003' vs 'S&P500 선물 7,406.75']. 금리(bp 항목)는 제외."""
    rows = [r for k in ("global_markets", "us_futures", "kr_indexes", "fx", "kr_previous_close")
            for r in (snap or {}).get(k) or [] if isinstance(r, dict)]
    names = sorted({_short(r["name"]) for r in rows if r.get("name") and r.get("price") is not None
                    and not yahoo.is_rate(r)}, key=len, reverse=True)
    out = []
    for ln in text.splitlines():
        for n in names:
            for m in re.finditer(_name_pattern(n) + r"(?:\([^)]*\))?\s+(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\d%.,])(?=\s*(?:🔺|🔽|원|달러|0\.00%|$))", ln):
                if len(m.group(2) or "") != 3:
                    out.append(f"가격 소수 자리: '{n} {m.group(1)}{m.group(2) or ''}' → 소수 둘째 자리")
    return sorted(set(out))


LARGE_CAP = {"^GSPC": "S&P500", "^DJI": "다우", "^NDX": "나스닥100"}
SMALL_CAP = {"^RUT": "러셀2000"}
SECTOR_IDX = re.compile(r"필라델피아\s?반도체|반도체\s?지수|SOX|업종\s?지수|XL[A-Z]\b")
CAP_DIVERGE = re.compile(r"대형주[^.\n]{0,40}?(?:중소형주|소형주|중소형)|(?:중소형주|소형주|중소형)[^.\n]{0,40}?대형주")
DIVERGE_WORD = re.compile(r"달랐|다르|달리|엇갈|갈렸|갈려|반대|차이|대비(?:됐|되)")


def check_index_character(text: str, snap: dict) -> list[str]:
    """12/29 [J]2 (종류 J): '대형주와 중소형주 흐름이 달랐다' 같은 지수 성격 비교는 그 성격의 지수끼리만.
    대형주 = S&P500·다우·나스닥100, 중소형주 = 러셀2000. 업종 지수(필라델피아 반도체 등)를 대형주·중소형주 근거로 쓰면 실패
    [실제: 12/29 07:18 미국장 마감 한마디 '대형주와 중소형주 사이 흐름이 달랐고' - 근거는 필라델피아 반도체 vs 러셀2000, S&P500 도 하락]."""
    rows = {r.get("symbol"): r for k in ("us_indexes", "global_markets") for r in (snap or {}).get(k) or [] if isinstance(r, dict)}
    pct = {s: rows[s].get("change_pct") for s in rows if rows[s].get("change_pct") is not None}
    out = []
    for sent in re.split(r"(?<=[.!?다])\s+|\n", text):
        if not CAP_DIVERGE.search(sent):
            continue
        if SECTOR_IDX.search(sent):
            out.append(f"업종 지수를 대형주·중소형주 비교 근거로 씀: '{sent.strip()[:50]}' → S&P500·다우 대 러셀2000 으로만")
            continue
        if not DIVERGE_WORD.search(sent):
            continue
        large = {LARGE_CAP[s]: pct[s] for s in LARGE_CAP if s in pct}
        small = pct.get("^RUT")
        if small is None or not large:
            out.append(f"대형주·중소형주 비교인데 S&P500·러셀2000 값이 없음: '{sent.strip()[:50]}'")
            continue
        same = [f"{n} {v:+.2f}%" for n, v in large.items() if (v > 0) == (small > 0) and v != 0 and small != 0]
        if len(same) == len(large):
            out.append(f"대형주·중소형주 방향이 같음({', '.join(same)} · 러셀2000 {small:+.2f}%): '{sent.strip()[:40]}' → '흐름이 달랐다' 쓰지 않음")
    return out


def check_us(text: str, snap: dict) -> list[str]:
    """미국 채널 전용 (2026-12-19): '간밤'은 직전 세션이 바로 전날 밤일 때만, 국내 전용 항목(코스피·수급·EWY·사이드카) 금지."""
    out = []
    label = (snap.get("us_session") or {}).get("label", "")
    if snap.get("kind") == "us_close" and label != "간밤":
        for w in ("간밤", "어젯밤", "전날 밤"):
            if w in text:
                out.append(f"'{w}' 사용: 직전 미국 세션이 바로 전날 밤이 아님 → '{label}'")
    for w, what in US_BANNED:
        if w in text:
            out.append(f"미국 채널에 국내 전용 항목({what}): '{w}'")
    return out


# 12/23 [8]: 기사의 'S&P'가 신용평가사면 'S&P글로벌(신용평가사)' (S&P500 지수와 구분)
SP_AGENCY = re.compile(r"S&P(?!\s?500|\s?글로벌|\s?\d)(?=[^.\n]{0,30}?(?:신용\s?등급|신용\s?평가|등급\s?(?:전망|강등|상향|하향)|국가\s?신용|강등|"
                       r"\bAA|\bBBB|\bA[+-]))|(?:신용\s?등급|신용\s?평가|국가\s?신용)[^.\n]{0,30}?S&P(?!\s?500|\s?글로벌|\s?\d)")


# 12/23 [10]: 체크포인트 이벤트는 일정 DATA 로 날짜가 확인될 때만 [실제: 사용자 전달 12/23 아침 '배당락 이후 자금 흐름' - 배당락은 이번 주 아님]
CP_EVENTS = {"배당락": ("배당락",), "옵션만기": ("옵션만기", "옵션 만기", "동시만기", "만기일"),
             "동시만기": ("동시만기", "옵션만기", "만기일"), "쿼드러플 위칭": ("쿼드러플", "위칭", "동시만기"),
             "FOMC": ("FOMC",), "금통위": ("금통위", "금융통화위원회", "한국은행 기준금리"),
             "CPI": ("CPI", "소비자물가"), "PCE": ("PCE",), "고용보고서": ("비농업", "고용"),
             "MSCI": ("MSCI",), "리밸런싱": ("리밸런싱", "정기변경"), "잭슨홀": ("잭슨홀",)}
SCHEDULE_KEYS = ("today_events", "tomorrow_events", "upcoming_key", "this_week_events", "kr_market_closures",
                 "tonight_events", "next_night_events", "tonight_us", "next_week_events", "releases")


def check_checkpoint_events(text: str, snap: dict) -> list[str]:
    from . import repeat
    import json as _json
    cps = repeat.checkpoint_lines(text)
    if not cps:
        return []
    data = _json.dumps({k: (snap or {}).get(k) for k in SCHEDULE_KEYS}, ensure_ascii=False, default=str)
    out = []
    for cp in cps:
        for word, alts in CP_EVENTS.items():
            if word in cp and not any(a in data for a in alts):
                out.append(f"체크포인트 일정 근거 없음: '{word}' ('{cp[:30]}') → 일정 DATA 로 날짜가 확인될 때만")
    return out


def check_released_in_today(text: str, snap: dict) -> list[str]:
    """12/23 [6]: 아침 '📅 오늘 일정'에 브리핑 시각 전(00:00~지금)에 이미 발표된 지표가 남으면 실패."""
    if (snap or {}).get("kind") != "morning":
        return []
    now_hm = str(snap.get("as_of", ""))[11:16]
    if not now_hm:
        return []
    return [f"오늘 일정에 이미 발표된 지표: '{ln.lstrip('•-· ')[:40]}' → 📢 발표 결과로"
            for head, ls in _sections(text).items() if "오늘 일정" in head for ln in ls
            if (m := re.match(r"^[•·-]\s*(\d{2}:\d{2}) ", ln)) and m.group(1) <= now_hm
            and not re.search(r"실적|휴장|폐장", ln)]


# 12/24 [10]: 한마디가 수급 블록을 되풀이 [실제: 사용자 전달 12/24 10:00·12:30·마감 '두 주체 방향이 갈렸다']
FLOW_RESTATE = re.compile(r"(?:두|세)\s?주체[^.\n]{0,12}(?:방향|엇갈|갈렸|갈리)|주체(?:별)?\s?방향이\s?(?:갈|엇갈)|"
                          r"(?:외국인|기관|개인)(?:과|와|·)\s?(?:외국인|기관|개인)[^.\n]{0,10}(?:엇갈|방향이\s?갈|반대\s?방향)")


def check_remark_week(text: str, snap: dict) -> tuple[list[str], list[str]]:
    """(실패, 경고). 실패: 한마디가 수급 블록의 주체 방향을 되풀이. 경고: 주간 마지막 거래일인데 week_wrap 숫자가 한마디에 없음."""
    from . import remarks
    m = re.search(re.escape(remarks.MARK) + r"\s*(.+)", text)
    if not m:
        return [], []
    rm = m.group(1)
    fails = [f"한마디가 수급 블록 되풀이: '{rm[:40]}' → 다른 관점으로"] if FLOW_RESTATE.search(rm) else []
    ww = (snap or {}).get("week_wrap") or {}
    nums = [f"{i['pct']:+.2f}%" for i in ww.get("indexes") or []] + [
        f"{abs(v):,}억" for f in ww.get("flows") or [] for k, v in f.items() if k in ("외국인", "기관", "개인")]
    warns = []
    if ww.get("lines") and ((snap or {}).get("remark_fact") or {}).get("remark") != rm.strip() and not any(n.lstrip("+") in rm for n in nums):   # 후보를 골랐으면 [B] 규칙이 우선
        warns.append("그 주 마지막 거래일: 한마디에 주간 정리(DATA week_wrap 이번 주 등락·주체별 합계) 숫자가 없음")
    return fails, warns


def check_week_wrap_numbers(text: str, snap: dict) -> list[str]:
    """12/24 [10]: 주간 정리 한마디의 '○○ 이번 주 ±x.xx%'·종가는 DATA week_wrap 값과 같아야 함."""
    ww = (snap or {}).get("week_wrap") or {}
    line = next((ln for ln in text.splitlines() if "경분이 한마디" in ln and "이번 주" in ln), "")
    if not ww or not line:
        return []
    out = []
    for i in ww.get("indexes") or []:
        for m in re.finditer(re.escape(i["name"]) + r"[^%\n]{0,12}?이번\s?주[^%\n]{0,6}?([+-]?\d+\.\d{2})%", line):
            if abs(float(m.group(1)) - i["pct"]) > 0.005:
                out.append(f"주간 정리 숫자 불일치: {i['name']} 이번 주 {m.group(1)}% ≠ 데이터 {i['pct']:+.2f}%")
    return out




def check_schedule_lines(text: str, snap: dict | None = None) -> list[str]:
    """12/28 [I]5 (종류 E): 일정 섹션(📅·⏳·'이번 주 남은 일정')의 줄은 날짜·시각·D-N 이 있는 일정이어야 함
    [실제: 12/28 16:00 마감 '👀 이번 주 남은 일정'에 반도체 규제 해석·장중 흐름·환율/선물 요약 3줄]."""
    out = []
    for head, lines in _sections(text).items():
        if not tidy._is_sched(head):
            continue
        for ln in lines:
            if not tidy.is_schedule_row(ln):
                out.append(f"일정 섹션에 일정이 아닌 줄: '{ln[:40]}' ({head[:20]}) → 일정만, 없으면 섹션째 빼기")
    return out


CP_GENERIC = {"코스피", "코스닥", "외국인", "기관", "개인", "반도체", "환율", "원/달러", "미국", "국내", "증시", "선물"}


def check_checkpoint_info(text: str, snap: dict | None = None) -> list[str]:
    """12/28 [I]3 (종류 J): 체크포인트 줄마다 숫자·일정·종목 중 하나는 있어야 함 (정보 없는 문장 금지)
    [실제: 12/28 07:45 아침 체크포인트 '…이번 주 거래일 범위 밖의 일정도 함께 보입니다']."""
    out = []
    for head, lines in _sections(text).items():
        if "체크포인트" not in head and "주목하는 포인트" not in head:
            continue
        if (snap or {}).get("kind") == "closing" and "내일" in head:      # 12/29 [J]7: 마감은 내일 일정·내일 확인할 데이터만
            out += [f"내일 체크포인트에 내일 일정·데이터 없는 줄: '{ln[:40]}' → 내일 일정·지표를 넣거나 줄 빼기(없으면 섹션 생략)"
                    for ln in lines if not writer.tomorrow_point(ln, snap)]
            continue
        out += [f"체크포인트에 정보 없는 줄: '{ln[:40]}' → 앞으로의 일정이나 확인할 데이터를 넣거나 줄 빼기"      # 2027-01-01 [C]2: 숫자만으로는 부족
                for ln in lines if not tidy.forward_point(ln, snap or {})]
    return out


def _snap_names(obj, depth: int = 0) -> set[str]:
    """스냅샷 안의 종목·지표 이름 (name 키)."""
    if depth > 4:
        return set()
    if isinstance(obj, dict):
        got = {str(obj["name"]).strip()} if isinstance(obj.get("name"), str) else set()
        for v in obj.values():
            if isinstance(v, (dict, list)):
                got |= _snap_names(v, depth + 1)
        return got
    if isinstance(obj, list):
        return set().union(*(_snap_names(v, depth + 1) for v in obj[:200])) if obj else set()
    return set()


def check_feature_quality(text: str) -> list[str]:
    """12/24 [7]: 특징주·강세·약세 종목 줄 품질."""
    return [f"특징주 '{ln.lstrip('•-· ')[:30]}': {p}" for head, ls in _sections(text).items()
            if writer.FEATURE_HEAD.search(head) for ln in ls for p in writer.feature_quality(ln)]


def check_flow_changes(text: str, snap: dict) -> list[str]:
    """12/24 [5]: '🔄 아침 이후 달라진 점'의 수급 변화는 '•' 줄로, DATA since_morning.flow_changes 줄이 모두 있어야 함."""
    ch = ((snap or {}).get("since_morning") or {}).get("flow_changes") or []
    m = re.search(r"🔄[^\n]*\n((?:[^\n]+\n?)*)", text)
    if not ch or not m:
        return []
    body = m.group(1)
    out = [f"아침 이후 달라진 점: 들여쓴 '  · ' 줄 → '•' 줄로: '{ln.strip()[:40]}'"
           for ln in body.split("\n") if re.match(r"^\s+[·-]\s", ln)]
    norm = lambda x: re.sub(r"[\s🔺🔽➖]", "", x)                            # noqa: E731
    out += [f"아침 이후 달라진 점에 수급 변화 빠짐: '{c['text']}'" for c in ch if norm(c["text"]) not in norm(body)]
    return out


def check_bond_drivers(text: str, snap: dict) -> list[str]:
    """12/23 [17]: 장중 '📰 재료'에 주식과 무관한 채권·금리 기사 → 실패 (남는 재료가 없으면 섹션째 생략)."""
    if (snap or {}).get("kind") not in ("early", "midday"):
        return []
    from .newsclean import is_bond_only, is_stock_only
    out = [f"재료에 채권·금리 기사: '{ln.lstrip('•-· ')[:40]}' → 빼기 (남는 재료가 없으면 섹션 생략)"
           for head, ls in _sections(text).items() if "재료" in head for ln in ls if is_bond_only(ln)]
    out += [f"재료에 개별 종목 기사(신규 상장 등): '{ln.lstrip('•-· ')[:40]}' → 강세·약세 종목(특징주)으로"
            for head, ls in _sections(text).items() if "재료" in head for ln in ls if is_stock_only(ln)]
    return out


def check_sp_agency(text: str) -> list[str]:
    return [f"신용평가사 S&P 표기: '{m.group(0)[:30]}' → 'S&P글로벌(신용평가사)' (S&P500 지수와 구분)"
            for m in SP_AGENCY.finditer(text)][:2]






def check_us_close_base(text: str, snap: dict, prev_of=None) -> list[str]:
    """12/24 긴급: 미국 종가 항목 등락률을 '그날 종가 / 직전 거래일 종가'로 다시 계산해 표시 값과 다르면(basis.same_change) 경고.
    직전 거래일 종가는 앞서 저장한 스냅샷(그 거래일 종가가 찍힌 값)에서 따로 찾음
    [실제: 12/24 아침 S&P500 7,378.44 +0.40% 표시 = 12/21 7,349.16 대비, 맞는 값 +0.82%(12/22 7,318.07 대비) - 사용자 전달]."""
    from datetime import date as _d
    from . import basis, collect
    prev_of = prev_of or collect._prev_close_from_snapshots
    out = []
    for r in (snap or {}).get("global_markets") or []:
        if r.get("basis") != "미국 종가" or not r.get("price") or r.get("symbol") in yahoo.RATE_SYMBOLS:
            continue
        name = _short(r.get("name") or r.get("symbol"))
        if r.get("prev_unverified"):
            out.append(f"미국 종가 기준 확인 못 함: {name} ({r['prev_unverified']}) → 등락률 직접 확인")
            continue
        day = r.get("pinned_to") or (collect._et_date(r).isoformat() if collect._et_date(r) else None)
        if not day:
            continue
        want = collect.previous_us_trading_day(_d.fromisoformat(day))
        try:
            prev = prev_of(r["symbol"], want)
        except Exception:  # noqa: BLE001
            prev = None
        if not prev:
            continue
        right = (r["price"] / prev - 1) * 100
        m = re.search(_name_pattern(name) + r"[^\n%]*?([+-]\d+\.\d+)%", text)
        shown = float(m.group(1)) if m else r.get("change_pct")
        if shown is not None and not basis.same_change(shown, right, prev):
            out.append(f"미국 종가 등락률 기준일 의심: {name} 표시 {shown:+.2f}% / {r['price']:,.2f} ÷ {want:%m/%d} 종가 {prev:,.2f} = "
                       f"{right:+.2f}% (분배락일이면 차이 날 수 있음) → 직접 확인")
    return out


def check_us_pre_paths(text: str, snap: dict) -> list[str]:
    """12/23 [3][4]: '🔄 국내 마감 때 대비'·'🇰🇷 오늘 국내 장과 연결' 줄의 등락률은 DATA futures_since_closing·kr_link 값만."""
    if snap.get("kind") != "us_pre":
        return []
    allowed = {}
    for x in snap.get("futures_since_closing") or []:
        allowed.setdefault("마감 때 대비", set()).update({round(x["then_pct"], 2), round(x["now_pct"], 2)})
    link = snap.get("kr_link") or {}
    vals = {round(k["change_pct"], 2) for k in link.get("kr") or []}
    vals |= {round(r["change_pct"], 2) for r in snap.get("us_premarket") or [] if r.get("change_pct") is not None}
    allowed["국내 장과 연결"] = vals
    out = []
    for head, ls in _sections(text).items():
        for key, ok in allowed.items():
            if key not in head:
                continue
            for ln in ls:
                for m in re.finditer(r"([+-]?\d+\.\d+)\s?%", ln):
                    if round(float(m.group(1)), 2) not in ok and round(-abs(float(m.group(1))), 2) not in ok \
                            and round(abs(float(m.group(1))), 2) not in ok:
                        out.append(f"{key} 숫자가 DATA 와 다름: '{m.group(0)}'")
    return out


def _ts_hm(ts) -> str | None:
    if not ts:
        return None
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(float(ts), ZoneInfo("Asia/Seoul")).strftime("%H:%M")


US_FUT = re.compile(r"(?:나스닥100|S&P500|다우|지수|미국(?:\s?지수)?)\s?선물|·\s?선물\s")
FUT_STAMP = re.compile(r"선물\s(?:휴장 전 마지막 시세\s)?(\d{1,2})/(\d{1,2})(?:\([월화수목금토일]\))?\s(\d{1,2}:\d{2})")


def check_futures_times(text: str, snap: dict, level: str = "fail") -> list[str]:
    """미국 지수 선물 줄·제목에 적힌 시각은 시세 시각(DATA futures_since_closing, 선물 price_ts, vs·quote_note 속 시각)만. 일정(📅) 섹션은 제외.
    [실제: 12/23 22:45 초안 시세 22:35 인데 '22:45', 12/21 아침 '선물 12/21 07:45' - 실제 12/19(토) 06:59].
    level='fail' (text.futures_time): 프리뷰에서 시각이 시세 시각으로 쓰인 것이 확실할 때(numuse.clock). 'warn' (….wide): 다른 종류·날짜만 틀림·쓰임이 확실하지 않음.
    코드가 만든 제목의 시각은 data.quote_time 이 저장된 값끼리 따로 봄."""
    allowed, stamps, pre = set(), set(), (snap or {}).get("kind") == "us_pre"
    for x in (snap or {}).get("futures_since_closing") or []:
        allowed |= {x.get("then_hm"), x.get("now_hm")}
    for r in [*(snap.get("us_futures") or []), *(r for r in snap.get("global_markets") or [] if r.get("symbol") in ("NQ=F", "ES=F", "YM=F"))]:
        ts = r.get("price_ts") or r.get("market_time")
        allowed.add(_ts_hm(ts))
        if ts:
            t = datetime.fromtimestamp(float(ts), ZoneInfo("Asia/Seoul"))
            stamps.add((t.month, t.day, f"{t:%H:%M}"))
        allowed |= set(re.findall(r"\d{1,2}:\d{2}", f"{r.get('vs') or ''} {r.get('quote_note') or ''}"))
    allowed.discard(None)
    if not allowed:
        return []
    out, head = [], ""
    for ln in text.splitlines():
        st = ln.strip()
        if st and not st.startswith(("•", "-", "·")):
            head = st
        if head.startswith("📅") or not ("선물" in st if pre else US_FUT.search(st)):
            continue
        for s in FUT_STAMP.finditer(st) if level == "warn" else ():
            mo, dd, hm = s.groups()
            if numuse.clock(st, numuse.HM.search(st, s.start(3)))[0] != numuse.QUOTE_TIME:       # '선물 12/24 22:30 발표' 같은 일정
                continue
            if stamps and hm.zfill(5) in allowed and (int(mo), int(dd), hm.zfill(5)) not in stamps:       # 시각은 맞고 날짜만 다름
                out.append(f"선물 시각 '{mo}/{dd} {hm}'이 시세 시각({_stamps(stamps)})과 다름: '{st[:50]}'")
        for m in numuse.HM.finditer(st):
            use, hm = numuse.clock(st, m)
            if use == numuse.EVENT_TIME or hm in allowed or (level == "fail") != (pre and use == numuse.QUOTE_TIME):
                continue
            out.append(f"선물 시각 '{hm}'이 시세 시각({_stamps(stamps) or ', '.join(sorted(allowed))})과 다름: '{st[:50]}'"
                       + ("" if use == numuse.QUOTE_TIME else " (시세 시각인지 확실하지 않음)"))
    return out


def _stamps(stamps) -> str:
    return ", ".join(f"{a}/{b} {c}" for a, b, c in sorted(stamps))


check_us_pre_times = check_futures_times           # 예전 이름 (us_pre 전용이던 때)


def check_us_pre_movers(text: str, snap: dict) -> list[str]:
    """12/23 [1]: 📰 프리마켓 재료는 DATA us_premarket_movers(±3% 이상)를 빠짐없이, 이유 기사가 없는 종목은 숫자만
    [실제: 사용자 전달 12/22 us_pre 엔비디아 -5.13% 이유 없음]."""
    if snap.get("kind") != "us_pre" or not snap.get("us_premarket_movers"):
        return []
    lines = []
    for head, ls in _sections(text).items():
        if "재료" in head:
            lines += ls
    out = []
    for m in snap["us_premarket_movers"]:
        hit = next((l for l in lines if m.get("name") and m["name"] in l), None)
        if not hit:
            out.append(f"프리마켓 재료 빠짐: {m.get('name')} {m['change_pct']:+.2f}% (±3% 이상 종목은 모두)")
        elif not m.get("reason") and re.search(r"\s[-–—]\s|때문|영향|덕분|여파", hit):
            out.append(f"프리마켓 재료 이유를 지어냄: '{hit[:40]}' (DATA 에 이유 기사 없음 → 숫자만)")
    return out


def check(text: str, snap: dict | None, judge=None, attribution_judge=None) -> list[str]:
    if not snap:
        return ["검증용 데이터(스냅샷)를 찾지 못함"]
    from .config import US_KINDS
    if snap.get("kind") in US_KINDS:
        return check_us_kind(text, snap, judge, attribution_judge)
    year = int(str(snap.get("as_of", "2026"))[:4])
    fails, fixed = [], _corrected(text, snap)        # 저장된 값이 틀려 답장 명령대로 고친 글은 고친 값과 대조
    fails += check_numbers(text, fixed)
    fails += check_block_basis(text, snap)
    fails += check_role(text, snap.get("kind"))
    fails += check_core_theme(text, fixed)
    fails += check_stock_reasons(text)
    from . import stockflow
    fails += stockflow.check(text, snap)
    fails += check_driver_lines(text)
    fails += check_mover_pcts(text)
    fails += check_since_morning(text, fixed)
    fails += check_flow_lead(text, snap)
    fails += check_theme_outcome(text, snap)
    fails += check_closing_dups(text, snap)
    fails += check_repro_block(text, snap)
    fails += check_tonight_preview(text)
    fails += check_calendar_labels(text)
    fails += check_calendar_failed(text, snap)
    fails += check_checkpoint_numbers(text, snap)
    fails += check_ahead_events(text, snap)
    fails += check_ewy_price(text, snap)
    fails += check_upcoming_kept(text, snap)
    fails += check_other_estimate(text, snap)
    fails += check_materials(text, snap)
    fails += check_same_article(text)
    fails += check_night_futures(text, snap)
    fails += check_live_title(text, snap)
    fails += check_rate_decimals(text, snap)
    fails += check_weekly_kr_point(text, snap)
    fails += check_week_review(text, snap)
    fails += check_flow_blocks(text, fixed)         # 12/21 검토 반영
    fails += check_break_words(text, snap)
    fails += check_morning_basis(text, snap)
    fails += check_remark_facts(text, snap)
    fails += check_remark_fact(text, snap)            # 2027-01-01 [B]
    fails += check_basis_dates(text)                 # 12/22 검토 반영
    fails += check_sp_agency(text)                    # 12/23 [8]
    fails += check_checkpoint_events(text, snap)      # 12/23 [10]
    fails += check_headline_rules(text, snap)         # 12/23 [12][13]
    fails += check_bond_drivers(text, snap)           # 12/23 [17]
    fails += check_flow_changes(text, snap)           # 12/24 [5]
    fails += check_feature_quality(text)              # 12/24 [7]
    fails += check_schedule_lines(text, snap)         # 12/28 [I]5
    fails += check_checkpoint_info(text, snap)        # 12/28 [I]3
    fails += check_index_character(text, snap)        # 12/29 [J]2
    fails += josa.problems(text)                      # 12/29 [J]5 (보통은 writer.clean 이 고침)
    fails += check_remark_week(text, snap)[0]         # 12/24 [10]
    fails += check_week_wrap_numbers(text, snap)
    fails += check_released_in_today(text, snap)      # 12/23 [6]
    fails += check_mover_threshold(text)
    from . import repeat as _repeat
    fails += _repeat.cross_repeat(text, snap)[0]
    fails += check_price_decimals(text, snap)
    fails += check_trading_days(text, snap)          # 12/21 regen 보고서 반영 (K1~K5, U3)
    fails += check_holiday_claims(text, snap)
    fails += check_flow_causal(text, snap)
    fails += check_bigcap_dups(text, snap)
    fails += check_range_claims(text, snap)
    from . import releases, usnews
    fails += releases.check(text, snap)
    fails += usnews.check_moves(text, snap)[0]
    fails += usnews.check_big_events(text, snap)
    if snap.get("kind") == "morning":
        fails += usnews.check_prev_morning(text, usnews.prev_morning_text(date.fromisoformat(str(snap.get("as_of", ""))[:10]))
                                           if re.match(r"\d{4}-\d{2}-\d{2}", str(snap.get("as_of", ""))) else None)
    fails += check_fact_sources(text)
    fails += check_us_intraday(text, snap)
    fails += [f"기준가/수급 경고: {w}" for w in snap.get("warnings") or []]      # [2][4]
    fails += check_week_vs_day(snap)
    fails += check_news_age(snap)
    fails += check_dates(text, year, int(str(snap.get("as_of", "2026-06"))[5:7] or 6))
    fails += check_cleanliness(text)
    fails += check_forecast_arrows(text)
    fails += check_article_prices(text, snap)
    fails += check_repeats(text, snap)
    fails += check_remark_events(text, snap)
    fails += check_remark_tone(text, snap)
    fails += check_turn_claims(text, snap)
    fails += check_experts(text, snap, judge)
    from . import attribution, sentlog
    fails += attribution.check(text, snap, attribution_judge)
    fails += sentlog.check(text, snap)[0]
    fails += check_futures_times(text, snap)          # 안정화 사례 12
    fails += check_time_words(text, snap.get("kind"))
    return list(dict.fromkeys(fails + invariant_messages(text, snap, "fail")))


def _context(snap: dict) -> dict:
    """불변 조건이 대조할 저장된 값: 앞선 스냅샷의 종가, 그날 아침 스냅샷, 일정에 있던 핵심 지표."""
    from . import basis, collect, daystate, releases
    now, morning = basis.as_of_dt(snap), None
    if now and snap.get("kind") in ("early", "midday", "closing"):
        morning = daystate.load_snapshot(now.date(), "morning")
    return {"closes": collect._prev_close_from_snapshots, "morning": morning, "scheduled": releases.scheduled(_earlier_snapshots(snap), snap)}


def find(text: str, snap: dict) -> list:
    """발송 전 불변 조건 (안정화 3단계)."""
    from . import invariants
    return invariants.check(text, snap, **_context(snap))


def _corrected(text: str, snap: dict) -> dict:
    """저장된 값이 틀렸고 글은 답장 명령대로 고친 경우: 고친 값을 넣은 사본 (옛 값과 대조해 고친 글을 다시 막지 않게)."""
    from . import invariants
    return invariants.corrected(text, snap, **_context(snap))


def text_findings(text: str, snap: dict) -> list:
    """validate·repeat 에 있는 문장 검사 가운데 audit 이 따로 세는 것 (등급은 checks)."""
    from . import repeat
    from .invariants import Finding
    got = [("text.day_scope", w) for w in check_day_scope(text)]
    got += [("text.futures_time", w) for w in check_futures_times(text, snap)] + [("text.futures_time.wide", w) for w in check_futures_times(text, snap, "warn")]
    got += [("repeat.trading_days.wide", w) for w in repeat.week_end_repeat(text, snap)]
    got += [("repeat.trading_days", w) for w in repeat.cross_repeat(text, snap)[0]]
    return [Finding(i, w) for i, w in got]


def earlier_today_and_yesterday(snap: dict) -> list[dict]:
    """예정 발표 장부용: 직전 거래일(미국 채널은 전날)부터 지금까지 같은 채널의 앞 브리핑 스냅샷."""
    from . import basis, daystate, releases
    from .config import market_of
    now, kind = basis.as_of_dt(snap), snap.get("kind")
    if not now or kind not in releases.LEDGER_KINDS:
        return []
    kr = market_of(kind) == "kr"
    first = basis.previous_trading_day(now.date()) if kr else now.date() - timedelta(days=1)
    got = [daystate.load_snapshot(d, k) for d in (first, now.date()) for k in (("morning", "early", "midday", "closing") if kr else ("us_close", "us_pre"))]
    return [s for s in got if s and (at := basis.as_of_dt(s)) and at < now - timedelta(minutes=5)]


def _earlier_snapshots(snap: dict) -> list[dict]:
    """발표 결과 섹션이 있는 종류: 직전 거래일부터 오늘까지 같은 채널의 앞 브리핑 스냅샷 (일정 대조용)."""
    from . import basis, daystate, releases
    from .config import market_of
    now, kind = basis.as_of_dt(snap), snap.get("kind")
    if not now or kind not in releases.SECTION_KINDS:
        return []
    kr = market_of(kind) == "kr"
    first = basis.previous_trading_day(now.date()) if kr else now.date() - timedelta(days=1)
    kinds = ("morning", "early", "midday", "closing") if kr else ("us_close", "us_pre")
    days = [first] if kr else [first, now.date()]
    return [s for d in days for k in kinds if (s := daystate.load_snapshot(d, k))]


def invariant_messages(text: str, snap: dict, level: str) -> list[str]:
    """문구(phrases)·반복(ledger)은 다른 자리에서 이미 넣으므로 뺌."""
    from . import phrases as _p
    said = set(_p.fails(text))
    return [f"[{f.cls}] {f.why}" for f in find(text, snap) if f.level == level and f.why not in said]


def check_us_kind(text: str, snap: dict, judge=None, attribution_judge=None) -> list[str]:
    """미국 종류(us_close·us_pre) 검증: 숫자 1:1 대조·기준 시점·금지 표현·내부 문구 검사는 국내와 같고,
    국내 전용 검사(수급·사이드카·코스피 지수 블록·EWY·테마의 결말 등)는 끔 (2026-12-19)."""
    year = int(str(snap.get("as_of", "2026"))[:4])
    fails = []
    fails += check_numbers(text, _corrected(text, snap))
    fails += check_block_basis(text, snap)
    fails += check_stock_reasons(text)
    fails += check_driver_lines(text)
    fails += check_mover_pcts(text)
    fails += check_repro_block(text, snap)
    fails += check_calendar_labels(text)
    fails += check_calendar_failed(text, snap)
    fails += check_schedule_lines(text, snap)         # 2027-01-01 [C]2·3: 미국 종류도
    fails += check_checkpoint_info(text, snap)
    fails += check_ahead_events(text, snap)
    fails += check_same_article(text)
    fails += check_night_futures(text, snap)
    fails += check_rate_decimals(text, snap)
    from . import attribution, releases, usnews
    fails += releases.check(text, snap)
    fails += usnews.check_big_events(text, snap)
    fails += check_fact_sources(text)
    fails += [f"기준가 경고: {w}" for w in snap.get("warnings") or []]
    fails += check_news_age(snap)
    fails += check_dates(text, year, int(str(snap.get("as_of", "2026-06"))[5:7] or 6))
    fails += check_cleanliness(text)
    fails += check_forecast_arrows(text)
    fails += check_article_prices(text, snap)
    fails += check_repeats(text, snap)
    fails += check_remark_tone(text, snap)
    fails += check_experts(text, snap, judge)
    fails += attribution.check(text, snap, attribution_judge)
    fails += check_time_words(text, snap.get("kind"))
    fails += check_us(text, snap)
    fails += check_index_character(text, snap)       # 12/29 [J]2
    fails += check_remark_fact(text, snap)            # 2027-01-01 [B]
    fails += josa.problems(text)                      # 12/29 [J]5
    fails += check_range_claims(text, snap)           # 12/21 [U3]
    fails += check_us_failures(text, snap)            # 12/21 [U1][U2][U4]
    fails += check_us_pre_movers(text, snap)          # 12/23 [1]
    fails += check_us_pre_paths(text, snap)           # 12/23 [3][4]
    fails += check_futures_times(text, snap)          # 12/23 저녁 [4], 안정화 사례 12
    fails += check_sp_agency(text)
    return list(dict.fromkeys(fails + invariant_messages(text, snap, "fail")))


# ---------- 마감 자동 발송: ⚠️ 가운데 막을 것 (사용자 승인 2027-01-01) ----------
NOTE_DONE = re.compile(r"뺌|생략|본문엔\s?(?:안\s?씀|이전만|[^.\n]{0,12}함께)|본문\s?'|가격\s?유지|다시\s?확인한\s?값|다시\s?받음|확인된\s?값만|본문에\s?(?:쓰지\s?않음|그\s?날짜\s?표시)")
NOTE_BAD = re.compile(r"확인\s?필요|직접\s?확인|의심|≠|이상치|이상함")


def note_holds(snap: dict) -> list[str]:
    """수집 단계 메모 가운데, 본문에 남은 값이 틀릴 수 있다는 것 (이미 본문에서 뺐거나 본문이 밝힌 것은 괜찮음)."""
    rows = [(w, True) for w in snap.get("price_warnings") or []] + [(w, True) for w in snap.get("source_warnings") or []]
    rows += [(w, False) for k in ("release_warnings", "calendar_warnings") for w in snap.get(k) or []]
    rows += [(w, False) for w in snap.get("review_notes") or [] if w.startswith("순위 목록")]
    return [w for w, strict in rows if not NOTE_DONE.search(w) and (strict or NOTE_BAD.search(w))]


def holds(text: str, snap: dict) -> list[str]:
    """틀린 정보가 채널에 나갈 수 있는 ⚠️ (등급표: checks.auto). 여기 걸리면 자동 수정하거나 보류한다."""
    from . import checks, phrases as _p, repeat, usnews
    snap = snap or {}
    said = set(_p.fails(text))
    out = [f"[{f.cls}] {f.why}" for f in find(text, snap) if f.level == checks.WARN and checks.auto(f.id) == checks.HOLD and f.why not in said]
    rows = [("text.day_scope", check_day_scope(text)), ("text.futures_time.wide", check_futures_times(text, snap, "warn")),
            ("repeat.trading_days.wide", repeat.week_end_repeat(text, snap)), ("validate.person_warnings", person_warnings(text, snap)),
            ("validate.forecast_previous_warnings", forecast_previous_warnings(text, {})), ("validate.check_us_close_base", check_us_close_base(text, snap)),
            ("validate.usnews.check_moves", usnews.check_moves(text, snap)[1])]
    for i, got in rows:
        out += got if checks.auto(i) == checks.HOLD else []
    return list(dict.fromkeys(out + note_holds(snap)))
