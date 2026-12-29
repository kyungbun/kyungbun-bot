"""아침 '간밤 미국장' 뉴스 점검 (2026-12-09 요청).

1) 미국장 기사는 직전 미국 정규장 마감(뉴욕 16:00 = 한국 06:00, 서머타임 05:00) 이후 발행된 것만
2) 본문 미국장 섹션의 종목 등락률이 그 미국 거래일 실제 시세와 방향이 반대이거나 3%p 이상 다르면 실패
   (시세를 못 받으면 경고)
3) 전날 아침 브리핑에 쓴 기사 링크·뉴스 문장은 다음 날 아침에 다시 쓰지 않음
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .sources import econcal

ET = ZoneInfo("America/New_York")
US_NEWS = re.compile(r"뉴욕|미\s?증시|미국\s?증시|월가|나스닥|다우|S&P|미국\s?주식|미\s?국채|연준|파월")
MOVE_GAP = 3.0           # %p
MIN_SAME_RUN = 15        # 전날 아침 문장과 띄어쓰기 뺀 같은 구절이 이 글자 수 이상이면 같은 문장


def last_us_close(now: datetime) -> datetime:
    """now 직전의 미국 정규장 마감 시각 (평일 뉴욕 16:00)."""
    d = now.astimezone(ET).date()
    for _ in range(8):
        close = datetime(d.year, d.month, d.day, 16, 0, tzinfo=ET)
        if d.weekday() < 5 and close <= now:
            return close
        d -= timedelta(days=1)
    return now - timedelta(days=1)


def us_names() -> dict[str, str]:
    """{한국어 종목명: 티커} (실적 일정에 쓰는 미국 대형주)."""
    out: dict[str, str] = {}
    for sym, name in econcal.EARN_NAMES.items():
        out.setdefault(name, sym)
    return out


def is_us_news(item: dict, names: dict[str, str] | None = None) -> bool:
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    names = names if names is not None else us_names()
    return item.get("query") == "뉴욕증시 마감" or bool(US_NEWS.search(text)) or any(n in text for n in names)


def filter_news(rows: list[dict], now: datetime, prev_links: set[str], tz) -> tuple[list[dict], list[str]]:
    """미국장 기사는 직전 미국 정규장 마감 이후 발행분만, 전날 아침에 쓴 기사 링크는 제외 → (남은 기사, 뺀 사유)."""
    cutoff = last_us_close(now)
    names = us_names()
    keep, notes = [], []
    for r in rows:
        if r.get("link") and r["link"] in prev_links:
            notes.append(f"제외(전날 아침 브리핑에 씀): {r.get('title', '')[:40]} ({r.get('source', '')})")
            continue
        if is_us_news(r, names):
            r["us_market"] = True
            ts = r.get("published_ts")
            if not ts or ts < cutoff.timestamp():
                when = datetime.fromtimestamp(ts, tz).strftime("%m/%d %H:%M") if ts else "알 수 없음"
                notes.append(f"제외(미국 정규장 마감 {cutoff.astimezone(tz):%m/%d %H:%M} 이전 기사, 발행 {when}): "
                             f"{r.get('title', '')[:40]} ({r.get('source', '')})")
                continue
        keep.append(r)
    return keep, notes


def mentioned(rows: list[dict]) -> list[str]:
    """기사(제목·요약)에 나온 미국 종목명 → 시세를 받아 둘 대상."""
    names = us_names()
    text = " ".join(f"{r.get('title', '')} {r.get('summary', '')}" for r in rows)
    return [n for n in names if n in text]


# ---------- 2) 본문 등락률 대조 ----------
PCT = re.compile(r"(🔺|🔼|🔽|🔻)?\s*([+\-−]?)\s*(\d+(?:\.\d+)?)\s*%(?!p)\s*(?:대\s*)?(?:가량|가까이|넘게|이상|안팎|정도)?\s*"
                 r"(급락|하락|내림|떨어|밀|약세|빠|급등|상승|올|오름|뛰|강세|반등)?")
DOWN = ("급락", "하락", "내림", "떨어", "밀", "약세", "빠")


def _claims(line: str, names: list[str]) -> list[tuple[str, float, bool]]:
    """[(종목, 등락률, 부호를 아는가)] - 종목명 뒤 첫 등락률 (다음 종목명 전까지)."""
    spans = []
    for n in sorted(names, key=len, reverse=True):
        for m in re.finditer(re.escape(n), line):
            if not any(m.start() < e and s < m.end() for s, e, _ in spans):
                spans.append((m.start(), m.end(), n))
    spans.sort()
    out = []
    for i, (_, e, n) in enumerate(spans):
        seg = line[e: spans[i + 1][0] if i + 1 < len(spans) else len(line)]
        m = PCT.search(seg)
        if not m:
            continue
        v = float(m.group(3))
        arrow, sign, word = m.group(1), m.group(2), m.group(4)
        if sign in ("-", "−") or arrow in ("🔽", "🔻") or (word and word.startswith(DOWN)):
            out.append((n, -v, True))
        elif sign == "+" or arrow in ("🔺", "🔼") or word:
            out.append((n, v, True))
        else:
            out.append((n, v, False))
    return out


def us_section(text: str) -> list[str]:
    """미국장 섹션(제목에 '미국' 이 든 블록)의 줄."""
    out, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith(("•", "-", "·")):
            inside = "미국" in st and "선물" not in st and "미리보기" not in st
            continue
        if inside:
            out.append(st)
    return out


def check_moves(text: str, snap: dict) -> tuple[list[str], list[str]]:
    """(실패, 경고) 본문 미국장 섹션의 종목 등락률 vs 실제 시세(snap us_stock_quotes)."""
    if snap.get("kind") != "morning":
        return [], []
    quotes = snap.get("us_stock_quotes") or {}
    names = list(us_names())
    fails, warns = [], []
    for line in us_section(text):
        for n, v, signed in _claims(line, names):
            q = quotes.get(n)
            if not q or q.get("change_pct") is None:
                warns.append(f"미국 종목 시세 없음: {n} {v:+.2f}% 를 대조 못 함 ({line[:40]})")
                continue
            real = q["change_pct"]
            opposite = signed and v * real < 0 and abs(real) >= 0.05
            gap = abs(v - real) if signed else abs(abs(v) - abs(real))
            if opposite or gap >= MOVE_GAP:
                fails.append(f"미국 종목 등락률 불일치: {n} 본문 {v:+.2f}%{'' if signed else '(부호 없음)'} vs "
                             f"실제 {real:+.2f}% ({q.get('session', '직전 미국 거래일')}) - 전날 기사일 수 있음")
    return fails, warns


# ---------- 3) 전날 아침 문장 ----------
def _norm(s: str) -> str:
    s = re.sub(r"\s*\([^()]*\)\s*$", "", s.strip().lstrip("•-· "))
    return re.sub(r"[\s,.·'\"“”‘’…]", "", s)


# 사건 단어 (어간으로 묶음). 방향 단어(상승·하락)만 겹치는 건 같은 사건으로 보지 않음
EVENT_WORDS = {
    "합병": r"합병", "무산": r"무산|결렬|논의\s?종료|철회|불발", "인수": r"인수", "분사": r"분사|분할",
    "실적": r"실적|어닝|매출|영업이익", "가이던스": r"가이던스|전망치", "소송": r"소송|제소|판결",
    "리콜": r"리콜", "규제": r"규제|제재|수출\s?통제", "관세": r"관세", "수주": r"수주|공급\s?계약",
    "감원": r"감원|해고|구조조정", "보고서": r"보고서", "지연": r"지연|연기", "승인": r"승인|허가",
    "급락": r"급락|폭락|곤두박질", "급등": r"급등|폭등|치솟",
}
DIRECTION_ONLY = {"급락", "급등"}


def _companies(line: str) -> frozenset[str]:
    from .collect import KR_STOCK_CODES
    names = list(us_names()) + list(KR_STOCK_CODES)
    return frozenset(n for n in names if n in line)


def _events(line: str) -> set[str]:
    return {k for k, rx in EVENT_WORDS.items() if re.search(rx, line)}


# 12/17 [G]2: 계약·인수·소송·제재 같은 큰 사건 주장은 서로 다른 매체 2곳 이상이 같은 사건을 낼 때만 (속보 G1 과 같은 기준)
# [실제: 12/17 아침 '애플과 마이크론의 85억달러 규모 반도체 계약' - 이코노미블록 한 곳, 다른 기사로 확인 안 됨]
BIG_EVENT = {"합병": r"합병", "인수": r"인수|M&A", "소송": r"소송|제소|판결", "제재": r"제재|수출\s?통제|규제",
             "계약": r"계약|수주|협약|파트너십", "분사": r"분사|분할", "무산": r"무산|결렬|철회|불발", "파산": r"파산|회생",
             # 12/28 [I]1: 지정학 (전쟁·공격·군사·외교 경고) [실제: 12/28 07:45 아침 초안 '백악관의 대만 공격 불가피 경고' - 톱뉴스 1곳]
             "지정학": r"전쟁|침공|(?<!사이버\s)(?<!사이버)공격(?!적)|군사|미사일|교전|봉쇄|무력|도발|핵\s?(?:실험|위협|무기)|"
                       r"(?:외교|안보|전쟁|침공|공격)\s?(?:경고|위협|긴장)"}
BIG_MIN_SOURCES = 2
_TOKEN = re.compile(r"[가-힣A-Za-z]{2,}")


def _big(line: str) -> set[str]:
    return {k for k, rx in BIG_EVENT.items() if re.search(rx, line)}


def _story_key(title: str) -> tuple[frozenset, set[str], set[str]]:
    return _companies(title), _big(title), set(_TOKEN.findall(title))


def _same_big(a: str, b: str) -> bool:
    (ca, ea, ta), (cb, eb, tb) = _story_key(a), _story_key(b)
    if not (ea & eb):
        return False
    if ca or cb:
        return bool(ca & cb)
    return len(ta & tb) >= 3


def major_sources() -> list[str]:
    """config.yaml news.major_sources (12/29 [J]3)."""
    try:
        import yaml
        from .config import ROOT
        return list(((yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("news") or {}).get("major_sources") or [])
    except Exception:  # noqa: BLE001
        return []


def _is_major(src: str, major: list[str]) -> bool:
    s = (src or "").strip()
    return any(m and (m == s or (len(m) >= 3 and m.lower() in s.lower()) or s.startswith(m + " ")) for m in major)


def confirm_big_events(rows: list[dict], major: list[str] | None = None) -> tuple[list[dict], list[dict], list[str]]:
    """(남길 기사, 뺀 큰 사건 기사, 관리자 경고). 큰 사건 단어가 있는 기사는 같은 사건을 다룬 다른 매체 기사가 있어야 남김.
    12/29 [J]3: 지정학 사건은 통신사·주요 일간/경제지(config news.major_sources) 1곳 이상이 있어야 남김
    [실제: 12/29 아침 '미국의 쿠바 공습'이 오피니언뉴스·theconnectmoney 두 곳으로 통과, 한국경제 보도는 12:30 에야]."""
    major = major_sources() if major is None else major
    keep, dropped, warns = [], [], []
    for r in rows:
        t = r.get("title", "")
        if not _big(t):
            keep.append(r)
            continue
        srcs = {x.get("source") for x in rows if x.get("source") and _same_big(t, x.get("title", ""))}
        srcs |= {r.get("source")}
        if "지정학" in _big(t) and major and not any(_is_major(s, major) for s in srcs if s):
            dropped.append(r)
            warns.append(f"지정학 사건 기사에 주요 매체 없음({', '.join(sorted(s for s in srcs if s))})이라 뺌: {t[:50]}")
            continue
        if len(srcs) >= BIG_MIN_SOURCES:
            keep.append(r)
        else:
            dropped.append(r)
            warns.append(f"큰 사건({'·'.join(sorted(_big(t)))}) 기사 1곳뿐이라 뺌: {t[:50]} ({r.get('source', '')})")
    return keep, dropped, warns


def check_big_events(text: str, snap: dict) -> list[str]:
    """본문 줄이 2곳 확인 안 돼 뺀 큰 사건 기사(DATA big_event_dropped)와 같은 사건이면 실패."""
    out = []
    for ln in text.splitlines():
        if not _big(ln):
            continue
        for d in snap.get("big_event_dropped") or []:
            if _same_big(ln, d.get("title", "")):
                out.append(f"큰 사건 주장이 기사 1곳({d.get('source', '')})뿐: '{ln.strip()[:40]}' → 2곳 이상 확인될 때만, 아니면 줄 삭제")
                break
    return out


def same_story(a: str, b: str) -> bool:
    """같은 기업 조합 + 같은 사건 (숫자 반올림·출처·조사·어미 차이는 무시).
    예) '테슬라는 스페이스X와의 합병 논의 무산 소식에 10.36% 급락했고, 엔비디아도 5.72% 내렸습니다 (CBC뉴스)'
        ≈ '테슬라는 합병 무산 소식에 10% 급락했고, 엔비디아도 6% 하락했습니다 (머니투데이)'"""
    ca, cb = _companies(a), _companies(b)
    if not ca or ca != cb:
        return False
    common = _events(a) & _events(b)
    return len(common) >= 2 and bool(common - DIRECTION_ONLY)


def check_prev_morning(text: str, prev_text: str | None) -> list[str]:
    """전날 아침 발송본의 뉴스 문장(• 줄)과 같은 문장이 오늘 아침에 또 나오면 실패."""
    if not prev_text:
        return []
    prev_lines = _news_lines(prev_text)
    prev = [_norm(l) for l in prev_lines]
    prev = [p for p in prev if len(p) >= MIN_SAME_RUN]
    fails = []
    for line in _news_lines(text):
        cur = _norm(line)
        if len(cur) < MIN_SAME_RUN:
            continue
        for p in prev:
            if cur == p or _common_run(cur, p) >= max(MIN_SAME_RUN, int(min(len(cur), len(p)) * 0.6)):
                fails.append(f"전날 아침 브리핑과 같은 뉴스 문장: '{line[:50]}'")
                break
        else:
            for pl in prev_lines:
                if same_story(line, pl):
                    fails.append(f"전날 아침 브리핑과 같은 기사 내용(같은 기업·같은 사건): '{line[:50]}' ≈ '{pl[:40]}'")
                    break
    return sorted(set(fails))


CITED = re.compile(r"\(([^()\d]*[가-힣A-Za-z][^()\d]*)\)\s*$")     # 끝이 '(머니투데이)' 처럼 숫자 없는 출처 괄호


def _news_lines(text: str) -> list[str]:
    """기사를 인용한 • 줄 (끝에 언론사 괄호)."""
    return [l.strip() for l in text.splitlines() if l.strip().startswith("•") and CITED.search(l.strip())
            and "기준" not in CITED.search(l.strip()).group(1) and "대비" not in CITED.search(l.strip()).group(1)]


def _common_run(a: str, b: str) -> int:
    """가장 긴 공통 부분 문자열 길이."""
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def prev_morning_text(day: date, path=None) -> str | None:
    """직전 날짜에 채널로 나간 아침 브리핑 본문."""
    from . import repeat
    sent = [d for d in repeat._published(path) if d.get("kind") == "morning"
            and str(d.get("created_at", ""))[:10] < day.isoformat()]
    return max(sent, key=lambda d: d.get("created_at", ""))["text"] if sent else None
