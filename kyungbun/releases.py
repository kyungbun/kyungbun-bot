"""📢 발표 결과 (2026-12-08 요청): 주요 지표가 발표된 뒤 첫 브리핑에 발표치·예상치·이전치와 시장 반응(사실만).

- 어느 브리핑에: 발표 시각이 '직전 브리핑 수집 시각 < 발표 ≤ 이번 수집 시각' 인 것
  (FOMC 12/10 04:00 → 12/10 아침, 한국 GDP 08:00 → 10:00, 중국 CPI 10:30 → 12:30, 미국 CPI 22:30 → 다음 날 아침)
- 발표치·예상치·이전치: 나스닥 경제지표 일정의 actual·consensus·previous
  (같은 이름 행이 둘이면 ForexFactory 제목의 y/y·m/m·q/q 를 예상치가 같은 것끼리 맞춰 '전년비' 등으로 구분)
- 발표치가 나스닥에 아직 없으면 기사(2곳 이상 같은 값)로 채우고, 그래도 없으면 채널 본문에서 빼고 검수 메시지에만 경고
- 같은 지표 두 줄(전기비·전년비 등)은 한 줄로, 이름에 기준 시점('한국 3분기 GDP 잠정', '중국 11월 CPI')
- 시장 반응 줄은 핵심 지표(FOMC·미국 CPI·고용)이거나 예상과 다를 때만
- 시장 반응: 발표 직전 5분봉 vs 지금 - 미국 10년물(bp), 나스닥100 선물(%), 원/달러(원). 직전 값이 없으면 그 항목 생략
"""
from __future__ import annotations

import re
from datetime import date, datetime, time as dtime, timedelta
from functools import lru_cache

from . import basis, phrases
from .basis import is_trading_day
from .sources import econcal, ffcal, req_timeout, yahoo

# 대상 지표 (econcal 한국어 이름) → 표시 이름
TARGETS = {
    "미국 FOMC 금리 결정": "FOMC 기준금리",
    "미국 소비자물가지수(CPI)": "미국 CPI",
    "미국 근원 소비자물가지수(CPI)": "미국 근원 CPI",
    "미국 비농업 고용": "미국 비농업 고용",
    "미국 실업률": "미국 실업률",
    "한국 GDP": "한국 GDP",
    "중국 소비자물가지수": "중국 CPI",
    "중국 무역수지": "중국 무역수지",
    # 12/16 [F]3: 12/15 22:30 PPI 가 아침 발표 결과에 없었음 [실제: 12/16 07:45 초안] - 대상 목록에 PPI 가 없던 탓
    "미국 생산자물가지수(PPI)": "미국 PPI",
    "미국 근원 생산자물가지수(PPI)": "미국 근원 PPI",
    # 12/18 [H1]: 12/17 22:30 실업수당·22:15 ECB 가 12/18 아침 발표 결과에 없었음 [실제: 12/18 아침 발송본] - 대상 목록에 없던 탓
    "미국 신규 실업수당 청구건수": "미국 신규 실업수당 청구건수",
    "유럽중앙은행(ECB) 금리 결정": "ECB 금리 결정",
    "일본은행 금리 결정": "일본은행 금리 결정",
    "한국은행 기준금리 결정": "한국은행 기준금리 결정",
    "미국 PCE 물가": "미국 PCE 물가",
    "미국 근원 PCE 물가": "미국 근원 PCE 물가",
    # 12/23 [2]: 3분기 GDP 확정치(12/23 22:30)가 발표 결과 대상에 없었음 [실제: 12/23 22:45 us_pre 초안]
    "미국 GDP": "미국 GDP",
}
# 주간 '지난주 돌아보기'에만 더하는 지표 (12/14 [C]: 실업수당 누락). 아침·장중 발표 결과는 자동 속보가 다룸.
CLAIMS = "미국 신규 실업수당 청구건수"
WEEKLY_EXTRA = {CLAIMS: CLAIMS}
NAMES = {**TARGETS, **WEEKLY_EXTRA}
FOMC = "미국 FOMC 금리 결정"
FF_CUR = {"🇺🇸": "USD", "🇨🇳": "CNY", "🇰🇷": "KRW"}
FF_BASE = {"미국 CPI": r"^CPI ", "미국 근원 CPI": r"^Core CPI ", "한국 GDP": r"GDP", "중국 CPI": r"^CPI ",
           "미국 PPI": r"^PPI ", "미국 근원 PPI": r"^Core PPI ", "미국 소매판매": r"^Retail Sales ",
           "미국 근원 소매판매": r"^Core Retail Sales ",
           # 12/17 [G]4: 근원 PCE 두 행 라벨 [실제: 12/17 아침 '12/23(수) 22:30 미국 근원 PCE 물가 (값 구분 확인 필요)']
           "미국 PCE 물가": r"^PCE Price Index ", "미국 근원 PCE 물가": r"^Core PCE Price Index "}
SUFFIX = {"y/y": "전년비", "q/y": "전년비", "m/m": "전월비", "q/q": "전기비"}
# 1등급(FOMC·CPI 등) 반응: 나스닥100 선물·미국 10년물·달러인덱스·원/달러 (12/10: 아침엔 원/달러만 나왔음)
REACTION = (("NQ=F", "나스닥100 선물", "%"), ("^TNX", "미국 10년물", "bp"), ("DX-Y.NYB", "달러인덱스", "%"),
            ("KRW=X", "원/달러", "원"))
STALE_MIN = 30                # 마지막 봉이 이보다 오래됐으면(장 마감·일일 휴장) '(HH:MM까지)'를 붙여 마지막 값 사용
MIN_REACTION_MIN = 5          # 발표 뒤 5분이 안 됐으면 반응 줄 없음


def num(s: str) -> float | None:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", (s or "").replace(",", ""))
    return float(m.group()) if m else None


# 서프라이즈 허용 범위 (12/11 요청): 이 안의 차이는 '예상 부합'. 건수·고용은 천 단위(K), % 지표는 %p.
# 기본값은 코드, config.yaml release_flash.surprise_tolerance 로 바꿀 수 있음 (flash.cfg 가 덮어씀)
TOLERANCE = {"미국 신규 실업수당 청구건수": 5, "미국 계속 실업수당 청구건수": 5, "미국 비농업 고용": 20}
ROUND1 = {"미국 CPI", "미국 근원 CPI", "미국 PCE 물가", "미국 근원 PCE 물가", "중국 CPI", "한국 CPI"}   # 소수 첫째 자리가 같으면 부합


def _kval(s: str) -> float | None:
    """'1,661K' → 1661, '1.2M' → 1200 (천 단위)."""
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*([KkMm])\b", (s or "").replace(",", ""))
    if not m:
        return None
    return float(m.group(1)) * (1 if m.group(2).lower() == "k" else 1000)


def surprise(actual: str, consensus: str, disp: str = "") -> str:
    if _kval(actual) is not None and _kval(consensus) is not None:
        a, c = _kval(actual), _kval(consensus)
    else:
        a, c = num(actual), num(consensus)
    if a is None or c is None:
        return ""
    if disp in ROUND1:
        a, c = round(a + 1e-9, 1), round(c + 1e-9, 1)
    tol = float(TOLERANCE.get(disp) or 0)
    if abs(a - c) <= tol + 1e-9:
        return "예상 부합"
    return "예상 상회" if a > c else "예상 하회"


def window_start(now: datetime, settings) -> datetime:
    """이번 브리핑 바로 앞 브리핑(거래일 아침·10:00·12:30·마감)의 수집 시각."""
    slots = []
    for back in range(0, 7):
        d = now.date() - timedelta(days=back)
        if not is_trading_day(d, settings.extra_holidays):
            continue
        for kind in ("morning", "early", "midday", "closing"):
            b = settings.briefings.get(kind)
            if not b:
                continue
            dt = datetime.combine(d, b.collect, tzinfo=now.tzinfo)
            if dt < now - timedelta(minutes=2):
                slots.append(dt)
        if slots:
            break
    return max(slots) if slots else now - timedelta(days=1)


CORE = {FOMC, "미국 소비자물가지수(CPI)", "미국 근원 소비자물가지수(CPI)", "미국 비농업 고용", "미국 실업률"}
# 두 행일 때 표시 순서와 짝 (한쪽만 알면 나머지는 짝으로)
PAIR = {"한국 GDP": ("전기비", "전년비"), "중국 CPI": ("전년비", "전월비"),
        "미국 CPI": ("전년비", "전월비"), "미국 근원 CPI": ("전년비", "전월비"),
        # 12/13 [실제: 나스닥 12/13 22:16 조회] PPI·근원 PPI·소매판매도 이름 같은 두 행(전년비 행은 예상치 없음)
        "미국 PPI": ("전년비", "전월비"), "미국 근원 PPI": ("전년비", "전월비"),
        "미국 소매판매": ("전년비", "전월비"), "미국 근원 소매판매": ("전년비", "전월비"),
        "미국 PCE 물가": ("전년비", "전월비"), "미국 근원 PCE 물가": ("전년비", "전월비")}
# 일정 라벨용 표시 이름 (발표 결과 대상 TARGETS 에 더해 일정에만 쓰는 지표)
CAL_DISP = {**TARGETS,
            "미국 소매판매": "미국 소매판매", "미국 근원 소매판매": "미국 근원 소매판매",
            "미국 PCE 물가": "미국 PCE 물가", "미국 근원 PCE 물가": "미국 근원 PCE 물가"}
MONTHLY = {"미국 CPI", "미국 근원 CPI", "미국 PPI", "미국 근원 PPI", "미국 PCE 물가", "미국 근원 PCE 물가", "미국 비농업 고용", "미국 실업률", "중국 CPI", "중국 무역수지"}


def title(disp: str, kst: datetime) -> str:
    """기준 시점을 붙인 이름: '한국 3분기 GDP 잠정', '중국 11월 CPI' (발표 달 기준 추정, 모르면 그대로)."""
    country, rest = disp.split(" ", 1) if " " in disp else ("", disp)
    if disp in MONTHLY:
        m = (kst.month - 2) % 12 + 1                                   # 전달 지표
        return f"{country} {m}월 {rest}"
    if disp == "한국 GDP":
        m = kst.month
        if m in (1, 4, 7, 10):                                         # 분기 끝 다음 달: 직전 분기 속보
            return f"한국 {((m - 2) % 12) // 3 + 1}분기 GDP 속보"
        if m in (3, 6, 9, 12):                                         # 분기 끝 석 달째: 직전 분기 잠정
            return f"한국 {((m - 4) % 12) // 3 + 1}분기 GDP 잠정"
    if disp == "미국 GDP":                # 분기 지표: 발표 달의 직전 분기 (12월 → 3분기, 1월 → 4분기)
        return f"미국 {((kst.month - 1) // 3 - 1) % 4 + 1}분기 GDP"
    if disp == CLAIMS:                    # 목요일 발표 = 직전 토요일로 끝나는 주 (자동 속보와 같은 꼴 '(12월 5일 주간)')
        w = kst.astimezone(econcal.ET).date() - timedelta(days=(kst.astimezone(econcal.ET).weekday() - 5) % 7)
        return f"{disp}({w.month}월 {w.day}일 주간)"
    return disp


def _labels(item: dict, disp: str, ff_rows: list[dict]) -> list[str]:
    """행마다 '전년비'·'전월비'·'전기비'. ForexFactory 제목(예상치 같은 행) → 한쪽만 알면 짝으로 →
    한국 GDP 는 예상치(없으면 이전치) 절댓값이 작은 쪽을 전기비로. 모르면 ''."""
    rows = item.get("rows") or []
    if len(rows) < 2:
        return [""] * len(rows)
    named = [r.get("label", "") for r in rows]
    if all(named) and len(set(named)) == len(named):        # 행 이름으로 구분되는 지표 (ECB 예금금리·기준금리)
        return named
    cur, base = FF_CUR.get(item.get("flag", "")), FF_BASE.get(disp)
    out = []
    for r in rows:
        lab = ""
        for f in ff_rows if cur and base else []:
            t = str(f.get("title", ""))
            if f.get("country") == cur and re.search(base, t) and num(f.get("forecast")) is not None \
                    and num(f.get("forecast")) == num(r.get("consensus")):
                lab = next((v for k, v in SUFFIX.items() if t.endswith(k)), "")
                if lab:
                    break
        out.append(lab)
    pair = PAIR.get(disp)
    if pair and len(rows) == 2 and sum(bool(x) for x in out) == 1 and (out[0] or out[1]) in pair:
        known = out[0] or out[1]
        other = pair[1] if known == pair[0] else pair[0]
        out = [x or other for x in out]
    if disp == "한국 GDP" and len(rows) == 2 and not any(out):
        size = [abs(num(r.get("consensus")) if num(r.get("consensus")) is not None else (num(r.get("previous")) or 0))
                for r in rows]
        if size[0] != size[1]:
            out = ["전기비", "전년비"] if size[0] < size[1] else ["전년비", "전기비"]
    if pair and set(pair) == {"전년비", "전월비"} and len(rows) == 2 and not any(out):
        out = size_labels(rows) or out
    return out if len(set(out)) == len(out) else [""] * len(rows)


def size_labels(rows: list[dict]) -> list[str] | None:
    """ForexFactory 가 비었을 때 (12/10 22:30 원인): 물가 두 줄은 전월비가 전년비보다 작음.
    예상치·이전치 각각에서 작은 쪽(1% 미만)과 큰 쪽(1% 이상)이 갈리고 두 기준이 같은 행을 가리킬 때만."""
    votes = set()
    for f in ("consensus", "previous"):
        v = [num(r.get(f)) for r in rows]
        if None in v:
            continue
        a = [abs(x) for x in v]
        if min(a) >= 1.0 or max(a) < 1.0:
            return None                                   # 전년비가 1% 아래인 시기 등: 추정하지 않음
        votes.add(0 if a[0] < a[1] else 1)
    if len(votes) != 1:
        return None
    i = votes.pop()
    return ["전월비", "전년비"] if i == 0 else ["전년비", "전월비"]


FED_WIDTH = 0.25              # 연준 목표 범위 폭 (상단 - 0.25 = 하단)


def fed_range(v: str) -> str:
    """'4.25%'(상단) → '4.00~4.25%'. 이미 범위면 그대로."""
    if re.search(r"\d\s?[~∼]\s?\d", v or ""):
        return v
    u = num(v)
    return f"{u - FED_WIDTH:.2f}~{u:.2f}%" if u is not None else (v or "")


def _fomc_line(r: dict) -> str:
    """'FOMC 기준금리 4.00~4.25%(상단 기준 0.25%p 인상) · 예상 4.00~4.25% · 이전 3.75~4.00% → 예상 부합' (12/10 요청)."""
    a, c, p = r.get("actual"), r.get("consensus"), r.get("previous")
    move = ""
    if num(a) is not None and num(p) is not None:
        d = num(a) - num(p)
        move = "동결" if abs(d) < 1e-9 else f"상단 기준 {abs(d):.2f}%p {'인상' if d > 0 else '인하'}"
    sp = surprise(a, c)
    return (f"FOMC 기준금리 {fed_range(a)}" + (f"({move})" if move else "") + (f" · 예상 {fed_range(c)}" if c else "")
            + (f" · 이전 {fed_range(p)}" if p else "") + (f" → {sp}" if sp else ""))


def lines_for(item: dict, ff_rows: list[dict], kst: datetime | None = None) -> tuple[list[str], bool, list[str]]:
    """(줄, 발표치가 빠졌나, 서프라이즈들). 같은 지표 두 줄은 한 줄로:
    '중국 11월 CPI: 전년비 0.6%(예상 0.6%) · 전월비 -0.2%(예상 -0.2%) → 예상 부합'."""
    disp = NAMES[item["name"]]
    rows = item.get("rows") or []
    if not rows or not any(r.get("actual") for r in rows):
        return [], True, []
    if any(not r.get("actual") for r in rows):          # 일부만 있음: 기준(전기비 등)을 알 때만 있는 값으로
        labels = _labels(item, disp, ff_rows)
        if not all(labels):
            return [], True, []
        item = dict(item, rows=[r for r in rows if r.get("actual")], _labels=[l for r, l in zip(rows, labels) if r.get("actual")])
        rows = item["rows"]
    if item["name"] == FOMC:
        r = rows[0]
        return [_fomc_line(r)], False, [surprise(r["actual"], r.get("consensus"), disp)]
    name = title(disp, kst or item["kst"])
    sups = [surprise(r["actual"], r.get("consensus"), disp) for r in rows]
    if len(rows) == 1 and item.get("_labels"):
        lab, r = item["_labels"][0], rows[0]
        return [f"{name}: {lab} {r['actual']}" + (f"(예상 {r['consensus']})" if r.get("consensus") else "")
                + (f" → {sups[0]}" if sups[0] else "")], False, sups
    if len(rows) == 1:
        r = rows[0]
        return [f"{name} {r['actual']}" + (f" · 예상 {r['consensus']}" if r.get("consensus") else "")
                + (f" · 이전 {r['previous']}" if r.get("previous") else "") + (f" → {sups[0]}" if sups[0] else "")], False, sups
    labels = item.get("_labels") or _labels(item, disp, ff_rows)
    pairs = list(zip(labels, rows, sups))
    order = PAIR.get(disp)
    if order and all(labels):
        pairs.sort(key=lambda x: order.index(x[0]) if x[0] in order else 9)
    parts = [f"{lab + ' ' if lab else ''}{r['actual']}" + (f"(예상 {r['consensus']})" if r.get("consensus") else "")
             for lab, r, _ in pairs]
    if len({x for x in sups if x}) == 1:
        tail = sups[0] if sups[0] else ""
    else:
        tail = " · ".join(f"{lab} {sp}" for lab, _, sp in pairs if sp) if all(labels) else ""
    if not all(labels):                  # 12/11 요청: 라벨 없는 두 값은 본문에 쓰지 않음 (검수 메시지 경고로)
        return [], True, sups
    line = f"{name}: " + " · ".join(parts) + (f" → {tail}" if tail else "")
    return [line], False, sups


# ---------- 발표치 대체 경로: 기사 2곳 이상 일치 ----------
NEWS_QUERIES = {"한국 GDP": lambda t: [f"{t.split(' ')[1]} GDP 잠정치 한국은행" if "잠정" in t else
                                        f"{t.split(' ')[1]} GDP 속보치 한국은행", f"{t.split(' ')[1]} 경제성장률 한국은행"],
                FOMC: lambda t: ["FOMC 기준금리 결정", "연준 기준금리 동결 인하"]}
LABEL_RX = {"전기비": re.compile(r"(?:전기|전\s?분기)\s?(?:대비|比)\s?(-?\d+\.\d)\s?%|"
                                r"(?<!전년)(?:실질\s?)?(?:GDP\s?|경제\s?)?성장률\s?(?:잠정치|속보치)\s?(-?\d+\.\d)\s?%"),
            "전년비": re.compile(r"전년\s?(?:동기|동분기|같은\s?기간)?\s?(?:대비|比)\s?(-?\d+\.\d)\s?%")}
FOMC_RX = re.compile(r"(\d\.\d{2})\s?[~∼\-]\s?(\d\.\d{2})\s?%")
DOTS_RX = re.compile(r"점도표[^.\n]{0,40}?(?:내년|20\d\d년)\s?말?[^.\n]{0,20}?(\d\.\d{2})\s?%")
# 기사가 금리 대신 횟수로 쓰는 경우: '점도표상 내년에 추가 두 차례 인상', '점도표, 내년 두 차례 인상 시사' (12/10 [실제])
DOTS_COUNT_RX = re.compile(r"점도표[^.\n…]{0,20}?내년(?:에|도)?\s?(?:추가\s?)?(한|두|세|네|\d)\s?(?:차례|번|회)\s?"
                           r"(?:추가\s?|더\s?)?(인상|인하)")
KOR_NUM = {"한": "1", "두": "2", "세": "3", "네": "4"}


def news_texts(queries: list[str], settings=None, search=None) -> list[tuple[str, str]]:
    """[(언론사, 제목+요약)] 구글 뉴스 제목, 네이버 키가 있으면 네이버 기사 요약도."""
    from .sources import experts, news
    out = []
    for q in queries:
        try:
            for r in (search or news.search)(q, 12):
                out.append((r.get("source", ""), f"{r.get('title', '')} {r.get('summary', '')}"))
        except Exception:  # noqa: BLE001
            pass
        if settings is not None and getattr(settings, "naver_client_id", "") and search is None:
            try:
                data = experts.search(q, settings.naver_client_id, settings.naver_client_secret, 20)
                for it in data.get("items", []):
                    src = experts.press_name(it.get("originallink") or it.get("link", ""))
                    out.append((src, f"{experts.clean_text(it.get('title'))} {experts.clean_text(it.get('description'))}"))
            except Exception:  # noqa: BLE001
                pass
    from .sources.grade import excluded_source
    return [(s, t) for s, t in out if not excluded_source(s)]           # 2027-01-01 [E]2: 2곳 일치도 제외 매체는 세지 않음


NOT_REAL = re.compile(r"명목|1인당|국민소득|GNI|GDI|디플레이터")


def agreed(texts: list[tuple[str, str]], rx: re.Pattern, group: int = 1, min_sources: int = 2,
           near: float | None = None) -> tuple[str, list[str]] | None:
    """정규식이 뽑은 값이 서로 다른 언론사 2곳 이상에서 같을 때만 (값, 언론사들). 값이 둘 이상 갈리면 None.
    숫자 앞 30자 안에 '명목'·'1인당' 등이 있으면 버림, near(예상치)와 3%p 넘게 다르면 버림."""
    seen: dict[str, set[str]] = {}
    for src, t in texts:
        for m in rx.finditer(t):
            v = m.group(group) or next((g for g in m.groups() if g), None)
            if not v or NOT_REAL.search(t[max(0, m.start() - 30): m.end()]):
                continue
            if near is not None and abs(float(v) - near) > 3.0:
                continue
            seen.setdefault(v, set()).add(src or t[:20])
    ok = {v: s for v, s in seen.items() if len(s) >= min_sources}
    if len(ok) != 1:
        return None
    v, s = next(iter(ok.items()))
    return v, sorted(s)


def fill_from_news(item: dict, disp: str, kst: datetime, texts_of) -> str:
    """나스닥에 발표치가 없을 때 기사로 채움 (기사 2곳 이상 일치). 채웠으면 출처 설명, 아니면 ''."""
    rows = item.get("rows") or []
    if item["name"] == FOMC and rows and not rows[0].get("actual"):
        got = agreed(texts_of(NEWS_QUERIES[FOMC](disp)), FOMC_RX, group=2)
        if got:
            rows[0]["actual"] = got[0] + "%"
            return f"FOMC 기준금리 발표치: 기사 {len(got[1])}곳 일치 ({', '.join(got[1][:3])})"
        return ""
    if disp != "한국 GDP" or all(r.get("actual") for r in rows):
        return ""
    t = title(disp, kst)
    texts = texts_of(NEWS_QUERIES["한국 GDP"](t))
    labels = _labels(item, disp, [])
    notes = []
    for r, lab in zip(rows, labels or [""] * len(rows)):
        if r.get("actual") or lab not in LABEL_RX:
            continue
        got = agreed(texts, LABEL_RX[lab], near=num(r.get("consensus")))
        if got:
            r["actual"] = got[0] + "%"
            notes.append(f"{lab} {got[0]}% (기사 {len(got[1])}곳 일치: {', '.join(got[1][:3])})")
    return f"{t} 발표치 기사로 채움: " + ", ".join(notes) if notes else ""


def dots_from_news(texts: list[tuple[str, str]]) -> tuple[str, str]:
    """(본문 줄, 검수 메시지용 출처) 점도표 내년 말 중간값 - 기사 2곳 이상 일치할 때만."""
    got = agreed(texts, DOTS_RX)
    if got:
        return f"점도표 내년 말 중간값 {got[0]}%", f"점도표: 기사 {len(got[1])}곳 일치 ({', '.join(got[1][:3])})"
    seen: dict[str, set[str]] = {}
    for src, t in texts:
        for m in DOTS_COUNT_RX.finditer(t):
            seen.setdefault(f"{KOR_NUM.get(m[1], m[1])}차례 {m[2]}", set()).add(src or t[:20])
    ok = {v: s for v, s in seen.items() if len(s) >= 2}
    if len(ok) != 1:
        return "", ""
    v, s = next(iter(ok.items()))
    return f"점도표: 내년 {v} 시사", f"점도표: 기사 {len(s)}곳 일치 ({', '.join(sorted(s)[:3])})"


def reaction(release: datetime, now: datetime, bars_of=None) -> str:
    """'시장 반응(발표 직전 → 07:40): 미국 10년물 +3.2bp · 나스닥100 선물 -0.45% · 원/달러 +4.10원'. 값이 없으면 ''."""
    if (now - release).total_seconds() < MIN_REACTION_MIN * 60:
        return ""
    bars_of = bars_of or (lambda sym: yahoo._bars(sym, "5d"))
    parts = []
    for sym, label, unit in REACTION:
        try:
            bars = bars_of(sym)
        except Exception:  # noqa: BLE001
            continue
        before = yahoo.price_at(bars, release.timestamp(), max_gap=20 * 60)
        later = [(t, c) for t, c in bars if release.timestamp() < t < now.timestamp() + 1]
        if before is None or not later:
            continue
        t_last, after = later[-1]
        # 장 마감(10년물 ~05:00)·일일 휴장(선물 07:00~08:00) 뒤면 마지막 값 + 그 시각 (12/10: 이 경우 빠졌음)
        until = (f"({datetime.fromtimestamp(t_last, release.tzinfo):%H:%M}까지)"
                 if now.timestamp() - t_last > STALE_MIN * 60 else "")
        d = after - before
        if unit == "bp":
            parts.append(f"{label} {d * 100:+.1f}bp{until}")
        elif unit == "%":
            parts.append(f"{label} {d / before * 100:+.2f}%{until}")
        else:
            parts.append(f"{label} {d:+.2f}원{until}")
    return f"시장 반응(발표 직전 → {now:%H:%M}): " + " · ".join(parts) if parts else ""


STORED_RX = re.compile(r"발표 (\d+)분 뒤 시장 \(발표 직전 (\d{1,2}:\d{2}) → (\d{1,2}:\d{2})\)\s*•\s*(.+)", re.S)


def stored_reaction(release: datetime, state: dict | None = None) -> str:
    """자동 속보 ②(발표 15분 뒤)로 저장해 둔 시장 반응을 아침 브리핑 줄로 (12/10: 같은 값을 그대로 쓰기).
    '시장 반응(발표 직전 04:00 → 04:15, 자동 속보 기준): 나스닥100 선물 -0.47% · ...'. 없으면 ''."""
    if state is None:
        try:
            from .flash import load_state
            state = load_state()
        except Exception:  # noqa: BLE001
            return ""
    ev = (((state.get("days") or {}).get(release.date().isoformat()) or {}).get("events") or {}).get(release.isoformat()) or {}
    m = STORED_RX.search(((ev.get("reaction") or {}).get("text")) or "")
    if not m:
        return ""
    return f"시장 반응(발표 직전 {m[2]} → {m[3]}, 자동 속보 기준): {m[4].strip()}"


SESSION = (("^GSPC", "S&P500", "%"), ("^TNX", "미국 10년물", "bp"))


def _daily_closes(sym: str) -> list[tuple]:
    data = yahoo.get_json(yahoo.URL.format(symbol=sym), params={"range": "1mo", "interval": "1d"})
    return yahoo._daily(data["chart"]["result"][0], econcal.ET)


def session_reaction(release: datetime, now: datetime, daily_of=None) -> str:
    """발표가 있던 미국 정규장 하루 반응 (12/10 요청: 종가 기준을 밝혀서).
    '미국장 하루 반응(12/09 종가, 전일 종가 대비): S&P500 -0.40% · 미국 10년물 +5.1bp'.
    그 장이 아직 안 끝났거나 값이 없으면 ''."""
    et = release.astimezone(econcal.ET)
    sess = et.date()
    close = datetime(sess.year, sess.month, sess.day, 16, 0, tzinfo=econcal.ET)
    if et >= close or now < close + timedelta(minutes=20):
        return ""
    daily_of = daily_of or _daily_closes
    parts, prev_day = [], None
    for sym, label, unit in SESSION:
        try:
            rows = [(d, c) for d, c in daily_of(sym) if d <= sess]
        except Exception:  # noqa: BLE001
            continue
        if len(rows) < 2 or rows[-1][0] != sess:
            continue
        prev, last = rows[-2][1], rows[-1][1]
        prev_day = prev_day or rows[-2][0]
        parts.append(f"{label} {(last - prev) * 100:+.1f}bp" if unit == "bp" else f"{label} {(last - prev) / prev * 100:+.2f}%")
    # 12/23 [11]: '전일 종가 대비' 대신 실제 날짜
    base = f"{prev_day:%m/%d} 종가 대비" if prev_day else "직전 종가 대비"
    return f"미국장 하루 반응({sess:%m/%d} 종가, {base}): " + " · ".join(parts) if parts else ""


# ---------- 미국 대형주 실적 결과 (12/10 요청: 일정에 있던 실적은 발표 뒤 첫 브리핑에 EPS 결과) ----------
SURPRISE_URL = "https://api.nasdaq.com/api/company/{sym}/earnings-surprise"
EPS_RX = re.compile(r"(?:주당\s?순이익|EPS)[^0-9\n]{0,20}?(\d{1,3}\.\d{1,2})\s?달러")
EPS_FC_RX = re.compile(r"(?:예상치|예상|전망치|컨센서스)\s?(\d{1,3}\.\d{1,2})\s?달러")


def _money(v) -> float | None:
    try:
        return float(str(v).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def surprise_rows(sym: str) -> list[dict]:
    import requests
    r = requests.get(SURPRISE_URL.format(sym=sym), headers=econcal.HEADERS, timeout=req_timeout())
    r.raise_for_status()
    return ((((r.json() or {}).get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []


def _set_forecast(e: dict, value: str, src: str) -> None:
    """예상치를 실제치와 같은 출처로 바꾸되, 나스닥 일정 예상치를 남겨 둠 (12/15 [E]: 오라클 일정 1.56달러 vs 결과 줄 1.89달러)."""
    if "eps_forecast_cal" not in e:
        e["eps_forecast_cal"] = e.get("eps_forecast") or ""
    e["eps_forecast"], e["eps_forecast_src"] = value, src


def earnings_actual(e: dict, et_rows: list[dict] | None, surprise_of=None, texts_of=None) -> tuple[float | None, str]:
    """(EPS 실제치, 출처). 1) 나스닥 실적 일정의 EPS 2) 나스닥 회사별 실적 서프라이즈 표(그날 발표분)
    3) 기사 2곳(서로 다른 언론사) 일치. 못 구하면 (None, '').
    예상치는 실제치와 같은 출처 기준으로 e['eps_forecast'] 를 맞춤 (12/10: 기사 예상 3.83달러 vs 나스닥 3.45달러로 기준이 다름)."""
    row = next((r for r in et_rows or [] if econcal._clean(r.get("symbol")) == e["symbol"]), None)
    v = _money((row or {}).get("eps"))
    if v is not None:
        return v, "나스닥 실적 일정"
    et_day = date.fromisoformat(e["et_day"])
    try:
        for r in (surprise_of or surprise_rows)(e["symbol"]):
            try:
                rep = datetime.strptime(str(r.get("dateReported")), "%m/%d/%Y").date()
            except ValueError:
                continue
            if rep == et_day and _money(r.get("eps")) is not None:
                if _money(r.get("consensusForecast")) is not None:
                    _set_forecast(e, str(r["consensusForecast"]), "나스닥 실적 서프라이즈")
                return _money(r["eps"]), "나스닥 실적 서프라이즈"
    except Exception:  # noqa: BLE001
        pass
    if texts_of is not None:
        fc = _money(e.get("eps_forecast"))
        texts = [(src, t) for src, t in texts_of([f"{e['name']} 실적 주당순이익", f"{e['name']} EPS"])
                 if e["name"] in t or e["symbol"] in t]
        got = agreed(texts, EPS_RX)
        if got and (fc is None or abs(float(got[0]) - fc) <= abs(fc) * 0.5):
            fc_art = agreed(texts, EPS_FC_RX)       # 기사 예상치가 2곳 일치하면 그 기준으로, 아니면 예상치 비교 안 함
            _set_forecast(e, fc_art[0] if fc_art else "", "기사")
            return float(got[0]), f"기사 {len(got[1])}곳 일치 ({', '.join(got[1][:3])})"
    return None, ""


def forecast_gap(e: dict) -> str:
    """결과 줄의 예상치와 나스닥 일정의 예상치가 다르면 관리자에게 알릴 말."""
    fc, cal = _money(e.get("eps_forecast")), _money(e.get("eps_forecast_cal"))
    if fc is None or cal is None or not e.get("eps_forecast_src") or round(cal, 2) == round(fc, 2):
        return ""
    return f"예상치가 출처마다 다름: {e['name']} {fc:.2f}달러({e['eps_forecast_src']}) / {cal:.2f}달러(나스닥 일정) → 본문엔 {e['eps_forecast_src']} 기준과 '일정 때 예상'을 함께"


def earnings_line(e: dict, actual: float) -> tuple[str, str]:
    """('브로드컴(AVGO) 실적: EPS 3.55달러 · 예상 3.45달러 → 예상 상회 +2.9%', 서프라이즈 방향).
    예상치 출처가 일정과 다르고 값도 다르면 '예상 1.89달러(일정 때 예상 1.56달러)' (사용자 지시 2027-01-01: 둘 다 밝힘).
    출처 이름('나스닥 일정')은 본문에 쓰지 않고 earnings_results 의 경고로 관리자에게만 (사용자 지시 2026-12-25)."""
    fc = _money(e.get("eps_forecast"))
    fc_txt = f"{fc:.2f}달러" if fc is not None else ""
    if forecast_gap(e):                                       # 2027-01-01 [D]3: 일정 때 예상치도 함께 (출처 이름은 쓰지 않음)
        fc_txt += f"(일정 때 예상 {_money(e['eps_forecast_cal']):.2f}달러)"
    if fc is None:
        return f"{e['name']}({e['symbol']}) 실적: EPS {actual:.2f}달러", ""
    if round(actual, 2) == round(fc, 2):
        sup = "예상 부합"
    else:
        sup = "예상 상회" if actual > fc else "예상 하회"
    pct = f" {(actual - fc) / abs(fc) * 100:+.1f}%" if fc and sup != "예상 부합" else ""
    return f"{e['name']}({e['symbol']}) 실적: EPS {actual:.2f}달러 · 예상 {fc_txt} → {sup}{pct}", sup


def earnings_results(start: datetime, now: datetime, errors: list[str], get=None, surprise_of=None, texts_of=None,
                     min_cap_billion: float = 100, per_day: int = 6) -> tuple[list[dict], list[str]]:
    """직전 브리핑 이후 발표된(발표 시각 지남) 주요 실적의 결과 줄. 실제치를 못 구하면 본문에서 빼고 경고."""
    get = get or econcal._get
    out, warns = [], []
    d, end = start.astimezone(econcal.ET).date() - timedelta(days=1), now.astimezone(econcal.ET).date()
    while d <= end:
        if d.weekday() >= 5 or econcal.us_holiday(d):      # 주말·미국 공휴일: 실적 발표 없음
            d += timedelta(days=1)
            continue
        try:
            rows = get(econcal.EARN_URL, d)
        except Exception as e:  # noqa: BLE001
            errors.append(f"실적 결과 일정 {d}: {type(e).__name__}: {e}")
            rows = []
            close = datetime(d.year, d.month, d.day, 16, 5, tzinfo=econcal.ET).astimezone(start.tzinfo)
            if start < close <= now or start < close - timedelta(hours=9) <= now:
                # 12/18 [H1]: 실적 일정 자체를 못 받으면 조용히 빠지지 않게 한 줄
                out.append(unconfirmed("실적", f"미국 {d.month}/{d.day}(현지) 대형주 실적", "", REASON_EARN_DAY, earnings=True))
                warns.append(f"실적 결과 일정 {d} 응답 없음 (나스닥 실적 일정) → 본문에서 뺌")
        for it in econcal.parse_earnings(rows, d, min_cap_billion, per_day):
            e = it.get("earnings") or {}
            k = e.get("release_kst")
            guessed = False
            if not k and e.get("symbol") in econcal.EARN_NAMES:
                # 12/18 [H1]: 발표 시각 미정(time-not-supplied)이면 전엔 조용히 빠졌음 → 그날 장 마감 뒤로 보고 확인
                k = datetime(d.year, d.month, d.day, 16, 5, tzinfo=econcal.ET).astimezone(start.tzinfo)
                guessed = True
            if not k or not (start < k <= now):
                continue
            actual, src = earnings_actual(e, rows, surprise_of, texts_of)
            when = f"{k.month}/{k.day} 새벽" if k.hour < 9 else f"{k.month}/{k.day} {k:%H:%M}경"
            if actual is None:
                why = "EPS 실제치 없음" + (", 발표 시각 미정" if guessed else "")
                warns.append(f"실적 결과 수집 실패: {e['name']}({e['symbol']}) ({when} 발표) - {why} → 본문에서 뺌")
                out.append(unconfirmed(e["symbol"], f"{e['name']} 실적", when, why, earnings=True))
                continue
            line, sup = earnings_line(e, actual)
            if gap := forecast_gap(e):
                warns.append(gap)
            if not src.startswith("나스닥"):
                warns.append(f"실적 결과 확인 필요: {e['name']} EPS {actual:.2f}달러 - {src}")
            out.append({"name": f"{e['name']} 실적", "display": f"{e['name']} 실적", "title": f"{e['name']} 실적",
                        "kst": k.isoformat(), "time": when, "lines": [line], "reaction": "", "session": "",
                        "surprise": [sup] if sup else [], "fomc": False, "earnings": True, "source": src})
        d += timedelta(days=1)
    return out, warns


UNCONFIRMED = "결과 확인 못 함"
# 12/23 [2]: 채널 본문 괄호엔 출처 내부 사정('나스닥 일정 응답 없음, 일정은 ForexFactory 기준')을 쓰지 않음 → 자세한 이유는 경고(DM)로
REASON_SOURCES = "발표치 출처 2곳 확인 안 됨"
REASON_DAY = "일정 확인 안 됨"
REASON_EARN_DAY = "실적 일정 확인 안 됨"
INTERNAL_WORDS = phrases.regex("source_state")


def unconfirmed(name: str, ttl: str, when: str, reason: str, earnings: bool = False) -> dict:
    """일정에 있던 주요 발표의 결과를 못 구했을 때 본문 한 줄 (12/18 [H1]: 조용히 빠지면 검증 실패)."""
    return {"name": name, "display": ttl, "title": ttl, "kst": "", "time": when,
            "lines": [f"{ttl}: {UNCONFIRMED} ({reason})"], "reaction": "", "session": "", "surprise": [],
            "fomc": False, "earnings": earnings, "unconfirmed": True, "reason": reason}


def schedule_gaps(failed_days: list[date], ff_rows: list[dict], targets: dict, start: datetime, now: datetime,
                  have: set[str], fill=None, warns: list[str] | None = None, why_missing: str = "나스닥 일정 응답 없음",
                  whole_day: bool = True) -> list[dict]:
    """나스닥 일정을 못 받은 날: ForexFactory 일정에서 기간 안 대상 지표를 찾아 결과를 채움 (12/23 [2]: 자동 속보
    발송값 → 공식 출처(노동부·BEA·BLS) + 기사 2곳 일치). 못 채우면 '결과 확인 못 함' 줄.
    ForexFactory 에도 그날이 없으면 그날 전체를 한 줄로."""
    out = []
    warns = warns if warns is not None else []
    for d in failed_days:
        if econcal.us_holiday(d):           # 미국 공휴일: 지표 발표 없음 (12/20)
            continue
        qd = econcal.econ_query_day(d)
        backup = ffcal.to_nasdaq_rows(ff_rows, d) if ff_rows else []
        found = [it for it in econcal.parse_econ(backup, qd)
                 if it["name"] in targets and it.get("kst") and start < it["kst"] <= now and it["name"] not in have]
        for it in found:
            k = it["kst"]
            ttl = title(targets[it["name"]], k)
            got, why = fill(it, targets[it["name"]], k) if fill else (None, "")
            if got:
                warns.append(f"발표 결과 {ttl}: {why_missing} → ForexFactory 일정 + {why}")
                out.append(got)
                continue
            warns.append(f"발표 결과 확인 못 함: {ttl} - {why_missing}, 일정은 ForexFactory 기준"
                         + (f", {why}" if why else ""))
            out.append(unconfirmed(it["name"], ttl, f"{k.month}/{k.day} {k:%H:%M}", REASON_SOURCES))
        if whole_day and not backup and not ffcal.covers(ff_rows, d):
            warns.append(f"발표 결과 확인 못 함: 미국 {d.month}/{d.day}(현지) 경제지표 - 나스닥·ForexFactory 일정 모두 응답 없음")
            out.append(unconfirmed("일정", f"미국 {d.month}/{d.day}(현지) 경제지표", "", REASON_DAY))
    return out


# ---------- 나스닥에 발표치가 없을 때: 자동 속보 발송값 → 공식 출처 + 기사 (12/23 [2]) ----------
def flash_sent_rows(name: str, k: datetime, st: dict | None) -> list[dict] | None:
    """그 발표의 자동 속보가 게이트를 통과해 채널에 나갔으면 그때 값 [{label, actual, consensus, previous}]."""
    ev = ((((st or {}).get("days") or {}).get(k.date().isoformat()) or {}).get("events") or {}).get(k.isoformat()) or {}
    if ev.get("first") != "sent":
        return None
    for g in ev.get("sent_rows") or []:
        rows = [r for r in g.get("rows") or [] if r.get("actual")]
        if g.get("name") == name and rows:
            return rows
    return None


def _ff_label(row: dict, disp: str) -> str:
    """ForexFactory 제목 끝 'm/m'·'y/y' → 전월비·전년비. 미국 GDP 'q/q' 는 연율."""
    t = str(row.get("ff_title") or "")
    if disp == "미국 GDP":
        return "연율" if re.search(r"GDP q/q$", t) else ""
    m = re.search(r"([mqy]/[mqy])$", t)
    return SUFFIX.get(m.group(1), "") if m and disp in PAIR else ""


def backup_articles(items: list[dict], settings, hours: float) -> list[dict]:
    """공식 출처(노동부·BEA·BLS…) + 기사. 테스트에서는 conftest 가 막음."""
    from . import flash
    return flash.articles_for(items, settings, max_age_hours=hours)


def backup_fill(it: dict, disp: str, k: datetime, ff_rows: list[dict], now: datetime, settings=None,
                st: dict | None = None, articles_of=None, doubted: bool = False) -> tuple[dict | None, str]:
    """(발표 결과 dict | None, 설명). 1) 자동 속보 발송값(게이트 통과) 2) 공식 출처 + 기사, 행마다 서로 다른 출처 2곳 일치.
    doubted: 앞 출처의 값이 의심돼 다시 확인하는 중 → 실제치가 일정의 이전치와 같으면 공식 출처 + 다른 출처 1곳이 있어야 함."""
    from . import flash
    if st is None:
        st = flash.load_state()
    raw_rows = it.get("rows") or []

    def sched_of(rows):
        if it["name"] == CLAIMS:
            return [next((x for x in raw_rows if (x.get("event") == flash.CONT_EVENT) == (r.get("label") == flash.CONT)), {}) for r in rows]
        labs = [lab or _ff_label(x, disp) for x, lab in zip(raw_rows, _labels(it, disp, ff_rows))]
        if any(labs):                                       # 나스닥 행 순서와 표시 순서가 다름 → 전년비·전월비로 짝지음
            return [next((x for x, lab in zip(raw_rows, labs) if lab == r.get("label")), {}) for r in rows]
        return [raw_rows[i] if i < len(raw_rows) else {} for i in range(len(rows))]
    rows = flash_sent_rows(it["name"], k, st)
    how, note, confirmed = "자동 속보 발송값(게이트 통과)", "", []
    if rows is not None and (doubt := suspect(it["name"], rows, sched_of(rows))):
        rows, doubted, note = None, True, f"값 의심: {doubt} ({how}) → "       # 거기서 끝내지 않고 공식 출처 + 기사로 (안정화 사례 2)
    if rows is None:
        if it["name"] not in flash.INDICATORS:
            return None, note + "공식 출처·기사 대조 대상 아님"
        hours = max(2.0, (now - k).total_seconds() / 3600 + 1)
        arts = (articles_of or (lambda items: backup_articles(items, settings, hours)))([it]) or []
        official = [a for a in arts if a.get("official")]
        raw = it.get("rows") or []
        frows, _ = flash.rows_of(it, ff_rows, official)
        if it["name"] == CLAIMS:
            frows = [r for r in frows if not r["label"]]
        if len(frows) == 1 and not frows[0]["label"] and raw:
            frows[0]["label"] = _ff_label(raw[0], disp)
        have = {r["label"] for r in frows}
        if all(have) or disp == "미국 GDP":           # 공식 출처에만 있는 줄(BEA 전년비 등)도 대조해서 더함
            for a in official:
                if a.get("indicator") != it["name"]:
                    continue
                for lab, v in (a.get("values") or {}).items():
                    if lab and lab not in have:
                        frows.append({"label": lab, "actual": "", "consensus": "", "previous": "", "label_src": a["source"],
                                      "surprise": "", "extra": True})
                        have.add(lab)
        flash.fill_from_official(it, frows, arts)
        flash.fill_from_articles(it, frows, arts)
        srcs = flash.corroborate(it, frows, arts, True)
        main = [(r, ss) for r, ss in zip(frows, srcs) if not r.get("extra")]
        if not main or not all(r["actual"] and ss for r, ss in main):
            miss = [f"{r['label'] or disp} {'값 없음' if not r['actual'] else r['actual'] + ' 두 번째 출처 없음'}" for r, ss in main
                    if not (r["actual"] and ss)]
            return None, note + "공식 출처·기사 2곳 일치 없음 (" + "; ".join(miss) + f", 기사·공식 {len(arts)}건)"
        good = [(r, ss) for r, ss in zip(frows, srcs) if r["actual"] and ss]
        if len(good) > 1 and not all(r["label"] for r, _ in good):
            return None, note + "전년비·전월비 구분 못 함"
        rows = [r for r, _ in good]
        for r, ss in good:                                  # 공식 출처 값과 같고 다른 출처(나스닥 제외)도 같은 행
            names = {a["source"] for a in official if a.get("indicator") == it["name"]
                     and flash.same_value(str((a.get("values") or {}).get(r["label"]) or ""), r["actual"])}
            confirmed.append(bool(names) and bool(({r.get("filled_from"), *(r.get("filled_by") or []), *ss} - {None, "나스닥"}) - names))
        how = "출처 " + ", ".join(dict.fromkeys([r.get("filled_from") or "나스닥" for r in rows] + [s for _, ss in good for s in ss]))
    sched = sched_of(rows)
    doubt = suspect(it["name"], rows, sched, confirmed, doubted)                 # 이전치만 일정 값으로 바꿔 끼우면 틀렸을 수 있는 실제치가 남음 → 통째로 '확인 못 함'
    if doubt:
        return None, f"{note}값 의심: {doubt} ({how})"
    sanity = value_warnings(title(disp, k), rows, sched)
    order = PAIR.get(disp)
    if order and all(r.get("label") for r in rows):          # 표시 순서 고정 (전년비 → 전월비)
        rows = sorted(rows, key=lambda r: order.index(r["label"]) if r["label"] in order else 9)
    labels = [r.get("label") or "" for r in rows]
    item = {"name": it["name"], "kst": k,
            "rows": [{"actual": r["actual"], "consensus": r.get("consensus") or "", "previous": r.get("previous") or ""}
                     for r in rows]}
    if all(labels):
        item["_labels"] = labels
    lines, missing, sups = lines_for(item, ff_rows, k)
    if missing or not lines:
        return None, note + how + " → 줄 만들기 실패(구분 못 함)"
    return {"name": it["name"], "display": disp, "title": title(disp, k), "kst": k.isoformat(),
            "time": f"{k.month}/{k.day} {k:%H:%M}", "lines": lines, "reaction": "", "session": "", "surprise": sups,
            "actuals": [r["actual"] for r in rows], "fomc": False, "source": how, "sanity": sanity,
            "results": structured(it["name"], disp, k, rows, labels, how)}, note + how


PREV_RATIO_MAX = 3.0


def _mag(v: str) -> float | None:
    """'181K' → 181000, '1,671K' → 1671000, '0.3%' → 0.3."""
    v = str(v or "").strip()
    return _kval(v) if re.search(r"[KkMm]$", v) else num(v)


CHANGE_KIND = re.compile(r"비농업|ADP|무역수지|수지|재고|증감|고용|일자리|취업자|감원")     # 증감·수지 지표: 크기가 몇 배씩 달라도 정상


def is_level(name: str, *vals) -> bool:
    """수준 지표(실업수당 청구건수처럼 K·M 단위로 비슷한 크기가 이어지는 값)인가."""
    return not CHANGE_KIND.search(name) and any(re.search(r"\d\s?[KkMm]$", str(v or "").strip()) for v in vals)


def far_apart(a: float | None, b: float | None) -> bool:
    return bool(a and b) and max(abs(a), abs(b)) / min(abs(a), abs(b)) > PREV_RATIO_MAX


def suspect(name: str, rows: list[dict], sched: list[dict], confirmed=(), strict: bool = False) -> str:
    """본문에 쓰면 안 되는 값이면 이유, 아니면 '' (안정화 사례 2). rows·sched 는 같은 순서.
    1) 수준 지표의 실제·예상·이전 크기가 3배 넘게 차이 (신규와 계속 청구가 섞임)
    2) 실제치가 일정의 이전치인데 결과의 이전치는 다른 값 (이전치를 실제치로 잡음).
       이전치가 수정되고 실제치가 우연히 같은 정상 주도 이 모양 → confirmed[i](공식 출처 + 다른 출처 1곳이 같은 값)면 통과.
       strict(의심된 값을 다시 확인하는 중)면 이전치가 일정 값 그대로여도 confirmed 가 있어야 함."""
    for i, r in enumerate(rows):
        act, cons, prev = (r.get(f) or "" for f in ("actual", "consensus", "previous"))
        a, s = _mag(act), _mag((sched[i] if i < len(sched) else {}).get("previous"))
        if is_level(name, act):
            for what, v in (("예상", cons), ("이전", prev)):
                if far_apart(a, _mag(v)):
                    return f"실제 {act} · {what} {v} 크기가 3배 넘게 차이"
        if i < len(confirmed) and confirmed[i]:
            continue
        if "금리" not in name and a is not None and a == s:
            if prev and _mag(prev) != s:
                return f"실제 {act} 가 일정의 이전치와 같은데 결과의 이전치는 {prev}"
            if strict:
                return f"실제 {act} 가 일정의 이전치와 같은데 공식 출처로 확인 못 함"
    return ""


def _sched_rows(ff_rows: list[dict], start: datetime, now: datetime) -> dict[str, list[dict]]:
    """기간 안 ForexFactory 일정 {지표 이름: 행들}."""
    out: dict[str, list[dict]] = {}
    d = start.astimezone(econcal.ET).date()
    while ff_rows and d <= now.astimezone(econcal.ET).date():
        for it in econcal.parse_econ(ffcal.to_nasdaq_rows(ff_rows, d), econcal.econ_query_day(d)):
            if it.get("kst") and start < it["kst"] <= now:
                out.setdefault(it["name"], []).extend(it.get("rows") or [])
        d += timedelta(days=1)
    return out


def _bare(s: str) -> str:
    """지표 줄에서 시각·국기·괄호·기간을 뺀 글: '22:30 🇺🇸 미국 11월 근원 PCE 물가 (예상 0.2%)' → '미국 근원 PCE 물가'."""
    s = re.sub(r"\([^()]*\)", " ", s or "")
    s = re.sub(r"\d{1,2}/\d{1,2}|\d{1,2}:\d{2}|\d{1,2}월\s?\d{1,2}일(?:\s?주간)?|(?<!\d)\d{1,2}월|\d분기|[\U0001F1E6-\U0001F1FF•]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=1)
def _indicator_names() -> list[tuple[str, str]]:
    """[(표기, 지표 이름)] 긴 것부터. 미국 지표는 나라 이름을 뺀 표기도."""
    out: dict[str, str] = {}
    for name, disp in TARGETS.items():
        for s in (_bare(name), _bare(disp)):
            out.setdefault(s, name)
            if s.startswith("미국 "):
                out.setdefault(s[3:], name)
    out["신규 실업수당 청구"] = CLAIMS
    return sorted(out.items(), key=lambda x: -len(x[0]))


def indicators_in(line: str) -> set[str]:
    """글 한 줄에 나온 지표 이름들. 이름 전체로만 봄 ('PCE 물가'가 있다고 '근원 PCE 물가'가 있는 것은 아님)."""
    rest, out = _bare(line), set()
    for s, name in _indicator_names():
        rx = re.compile((r"" if s[:2] in ("미국", "한국", "중국", "유럽", "일본") else r"(?<![가-힣A-Za-z])(?<![가-힣] )") + re.escape(s))
        if rx.search(rest):
            out.add(name)
            rest = rx.sub("|", rest)
    return out


SECTION_KINDS = ("morning", "us_close", "us_pre")            # 발표 결과 섹션이 있는 종류
LEDGER_KINDS = ("morning", "early", "midday", "closing", "us_close", "us_pre")


def scheduled(snaps: list[dict], snap: dict, wide: bool = False) -> list[tuple[datetime, str]]:
    """앞 브리핑들(snaps) 일정에 있었고, 이 브리핑의 발표 결과 기간 안에 이미 발표된 핵심 지표 [(시각, 지표 이름)].
    기간 시작: 아침은 직전 국내 브리핑, 미국 마감·프리뷰는 그 세션 날짜(뉴욕) 0시 (us_collect 와 같음).
    wide: 핵심 지표만이 아니라 발표 결과 대상 전부, 10:00·12:30·마감도 (예정 발표 장부, 2027-01-01 [D]1)."""
    from .config import market_of
    now, kind = basis.as_of_dt(snap), snap.get("kind")
    if not now or kind not in (LEDGER_KINDS if wide else SECTION_KINDS):
        return []
    prior = [(basis.as_of_dt(s), s) for s in snaps if s and market_of(s.get("kind", "")) == market_of(kind) and "weekly" not in s.get("kind", "")]
    prior = [(at0, s) for at0, s in prior if at0 and at0 < now and not (s.get("kind") == kind and at0.date() == now.date())]
    if not prior:
        return []
    start = max(at0 for at0, _ in prior)
    if kind in ("us_close", "us_pre"):
        et = (snap.get("us_session") or {}).get("et_date")
        start = datetime.combine(date.fromisoformat(et) if et else now.astimezone(basis.ET).date(), dtime(0), basis.ET).astimezone(basis.KST)
    out: dict[str, tuple[datetime, str]] = {}
    for at0, s in prior:
        if at0 < start - timedelta(hours=30):
            continue
        lines = [(str(x), at0.date()) for k in ("today_events", "tonight_events", "tonight_us") for x in s.get(k) or []]
        lines += [(str(x), date.fromisoformat(d["date"])) for d in s.get("this_week_events") or [] for x in d.get("items") or []]
        last = None
        for line, day in lines:
            m = EVENT_AT.match(line)
            if not m or int(m["h"]) > 23 or "내일" in line[:4]:
                continue
            if m["md"]:
                day = last = basis.label_date(line, at0.date()) or day
            elif last and line in (s.get("tonight_us") or []):       # 앞 항목과 날짜가 같으면 시각만 적힘 (collect.tonight_us)
                day = last
            at = datetime.combine(day, dtime(int(m["h"]), int(m["m"])), basis.KST)
            if start < at < now - timedelta(minutes=10):
                for name in indicators_in(line):
                    if wide or KEY_RESULTS.search(name):
                        out[name] = (at, name)
    return sorted(out.values())


# ---------- 예정 발표 장부 (2027-01-01 [D]1) ----------
EARN_LINE = re.compile(r"(?P<name>[^\s()][^()]*?)\((?P<sym>[A-Z.]{1,6})\)\s실적 발표\s\((?P<when>새벽|저녁|미국 시간 미정)")
EARN_AT = {"새벽": dtime(6, 5), "저녁": dtime(21, 0), "미국 시간 미정": dtime(6, 5)}


def scheduled_earnings(snaps: list[dict], snap: dict) -> list[tuple[datetime, str]]:
    """앞 브리핑들의 일정에 있던 관심 실적 종목(econcal.EARN_NAMES) 가운데 직전 브리핑 이후 발표 시각이 지난 것 [(시각, '마이크론 실적')]."""
    now = basis.as_of_dt(snap)
    prior = [(at0, s) for s in snaps if s and (at0 := basis.as_of_dt(s)) and now and at0 < now]
    if not prior:
        return []
    start, out = max(at0 for at0, _ in prior), {}
    for at0, s in prior:
        rows = [(str(x), at0.date() + timedelta(days=n)) for k, n in (("today_events", 0), ("tonight_events", 0), ("tomorrow_events", 1)) for x in s.get(k) or []]
        rows += [(str(x), date.fromisoformat(d["date"])) for d in s.get("this_week_events") or [] for x in d.get("items") or []]
        for line, day in rows:
            m = EARN_LINE.search(line)
            if not m or m["sym"] not in econcal.EARN_NAMES:
                continue
            day = basis.label_date(line, at0.date()) or day
            if m["when"] == "미국 시간 미정":                  # 미국 날짜 하루가 다 지난 뒤로
                day += timedelta(days=1)
            at = datetime.combine(day, EARN_AT[m["when"]], basis.KST)
            if start < at <= now:
                out[m["sym"]] = (at, f"{econcal.EARN_NAMES[m['sym']]} 실적")
    return sorted(out.values())


def _covers(r: dict) -> set[str]:
    """발표 결과 항목 하나가 다루는 지표·실적 이름."""
    ttl = r.get("title") or r.get("display") or r.get("name") or ""
    return {r.get("name") or "", ttl} | set().union(*(indicators_in(x) for x in [ttl, *(r.get("lines") or [])]))


def settle(snap: dict, prior: list[dict] | None = None) -> None:
    """예정 발표 장부를 만들고 '확인 못 함'을 채널 본문에서 뺌 (국내·미국 공통).
    - snap['release_ledger']: 직전 브리핑 이후 예정이던 지표·관심 실적마다 {at, name, status: 결과|확인 못 함, reason}
    - 결과를 못 구한 항목은 snap['releases_hidden'] 과 검수 경고로만. 장부에 있는데 수집이 조용히 빠뜨린 것도 여기서 '확인 못 함'이 됨."""
    rels = snap.get("releases") or []
    ok, hidden = [r for r in rels if not r.get("unconfirmed")], list(snap.get("releases_hidden") or [])
    fresh = [r for r in rels if r.get("unconfirmed")]
    want = scheduled(prior or [], snap, wide=True) + scheduled_earnings(prior or [], snap)
    have = set().union(*(_covers(r) for r in ok + hidden + fresh))
    for at, name in want:
        if name not in have:
            fresh.append(unconfirmed(name, name if name.endswith("실적") else title(NAMES.get(name, name), at), f"{at.month}/{at.day} {at:%H:%M}",
                                     "앞 브리핑 일정에 있었는데 결과 수집에서 빠짐", earnings=name.endswith("실적")))
    if fresh:
        snap["release_warnings"] = list(dict.fromkeys(list(snap.get("release_warnings") or []) + [
            f"발표 결과 본문에서 뺌: {(r.get('lines') or [''])[0]}" + (f" ({r['time']} 발표)" if r.get("time") else "") for r in fresh]))
        snap["releases_hidden"] = hidden + fresh
    snap["releases"] = ok
    done, lost = set().union(*(_covers(r) for r in ok), set()), {n: r for r in snap.get("releases_hidden") or [] for n in _covers(r)}
    snap["release_ledger"] = [{"at": at.isoformat(), "name": name, "status": "결과" if name in done else "확인 못 함",
                               "reason": "" if name in done else (lost.get(name) or {}).get("reason", "")} for at, name in want]


def ledger_gaps(text: str, snap: dict) -> list[str]:
    """장부의 '결과' 항목이 글에 없으면 조용히 빠진 것 → 실패. ('확인 못 함'은 검수 경고에 이미 있음)"""
    said, text = indicators_in_text(text), re.sub(r"\([A-Z.]{1,6}\)", "", text)          # '오라클(ORCL) 실적' → '오라클 실적'
    return [f"예정 발표 장부: '{x['name']}' 결과가 글에 없음 → 결과 줄 넣기" for x in snap.get("release_ledger") or []
            if x["status"] == "결과" and x["name"] not in said and x["name"] not in text]


def indicators_in_text(text: str) -> set[str]:
    return set().union(*(indicators_in(ln) for ln in (text or "").splitlines() if ln.strip()), set())


# ---------- 이전 값 '(수정)' (2027-01-01 [D]4, 자동 속보와 같은 함수) ----------
HISTORY_DAYS = 45


def last_actuals(before: datetime, wanted: set[tuple[str, str]], folder=None) -> dict[tuple[str, str], str]:
    """{(지표, 라벨): 직전 발표 때 우리가 쓴 실제치}. 저장된 스냅샷의 구조화 결과에서 가까운 날부터."""
    import json
    from .config import DATA_DIR
    folder, out = folder or DATA_DIR / "snapshots", {}
    if not wanted or not folder.is_dir():
        return out
    first = (before - timedelta(days=HISTORY_DAYS)).date().isoformat()
    files = sorted((f for f in folder.glob("*.json") if first <= f.name[:10] <= before.date().isoformat() and f.stem.rsplit("_", 1)[-1] != "weekly"), reverse=True)
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8")
            rels = json.loads(raw).get("releases") or [] if '"results"' in raw else []
        except (OSError, ValueError):
            continue
        for x in (x for r in rels for x in r.get("results") or []):
            key = (x.get("indicator") or "", x.get("label") or "")
            at = str(x.get("released_at") or "")
            if key in wanted and key not in out and x.get("actual") and at and datetime.fromisoformat(at) < before - timedelta(days=2):
                out[key] = x["actual"]
        if wanted <= set(out):
            break
    return out


def is_revised(previous: str, last: str) -> bool:
    """이번 '이전' 값이 지난 발표 때 쓴 실제치와 다른가 (단위가 같을 때만)."""
    a, b = _mag(previous), _mag(last)
    unit = lambda v: re.sub(r"[-+\d.,\s]", "", str(v))                          # noqa: E731
    return a is not None and b is not None and unit(previous) == unit(last) and abs(a - b) > 1e-9


def mark_revised(rels: list[dict], last_of=None) -> list[str]:
    """결과 줄의 '이전 195K' → '이전 195K(수정)' [실제: 12/17 실업수당 193K→195K, 12/31 181K→182K]. 반환: 관리자에게 알릴 말."""
    notes = []
    for r in rels:
        rows = [x for x in r.get("results") or [] if x.get("previous") and x.get("released_at")]
        if r.get("unconfirmed") or not rows:
            continue
        last = (last_of or last_actuals)(datetime.fromisoformat(rows[0]["released_at"]), {(x["indicator"], x.get("label") or "") for x in rows})
        for x in rows:
            was = last.get((x["indicator"], x.get("label") or ""))
            if not was or not is_revised(x["previous"], was):
                continue
            x["previous_revised"] = was
            r["lines"] = [re.sub(rf"(이전 {re.escape(x['previous'])})(?![\d(])", r"\1(수정)", ln) for ln in r.get("lines") or []]
            notes.append(f"이전 값 수정: {r.get('title') or x['indicator']} {was}(지난 발표) → {x['previous']} → 본문에 '(수정)'")
    return notes


EVENT_AT = re.compile(r"^(?P<md>\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?\s*)?(?P<h>\d{1,2}):(?P<m>\d{2})(?!\d)")

KEY_RESULTS = re.compile(r"CPI|PCE|비농업 고용|실업률|미국 GDP|FOMC 금리 결정|신규 실업수당")     # 빠지면 경고할 핵심 지표


def structured(name: str, disp: str, k: datetime, rows: list[dict], labels: list[str], source: str) -> list[dict]:
    """발표 결과 한 건 = 줄마다 {indicator, period, label, actual, consensus, previous, released_at, source}.
    본문 줄·경고·불변 조건 검사는 모두 이 값을 근거로 한다 (안정화 D)."""
    m = re.search(r"(\d{1,2}월 \d{1,2}일 주간|\d{1,2}월|\d분기)", title(disp, k))
    return [{"indicator": name, "period": m.group(1) if m else "", "label": lab or "", "actual": r.get("actual") or "",
             "consensus": r.get("consensus") or "", "previous": r.get("previous") or "", "released_at": k.isoformat(),
             "source": r.get("filled_from") or source} for r, lab in zip(rows, labels)]


def result_warnings(rels: list[dict], ff_rows: list[dict], start: datetime, now: datetime, targets=None) -> list[str]:
    """구조화 결과 전체를 일정과 대조 (어느 경로로 채웠든 같은 검사):
    1) 실제치가 일정의 이전치와 같음 2) 실제·예상·이전 크기가 3배 넘게 차이 3) 그날 일정의 핵심 지표 결과가 없음 4) 두 값에 라벨 없음."""
    out, sched = [], _sched_rows(ff_rows, start, now)
    for r in rels:
        rows, ttl = r.get("results") or [], r.get("title") or r.get("name", "")
        for x in rows:
            what = f"{ttl}{' ' + x['label'] if x['label'] else ''}"
            vals = {n: _mag(x[f]) for n, f in (("실제치", "actual"), ("예상치", "consensus"), ("이전치", "previous"))}
            a = vals.pop("실제치")
            for n, v in vals.items():
                if a and v and max(abs(a), abs(v)) / min(abs(a), abs(v)) > PREV_RATIO_MAX:
                    out.append(f"발표 결과 이상: {what} {n} {x['consensus' if n == '예상치' else 'previous']} 와 실제치 "
                               f"{x['actual']} 의 크기가 3배 넘게 차이 → 직접 확인")
            same = [s for s in sched.get(r.get("name"), []) if not (s.get("label") and x["label"]) or s["label"] == x["label"]]
            # 결과의 이전치가 바뀐 값이면 suspect() 가 이미 '확인 못 함'으로 돌림. 여기 남는 것은 가를 근거가 없는 경우 → 경고
            if x["actual"] and any(_norm(s.get("previous")) == _norm(x["actual"]) for s in same) and "금리" not in ttl:
                out.append(f"발표 결과 확인 필요: {what} 실제치 {x['actual']} 가 일정의 이전치와 똑같음 "
                           "(이전치를 실제치로 잡았을 수 있음) → 직접 확인")
        if len(rows) > 1 and not all(x["label"] for x in rows):
            out.append(f"발표 결과 이상: {ttl} 값 {len(rows)}개에 라벨(전년비·전월비) 없음 → 직접 확인")
    have = {r.get("name") for r in rels if not r.get("unconfirmed")}
    for name in sched:
        if KEY_RESULTS.search(name) and name not in have and (targets is None or name in targets):
            out.append(f"핵심 지표 결과 없음: {name} - 그날 일정에 있었는데 결과를 못 구함 → 직접 확인")
    return out


def _norm(v) -> str:
    return str(v or "").replace(",", "").strip()


def value_warnings(ttl: str, rows: list[dict], sched: list[dict]) -> list[str]:
    """12/24 긴급 [2]: 실제치·이전치 혼동 의심 경고.
    - 이전치가 실제치의 3배를 넘음 (계속 청구 1,671K 가 신규 청구 이전치로 [실제: 12/24 아침 '181K · 예상 190K · 이전 1671K'])
    - 실제치가 그날 일정의 이전치와 똑같음 (이전치가 실제치로 잡혔을 수 있음)
    rows: 본문에 쓸 행, sched: 일정(나스닥·ForexFactory) 원래 행 (같은 순서)."""
    out = []
    for i, r in enumerate(rows):
        a, p = _mag(r.get("actual")), _mag(r.get("previous"))
        sp = (sched[i] if i < len(sched) else {}).get("previous") or ""
        if a and p and abs(a) > 0 and abs(p) / abs(a) > PREV_RATIO_MAX:
            out.append(f"발표 결과 이상: {ttl} 이전치 {r['previous']} 가 실제치 {r['actual']} 의 3배 넘음 → 직접 확인")
        if r.get("actual") and sp and str(r["actual"]).replace(",", "") == str(sp).replace(",", ""):
            out.append(f"발표 결과 확인 필요: {ttl} 실제치 {r['actual']} 가 일정의 이전치와 똑같음 (이전치를 실제치로 잡았을 수 있음) → 직접 확인")
    return out


def wants_reaction(name: str, sups: list[str]) -> bool:
    """시장 반응 줄: 핵심 지표(FOMC·미국 CPI·고용)이거나 예상과 다를 때만 (예상 부합 일반 지표엔 원인처럼 읽혀서 안 붙임)."""
    return name in CORE or any(s in ("예상 상회", "예상 하회") for s in sups)


def collect(settings, now: datetime, errors: list[str], get=None, ff_fetch=None, bars_of=None,
            texts_of=None, state=None, daily_of=None, surprise_of=None, start: datetime | None = None,
            reactions_on: bool = True, extra_targets: dict | None = None,
            articles_of=None) -> tuple[list[dict], list[str]]:
    """(이번 브리핑에 넣을 발표 결과 [{name, title, time, lines, reaction, ...}], 검수 메시지용 경고)
    발표치를 못 구한 지표는 채널 본문에서 빼고 경고로만.
    start: 기간 시작(기본은 직전 브리핑 수집 시각). reactions_on=False: 시장 반응·점도표 기사 없이 결과 줄만 (주간 브리핑 돌아보기)."""
    start = start or window_start(now, settings)
    targets = {**TARGETS, **(extra_targets or {})}
    tol = ((getattr(settings, "raw", {}) or {}).get("release_flash") or {}).get("surprise_tolerance") or {}
    TOLERANCE.update({k: float(v) for k, v in tol.items()})          # 아침 브리핑도 같은 허용 범위
    base_get = get or (lambda u, d: econcal._get(u, d))
    ff_fetch = ff_fetch or ffcal.fetch
    texts_of = texts_of or (lambda qs: news_texts(qs, settings))
    items: dict[tuple, dict] = {}
    econ_failed: list[date] = []
    et_start = start.astimezone(econcal.ET).date()
    et_end = now.astimezone(econcal.ET).date()
    # 날짜별 나스닥 요청을 먼저 동시에 받아 둠 (주간 돌아보기는 7일치: 순서대로면 예산 60초를 넘음, 12/13)
    wdays = [et_start - timedelta(days=1) + timedelta(days=i) for i in range((et_end - et_start).days + 2)]
    wdays = [x for x in wdays if x.weekday() < 5]
    got = econcal.fetch_many([(econcal.ECON_URL, econcal.econ_query_day(x)) for x in wdays if x >= et_start]
                             + [(econcal.EARN_URL, x) for x in wdays], get=base_get)

    def get(url, day):
        v = got.get((url, day))
        if isinstance(v, Exception):
            raise v
        return v if v is not None else base_get(url, day)
    d = et_start
    while d <= et_end:
        if d.weekday() >= 5:            # 주말은 지표 없음: 나스닥 빈 응답 재시도(약 15초)를 피함 (주간 돌아보기는 7일 범위)
            d += timedelta(days=1)
            continue
        try:
            qd = econcal.econ_query_day(d)
            for it in econcal.parse_econ(get(econcal.ECON_URL, qd), qd):
                if it["name"] in targets and it.get("kst") and start < it["kst"] <= now:
                    items.setdefault((it["name"], it["kst"]), it)
        except Exception as e:  # noqa: BLE001
            errors.append(f"발표 결과 일정 {d}: {type(e).__name__}: {e}")
            econ_failed.append(d)
        d += timedelta(days=1)
    cal = getattr(settings, "raw", {}).get("calendar", {}) if isinstance(getattr(settings, "raw", None), dict) else {}
    try:
        earn, earn_warns = earnings_results(start, now, errors, get, surprise_of, texts_of,
                                            float((cal or {}).get("earnings_min_market_cap_billion", 100)),
                                            int((cal or {}).get("earnings_per_day", 6)))
    except Exception as e:  # noqa: BLE001
        errors.append(f"실적 결과: {type(e).__name__}: {e}")
        earn, earn_warns = [], []
    try:
        ff_rows = ff_fetch() or []
    except Exception:  # noqa: BLE001
        ff_rows = []
    st = None

    def fill(it, disp, k, doubted=False):
        nonlocal st
        if st is None:
            from . import flash
            st = flash.load_state()
        return backup_fill(it, disp, k, ff_rows, now, settings, st, articles_of, doubted)
    gap_warns: list[str] = []
    gaps = schedule_gaps(econ_failed, ff_rows, targets, start, now, {k[0] for k in items}, fill, gap_warns)
    # 12/24 긴급 [2]: 나스닥 응답은 왔는데 그날 일정(ForexFactory)에 있던 대상 지표가 빠졌으면 '결과 확인 못 함'
    # [실제: 사용자 전달 12/24 아침 - 12/23 22:30 근원 PCE 결과가 아예 빠짐]
    ok_days = [x for x in wdays if x >= et_start and x not in econ_failed]
    gaps += schedule_gaps(ok_days, ff_rows, targets, start, now, {k[0] for k in items} | {g["name"] for g in gaps},
                          fill, gap_warns, why_missing="나스닥 일정에 그 지표 없음", whole_day=False)
    for g in gaps:
        gap_warns += g.pop("sanity", None) or []
    if not items:
        return earn + gaps, list(dict.fromkeys(earn_warns + gap_warns + result_warnings(gaps, ff_rows, start, now, targets)))
    out, warns, reactions, ff_sched = [], [], {}, _sched_rows(ff_rows, start, now)
    for it in sorted(items.values(), key=lambda i: i["kst"]):
        disp, k = targets[it["name"]], it["kst"]
        when = f"{k.month}/{k.day} {k:%H:%M}"
        note = fill_from_news(it, disp, k, texts_of)
        if note:
            warns.append(f"발표 결과 확인 필요: {note}")
        lines, missing, sups = lines_for(it, ff_rows, k)
        if not missing and any(not r.get("actual") for r in it.get("rows") or []):
            warns.append(f"발표치 일부 수집 실패: {title(disp, k)} ({when} 발표) - 확인된 값만 본문에")
        # 12/18 [H1]: 조용히 빼지 않고 '결과 확인 못 함(이유)' 줄로 남김 (관리자 경고도 유지)
        if missing and all(r.get("actual") for r in it.get("rows") or []):
            warns.append(f"전년비·전월비 구분 못 함: {title(disp, k)} ({when} 발표) - ForexFactory·크기 추정 모두 실패 → 본문에서 뺌, 직접 확인")
            out.append(unconfirmed(it["name"], title(disp, k), when, "전년비·전월비 구분 못 함"))
            continue
        if missing:
            got, why = fill(it, disp, k)                  # 12/23 [2]: 자동 속보 발송값·공식 출처 + 기사
            if got:
                warns.append(f"발표 결과 {got['title']}: 나스닥 일정에 발표치 없음 → {why}")
                warns += got.pop("sanity", None) or []
                out.append(got)
                continue
            warns.append(f"발표치 수집 실패: {title(disp, k)} ({when} 발표) - 나스닥 일정 미갱신, 기사 2곳 일치 없음"
                         + (f", {why}" if why else "") + " → 본문에서 뺌")
            out.append(unconfirmed(it["name"], title(disp, k), when, REASON_SOURCES))
            continue
        labs = _labels(it, disp, ff_rows)
        lab_of = lambda s: s.get("label") or _ff_label(s, disp)                            # noqa: E731 - 전월비 일정 값을 전년비 줄에 대지 않게
        near = [next((s for s in ff_sched.get(it["name"], []) if not (lab_of(s) and lab) or lab_of(s) == lab), {}) for lab in labs]
        doubt = suspect(it["name"], it.get("rows") or [], near)
        if doubt:                                         # 안정화 사례 2: 뒤바뀐 값은 본문에 쓰지 않고 관리자에게만
            # 실제치를 비우고 이전치를 일정 값으로 바꾼 복사본으로 공식 출처 + 기사를 한 번 확인 (이전치가 수정된 정상 주를 살림)
            again = [{**r, "actual": "", "previous": s.get("previous") or ("" if is_level(it["name"], r.get("actual")) else r.get("previous") or ""),
                      **({"label": lab} if lab else {}), **({"ff_title": s["ff_title"]} if s.get("ff_title") else {})}
                     for r, s, lab in zip(it.get("rows") or [], near, labs)]
            got, why = fill({**it, "rows": again}, disp, k, True)
            if got:
                warns.append(f"발표 결과 값 의심: {title(disp, k)} ({when} 발표) - 나스닥 {doubt} → 다시 확인한 값을 본문에: {why}")
                warns += got.pop("sanity", None) or []
                out.append(got)
                continue
            warns.append(f"발표 결과 값 의심: {title(disp, k)} ({when} 발표) - {doubt}, {why} → 본문에서 뺌, 직접 확인")
            out.append(unconfirmed(it["name"], title(disp, k), when, REASON_SOURCES))
            continue
        extra = []
        if it["name"] == FOMC and reactions_on:
            dots, src = dots_from_news(texts_of(["FOMC 점도표", "점도표 내년 말 금리"]))
            if dots:
                extra.append(dots)
                warns.append(f"발표 결과 확인 필요: {src}")
        rx, day_rx = "", ""
        if reactions_on and wants_reaction(it["name"], sups):
            if k not in reactions:     # 자동 속보 ② 저장값이 있으면 그대로, 없으면 지금 계산
                reactions[k] = (stored_reaction(k, state) or reaction(k, now, bars_of),
                                session_reaction(k, now, daily_of))
            rx, day_rx = reactions[k]
        out.append({"name": it["name"], "display": disp, "title": title(disp, k), "kst": k.isoformat(), "time": when,
                    "lines": lines + extra, "reaction": rx, "session": day_rx, "surprise": sups,
                    "actuals": [r.get("actual") for r in it.get("rows") or [] if r.get("actual")],
                    "fomc": it["name"] == FOMC,
                    "results": [x for x in structured(it["name"], disp, k, it.get("rows") or [],
                                                      _labels(it, disp, ff_rows), "나스닥") if x["actual"]]})
    # 같은 시각 발표가 여럿이면 시장 반응 줄은 마지막 하나에만
    out += earn + gaps
    warns += earn_warns + gap_warns
    for key in ("reaction", "session"):
        seen = set()
        for r in reversed(out):
            if r[key] in seen:
                r[key] = ""
            elif r[key]:
                seen.add(r[key])
    return out, list(dict.fromkeys(warns + result_warnings(out, ff_rows, start, now, targets)))


def replay_text(settings, when: str) -> str:
    """CLI releasecheck: 그 시각(KST) 브리핑의 발표 결과 섹션을 지금 데이터로 재현 (시장 반응 없이)."""
    from zoneinfo import ZoneInfo
    now = datetime.fromisoformat(when.replace(" ", "T")).replace(tzinfo=ZoneInfo("Asia/Seoul"))
    errors: list[str] = []
    start = window_start(now, settings)
    rels, warns = collect(settings, now, errors, start=start, reactions_on=False)
    out = [f"📢 발표 결과 재현 ({start:%m/%d %H:%M} ~ {now:%m/%d %H:%M} KST, 시장 반응 제외)"]
    out += section_lines(rels) or ["(항목 없음)"]
    out += [f"⚠️ {w}" for w in warns] + [f"※ 수집 오류: {e}" for e in errors]
    return "\n".join(out)


def body_line(ln: str) -> str:
    """예전 스냅샷에 저장된 ', 나스닥 일정 1.56달러' 구절을 뺀 본문 줄 (사용자 지시 2026-12-25)."""
    return re.sub(r",\s?나스닥\s?(?:실적\s?)?일정\s?-?[\d.,]+\s?달러", "", ln)


def body_lines(r: dict) -> list[str]:
    return [body_line(ln) for ln in r.get("lines") or []]


def section_lines(rels: list[dict]) -> list[str]:
    """템플릿 작성기용 '📢 발표 결과' 본문 줄."""
    out = []
    for r in rels:
        out += [f"• {ln} ({r['time']} 발표)" if i == 0 and r.get("time") else f"• {ln}" for i, ln in enumerate(body_lines(r))]
        for key in ("reaction", "session"):
            if r.get(key):
                out.append(f"• {r[key]}")
    return out


ADVICE = re.compile(
    r"(?:코스피|코스닥|국내\s*증시|증시|지수|주가)[^.\n]{0,12}?(?:오를|내릴|상승할|하락할|반등할|밀릴)\s*(?:것|전망|가능성)|"
    r"(?:오를|내릴|상승할|하락할)\s*것으로|매수\s*기회|매도\s*기회|저가\s*매수|사\s*볼\s*만|사야|팔아야|비중\s*(?:확대|축소)|"
    r"(?:상승|하락|강세|약세)[^.,·\n]{0,6}?(?:예상됩니다|전망됩니다|점쳐집니다)")
NUM_TOKEN = re.compile(r"[-+]?\d+(?:[.,]\d+)*")
STRIP = re.compile(r"\d{1,2}:\d{2}|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?|나스닥100|10년물|S&P500|100\s*선물")


def _numset(texts: list[str]) -> set[str]:
    out = set()
    for t in texts:
        for m in NUM_TOKEN.findall(STRIP.sub(" ", t)):
            out.add(m.lstrip("+-").replace(",", ""))
    return out


def check(text: str, snap: dict) -> list[str]:
    """'📢 발표 결과' 섹션: 전망·권유 표현 금지, DATA 에 없는 숫자 금지(발표치를 지어내지 않게)."""
    rels = snap.get("releases") or []
    pre = []
    if re.search(r"발표치\s?수집\s?(?:전|실패)", text):
        pre.append("발표 결과: '발표치 수집 전/실패'는 채널 본문에 쓰지 않음 (검수 메시지 경고로만)")
    lines, inside = [], False
    for line in text.splitlines():
        st = line.strip()
        if not st:
            continue
        if not st.startswith(("•", "-", "·")):
            inside = "발표 결과" in st
            if inside:
                lines.append(st)
            continue
        if inside:
            lines.append(st)
    if UNCONFIRMED in text:
        pre.append(f"발표 결과: '{UNCONFIRMED}'은 채널 본문에 쓰지 않음 (검수 메시지 경고로만) → 줄 빼기")
    fails = pre + missing_releases(text, rels) + ledger_gaps(text, snap)
    fails += phrases.fails(text, ("source_state",))[:1]          # 12/23 [2]: 출처 내부 사정은 검수 DM 에만
    if not lines:
        return fails
    arrows = [l for l in lines[1:] if re.search(r"[🔺🔽🔼🔻]", l) and "반응" not in l]
    if arrows:
        fails.append(f"발표 결과: 지표 값에 등락 화살표 금지 '{arrows[0][:40]}'")
    bad = [l for l in lines if ADVICE.search(l)]
    if bad:
        fails.append(f"발표 결과: 전망·권유 표현 금지 '{bad[0][:50]}'")
    news_txt = [f"{n.get('title', '')} {n.get('summary', '')} {n.get('description', '')}"
                for n in snap.get("releases_news") or []]
    allowed = _numset([ln for r in rels for ln in r.get("lines", [])] + [r.get("reaction", "") for r in rels] + [r.get("session", "") for r in rels]
                      + [r.get("time", "") for r in rels] + news_txt)
    extra = sorted(_numset(lines[1:]) - allowed - {"0"})
    if extra:
        fails.append(f"발표 결과: DATA 에 없는 숫자 {', '.join(extra[:5])}")
    fails += label_fails(lines[1:], rels)
    return fails


def missing_releases(text: str, rels: list[dict]) -> list[str]:
    """12/18 [H1] 게이트: DATA releases 의 모든 결과 줄이 본문에 있어야 통과."""
    out = []
    for r in rels:
        ttl = r.get("title") or r.get("display") or r.get("name", "")
        head = (r.get("lines") or [""])[0].split(":")[0].strip()
        if r.get("unconfirmed"):                          # 2027-01-01 [D]1: '확인 못 함'은 본문에 쓰지 않음 (검수 경고로만)
            continue
        if ttl and ttl not in text and (not head or head not in text):
            out.append(f"발표 결과 누락: '{ttl}' (결과 줄) - 직전 브리핑 이후 발표된 항목은 결과 줄이 있어야 함")
    return out


def label_fails(lines: list[str], rels: list[dict]) -> list[str]:
    """두 줄 지표(CPI 등)는 값마다 전년비·전월비 라벨 필수 (12/11: 아침 초안에 '-0.1% · 3.7%'만 나옴)."""
    out = []
    for r in rels:
        pair, acts = PAIR.get(r.get("display", "")), r.get("actuals") or []
        if not pair or len(acts) < 2:
            continue
        for ln in lines:
            if all(value_token(a, ln) for a in acts) and not all(lab in ln for lab in pair):
                out.append(f"발표 결과: {r.get('title', r.get('display'))} 값에 {'·'.join(pair)} 라벨 없음 '{ln[:50]}'")
                break
    return out


def value_token(v: str, line: str) -> bool:
    n = num(v)
    return n is not None and any(abs(float(m) - n) < 1e-9 for m in re.findall(r"-?\d+\.\d+", line))


def _distinct_rows(rows: list[dict]) -> list[dict]:
    """예상·이전이 똑같은 행(나스닥+보조 캘린더 중복 등)은 하나로, 예상·이전이 모두 빈 행(성명 등)은 뺌."""
    out, seen = [], set()
    for r in rows:
        k = (r.get("consensus", ""), r.get("previous", ""), r.get("label", ""))
        if (r.get("consensus") or r.get("previous")) and k not in seen:
            seen.add(k)
            out.append(r)
    return out


def _same(r: dict) -> bool:
    return bool(r.get("consensus")) and r.get("consensus") == r.get("previous")


def _row_text(lab: str, r: dict, drop_forecast: bool = False) -> str:
    """행 하나 '전년비 예상 3.8%·이전 3.7%'. drop_forecast(모든 행이 예상=이전)면 '전년비 이전 3.7%' (12/14 [D])."""
    vals = "·".join(x for x in ((f"예상 {r['consensus']}" if r.get("consensus") and not drop_forecast else ""),
                                (f"이전 {r['previous']}" if r.get("previous") else "")) if x)
    return f"{lab} {vals}".strip()


def _all_same(pairs) -> bool:
    """모든 행이 예상=이전 → 예상칸에 이전치가 복사된 것으로 봄. 한 행이라도 다르면 예상은 진짜 예상치
    (예: CPI 전년비 예상 3.7%=이전 3.7%, 전월비 예상 -0.1%≠이전 0.4% → 둘 다 유지)."""
    return bool(pairs) and all(_same(r) for _, r in pairs)


def _pairs_text(pairs) -> str:
    drop = _all_same(pairs)
    return ", ".join(_row_text(l, r, drop) for l, r in pairs)


def _mark_same(it: dict, pairs) -> None:
    it["same_forecast_previous"] = _all_same(pairs)
    if it["same_forecast_previous"]:
        it["same_value"] = "·".join(f"{l} {r['consensus']}" for l, r in pairs)
    else:
        it.pop("same_value", None)


def label_calendar(items: list[dict], ff_rows: list[dict]) -> None:
    """여러 행 지표에 행마다 기준을 붙이고 순서 고정 (12/10: 날마다 '예상 -0.1%·3.7%' / '3.7%·-0.1%'로 바뀜,
    12/13: PPI·소매판매·ECB 가 '예상 -0.2%, 이전 6.5%·0.3%'처럼 짝이 사라진 채 나감).
    '22:30 🇺🇸 미국 소비자물가지수(CPI) (전년비 예상 3.7%·이전 3.7%, 전월비 예상 -0.1%·이전 0.4%)'.
    - 행 이름으로 구분되는 지표(ECB 예금금리·기준금리)는 행 라벨 사용. 일부만 알면 예금금리 한 값만.
    - 기준을 끝내 모르면 합친 숫자 없이 이름·시각만 (12/17 [G]4) + it['calendar_warning'] (검수 경고)."""
    for it in items:
        rows = _distinct_rows(it.get("rows") or [])
        if len(rows) < 2:
            continue
        when = it["kst"].strftime("%H:%M ") if it.get("kst") else ""
        head = f"{when}{it.get('flag', '')} {it['name']}"
        tail = econcal.TIME_VARIES if it.get("time_varies") else ""
        named = [r.get("label", "") for r in rows]
        if any(named):
            if all(named) and len(set(named)) == len(named):
                pairs = list(zip(named, rows))
            else:
                dep = [r for r in rows if r.get("label") == "예금금리"]
                pairs = [("예금금리", dep[0])] if dep else []
            if pairs:
                it["text"] = f"{head} ({_pairs_text(pairs)})".strip() + tail
                it["labels"] = [l for l, _ in pairs]
                _mark_same(it, pairs)
                continue
        disp = CAL_DISP.get(it.get("name", ""))
        labels = _labels(dict(it, rows=rows), disp, ff_rows) if disp and len(rows) == 2 else [""] * len(rows)
        if not all(labels):
            # 12/17 [G]4: 본문엔 이름·시각만 ('(값 구분 확인 필요)' 안 붙임), 관리자 경고는 그대로
            it["text"] = head.strip() + tail
            it["labels"] = []
            raw = " / ".join(f"{r.get('event', '')} 예상 {r.get('consensus') or '-'} 이전 {r.get('previous') or '-'}"
                             for r in rows)
            it["calendar_warning"] = f"일정 기준(전년비·전월비 등) 모름 → 값 생략: {it['name']} [원본 {raw}]"
            continue
        order = PAIR.get(disp, tuple(labels))
        pairs = sorted(zip(labels, rows), key=lambda x: order.index(x[0]) if x[0] in order else 9)
        it["text"] = f"{head} ({_pairs_text(pairs)})".strip() + tail
        it["labels"] = [lab for lab, _ in pairs]
        _mark_same(it, pairs)
