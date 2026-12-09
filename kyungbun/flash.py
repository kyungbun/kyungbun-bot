"""🚨 주요 지표 자동 속보 (2026-12-09 요청).

① 숫자 속보: 발표 1~3분 뒤 발표치·예상치·이전치·서프라이즈 방향 (템플릿만, AI 문장 없음). 1·2등급.
② 시장 반응: 발표 15분 뒤 발표 직전 대비 나스닥100 선물(%), 미국 10년물(bp), 달러인덱스(%) 또는 원/달러(원). 1등급만.
③ 과거 사례: 데이터 조사 뒤 결정 (이 모듈에는 없음).

검증 게이트 (하나라도 실패하면 자동 발송 대신 검수 요청으로):
 G1 출처 2곳 일치: 나스닥 발표치 + 발표 뒤 나온 기사(같은 기준 기간·같은 값) 1곳 이상, 또는 기사끼리 2곳
 G2 범위 점검: 예상치와의 차이가 지표별 기준(range_limit)을 넘으면 보류
 G3 기간 일치: 기사에 같은 기준 기간('11월')이 있어야 인정, 두 줄 지표(전년비·전월비)는 구분을 알아야 함
 G4 금지 표현: 예측·권유 표현, '수집 전/실패'
 G5 숫자 대조: 본문 숫자가 수집 값과 1:1
안전장치: /autopause·/autoresume, 하루 최대 발송 수, ② 시점에 발표치를 다시 받아 다르면 정정 초안(검수 요청).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import releases
from .config import DATA_DIR
from .sources import econcal

STATE_FILE = DATA_DIR / "flash_state.json"

# econcal 한국어 이름 → (표시 이름, 기사 검색어, 기사 관련성 단어)
INDICATORS = {
    "미국 FOMC 금리 결정": ("FOMC 기준금리", ["FOMC 기준금리", "연준 기준금리 결정"], r"FOMC|연준|기준금리"),
    "미국 소비자물가지수(CPI)": ("미국 CPI", ["미국 소비자물가", "미국 CPI"], r"소비자물가|CPI"),
    "미국 근원 소비자물가지수(CPI)": ("미국 근원 CPI", ["미국 근원 소비자물가", "근원 CPI"], r"근원"),
    "미국 비농업 고용": ("미국 비농업 고용", ["미국 비농업 고용", "미국 고용보고서"], r"비농업|고용"),
    "미국 실업률": ("미국 실업률", ["미국 실업률"], r"실업률"),
    "한국은행 기준금리 결정": ("한국은행 기준금리", ["한국은행 기준금리 결정", "금통위 기준금리"], r"한국은행|한은|금통위|기준금리"),
    "미국 신규 실업수당 청구건수": ("미국 신규 실업수당 청구건수", ["미국 신규 실업수당 청구"], r"실업수당"),
    "미국 PCE 물가": ("미국 PCE 물가", ["미국 PCE 물가"], r"PCE|개인소비지출"),
    "미국 근원 PCE 물가": ("미국 근원 PCE 물가", ["미국 근원 PCE"], r"근원\s?PCE|근원 개인소비지출"),
    "미국 GDP": ("미국 GDP", ["미국 GDP 성장률"], r"GDP|성장률"),
    "한국 소비자물가지수": ("한국 CPI", ["소비자물가 통계청", "한국 소비자물가"], r"소비자물가"),
}
RATE_DECISIONS = {"미국 FOMC 금리 결정", "한국은행 기준금리 결정"}

DEFAULTS = {
    "enabled": True,
    "start_at": "2026-12-10T12:00:00+09:00",          # 2등급 시작
    "start_at_tier1": "release",                     # 1등급: 발표 시각 기준 (12/10 요청, 이전엔 날짜 03:50)
    "quiet_hours": [0, 7],                            # 00:00~07:00 자동 속보는 무음 발송
    "tier1": ["미국 FOMC 금리 결정", "미국 소비자물가지수(CPI)", "미국 근원 소비자물가지수(CPI)", "미국 비농업 고용",
              "미국 실업률", "한국은행 기준금리 결정"],
    "tier2": ["미국 신규 실업수당 청구건수", "미국 PCE 물가", "미국 근원 PCE 물가", "미국 GDP", "한국 소비자물가지수"],
    "max_per_day": 10,
    "first_check_minutes": 0,        # 발표 정각부터 확인 (12/10 요청)
    "wait_minutes": 6,               # 이때까지 G1(출처 2곳)이 안 맞으면 검수 요청으로
    "reaction_minutes": 15,
    "history_auto": False,           # (예전 키, 안 씀) → history_mode
    "history_mode": "off",           # ③ 과거 사례: off / review(검수 요청) / auto(채널 자동). 미국 CPI 전년비만
    # G2: 예상치와 차이가 이보다 크면 보류 (% 지표는 %p, 고용·청구건수는 천 명)
    "range_limit": {"FOMC 기준금리": 0.5, "한국은행 기준금리": 0.5, "미국 CPI": 0.5, "미국 근원 CPI": 0.5,
                    "미국 실업률": 0.4, "미국 비농업 고용": 250, "미국 신규 실업수당 청구건수": 60,
                    "미국 PCE 물가": 0.5, "미국 근원 PCE 물가": 0.5, "미국 GDP": 2.0, "한국 CPI": 1.0},
}

# 두 줄 지표 구분용 (releases._labels 가 ForexFactory 제목으로 전년비·전월비를 맞춤)
releases.FF_BASE.update({"미국 PCE 물가": r"^PCE Price Index ", "미국 근원 PCE 물가": r"^Core PCE Price Index ",
                         "한국 CPI": r"^CPI ", "미국 GDP": r"^(?:Advance |Prelim |Final )?GDP "})
releases.PAIR.update({"미국 PCE 물가": ("전년비", "전월비"), "미국 근원 PCE 물가": ("전년비", "전월비"),
                      "한국 CPI": ("전년비", "전월비")})
MONTHLY = {"미국 CPI", "미국 근원 CPI", "미국 비농업 고용", "미국 실업률", "미국 PCE 물가", "미국 근원 PCE 물가", "한국 CPI"}


def cfg(settings) -> dict:
    raw = (getattr(settings, "raw", {}) or {}).get("release_flash") or {}
    out = {**DEFAULTS, **raw}
    out["range_limit"] = {**DEFAULTS["range_limit"], **(raw.get("range_limit") or {})}
    return out


def tier(name: str, c: dict) -> int:
    return 1 if name in c["tier1"] else 2 if name in c["tier2"] else 0


# ---------- 상태 ----------
def load_state(path: Path | None = None) -> dict:
    p = path or STATE_FILE
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st.setdefault("paused", False)
    st.setdefault("days", {})
    return st


def save_state(st: dict, path: Path | None = None) -> None:
    p = path or STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    days = dict(sorted(st.get("days", {}).items())[-14:])          # 최근 2주만
    p.write_text(json.dumps({**st, "days": days}, ensure_ascii=False, indent=1), encoding="utf-8")


def day_state(st: dict, day: date) -> dict:
    d = st["days"].setdefault(day.isoformat(), {})
    d.setdefault("count", 0)
    d.setdefault("events", {})
    return d


# ---------- 기간·이름 ----------
def period(disp: str, kst: datetime) -> str:
    """기준 기간: 월간 지표는 전달('11월'). 금리 결정·주간·분기 지표는 ''."""
    if disp in MONTHLY:
        return f"{(kst.month - 2) % 12 + 1}월"
    return ""


def name_with_period(disp: str, kst: datetime) -> str:
    per = period(disp, kst)
    if not per:
        return disp
    country, rest = disp.split(" ", 1)
    return f"{country} {per} {rest}"


# ---------- 숫자 ----------
def _fnum(s) -> float | None:
    return releases.num(str(s)) if s not in (None, "") else None


def _is_count(v: str) -> bool:
    return bool(re.search(r"\d\s*[KkMm]\b", v or ""))


def _count_value(v: str) -> int | None:
    """'64K' → 64000, '1.2M' → 1200000."""
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*([KkMm])", v or "")
    if not m:
        return None
    return int(round(float(m.group(1)) * (1000 if m.group(2).lower() == "k" else 1_000_000)))


def count_forms(n: int) -> list[str]:
    """기사 표기 후보: 64000 → ['64,000', '6만4000', '6만4천', '6만 4000', '6만 4천', '6.4만']."""
    a = abs(n)
    man, rest = divmod(a, 10000)
    out = [f"{a:,}"]
    if man:
        if rest:
            chun, r2 = divmod(rest, 1000)
            out += [f"{man}만{rest}", f"{man}만 {rest}"]
            if not r2:
                out += [f"{man}만{chun}천", f"{man}만 {chun}천"]
            if rest % 1000 == 0:
                out.append(f"{a / 10000:g}만")
        else:
            out.append(f"{man}만")
    elif a >= 1000 and a % 1000 == 0:
        out.append(f"{a // 1000}천")
    return out


def value_in(text: str, value: str, rate_decision: bool = False) -> bool:
    """기사 문장에 같은 값이 있나. % 값은 숫자 크기로(3.70%=3.7%), 금리 결정은 '3.50~3.75%'의 위끝도 인정.
    고용·청구건수(64K)는 한국어 표기(6만4천 명 등)로."""
    if _is_count(value):
        n = _count_value(value)
        return n is not None and any(re.search(rf"(?<![\d.,]){re.escape(f)}(?![\d,])", text) for f in count_forms(n))
    v = _fnum(value)
    if v is None:
        return False
    for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s?%", text):
        if abs(float(m.group(1)) - v) < 1e-9:
            return True
    if rate_decision:
        for m in releases.FOMC_RX.finditer(text):
            if abs(float(m.group(2)) - v) < 1e-9:
                return True
    return False


def same_value(a: str, b: str) -> bool:
    """'4.25%' = '4.250%', '-6K' = '-6.0K' (부호까지)."""
    if _is_count(a) or _is_count(b):
        x, y = _count_value(a), _count_value(b)
        return x is not None and x == y
    x, y = _fnum(a), _fnum(b)
    return x is not None and y is not None and abs(x - y) < 1e-9


def gap(a: str, c: str) -> float | None:
    """예상치와의 차이 (% 지표는 %p, 고용 등은 천 명)."""
    if _is_count(a) or _is_count(c):
        x, y = _count_value(a), _count_value(c)
        return abs(x - y) / 1000 if x is not None and y is not None else None
    x, y = _fnum(a), _fnum(c)
    return abs(x - y) if x is not None and y is not None else None


# ---------- 평가 ----------
FORBIDDEN = re.compile(r"오를\s*것|내릴\s*것|상승할\s*것|하락할\s*것|오를\s*전망|내릴\s*전망|매수|매도|사야|팔아야|"
                       r"전망됩니다|예상됩니다|점쳐|기대됩니다|발표치\s?수집\s?(?:전|실패)|수집\s?전")


def rows_of(item: dict, ff_rows: list[dict]) -> tuple[list[dict], bool]:
    """[{label, actual, consensus, previous, surprise}], 두 줄인데 구분을 아는가."""
    disp = INDICATORS[item["name"]][0]
    raw = item.get("rows") or []
    labels = releases._labels(item, disp, ff_rows) if len(raw) >= 2 else [""] * len(raw)
    out = []
    for r, lab in zip(raw, labels):
        a = (r.get("actual") or "").strip()
        out.append({"label": lab, "actual": a, "consensus": (r.get("consensus") or "").strip(),
                    "previous": (r.get("previous") or "").strip(),
                    "surprise": releases.surprise(a, r.get("consensus") or "") if a else ""})
    order = releases.PAIR.get(disp)
    if order and all(x["label"] for x in out):
        out.sort(key=lambda x: order.index(x["label"]) if x["label"] in order else 9)
    return out, len(raw) < 2 or all(labels)


def fill_from_official(item: dict, rows: list[dict], articles: list[dict]) -> None:
    """나스닥 발표치가 아직 비었으면 공식 출처 값으로 채움 (그 행은 공식 출처 + 기사 1곳 이상이어야 G1 통과)."""
    for a in articles:
        if not a.get("official") or a.get("indicator") != item["name"]:
            continue
        for r in rows:
            v = (a.get("values") or {}).get(r["label"])
            if not r["actual"] and v:
                r["actual"], r["filled_from"] = v, a["source"]
                r["surprise"] = releases.surprise(v, r["consensus"])


# 나스닥·공식 출처가 비었을 때 기사 2곳(서로 다른 언론사)이 같은 값이면 그 값으로 (12/10 요청: G1 = 서로 다른 2곳 일치)
_YOY = r"(?:전년\s?(?:동월|동기|같은\s?달)?\s?(?:대비|比)|전년비|1년\s?전(?:보다|대비))[^\d\n%]{0,10}?(-?\d+\.\d)\s?%"
_MOM = r"(?:전월\s?(?:대비|比)|전월비|한\s?달\s?전(?:보다|대비))[^\d\n%]{0,10}?(-?\d+\.\d)\s?%"
ART_VALUE = {   # 표시 이름 → {라벨: (정규식, 값 그룹)}
    "FOMC 기준금리": {"": (re.compile(r"(\d\.\d{2})\s?[~∼\-]\s?(\d\.\d{2})\s?%"), 2)},     # 범위의 상단
    "미국 CPI": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 근원 CPI": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 실업률": {"": (re.compile(r"실업률[^\d\n%]{0,8}?(\d\.\d)\s?%"), 1)},
}


def _fresh_articles(item: dict, articles: list[dict]) -> list[tuple[str, str]]:
    """발표 뒤 나온, 지표 단어·같은 기준 기간이 든 기사 [(언론사, 제목+요약)] (공식 출처 제외)."""
    disp, _, rx = INDICATORS[item["name"]]
    per = period(disp, item["kst"])
    after = item["kst"].timestamp() - 60
    out = []
    for a in articles:
        t = f"{a.get('title', '')} {a.get('summary', '')}"
        if a.get("official") or (a.get("published_ts") or 0) < after or not re.search(rx, t) or (per and per not in t):
            continue
        out.append((a.get("source") or t[:15], t))
    return out


def fill_from_articles(item: dict, rows: list[dict], articles: list[dict]) -> None:
    """빈 발표치를 기사 2곳 이상(서로 다른 언론사) 일치 값으로. 값이 갈리면 채우지 않음.
    헤드라인 CPI 는 바로 앞 20자에 '근원'이 없는 값만, 근원 CPI 는 '근원'이 있는 값만."""
    disp = INDICATORS[item["name"]][0]
    specs = ART_VALUE.get(disp)
    if not specs or all(r["actual"] for r in rows):
        return
    texts = _fresh_articles(item, articles)
    for r in rows:
        spec = specs.get(r["label"])
        if r["actual"] or not spec:
            continue
        rx, grp = spec
        seen: dict[str, set[str]] = {}
        for src, t in texts:
            for m in rx.finditer(t):
                near = t[max(0, m.start() - 20): m.start() + 4]
                if disp == "미국 근원 CPI" and "근원" not in near:
                    continue
                if disp == "미국 CPI" and "근원" in near:
                    continue
                seen.setdefault(m.group(grp), set()).add(src)
        ok = {v: s for v, s in seen.items() if len(s) >= 2}
        if len(ok) == 1:
            v, s = next(iter(ok.items()))
            r["actual"], r["filled_from"], r["filled_by"] = f"{v}%", sorted(s)[0], sorted(s)
            r["surprise"] = releases.surprise(r["actual"], r["consensus"])


def corroborate(item: dict, rows: list[dict], articles: list[dict]) -> list[list[str]]:
    """행마다 같은 값을 쓴 기사 언론사들 (발표 뒤 발행, 지표 단어·기준 기간 포함)."""
    disp, _, rx = INDICATORS[item["name"]]
    per = period(disp, item["kst"])
    after = item["kst"].timestamp() - 60
    out = []
    for r in rows:
        srcs = []
        for a in articles:
            t = f"{a.get('title', '')} {a.get('summary', '')}"
            if a.get("official"):                                      # 공식 출처: 지표·기간을 이미 확인한 값으로 대조
                if a.get("indicator") not in (None, item["name"]):
                    continue
                v = (a.get("values") or {}).get(r["label"])
                if v and r["actual"] and same_value(v, r["actual"]) and a["source"] not in srcs \
                        and a["source"] != r.get("filled_from"):
                    srcs.append(a["source"])
                continue
            if (a.get("published_ts") or 0) < after or not re.search(rx, t):
                continue
            if per and per not in t:                                   # G3: 같은 기준 기간
                continue
            if r["actual"] and value_in(t, r["actual"], item["name"] in RATE_DECISIONS):
                s = a.get("source") or t[:15]
                if s not in srcs and s != r.get("filled_from"):
                    srcs.append(s)
        out.append(srcs)
    return out


def _row_text(disp_name: str, r: dict, rate: bool = False) -> str:
    if disp_name == "FOMC 기준금리":          # 미국 기준금리는 범위로: '4.00~4.25%(상단 기준 0.25%p 인상)' (12/10 요청)
        return releases._fomc_line({**r, "consensus": r.get("consensus") or "", "previous": r.get("previous") or ""})
    head = f"{disp_name}({r['label']})" if r["label"] else disp_name
    tail = r["surprise"]
    if rate and _fnum(r["actual"]) is not None and _fnum(r["previous"]) is not None:
        a, p = _fnum(r["actual"]), _fnum(r["previous"])
        move = "동결" if a == p else "인상" if a > p else "인하"
        tail = ", ".join(x for x in (move, tail) if x)
    return (f"{head} {r['actual']}" + (f" · 예상 {r['consensus']}" if r["consensus"] else "")
            + (f" · 이전 {r['previous']}" if r["previous"] else "") + (f" → {tail}" if tail else ""))


def render(group: list[dict], extra: list[str] | None = None) -> str:
    """① 숫자 속보 본문 (템플릿만)."""
    k = group[0]["item"]["kst"]
    lines = []
    for g in group:
        it = g["item"]
        name = name_with_period(INDICATORS[it["name"]][0], k)
        for r in g["rows"]:
            if r["actual"]:
                lines.append(_row_text(name, r, it["name"] in RATE_DECISIONS))
    body = [f"🚨 {ln}" for ln in lines] + [f"• {x}" for x in extra or []]
    first = ["나스닥 경제지표 일정"] if any(r["actual"] and not r.get("filled_from") for g in group for r in g["rows"]) else []
    first += sorted({r["filled_from"] for g in group for r in g["rows"] if r.get("filled_from")})
    srcs = [s for s in dict.fromkeys(s for g in group for ss in g.get("sources", []) for s in ss) if s not in first]
    shown = list(dict.fromkeys(first + srcs[:2]))
    shown.sort(key=lambda s: s not in OFFICIAL_NAMES)                     # 공식 출처(연준 성명·BLS 등) 맨 앞
    body.append(f"({k.month}/{k.day} {k:%H:%M} 발표 · 출처: {', '.join(shown)})")
    return "\n".join(body)


def gates(group: list[dict], text: str, c: dict, now: datetime) -> tuple[list[tuple[str, bool, str]], bool]:
    """([(G, 통과, 설명)], 기다리면 G1 이 맞을 수 있나)."""
    res, pending = [], False
    # G1
    miss = []
    for g in group:
        disp = INDICATORS[g["item"]["name"]][0]
        for r, ss in zip(g["rows"], g["sources"]):
            lab = f" {r['label']}" if r["label"] else ""
            if not r["actual"]:
                miss.append(f"{disp}{lab} 발표치 없음 (나스닥·공식 출처 없음, 기사 2곳 일치 없음)")
            elif len(ss) < 1:
                first = r.get("filled_from") or "나스닥"
                miss.append(f"{disp}{lab} {r['actual']}: 두 번째 출처(공식·기사) 없음 ({first} 1곳뿐)")
    if miss:
        k = group[0]["item"]["kst"]
        pending = now < k + timedelta(minutes=c["wait_minutes"])
        res.append(("G1", False, "; ".join(miss)))
    else:
        res.append(("G1", True, "; ".join(f"{INDICATORS[g['item']['name']][0]}{' ' + r['label'] if r['label'] else ''} {r['actual']}: {r.get('filled_from') or '나스닥'} + {', '.join(ss)}"
                                          for g in group for r, ss in zip(g["rows"], g["sources"]))))
    # G2
    bad, notes = [], []
    for g in group:
        disp = INDICATORS[g["item"]["name"]][0]
        lim = c["range_limit"].get(disp)
        for r in g["rows"]:
            d = gap(r["actual"], r["consensus"]) if r["actual"] and r["consensus"] else None
            if d is None:      # 12/10: 발표치가 비었는데 '예상치 없음'으로 표시됐음 → 무엇이 없는지 구분
                why = "발표치 없음" if not r["actual"] else "예상치 없음"
                notes.append(f"{disp}{' ' + r['label'] if r['label'] else ''} {why}(비교 못 함)")
            elif lim is not None and d > lim:
                bad.append(f"{disp} {r['label']} 발표 {r['actual']} vs 예상 {r['consensus']} (차이 {d:g}, 기준 {lim:g})")
    res.append(("G2", not bad, "; ".join(bad) if bad else ("범위 안" + (f" ({'; '.join(notes)})" if notes else ""))))
    # G3
    bad = [INDICATORS[g["item"]["name"]][0] for g in group if not g["labels_ok"]]
    per = period(INDICATORS[group[0]["item"]["name"]][0], group[0]["item"]["kst"])
    res.append(("G3", not bad, f"전년비·전월비 구분 정보 없음: {', '.join(bad)}" if bad else
                f"기준 기간 {per or '해당 없음'} · 기사도 같은 기간만 인정"))
    # G4
    m = FORBIDDEN.search(text) or releases.ADVICE.search(text)
    res.append(("G4", not m, f"금지 표현 '{m.group()}'" if m else "없음"))
    # G5
    k = group[0]["item"]["kst"]
    allowed = releases._numset([f"{r['actual']} {r['consensus']} {r['previous']}" for g in group for r in g["rows"]]
                               + [f"{k.month}/{k.day} {k:%H:%M}", per] + list(group[0].get("extra_nums", []))
                               + [releases._fomc_line(r) for g in group for r in g["rows"]
                                  if INDICATORS[g["item"]["name"]][0] == "FOMC 기준금리" and r["actual"]])
    extra = sorted(releases._numset([text]) - allowed - {"0"})
    res.append(("G5", not extra, f"수집 값에 없는 숫자 {', '.join(extra)}" if extra else "본문 숫자 = 수집 값"))
    return res, pending


def log_check(ev: dict, k: datetime, now: datetime, res: dict, articles: list[dict]) -> None:
    """06:40 보고용 기록: 확인할 때마다 게이트 결과(발표 뒤 몇 분), 출처가 처음 잡힌 시각."""
    mins = round((now - k).total_seconds() / 60, 1)
    ev.setdefault("checks", []).append({"min": mins, "gates": {g: ok for g, ok, _ in res["gates"]},
                                        "why": {g: w for g, ok, w in res["gates"] if not ok}})
    seen = ev.setdefault("seen", {})
    for a in articles:
        src = a.get("source") or "?"
        if src not in seen and (a.get("published_ts") or 0) >= k.timestamp() - 60:
            seen[src] = {"seen_min": mins, "published_min": round(((a.get("published_ts") or 0) - k.timestamp()) / 60, 1),
                         "official": bool(a.get("official")), "title": (a.get("title") or "")[:60]}


def timeline_text(ev: dict, k: datetime) -> str:
    """게이트별 처음 통과(발표 뒤 분)와 출처가 잡힌 시각."""
    checks = ev.get("checks") or []
    lines = ["⏱ 게이트 통과 시각 (발표 뒤):"]
    for g in ("G1", "G2", "G3", "G4", "G5"):
        first = next((c["min"] for c in checks if c["gates"].get(g)), None)
        lines.append(f"  {g}: " + (f"{first:g}분" if first is not None else
                                   f"통과 못 함 (마지막 확인 {checks[-1]['min']:g}분)" if checks else "확인 없음"))
    seen = ev.get("seen") or {}
    if seen:
        lines.append("⏱ 출처가 잡힌 시각 (발표 뒤, 잡힘/기사 발행):")
        for src, v in sorted(seen.items(), key=lambda x: x[1]["seen_min"]):
            lines.append(f"  {'[공식] ' if v['official'] else ''}{src}: {v['seen_min']:g}분 / {v['published_min']:g}분")
    else:
        lines.append("⏱ 발표 뒤 잡힌 공식 출처·기사 없음")
    return "\n".join(lines)


def gate_report(title: str, res: list[tuple[str, bool, str]]) -> str:
    return title + "\n" + "\n".join(f"{'✅' if ok else '🚫'} {g}: {why}" for g, ok, why in res)


def evaluate(items: list[dict], now: datetime, c: dict, ff_rows: list[dict], articles: list[dict],
             extra: list[str] | None = None) -> dict:
    """같은 시각 발표 묶음 → {"text", "gates", "pending", "ok", "group"}."""
    group = []
    for it in items:
        rows, labels_ok = rows_of(it, ff_rows)
        fill_from_official(it, rows, articles)          # 1순위: 공식 출처 (FOMC 연준 성명, CPI·고용 BLS …)
        fill_from_articles(it, rows, articles)          # 그래도 비면: 기사 2곳 일치
        group.append({"item": it, "rows": rows, "labels_ok": labels_ok, "sources": corroborate(it, rows, articles)})
    if group:
        group[0]["extra_nums"] = list(extra or [])
    rows_ok = [g for g in group if any(r["actual"] for r in g["rows"])]
    text = render(rows_ok or group, extra) if rows_ok else ""
    res, pending = gates(group, text, c, now)
    others_ok = all(ok for g, ok, _ in res if g != "G1")
    return {"text": text, "gates": res, "pending": pending and others_ok,
            "ok": all(ok for _, ok, _ in res), "group": group}


# ---------- ② 시장 반응 ----------
def reaction_symbols(items: list[dict]) -> tuple:
    kr = any(it["name"] == "한국은행 기준금리 결정" or it.get("flag") == "🇰🇷" for it in items)
    fx = ("KRW=X", "원/달러", "원") if kr else ("DX-Y.NYB", "달러인덱스", "%")
    return (("NQ=F", "나스닥100 선물", "%"), ("^TNX", "미국 10년물", "bp"), fx)


PRE_MINUTES = 1        # 발표 이 분 전부터 '발표 직전 시세'를 내부 저장 (12/10: 자동 속보는 발표 정각부터, ② 기준값은 미리)


def pre_due(items: list[dict], now: datetime, c: dict, st: dict) -> list[datetime]:
    """지금 '발표 직전 시세'를 저장할 발표 시각들 (발표 PRE_MINUTES 분 전 ~ 발표 전, 아직 저장 안 한 것)."""
    out = set()
    for it in items:
        k, t = it["kst"], tier(it["name"], c)
        if t and k >= start_of(c, t) and k - timedelta(minutes=PRE_MINUTES) <= now < k:
            if "pre" not in (day_state(st, k.date())["events"].get(k.isoformat()) or {}):
                out.add(k)
    return sorted(out)


def pre_prices(items: list[dict], now: datetime, bars_of) -> dict:
    """{종목: 지금 가격} - 발표 직전 시세 (채널에 안 보냄, ② 계산 기준값으로만)."""
    from .sources import yahoo
    out = {}
    for sym, _, _ in reaction_symbols(items) + (("KRW=X", "원/달러", "원"), ("DX-Y.NYB", "달러인덱스", "%")):
        if sym in out:
            continue
        try:
            v = yahoo.price_at(bars_of(sym), now.timestamp() + 1, max_gap=20 * 60)
        except Exception:  # noqa: BLE001
            v = None
        if v is not None:
            out[sym] = v
    return out


def reaction_text(items: list[dict], now: datetime, bars_of, pre: dict | None = None) -> tuple[str, list[str]]:
    """'📊 미국 11월 CPI 발표 15분 뒤 (22:30 직전 → 22:45)\n• 나스닥100 선물 -0.45% · ...' 와 못 구한 항목.
    pre: 발표 1분 전에 저장한 {종목: 가격} - 분봉에서 발표 직전 값을 못 찾으면 이것을 씀."""
    from .sources import yahoo
    k = items[0]["kst"]
    parts, missing = [], []
    for sym, label, unit in reaction_symbols(items):
        try:
            bars = bars_of(sym)
        except Exception:  # noqa: BLE001
            missing.append(label)
            continue
        before = yahoo.price_at(bars, k.timestamp(), max_gap=20 * 60)
        if before is None and pre and pre.get(sym) is not None:
            before = float(pre[sym])
        after = yahoo.price_at(bars, now.timestamp() + 1, max_gap=20 * 60)
        if before is None or after is None:
            missing.append(label)
            continue
        d = after - before
        parts.append(f"{label} {d * 100:+.1f}bp" if unit == "bp" else
                     f"{label} {d / before * 100:+.2f}%" if unit == "%" else f"{label} {d:+.2f}원")
    if not parts:
        return "", missing
    names = " · ".join(dict.fromkeys(name_with_period(INDICATORS[it["name"]][0], k) for it in items))
    mins = int(round((now - k).total_seconds() / 60))
    return (f"📊 {names} 발표 {mins}분 뒤 시장 (발표 직전 {k:%H:%M} → {now:%H:%M})\n• " + " · ".join(parts)), missing


def reaction_gates(text: str, nums: list[str]) -> list[tuple[str, bool, str]]:
    m = FORBIDDEN.search(text) or releases.ADVICE.search(text) or re.search(r"때문|영향|여파|탓|덕분|반영", text)
    res = [("G4", not m, f"금지·해석 표현 '{m.group()}'" if m else "숫자 사실만")]
    extra = sorted(releases._numset([text]) - releases._numset(nums) - {"0"})
    res.append(("G5", not extra, f"계산값에 없는 숫자 {', '.join(extra)}" if extra else "본문 숫자 = 계산 값"))
    return res


# ---------- 일정 ----------
def schedule(now: datetime, get=None) -> list[dict]:
    """지금 앞뒤 미국 동부 날짜의 대상 지표 일정 (발표치 포함)."""
    get = get or econcal._get
    out, seen = [], set()
    et = now.astimezone(econcal.ET).date()
    for d in (et - timedelta(days=1), et):
        qd = econcal.econ_query_day(d)
        for it in econcal.parse_econ(get(econcal.ECON_URL, qd), qd):
            if it["name"] in INDICATORS and it.get("kst") and (it["name"], it["kst"]) not in seen:
                seen.add((it["name"], it["kst"]))
                out.append(it)
    return out


RELEASE = "release"          # 시작 설정값: 날짜 대신 '발표 시각 기준' (12/10 요청: 발표 정각부터 확인)
EPOCH = datetime(2000, 1, 1, tzinfo=econcal.KST)


def start_of(c: dict, t: int) -> datetime:
    """등급별로 켜지는 날짜. 'release' 면 제한 없음 (각 발표를 발표 시각부터 처리)."""
    v = (c.get("start_at_tier1") or c["start_at"]) if t == 1 else c["start_at"]
    return EPOCH if str(v) == RELEASE else datetime.fromisoformat(v)


def start_text(c: dict) -> str:
    """'시작: 1등급 발표 시각 기준 · 2등급 12/10 12:00'."""
    def one(t):
        s = start_of(c, t)
        return "발표 시각 기준" if s == EPOCH else f"{s:%m/%d %H:%M}"
    return f"시작: 1등급 {one(1)} · 2등급 {one(2)}"


def first_start(c: dict) -> datetime:
    return min(start_of(c, 1), start_of(c, 2))


def quiet(now: datetime, c: dict) -> bool:
    """00:00~07:00: 채널 자동 속보를 무음(disable_notification)으로, 실패하면 검수 요청 대신 아침 브리핑으로."""
    a, b = c.get("quiet_hours") or [0, 7]
    return a <= now.hour < b


def due_groups(items: list[dict], now: datetime, c: dict, st: dict) -> list[list[dict]]:
    """지금 처리할 발표 묶음 (같은 시각끼리). 시작 시각 이전·등급 밖·이미 처리한 것 제외."""
    groups: dict[datetime, list] = {}
    for it in items:
        k = it["kst"]
        t = tier(it["name"], c)
        if not t or k < start_of(c, t):
            continue
        if not (k + timedelta(minutes=c["first_check_minutes"]) <= now <= k + timedelta(minutes=c["reaction_minutes"] + 10)):
            continue
        groups.setdefault(k, []).append(it)
    out = []
    for k, g in sorted(groups.items()):
        ev = day_state(st, k.date())["events"].get(k.isoformat()) or {}
        if ev.get("done"):
            continue
        out.append(sorted(g, key=lambda i: c["tier1"].index(i["name"]) if i["name"] in c["tier1"] else 99))
    return out


def articles_for(items: list[dict], settings, search=None, max_age_hours: float = 2) -> list[dict]:
    """발표 직후 기사: 구글 뉴스(제목) + 네이버(요약, 키 있을 때)."""
    from .sources import experts, news
    qs = [q for it in items for q in INDICATORS[it["name"]][1]]
    out = official_sources([it for it in items if it.get("kst")], bls_key=getattr(settings, "bls_api_key", "")) \
        if search is None else []
    for q in dict.fromkeys(qs):
        try:
            for r in (search or news.search)(q, max_age_hours):
                out.append({"source": r.get("source", ""), "title": r.get("title", ""), "summary": r.get("summary", ""),
                            "published_ts": r.get("published_ts")})
        except Exception:  # noqa: BLE001
            pass
        if search is None and getattr(settings, "naver_client_id", ""):
            try:
                data = experts.search(q, settings.naver_client_id, settings.naver_client_secret, 20)
                for it in data.get("items", []):
                    out.append({"source": experts.press_name(it.get("originallink") or it.get("link", "")),
                                "title": experts.clean_text(it.get("title")), "summary": experts.clean_text(it.get("description")),
                                "published_ts": experts._parse_ts(it.get("pubDate", ""))})
            except Exception:  # noqa: BLE001
                pass
    return out


FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
FED_PAGE = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{d:%Y%m%d}a.htm"
OFFICIAL_NAMES = {"연준 성명", "BLS", "미국 노동부", "한국은행"}
# 동결 "…rate at 3-3/4 to 4 percent", 변경 "…rate by 1/4 percentage point to 4 to 4-1/4 percent" (12/9 성명 [실제])
FED_RANGE = re.compile(r"target range for the federal funds rate (?:at|(?:by [^,.]{0,40}?point )?to) (\d+(?:-\d/\d)?|\d/\d) to (\d+(?:-\d/\d)?|\d/\d) percent")


def _frac(s: str) -> float:
    """'3-3/4' → 3.75, '4' → 4.0, '1/4' → 0.25."""
    whole, _, frac = s.partition("-") if "/" in s and "-" in s else ((s, "", "") if "/" not in s else ("0", "", s))
    v = float(whole)
    if frac:
        n, d = frac.split("/")
        v += int(n) / int(d)
    return v


def fed_statement_range(text: str) -> tuple[float, float] | None:
    m = FED_RANGE.search(re.sub(r"\s+", " ", text))
    return (_frac(m.group(1)), _frac(m.group(2))) if m else None


def official_sources(items: list[dict], get_text=None, post_json=None, get_bytes=None, bls_key: str = "") -> list[dict]:
    """공식 발표 기관 값 (기사와 같은 꼴 + values): FOMC → 연준 성명, CPI·고용 → BLS, 실업수당 → 미국 노동부(DOL),
    한국은행 금리 → 한국은행 보도자료. 접속·해석이 안 되면 빠짐 (그때는 기사로 두 번째 출처 확인)."""
    import requests
    from email.utils import parsedate_to_datetime
    ua = {"User-Agent": "Mozilla/5.0"}
    # 연준 서버는 charset 없이 text/html 을 줘 requests 가 latin-1 로 읽음 → 좁은 공백(U+202F)이 깨짐. 바이트를 UTF-8 로
    get_text = get_text or (lambda url: requests.get(url, headers=ua, timeout=15).content.decode("utf-8", "replace"))
    get_bytes = get_bytes or (lambda url: requests.get(url, headers=ua, timeout=20).content)
    post_json = post_json or (lambda url, body: requests.post(url, json=body, headers=ua, timeout=20).json())
    out = []
    bls_items = [it for it in items if it["name"] in BLS_SERIES]
    bls_res = None
    if bls_items:
        try:
            bls_res = bls_fetch(bls_items, post_json, bls_key)
        except Exception:  # noqa: BLE001
            bls_res = None
    for it in items:
        try:
            if it["name"] in BLS_SERIES:
                src = bls_source(it, res=bls_res) if bls_res else None
                out += [src] if src else []
            elif it["name"] == "미국 신규 실업수당 청구건수":
                src = dol_source(it, get_bytes)
                out += [src] if src else []
            elif it["name"] == "한국은행 기준금리 결정":
                src = bok_source(it, get_text)
                out += [src] if src else []
        except Exception:  # noqa: BLE001 - 공식 출처가 안 되면 기사 기준
            pass
        if it["name"] != "미국 FOMC 금리 결정":
            continue
        # 1) 성명 주소는 날짜로 정해져 있음 (미국 동부 결정일): RSS 갱신을 기다리지 않고 바로
        try:
            page = get_text(FED_PAGE.format(d=it["kst"].astimezone(econcal.ET).date()))
            rng = fed_statement_range(re.sub(r"<[^>]+>", " ", page or ""))
        except Exception:  # noqa: BLE001
            rng = None
        if rng:
            out.append(_fed_source(it, rng, it["kst"].timestamp()))
            continue
        try:
            feed = get_text(FED_FEED)
        except Exception:  # noqa: BLE001
            continue
        for block in re.findall(r"<item>(.*?)</item>", feed, flags=re.S):
            if "FOMC statement" not in block:
                continue
            link = re.search(r"<link>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</link>", block, flags=re.S)
            pub = re.search(r"<pubDate>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</pubDate>", block, flags=re.S)
            if not link or not pub:
                continue
            ts = parsedate_to_datetime(pub.group(1).strip()).timestamp()
            if abs(ts - it["kst"].timestamp()) > 30 * 60:               # 이번 회의 성명만
                continue
            try:
                rng = fed_statement_range(re.sub(r"<[^>]+>", " ", get_text(link.group(1).strip())))
            except Exception:  # noqa: BLE001
                rng = None
            if rng:
                out.append(_fed_source(it, rng, ts))
            break
    return out


# ---------- BLS (CPI·고용) ----------
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_SERIES = {   # 지표 → {라벨: (시리즈, 계산)}
    "미국 소비자물가지수(CPI)": {"전년비": ("CUUR0000SA0", "yoy"), "전월비": ("CUSR0000SA0", "mom")},
    "미국 근원 소비자물가지수(CPI)": {"전년비": ("CUUR0000SA0L1E", "yoy"), "전월비": ("CUSR0000SA0L1E", "mom")},
    "미국 실업률": {"": ("LNS14000000", "level")},
    "미국 비농업 고용": {"": ("CES0000000001", "diff_k")},
}


def _bls_calc(data: list[dict], how: str, period: tuple[int, int]) -> str | None:
    """BLS 시리즈 값 → 발표 형식. 최신 값이 기대한 기간(연, 월)이 아니면 None (아직 갱신 전)."""
    vals = {(int(d["year"]), int(d["period"][1:])): float(d["value"]) for d in data
            if str(d.get("period", "")).startswith("M") and d.get("period") != "M13" and d.get("value") not in (None, "-")}
    if not vals or max(vals) != period:
        return None
    y, m = period
    cur = vals[period]
    prev = vals.get((y, m - 1) if m > 1 else (y - 1, 12))
    if how == "level":
        return f"{cur:.1f}%"
    if how == "yoy":
        base = vals.get((y - 1, m))
        return f"{(cur / base - 1) * 100:.1f}%" if base else None
    if how == "mom":
        return f"{(cur / prev - 1) * 100:.1f}%" if prev else None
    if how == "diff_k":
        return f"{int(round(cur - prev))}K" if prev is not None else None
    return None


BLS_URL_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_LIMIT = {False: 25, True: 500}      # 하루 요청 한도: 키 없음(v1) 25회, 무료 등록 키(v2) 500회 (BLS API FAQ)
BLS_RESERVE = 3                         # 한도 직전 이만큼은 남겨 둠 (/sourcecheck 등)
BLS_USAGE_FILE = DATA_DIR / "bls_usage.json"


def _bls_day() -> str:
    return datetime.now(econcal.ET).date().isoformat()        # 하루 기준: 미국 동부 날짜 (BLS 서버 기준 추정)


def bls_usage() -> dict:
    try:
        u = json.loads(BLS_USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        u = {}
    return u if u.get("date") == _bls_day() else {"date": _bls_day(), "count": 0, "limited": False}


def bls_count(limited: bool = False) -> dict:
    u = bls_usage()
    u["count"] += 1
    u["limited"] = u.get("limited") or limited
    BLS_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    BLS_USAGE_FILE.write_text(json.dumps(u), encoding="utf-8")
    return u


def bls_fetch(items: list[dict], post_json, key: str = "") -> dict | None:
    """묶음 안 BLS 지표를 한 번의 요청으로 (CPI+근원 CPI = 1회). 한도 직전이면 요청하지 않음 → 기사 기준."""
    u = bls_usage()
    if u.get("limited") or u["count"] >= BLS_LIMIT[bool(key)] - BLS_RESERVE:
        return None
    series, years = set(), set()
    for it in items:
        k = it["kst"].astimezone(econcal.ET)
        y = k.year if k.month > 1 else k.year - 1
        years |= {y - 1, y}
        series |= {s for s, _ in BLS_SERIES[it["name"]].values()}
    body = {"seriesid": sorted(series), "startyear": str(min(years)), "endyear": str(max(years))}
    if key:
        body["registrationkey"] = key
    res = post_json(BLS_URL_V2 if key else BLS_URL, body)
    msg = " ".join(map(str, (res or {}).get("message") or []))
    bls_count(limited="threshold" in msg.lower())
    return res


def bls_source(it: dict, post_json=None, res: dict | None = None) -> dict | None:
    k = it["kst"].astimezone(econcal.ET)
    period = (k.year, k.month - 1) if k.month > 1 else (k.year - 1, 12)
    spec = BLS_SERIES[it["name"]]
    if res is None:
        res = bls_fetch([it], post_json)
    if (res or {}).get("status") != "REQUEST_SUCCEEDED":
        return None
    by = {s["seriesID"]: s.get("data") or [] for s in res.get("Results", {}).get("series", [])}
    values = {lab: _bls_calc(by.get(sid, []), how, period) for lab, (sid, how) in spec.items()}
    values = {lab: v for lab, v in values.items() if v}
    if not values:
        return None
    import time as _t
    return {"source": "BLS", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": values,
            "title": f"BLS {period[1]}월 " + " ".join(f"{lab} {v}" for lab, v in values.items())}


# ---------- 미국 노동부 (신규 실업수당 청구) ----------
DOL_PDF = "https://www.dol.gov/ui/data.pdf"
DOL_RX = re.compile(r"week ending\s+([A-Z][a-z]+\s+\d{1,2}),?\s+the advance figure for seasonally adjusted\s+initial claims was\s+([\d,]+)", re.S)


def dol_claims(text: str) -> tuple[str, int] | None:
    m = DOL_RX.search(re.sub(r"\s+", " ", text))
    return (m.group(1), int(m.group(2).replace(",", ""))) if m else None


def dol_source(it: dict, get_bytes) -> dict | None:
    import io
    import time as _t
    from pypdf import PdfReader
    raw = get_bytes(DOL_PDF)
    text = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages[:2])
    got = dol_claims(text)
    if not got:
        return None
    et = it["kst"].astimezone(econcal.ET).date()
    week_end = et - timedelta(days=(et.weekday() - 5) % 7 or 7)            # 발표 직전 토요일
    if got[0] != f"{week_end:%B} {week_end.day}":
        return None                                                       # 지난주 자료 (아직 갱신 전)
    v = f"{round(got[1] / 1000)}K"
    return {"source": "미국 노동부", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": {"": v}, "title": f"신규 실업수당 청구 {got[1]:,}"}


# ---------- 한국은행 (기준금리 결정) ----------
BOK_LIST = "https://www.bok.or.kr/portal/bbs/B0000245/list.do?menuNo=200761"     # 통화정책방향 (응답 형식은 서버에서 확인 필요)
BOK_RX = [re.compile(r"(\d\.\d{2})\s?%에서\s?(\d\.\d{2})\s?%로"),                 # 'x%에서 y%로' → y
          re.compile(r"기준금리를\s*현\s*수준\s*\(?\s*(\d\.\d{2})\s?%\s*\)?\s*(?:에서|으로)\s*유지")]


def bok_rate(text: str) -> str | None:
    t = re.sub(r"\s+", " ", text)
    m = BOK_RX[0].search(t)
    if m and "기준금리" in t[max(0, m.start() - 60): m.end()]:
        return f"{float(m.group(2)):.2f}%"
    m = BOK_RX[1].search(t)
    return f"{float(m.group(1)):.2f}%" if m else None


def bok_source(it: dict, get_text) -> dict | None:
    import time as _t
    html = get_text(BOK_LIST)
    d = it["kst"].date()
    # 오늘 날짜의 '통화정책방향' 글
    m = re.search(r'href="([^"]+)"[^>]*>[^<]*통화정책방향[^<]*</a>.{0,400}?' + re.escape(f"{d:%Y.%m.%d}"), html, re.S)
    if not m:
        return None
    url = m.group(1) if m.group(1).startswith("http") else "https://www.bok.or.kr" + m.group(1)
    v = bok_rate(re.sub(r"<[^>]+>", " ", get_text(url)))
    if not v:
        return None
    return {"source": "한국은행", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": {"": v}, "title": f"한국은행 기준금리 {v}"}


def _fed_source(it: dict, rng: tuple[float, float], ts: float) -> dict:
    import time as _t
    return {"source": "연준 성명", "official": True, "indicator": it["name"], "published_ts": ts, "seen_ts": _t.time(),
            "summary": "", "title": f"FOMC 기준금리 {rng[0]:.2f}~{rng[1]:.2f}%", "values": {"": f"{rng[1]:.2f}%"}}


def correction(sent_group: list[dict], fresh: list[dict], ff_rows: list[dict]) -> str:
    """보낸 값과 다시 받은 나스닥 값이 다르면 정정 초안 본문, 같으면 ''."""
    fresh_by = {it["name"]: it for it in fresh}
    fixes = []
    for g in sent_group:
        it = fresh_by.get(g["name"])
        if not it:
            continue
        rows, _ = rows_of(it, ff_rows)
        k = datetime.fromisoformat(g["kst"])
        name = name_with_period(INDICATORS[g["name"]][0], k)
        for old, new in zip(g["rows"], rows):
            if new["actual"] and old["actual"] != new["actual"]:
                lab = f"({old['label']})" if old["label"] else ""
                fixes.append(f"• {name}{lab}: {new['actual']} (앞서 {old['actual']}로 잘못 전함)")
    return "🔁 정정\n" + "\n".join(fixes) if fixes else ""


def replay(settings, when: str, get=None, ff_fetch=None, search=None, bars_of=None, all_tiers: bool = True) -> str:
    """그 시각 발표 지표의 ①② 재현 (발송 안 함). 기사는 발표 뒤 wait_minutes 안에 나온 것만 써서
    '그때 자동으로 나갔을까'를 본다. 나스닥 발표치는 지금 받은 값이라 그 시각에 이미 있었는지는 알 수 없음."""
    from .sources import ffcal, yahoo
    c = cfg(settings)
    k = datetime.fromisoformat(when.replace(" ", "T"))
    if k.tzinfo is None:
        k = k.replace(tzinfo=settings.tz)
    group = [it for it in schedule(k + timedelta(minutes=5), get) if it["kst"] == k
             and (all_tiers or tier(it["name"], c))]
    if not group:
        return f"{k:%m/%d %H:%M} 발표 대상 지표 없음 (나스닥 일정)"
    try:
        ff_rows = (ff_fetch or ffcal.fetch)() or []
    except Exception:  # noqa: BLE001
        ff_rows = []
    check_at = k + timedelta(minutes=c["wait_minutes"])
    age = max(2.0, (datetime.now(k.tzinfo) - k).total_seconds() / 3600 + 1)
    arts = [a for a in articles_for(group, settings, search, age) if (a.get("published_ts") or 0) <= check_at.timestamp()]
    res = evaluate(group, check_at, c, ff_rows, arts)
    ev: dict = {}
    for m in range(c["first_check_minutes"], c["wait_minutes"] + 1):            # 분마다 그때까지 나온 출처로 다시 판정
        t = k + timedelta(minutes=m)
        part = [a for a in arts if (a.get("published_ts") or 0) <= t.timestamp()]
        r = evaluate(group, t, c, ff_rows, part)
        log_check(ev, k, t, r, part)
        if r["ok"]:
            res = r
            break
    tiers = ", ".join(f"{INDICATORS[i['name']][0]} {tier(i['name'], c) or '대상 아님'}등급" for i in group)
    out = [f"[지표 속보 재현] {k:%m/%d %H:%M} 발표 · {tiers}",
           f"(발표치: 지금 나스닥 값 / 기사: 발표 뒤 {c['wait_minutes']}분 안에 나온 {len(arts)}건만 / 발송 안 함)", "",
           "① " + ("자동 발송" if res["ok"] else "검수 요청으로 전환"), res["text"] or "(발표치 없음 → 속보 안 만듦)", "",
           gate_report("검증 게이트", res["gates"]), timeline_text(ev, k),
           f"무음 발송 대상: {'예 (00:00~07:00)' if quiet(k + timedelta(minutes=1), c) else '아니오'}"]
    if any(tier(i["name"], c) == 1 for i in group):
        at = k + timedelta(minutes=c["reaction_minutes"])
        text, missing = reaction_text(group, at, bars_of or (lambda s: yahoo._bars(s, "5d")))
        out += ["", "② " + (text or "시장 반응 값 없음") + (f"\n(못 구한 항목: {', '.join(missing)})" if missing else "")]
    return "\n".join(out)


# ---------- /sourcecheck ----------
SOURCES = [
    ("연준 성명 (RSS)", "FOMC", "https://www.federalreserve.gov/feeds/press_monetary.xml", lambda b: b"<rss" in b[:500]),
    ("BLS API (CPI·고용)", "CPI·고용", "https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000",
     lambda b: b"REQUEST_SUCCEEDED" in b),
    ("미국 노동부 DOL (실업수당 청구)", "실업수당", "https://www.dol.gov/ui/data.pdf", lambda b: b[:5] == b"%PDF-"),
    ("한국은행 (보도자료)", "한국은행 금리", "https://www.bok.or.kr/portal/bbs/B0000245/list.do?menuNo=200761",
     lambda b: "한국은행".encode() in b),
    ("나스닥 경제지표 일정", "전체(1번째 출처)", "https://api.nasdaq.com/api/calendar/economicevents", lambda b: b"data" in b[:200]),
]


def _default_get(url):
    import requests
    return requests.get(url, headers={"User-Agent": "Mozilla/5.0 (kyungbun-bot sourcecheck)", "Accept": "*/*"}, timeout=15)


def source_check(get=None, bls_key: str = "") -> list[dict]:
    """출처마다 응답 여부·HTTP 코드·응답 시간(ms)·내용 확인."""
    import time as _t
    import requests
    get = get or _default_get
    out = []
    for name, use, url, looks_ok in SOURCES:
        t0 = _t.monotonic()
        try:
            if "api.nasdaq.com" in url and get is _default_get:      # 나스닥은 브라우저 헤더·날짜가 있어야 응답
                r = requests.get(url, params={"date": date.today().isoformat()},
                                 headers={**econcal.HEADERS, "Connection": "close"}, timeout=15)
            elif "api.bls.gov" in url and get is _default_get and bls_key:     # 등록 키가 있으면 v2 로 점검
                r = requests.post(BLS_URL_V2, json={"seriesid": ["LNS14000000"], "registrationkey": bls_key},
                                  headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                bls_count(limited=b"threshold" in (r.content or b"").lower())
            else:
                r = get(url)
                if "api.bls.gov" in url and get is _default_get:
                    bls_count(limited=b"threshold" in (r.content or b"").lower())
            ms = int((_t.monotonic() - t0) * 1000)
            body = r.content or b""
            ok = r.status_code == 200 and looks_ok(body)
            out.append({"name": name, "use": use, "ok": ok, "status": r.status_code, "ms": ms,
                        "note": "" if ok else ("내용이 예상과 다름" if r.status_code == 200 else "")})
        except Exception as e:  # noqa: BLE001
            ms = int((_t.monotonic() - t0) * 1000)
            out.append({"name": name, "use": use, "ok": False, "status": None, "ms": ms, "note": type(e).__name__})
    return out


def source_check_text(rows: list[dict], now: datetime, bls_key: bool = False) -> str:
    lines = [f"🔌 지표 속보 출처 점검 ({now:%m/%d %H:%M})"]
    u, lim = bls_usage(), BLS_LIMIT[bool(bls_key)]
    for r in rows:
        st = f"HTTP {r['status']}" if r["status"] is not None else "응답 없음"
        lines.append(f"{'✅' if r['ok'] else '❌'} {r['name']} [{r['use']}] - {st}, {r['ms']:,}ms"
                     + (f" ({r['note']})" if r["note"] else ""))
    lines.append(f"📊 BLS 오늘({u['date']} 미국 동부 기준) 요청 {u['count']}회 / 한도 {lim}회 "
                 f"({'등록 키' if bls_key else '키 없음'}) · 남은 횟수 약 {max(lim - u['count'], 0)}회"
                 + (" · ⚠️ BLS가 한도 초과로 응답함" if u.get("limited") else "")
                 + " (BLS가 남은 횟수를 알려주지 않아 봇이 센 값)")
    lines.append("참고: ❌로 표시된 출처는 쓰지 않고 기사로 확인합니다 (그래도 없으면 자동 발송 안 함).")
    return "\n".join(lines)


def flashlog_text(st: dict, day: date) -> str:
    """/flashlog: 그날 지표 속보 처리 기록 (게이트별 통과 시각, 출처가 잡힌 시각, 발송·무음 여부)."""
    d = (st.get("days") or {}).get(day.isoformat()) or {}
    evs = d.get("events") or {}
    if not evs:
        return f"📒 {day:%m/%d} 지표 속보 기록 없음"
    out = [f"📒 {day:%m/%d} 지표 속보 기록 (자동 발송 {d.get('count', 0)}건)"]
    label = {"sent": "① 자동 발송", "review": "① 검수 요청", "morning": "① 자동 발송 안 함 → 아침 브리핑"}
    for key, ev in sorted(evs.items()):
        k = datetime.fromisoformat(key)
        out.append(f"\n[{k:%m/%d %H:%M} 발표] {label.get(ev.get('first'), '① 처리 전')}"
                   + (f" ({datetime.fromisoformat(ev['sent_at']):%H:%M:%S}, {'무음' if ev.get('silent') else '알림'})"
                      if ev.get("sent_at") else "") + (f" - {ev['reason']}" if ev.get("reason") else ""))
        out.append(timeline_text(ev, k))
        rx = ev.get("reaction")
        if rx:
            out.append(f"② {'자동 발송' if rx.get('ok') else '자동 발송 안 함'} ({datetime.fromisoformat(rx['at']):%H:%M}, "
                       f"{'무음' if rx.get('silent') else '알림'})")
        if ev.get("correction"):
            out.append("🔁 정정 초안 만듦")
    return "\n".join(out)


# ---------- ③ 과거 사례 (12/9 결정: 미국 CPI 전년비만, 중앙값, 부합은 생략) ----------
HISTORY_FILE = Path(__file__).with_name("history_cpi_yoy.json")
HISTORY_ITEMS = {"미국 소비자물가지수(CPI)": "전년비"}
HISTORY_MIN = 5
HISTORY_OPPOSITE_MIN = 0.1     # 반대 방향이라고 쓰려면 그 구간 중앙값이 ±0.1% 이상 (±0.03% 같은 보합은 제외)
HISTORY_NOTE = "과거 패턴이 반복된다는 보장은 없습니다."


def history_rows(path: Path | None = None) -> list[dict]:
    return json.loads((path or HISTORY_FILE).read_text(encoding="utf-8"))["rows"]


def _median_of(rows: list[dict], k: str) -> float:
    import statistics
    return statistics.median(r[k] for r in rows if r.get(k) is not None)


HISTORY_RECENT = 2022             # 12/9 결정: 2022년 이후를 첫 줄로 (그 전과 반응이 달라짐)
HISTORY_EARLY = (2019, 2021)


def _group(rows: list[dict], surprise: str, a: int, b: int = 9999) -> dict | None:
    """그 결과가 나온 발표일 중 a~b년: 표본·상승/하락·중앙값 (5회 미만이면 None)."""
    g = [r for r in rows if r.get("s") == surprise and r.get("spx") is not None and a <= int(r["day"][:4]) <= b]
    if len(g) < HISTORY_MIN:
        return None
    return {"n": len(g), "up": sum(r["spx"] > 0 for r in g), "down": sum(r["spx"] < 0 for r in g),
            "spx": _median_of(g, "spx"), "ndx": _median_of(g, "ndx"), "tnx": _median_of(g, "tnx"),
            "since": min(r["day"] for r in g)[:4]}


def history_text(surprise: str, rows: list[dict] | None = None) -> str:
    """③ 문구 (12/9 결정 형식). 부합·표본 부족이면 ''.
    📊 과거 사례: CPI 전년비 예상 상회
    2022년 이후 19회: 발표일 S&P500 상승 4회 / 하락 15회 (중앙값 -0.40%) · 10년물 중앙값 +5.1bp
    2019년 이후 전체 37회: 상승 16회 / 하락 21회 (중앙값 -0.16%)
    (2019~2021년이 실제로 반대 방향일 때만) 물가 걱정이 적었던 2019~2021년에는 반대로 오르는 경우가 많았습니다.
    과거 패턴이 반복된다는 보장은 없습니다."""
    if surprise not in ("상회", "하회"):
        return ""
    rows = rows if rows is not None else history_rows()
    recent, whole = _group(rows, surprise, HISTORY_RECENT), _group(rows, surprise, 0)
    early = _group(rows, surprise, *HISTORY_EARLY)
    if not whole:
        return ""
    lines = [f"📊 과거 사례: CPI 전년비 예상 {surprise}"]
    if recent:
        lines.append(f"{HISTORY_RECENT}년 이후 {recent['n']}회: 발표일 S&P500 상승 {recent['up']}회 / 하락 {recent['down']}회 "
                     f"(중앙값 {recent['spx']:+.2f}%) · 10년물 중앙값 {recent['tnx']:+.1f}bp")
    lines.append(f"{whole['since']}년 이후 전체 {whole['n']}회: 상승 {whole['up']}회 / 하락 {whole['down']}회 "
                 f"(중앙값 {whole['spx']:+.2f}%)")
    if recent and early and _opposite(recent, early):
        word = "오르는" if early["up"] > early["down"] else "내리는"
        lines.append(f"물가 걱정이 적었던 {HISTORY_EARLY[0]}~{HISTORY_EARLY[1]}년에는 반대로 {word} 경우가 많았습니다.")
    lines.append(HISTORY_NOTE)
    return "\n".join(lines)


def _opposite(recent: dict, early: dict) -> bool:
    """2019~2021 이 실제로 반대 방향: 상승/하락 다수 쪽이 반대이고, 중앙값 부호도 반대이며 ±0.1% 이상."""
    def side(g):
        return 1 if g["up"] > g["down"] else -1 if g["down"] > g["up"] else 0
    return (side(recent) * side(early) == -1 and (recent["spx"] > 0) != (early["spx"] > 0)
            and abs(early["spx"]) >= HISTORY_OPPOSITE_MIN)


def history_for(sent_rows: list[dict]) -> tuple[str, str]:
    """① 행에서 ③ 대상(미국 CPI 전년비)의 결과 → (본문, 결과). 대상 아님·부합이면 본문 ''."""
    for g in sent_rows or []:
        label = HISTORY_ITEMS.get(g.get("name"))
        if not label:
            continue
        for r in g.get("rows") or []:
            res = str(r.get("surprise") or "").replace("예상", "").strip()      # '예상 상회' → '상회'
            if r.get("label") == label and r.get("actual") and res:
                return history_text(res), res
    return "", ""
