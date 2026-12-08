"""📢 발표 결과 (2026-12-08 요청): 주요 지표가 발표된 뒤 첫 브리핑에 발표치·예상치·이전치와 시장 반응(사실만).

- 어느 브리핑에: 발표 시각이 '직전 브리핑 수집 시각 < 발표 ≤ 이번 수집 시각' 인 것
  (FOMC 12/10 04:00 → 12/10 아침, 한국 GDP 08:00 → 10:00, 중국 CPI 10:30 → 12:30, 미국 CPI 22:30 → 다음 날 아침)
- 발표치·예상치·이전치: 나스닥 경제지표 일정의 actual·consensus·previous
  (같은 이름 행이 둘이면 ForexFactory 제목의 y/y·m/m·q/q 를 예상치가 같은 것끼리 맞춰 '전년비' 등으로 구분)
- 발표치가 아직 없으면 '발표치 수집 전' (지어내지 않음)
- 시장 반응: 발표 직전 5분봉 vs 지금 - 미국 10년물(bp), 나스닥100 선물(%), 원/달러(원). 직전 값이 없으면 그 항목 생략
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .market_calendar import is_trading_day
from .sources import econcal, ffcal, yahoo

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
}
FOMC = "미국 FOMC 금리 결정"
FF_CUR = {"🇺🇸": "USD", "🇨🇳": "CNY", "🇰🇷": "KRW"}
FF_BASE = {"미국 CPI": r"^CPI ", "미국 근원 CPI": r"^Core CPI ", "한국 GDP": r"GDP", "중국 CPI": r"^CPI "}
SUFFIX = {"y/y": "전년비", "q/y": "전년비", "m/m": "전월비", "q/q": "전기비"}
REACTION = (("^TNX", "미국 10년물", "bp"), ("NQ=F", "나스닥100 선물", "%"), ("KRW=X", "원/달러", "원"))
MIN_REACTION_MIN = 5          # 발표 뒤 5분이 안 됐으면 반응 줄 없음


def num(s: str) -> float | None:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", (s or "").replace(",", ""))
    return float(m.group()) if m else None


def surprise(actual: str, consensus: str) -> str:
    a, c = num(actual), num(consensus)
    if a is None or c is None:
        return ""
    return "예상 상회" if a > c else "예상 하회" if a < c else "예상 부합"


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


def _labels(item: dict, disp: str, ff_rows: list[dict]) -> list[str]:
    """행마다 '전년비'·'전월비' 등 (ForexFactory 제목에서 예상치가 같은 행). 모르면 ''."""
    rows = item.get("rows") or []
    if len(rows) < 2:
        return [""] * len(rows)
    cur, base = FF_CUR.get(item.get("flag", "")), FF_BASE.get(disp)
    out = []
    for r in rows:
        lab = ""
        for f in ff_rows if cur and base else []:
            title = str(f.get("title", ""))
            if f.get("country") == cur and re.search(base, title) and num(f.get("forecast")) is not None \
                    and num(f.get("forecast")) == num(r.get("consensus")):
                lab = next((v for k, v in SUFFIX.items() if title.endswith(k)), "")
                if lab:
                    break
        out.append(lab)
    return out if len(set(out)) == len(out) else [""] * len(rows)


def _fomc_line(r: dict) -> str:
    a, c, p = r.get("actual"), r.get("consensus"), r.get("previous")
    if not a:
        return "FOMC 기준금리 발표치 수집 전" + (f" (예상 {c}, 이전 {p})" if c or p else "")
    move = ""
    if num(a) is not None and num(p) is not None:
        move = "동결" if num(a) == num(p) else "인상" if num(a) > num(p) else "인하"
    tail = ", ".join(x for x in (move, surprise(a, c)) if x)
    return f"FOMC 기준금리 {a}" + (f" · 예상 {c}" if c else "") + (f" · 이전 {p}" if p else "") + (f" → {tail}" if tail else "")


def lines_for(item: dict, ff_rows: list[dict]) -> tuple[list[str], bool]:
    """(한 줄씩, 발표치 수집 전인가)."""
    disp = TARGETS[item["name"]]
    rows = item.get("rows") or []
    if item["name"] == FOMC:
        return [_fomc_line(rows[0])] if rows else [], not (rows and rows[0].get("actual"))
    labels = _labels(item, disp, ff_rows)
    out, pending = [], False
    for r, lab in zip(rows, labels):
        name = f"{disp}({lab})" if lab else disp
        a, c, p = r.get("actual"), r.get("consensus"), r.get("previous")
        if not a:
            pending = True
            out.append(f"{name} 발표치 수집 전" + (f" (예상 {c}" + (f", 이전 {p})" if p else ")") if c else
                                                (f" (이전 {p})" if p else "")))
            continue
        s = surprise(a, c)
        out.append(f"{name} {a}" + (f" · 예상 {c}" if c else "") + (f" · 이전 {p}" if p else "") + (f" → {s}" if s else ""))
    if len(rows) > 1 and not any(labels):
        out.append(f"(출처 일정에 {disp}의 전기비·전년비 구분이 없어 값을 따로 표시)")
    return out, pending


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
        after = yahoo.price_at(bars, now.timestamp() + 1, max_gap=30 * 60)
        if before is None or after is None:
            continue
        d = after - before
        if unit == "bp":
            parts.append(f"{label} {d * 100:+.1f}bp")
        elif unit == "%":
            parts.append(f"{label} {d / before * 100:+.2f}%")
        else:
            parts.append(f"{label} {d:+.2f}원")
    return f"시장 반응(발표 직전 → {now:%H:%M}): " + " · ".join(parts) if parts else ""


def collect(settings, now: datetime, errors: list[str], get=None, ff_fetch=None, bars_of=None) -> list[dict]:
    """이번 브리핑에 넣을 발표 결과 [{name, kst, time, lines, pending, reaction}] (발표 시각 순)."""
    start = window_start(now, settings)
    get = get or econcal._get
    ff_fetch = ff_fetch or ffcal.fetch
    items: dict[tuple, dict] = {}
    et_start = start.astimezone(econcal.ET).date()
    et_end = now.astimezone(econcal.ET).date()
    d = et_start
    while d <= et_end:
        try:
            qd = econcal.econ_query_day(d)
            for it in econcal.parse_econ(get(econcal.ECON_URL, qd), qd):
                if it["name"] in TARGETS and it.get("kst") and start < it["kst"] <= now:
                    items.setdefault((it["name"], it["kst"]), it)
        except Exception as e:  # noqa: BLE001
            errors.append(f"발표 결과 일정 {d}: {type(e).__name__}: {e}")
        d += timedelta(days=1)
    if not items:
        return []
    try:
        ff_rows = ff_fetch() or []
    except Exception:  # noqa: BLE001
        ff_rows = []
    out, reactions = [], {}
    for it in sorted(items.values(), key=lambda i: i["kst"]):
        lines, pending = lines_for(it, ff_rows)
        if it["kst"] not in reactions:
            reactions[it["kst"]] = "" if pending else reaction(it["kst"], now, bars_of)
        k = it["kst"]
        when = f"{k.month}/{k.day} {k:%H:%M}"
        out.append({"name": it["name"], "display": TARGETS[it["name"]], "kst": k.isoformat(), "time": when,
                    "lines": lines, "pending": pending, "reaction": reactions[it["kst"]],
                    "fomc": it["name"] == FOMC})
    # 같은 시각 발표가 여럿이면 시장 반응 줄은 마지막 하나에만
    seen = set()
    for r in reversed(out):
        if r["reaction"] in seen:
            r["reaction"] = ""
        elif r["reaction"]:
            seen.add(r["reaction"])
    return out


def section_lines(rels: list[dict]) -> list[str]:
    """템플릿 작성기용 '📢 발표 결과' 본문 줄."""
    out = []
    for r in rels:
        out += [f"• {ln} ({r['time']} 발표)" if i == 0 else f"• {ln}" for i, ln in enumerate(r["lines"])]
        if r.get("reaction"):
            out.append(f"• {r['reaction']}")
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
    if not lines:
        return []
    fails = []
    bad = [l for l in lines if ADVICE.search(l)]
    if bad:
        fails.append(f"발표 결과: 전망·권유 표현 금지 '{bad[0][:50]}'")
    news_txt = [f"{n.get('title', '')} {n.get('summary', '')} {n.get('description', '')}"
                for n in snap.get("releases_news") or []]
    allowed = _numset([ln for r in rels for ln in r.get("lines", [])] + [r.get("reaction", "") for r in rels]
                      + [r.get("time", "") for r in rels] + news_txt)
    extra = sorted(_numset(lines[1:]) - allowed - {"0"})
    if extra:
        fails.append(f"발표 결과: DATA 에 없는 숫자 {', '.join(extra[:5])}")
    return fails
