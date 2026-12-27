"""블로그 초안 교차검증 (2026-12-27). 초안을 보내기 전에 반드시 돈다.

결과: [{mark, group, text}], 출처·조회 시각 목록.
mark: ✅ 맞음 / ⚠️ 확인 권장 / ❌ 틀림(재료에 없는 숫자, 부호·요일·일정 시각 불일치) / ❔ 확인 못 함(출처 조회 실패 등, ❌ 로 세지 않음)
숫자를 뽑는 규칙은 글 쓰는 쪽(slots.NUM)과 따로 둔다: 같은 실수를 같이 하지 않게.
외부 조회 함수는 deps 로 바꿔 끼울 수 있다 (테스트).
"""
from __future__ import annotations

import logging
import re
import time as _time
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import blog, streaks, us_calendar
from .basis import WEEKDAYS, is_trading_day, next_trading_day

log = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")
NO_SOURCE = "외부 조회 없음"
FINAL_FLOWS_AT = time(18, 0)
IDX = {"코스피": ("KOSPI", "^KS11"), "코스닥": ("KOSDAQ", "^KQ11")}
US = {"S&P500": "^GSPC", "나스닥": "^IXIC", "다우": "^DJI", "필라델피아 반도체": "^SOX", "미국 10년물": "^TNX", "VIX": "^VIX"}
FX_TOL, IDX_TOL = 3.0, 0.05


def fails(checks: list[dict]) -> int:
    return sum(c["mark"] == "❌" for c in checks)


# ---------- 외부 조회 ----------
def naver_index_rows(code: str, day: date) -> dict[str, dict]:
    """{날짜: {close, pct}} day 를 포함하는 최근 일별 시세."""
    from .sources import get_json, naver, to_float
    size = min(60, max(20, (datetime.now(KST).date() - day).days + 10))
    rows = get_json(f"{naver.BASE}/index/{code}/price", params={"pageSize": size, "page": 1})
    return {str(r["localTradedAt"])[:10]: {"close": to_float(r["closePrice"]), "pct": to_float(r.get("fluctuationsRatio"))} for r in rows or []}


def naver_fx(day: date) -> float | None:
    from .sources import get_json, to_float
    d = get_json("https://m.stock.naver.com/front-api/marketIndex/prices",
                 params={"category": "exchange", "reutersCode": "FX_USDKRW", "page": 1, "pageSize": 30})
    return next((to_float(r["closePrice"]) for r in d.get("result") or [] if str(r.get("localTradedAt"))[:10] == day.isoformat()), None)


def yahoo_fx(day: date) -> float | None:
    from .sources import yahoo
    return yahoo.seoul_fx_close(day)


def yahoo_closes(sym: str, tz: str) -> dict[date, float]:
    from .sources import yahoo
    return {d: v[0] for d, v in yahoo.daily_bars(sym, tz=tz).items()}


def naver_flows(code: str, day: date) -> dict[str, float] | None:
    """그날 투자자별 확정치(억원). 응답 날짜가 다르면 None."""
    from .sources import get_json, naver
    f = naver.parse_index_trend(get_json(f"{naver.BASE}/index/{code}/trend", params={"bizdate": f"{day:%Y%m%d}"}))
    if str(f["date"]).replace("-", "")[:8] != f"{day:%Y%m%d}":
        return None
    return {a: f[k] for a, k in streaks.INVESTORS3 if f.get(k) is not None}


def saved_flows(day: date) -> dict | None:
    from .closingctx import _closing_flows
    return _closing_flows(day, None)


def yahoo_eps(sym: str, et_day: date) -> tuple[float, str] | None:
    """야후 분기 희석 주당순이익 (발표일 앞 120일 안에 끝난 분기). GAAP 기준이라 시장 예상과 견주는 EPS 와 다를 수 있음."""
    from .sources import yahoo
    now = int(_time.time())
    d = yahoo.get_json(f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}",
                       params={"symbol": sym, "type": "quarterlyDilutedEPS", "period1": now - 500 * 86400, "period2": now})
    got = [x for r in (d.get("timeseries") or {}).get("result") or [] for x in r.get("quarterlyDilutedEPS") or [] if x]
    got = [x for x in got if 0 <= (et_day - date.fromisoformat(x["asOfDate"])).days <= 120]
    return (float(got[-1]["reportedValue"]["raw"]), got[-1]["asOfDate"]) if got else None


def nasdaq_eps(sym: str) -> list[dict]:
    from . import releases
    return releases.surprise_rows(sym)


def nasdaq_items(start: date, end: date) -> tuple[list[dict], set[str]]:
    """나스닥 경제 캘린더만 다시 받아 [{date, time, name}], 받지 못한 미국 날짜."""
    from .sources import econcal
    days = [d for d in (start - timedelta(days=1) + timedelta(days=i) for i in range((end - start).days + 2)) if d.weekday() < 5]
    got = econcal.fetch_many([(econcal.ECON_URL, econcal.econ_query_day(d)) for d in days])
    out, bad = [], set()
    for d in days:
        rows = got.get((econcal.ECON_URL, econcal.econ_query_day(d)))
        if isinstance(rows, Exception) or not rows:
            bad.add(d.isoformat())
        else:
            out += _econ(econcal.parse_econ(rows, econcal.econ_query_day(d)))
    return out, bad


def ff_items(start: date, end: date) -> tuple[list[dict], set[str]]:
    """ForexFactory 만 다시 받아 같은 모양으로, 이 파일이 다루지 않는 미국 날짜."""
    from .sources import econcal, ffcal
    rows, out, bad = ffcal.fetch(), [], set()
    for d in (start - timedelta(days=1) + timedelta(days=i) for i in range((end - start).days + 2)):
        if d.weekday() >= 5:
            continue
        if ffcal.covers(rows, d):
            out += _econ(econcal.parse_econ(ffcal.to_nasdaq_rows(rows, d), econcal.econ_query_day(d)))
        else:
            bad.add(d.isoformat())
    return out, bad


def fomc_days() -> set[date]:
    from .sources import fed
    return fed.decision_days()


def _econ(items: list[dict]) -> list[dict]:
    return [{"date": i["kst_date"].isoformat(), "time": i["kst"].strftime("%H:%M") if i["kst"] else "", "name": i["name"],
             "et": i["et_date"].isoformat()} for i in items]


def dart_item(settings, item: dict) -> dict | None:
    from . import blog_dart
    return blog_dart.refetch(settings.dart_api_key, item)


DEPS = {f.__name__: f for f in (naver_index_rows, naver_fx, yahoo_fx, yahoo_closes, naver_flows, saved_flows, yahoo_eps, nasdaq_eps, nasdaq_items,
                                ff_items, fomc_days, dart_item)}


class Run:
    def __init__(self, mat, text, settings, now, deps):
        self.mat, self.settings, self.now = mat, settings, now
        self.kind, self.day = mat["kind"], date.fromisoformat(mat["day"])
        self.text = blog.WARN_LINE.sub("", text)
        self.body = self.text.replace(blog.PROMO, "").replace(blog.DISCLAIMER, "")
        self.out: list[dict] = []
        self.stamp: dict[str, str] = {}
        self.deps, self.cache = {**DEPS, **{k: v for k, v in (deps or {}).items() if k in DEPS}}, {}

    def add(self, mark, group, text):
        if {"mark": mark, "group": group, "text": text} not in self.out:
            self.out.append({"mark": mark, "group": group, "text": text})

    def get(self, fn: str, label: str, *args):
        """(값, 실패 사유). 같은 조회는 한 번만. 예외 메시지는 주소(키)가 섞일 수 있어 종류만 남김."""
        key = (fn, *map(repr, args))
        if key not in self.cache:
            try:
                self.cache[key] = (self.deps[fn](*args), "")
            except Exception as e:  # noqa: BLE001
                self.cache[key] = (None, type(e).__name__)
            t = f"{datetime.now(KST):%m/%d %H:%M}"
            self.stamp[label] = t + (" 조회 실패" if self.cache[key][1] else "")
        return self.cache[key]


# ---------- (1) 숫자 대조 ----------
NAME_NUM = re.compile(r"S&P\s?500|나스닥\s?100|러셀\s?2000|코스피\s?200|코스닥\s?150|다우\s?30|\d+년물|TOP\s?\d|\dQ\d\d|[A-Za-z][A-Za-z&.\-]*\d+[A-Za-z0-9]*")
TOKEN = re.compile(
    r"(?P<date>(?<!\d)\d{1,2}/\d{1,2}(?!\d))|(?P<time>(?<!\d)\d{1,2}:\d{2}(?!\d))|"
    r"(?P<jo>[+-]?\d[\d,]*(?:\.\d+)?)\s?조(?:\s?(?P<eok>\d[\d,]*)\s?억)?|"
    r"(?P<num>(?<![\d.,])[+-]?\d[\d,]*(?:\.\d+)?)\s?(?P<unit>%p|%|bp|억|만|천|달러|원|거래일|일|개월|년|월|주|배|명|건|위|개|종목|포인트|분|시|차|대|호|p)?")
COUNT_UNITS = {"거래일": "일"}


def tokens(line: str) -> list[dict]:
    """[{key, sign, unit, raw, at}] 숫자 토큰. 조·억은 억 단위로 합침."""
    clean = NAME_NUM.sub(lambda m: "□" * len(m[0]), line)
    out = []
    for m in TOKEN.finditer(clean):
        raw = m[0].strip()
        if m["date"] or m["time"]:
            a, b = re.split(r"[/:]", raw)
            out.append({"key": ("date" if m["date"] else "time", int(a), int(b)), "sign": "", "unit": "", "raw": raw, "at": m.start()})
            continue
        v = m["jo"] or m["num"]
        sign, val = v[0] if v[0] in "+-" else "", float(v.lstrip("+-").replace(",", ""))
        unit = m["unit"] or ""
        if m["jo"]:
            val, unit = val * 10000 + float((m["eok"] or "0").replace(",", "")), "억"
        out.append({"key": ("num", round(val, 4)), "sign": sign, "unit": COUNT_UNITS.get(unit, unit), "raw": raw, "at": m.start()})
    return out


def body_lines(r: Run) -> list[str]:
    out = []
    for ln in r.body.splitlines():
        ln = re.sub(r"https?://\S+", "", ln).strip()
        if not ln or ln == blog.SEP or ln.startswith("#"):
            continue
        out.append(re.sub(r"^\d{1,2}\.\s", "", ln))
    return out


FIXED_LINE = re.compile(r"^📌 오늘의 3줄 요약$|^📌 3줄 요약$")
NAMES = ["코스피", "코스닥", "외국인", "기관", "개인", "기타법인", "나스닥", "S&P500", "다우", "필라델피아 반도체", "VIX", "원/달러", "WTI", "금 "]


def allowed_dates(mat: dict) -> tuple[set, set, set]:
    ds = [date.fromisoformat(d) for d in {mat["day"], *mat["dates"], *([mat["next"]] if mat.get("next") else []),
                                         *([mat["data"]["next_month"]] if mat["data"].get("next_month") else [])}]
    return {("date", d.month, d.day) for d in ds}, {d.year for d in ds}, {d.month for d in ds}


def check_numbers(r: Run) -> None:
    g, index = "숫자", {}
    mlines = blog.material_lines(r.mat)
    for _, ln in mlines + [("", x) for i in r.mat["data"].get("items") or [] if "company" in i for x in (f["text"] for f in i["facts"])]:
        for t in tokens(ln):
            index.setdefault(t["key"], []).append((t, ln))
    dates, years, months = allowed_dates(r.mat)
    calc = {t["key"]: c for c in r.mat["calcs"] for t in tokens(c["text"])}
    names = list(dict.fromkeys(NAMES + [m[1] for _, ln in mlines if (m := re.match(r"([A-Za-z가-힣][\w가-힣&·]{1,14})\s[\d,.]*(?:원|달러)?\s?[🔺🔽]?[+-]?\d", ln))]))
    ok = bad = 0
    for ln in body_lines(r):
        if FIXED_LINE.match(ln):
            continue
        for x in blog.sign_conflict(ln) + [m[0] for m in re.finditer(r"🔺\s?-\d[\d.,]*%?|🔽\s?\+\d[\d.,]*%?", ln)]:
            r.add("❌", g, f"부호와 방향이 다름 '{x}' ← {ln[:70]}")
        for t in tokens(ln):
            if t["key"] in dates or (t["unit"] == "년" and t["key"][1] in years) or (t["unit"] == "월" and t["key"][1] in months):
                ok += 1
                continue
            hits = index.get(t["key"], [])
            hits = [(h, s) for h, s in hits if not h["unit"] or not t["unit"] or h["unit"] == t["unit"]]
            if not hits and t["key"] not in calc:
                bad += 1
                r.add("❌", g, f"재료에 없는 숫자 '{t['raw']}' ← {ln[:80]}")
                continue
            if t["sign"] and hits and all(h["sign"] and h["sign"] != t["sign"] for h, _ in hits):
                bad += 1
                r.add("❌", g, f"재료와 부호가 다름 '{t['raw']}' (재료 {hits[0][0]['raw']}) ← {ln[:80]}")
                continue
            ok += 1
            if t["unit"] in ("%", "억", "bp") and hits:                      # 다른 이름에 붙은 숫자
                near = max(((ln.rfind(n, 0, t["at"]), n) for n in names), default=(-1, ""))
                if near[0] >= 0 and t["at"] - near[0] <= 30 and not any(near[1].strip() in s for _, s in hits):
                    r.add("⚠️", g, f"'{near[1].strip()}'의 값 '{t['raw']}'이 재료에서는 다른 이름에 붙어 있음 ← {ln[:70]}")
    if not bad:
        r.add("✅", g, f"본문 숫자 {ok}개 모두 재료(발송본·계산·수집값)에 있음")
    for c in r.mat["calcs"]:
        want, how = recalc(c)
        r.add("✅" if want == c["text"] else "❌", "계산", f"{c['name']} {c['text']} = {how}" + ("" if want == c["text"] else f" → 다시 계산하면 {want}"))


def recalc(c: dict) -> tuple[str, str]:
    """계산식을 여기서 따로 다시 계산: (글자, 식)."""
    from .closingctx import fmt_eok
    a = c["args"]
    if c["op"] == "pct":
        v = round((a[0] - a[1]) / a[1] * 100, 2) + 0.0
        return ("🔺" if v > 0 else "🔽" if v < 0 else "") + f"{v:+.2f}%", f"({a[0]:,.2f} - {a[1]:,.2f}) ÷ {a[1]:,.2f}"
    if c["op"] == "sum":
        total = 0.0
        for x in a:
            total += x
        return fmt_eok(total), " ".join(f"{x:+,.0f}" for x in a) + " (억원)"
    from .blog_dart import won_text
    return won_text(a[0]), f"{a[0]:,.0f}원"


# ---------- (2) 독립 출처 ----------
def _index_day(r: Run, name: str, d: date) -> tuple[float | None, float | None, float | None, str]:
    """(네이버 종가, 네이버 등락률, 야후 종가, 실패 메모)."""
    code, sym = IDX[name]
    first = min([d, *(date.fromisoformat(x) for x in r.mat["dates"] if x <= r.mat["day"])])
    nv, e1 = r.get("naver_index_rows", "네이버 지수 일별 시세", code, first)
    yh, e2 = r.get("yahoo_closes", f"야후 {sym}", sym, "Asia/Seoul")
    n = (nv or {}).get(d.isoformat()) or {}
    y = (yh or {}).get(d)
    memo = [f"네이버 {e1 or '그날 값 없음'}"] if n.get("close") is None else []
    memo += [f"야후 {e2 or '그날 값 없음'}"] if y is None else []
    return n.get("close"), n.get("pct"), y, ", ".join(memo)


def check_index(r: Run) -> None:
    g, want = "지수", []
    if r.kind == "kr_close":
        want = [(r.day, n, v["price"], v["pct"]) for n, v in blog.indexes(blog.text_of(r.mat, "closing")).items()]
    elif r.mat["data"].get("table"):
        for ln in r.mat["data"]["table"] + r.mat["data"].get("change", []):
            if m := re.match(r"(\d+)/(\d+)\(", ln):
                want += [(blog._near(int(m[1]), int(m[2]), r.day), n, float(p.replace(",", "")), None) for n, p in re.findall(r"(코스피|코스닥) ([\d,.]+)", ln)]
            elif m := re.match(r"(코스피|코스닥) .*\((\d+)/(\d+)\(.\) 종가 ([\d,.]+) 대비", ln):
                want.append((blog._near(int(m[2]), int(m[3]), r.day), m[1], float(m[4].replace(",", "")), None))
    good = []
    for d, n, price, pct in want:
        nv, npct, yh, memo = _index_day(r, n, d)
        head = f"{n} {blog.short(d)} 본문 {price:,.2f}"
        off = [f"{src} {v:,.2f}" for src, v in (("네이버", nv), ("야후", yh)) if v is not None and abs(price / v - 1) * 100 > IDX_TOL]
        if nv is None and yh is None:
            r.add("❔", g, f"{head}: {memo}")
        elif off:
            r.add("⚠️" if len(off) == 1 and off[0].startswith("야후") and nv is not None else "❌", g, f"{head} ≠ {', '.join(off)}")
        elif memo:
            r.add("❔", g, f"{head}: 한 곳과만 일치 ({memo})")
        else:
            good.append((d, n, price, nv, yh))
        if pct is not None and npct is not None and abs(pct - npct) > 0.011:
            r.add("❌", g, f"{n} 등락률 본문 {pct:+.2f}% ≠ 네이버 {npct:+.2f}%")
    if len(good) > 4:
        r.add("✅", g, f"종가 {len(good)}개(날짜 {len({x[0] for x in good})}일) 모두 네이버·야후와 {IDX_TOL}% 이내")
    else:
        for d, n, p, nv, yh in good:
            r.add("✅", g, f"{n} {blog.short(d)} {p:,.2f} = 네이버 {nv:,.2f} · 야후 {yh:,.2f}")


def check_fx(r: Run) -> None:
    line = next(iter(blog.pick(blog.text_of(r.mat, "closing"), r"💱")), "") if r.kind == "kr_close" else ""
    m = re.search(r"(?<!\d)(\d,\d{3}\.\d+)", line)
    if not m:
        return
    v = float(m[1].replace(",", ""))
    nv, e1 = r.get("naver_fx", "네이버 환율(하나은행 고시)", r.day)
    yh, e2 = r.get("yahoo_fx", "야후 KRW=X 15:30", r.day)
    show = f"원/달러 본문 {v:,.2f} · 네이버 {f'{nv:,.2f}' if nv else '확인 못 함'} · 야후 {f'{yh:,.2f}' if yh else '확인 못 함'}"
    got = [x for x in (nv, yh) if x]
    if not got:
        r.add("❔", "환율", f"{show} ({e1 or '값 없음'}, {e2 or '값 없음'})")
    elif all(abs(v - x) > FX_TOL for x in got):
        r.add("❌", "환율", f"{show}: 모두 ±{FX_TOL:g}원 넘게 다름")
    elif len(got) == 1:
        r.add("❔", "환율", f"{show}: 한 곳과만 비교함")
    elif abs(nv - yh) > FX_TOL or any(abs(v - x) > FX_TOL for x in got):
        r.add("⚠️", "환율", f"{show}: 두 출처가 ±{FX_TOL:g}원 넘게 다름 (네이버는 은행 고시 환율이라 시각·기준이 다름)")
    else:
        r.add("✅", "환율", f"{show} (±{FX_TOL:g}원 이내)")


def check_us(r: Run) -> None:
    from .sources import yahoo
    hol = (r.settings.us or {}).get("extra_holidays") or []
    prev = r.day - timedelta(days=1)
    session = prev if us_calendar.is_us_trading_day(prev, hol) else us_calendar.previous_us_trading_day(prev, hol)
    src, daily = {"kr_close": ("morning", True), "us_close": ("us_close", True), "weekly": ("us_weekly", False)}.get(r.kind, ("", False))
    if r.kind == "weekly":
        session = max(d for d in (r.day - timedelta(days=i) for i in range(1, 8)) if us_calendar.is_us_trading_day(d, hol) and d.weekday() < 5)
    good = []
    for ln in blog.pick(blog.text_of(r.mat, src), r"🇺🇸|💵|해외 시장", titled=True) if src else []:
        n = next((n for n in US if ln.startswith(n)), None)
        m = re.match(re.escape(n) + r"[^\d+-]{0,14}([\d,]+\.\d+)", ln) if n else None
        if not m:
            continue
        v, sym = float(m[1].replace(",", "")), US[n]
        got, e = r.get("yahoo_closes", f"야후 {sym}", sym, "America/New_York")
        y = (got or {}).get(session)
        if y is None:
            r.add("❔", "미국", f"{n} 본문 {v:,.2f}: 야후 {blog.short(session)} 종가 {e or '없음'}")
            continue
        tol = 0.02 if sym in yahoo.RATE_SYMBOLS else y * IDX_TOL / 100 if sym != "^VIX" else 0.05
        if abs(v - y) > tol:
            r.add("⚠️" if sym in (*yahoo.RATE_SYMBOLS, "^VIX") else "❌", "미국", f"{n} 본문 {v:,.2f} ≠ 야후 {blog.short(session)} 종가 {y:,.2f}")
            continue
        p = re.search(r"([+-]\d+\.\d+)%", ln)
        before = (got or {}).get(us_calendar.previous_us_trading_day(session, hol))
        if daily and p and before and sym not in yahoo.RATE_SYMBOLS and abs(float(p[1]) - (y / before - 1) * 100) > 0.05:
            r.add("❌", "미국", f"{n} 등락률 본문 {p[1]}% ≠ 야후 {(y / before - 1) * 100:+.2f}%")
            continue
        good.append(f"{n} {v:,.2f}")
    if good:
        r.add("✅", "미국", f"야후 {blog.short(session)} 종가와 일치: {', '.join(good)}")


def check_flows(r: Run) -> None:
    """수급: 채널 집계(16:00 무렵) ↔ 네이버 확정치. 하루 글은 주체별, 주간은 합계."""
    from .closingctx import fmt_eok
    g = "수급"
    if r.kind == "kr_close":
        per = {r.day: {m: {a: v["value"] for a, v in f.items()} for m, f in blog.flows(blog.text_of(r.mat, "closing")).items()}}
    elif r.kind == "weekly":
        per = {date.fromisoformat(d): f for d, f in r.mat["data"]["per_day"].items()}
    else:
        return
    now, final = r.now.astimezone(KST), {}
    for d in per:
        if datetime.combine(d, FINAL_FLOWS_AT, KST) > now:
            r.add("❔", g, f"{blog.short(d)} 확정치는 {FINAL_FLOWS_AT:%H:%M} 이후에 나옴")
            return
        for m, (code, _) in IDX.items():
            if per[d].get(m):
                got, e = r.get("naver_flows", "네이버 투자자별 매매동향", code, d)
                if not got:
                    r.add("❔", g, f"{blog.short(d)} {m} 확정치 {e or '그날 값 없음'}")
                else:
                    final.setdefault(d, {})[m] = got
    for m in IDX:
        have = [d for d in per if per[d].get(m)]
        if not have or any(m not in final.get(d, {}) for d in have):
            continue
        diff, same = [], []
        for a, _ in streaks.INVESTORS3:
            if any(a not in per[d][m] or a not in final[d][m] for d in have):
                continue
            sent, fin = sum(per[d][m][a] for d in have), sum(final[d][m][a] for d in have)
            (diff if abs(sent - fin) >= 1 else same).append(f"{a} 본문 {fmt_eok(sent)} / 확정 {fmt_eok(fin)}" if abs(sent - fin) >= 1 else a)
        label = "주간 합계" if r.kind == "weekly" else "순매수"
        if diff:
            r.add("⚠️", g, f"{m} {label}: " + ", ".join(diff))
        if same:
            r.add("✅", g, f"{m} {', '.join(same)} {label} = 네이버 확정치")
    if r.kind == "kr_close" and final.get(r.day):
        r.mat["final_available"] = final[r.day]


# ---------- (3) 연속·누적 ----------
def _records(r: Run, day: date, include_today: bool) -> dict[tuple[str, str], dict]:
    flows, _ = r.get("saved_flows", "상태 파일 마감 수급", day)
    if not flows:
        return {}
    code_name = {c: n for n, (c, _) in IDX.items()}
    return {(code_name.get(x["code"], x["code"]), x["actor"]): x
            for x in streaks.records(day, flows, lambda d: r.get("saved_flows", "상태 파일 마감 수급", d)[0], r.settings.extra_holidays, include_today=include_today)}


TAIL = re.compile(r"(\d+)(?:거래)?일 연속 (순매수|순매도)(?: · 누적 ([+-][\d조억, ]+))?( 뒤 (?:매수|매도) 전환)?")


def check_streaks(r: Run) -> None:
    if r.kind != "kr_close":
        return
    g, market, seen, good = "연속 기록", "", 0, 0
    rec, old = _records(r, r.day, True), _records(r, r.day, False)
    lines = r.body.splitlines()
    for ln in lines:
        if m := re.fullmatch(r"\[(코스피|코스닥)\]", ln.strip()):
            market = m[1]
        elif market and not ln.startswith("•"):
            market = ""
        f = re.match(r"• (외국인|기관|개인|기타법인)", ln) if market else None
        t = TAIL.search(ln) if f else None
        if not t:
            continue
        seen += 1
        x = (old if t[4] else rec).get((market, f[1]))
        what = f"{market} {f[1]} '{t[0]}'"
        if not x or x["ended"] == "missing":
            r.add("❔", g, f"{what}: " + (f"{x['gap']} 마감 수급 기록이 없음 (최소 {x['days']}일)" if x else "그날 마감 수급 기록이 없음"))
        elif (x["days"], x["side"]) != (int(t[1]), t[2]):
            r.add("❌", g, f"{what} ≠ 다시 세면 {x['days']}일 연속 {x['side']}")
        elif t[3] and abs(blog.eok(t[3].strip()) - x["total"]) > 1.5:
            r.add("❌", g, f"{what} ≠ 다시 더한 누적 {x['total']:+,.0f}억")
        else:
            good += 1
    # 문장 속 연속 기록 (수급 줄 밖)
    from .ledger import STREAK
    known = {(a, x["days"]) for d in (rec, old) for (_, a), x in d.items()}
    for ln in lines:
        if ln.startswith("• ") and TAIL.search(ln):
            continue
        for a, n in STREAK.findall(ln):
            seen += 1
            if (a, int(n)) in known:
                good += 1
            else:
                r.add("⚠️" if known else "❔", g, f"문장의 '{a} {n}일 연속'을 기록에서 다시 세지 못함 ← {ln[:60]}")
    if good:
        r.add("✅", g, f"연속 일수·누적 {good}/{seen}건이 상태 파일로 다시 센 값과 같음")
    elif not seen:
        r.add("✅", g, "본문에 연속 기록 표현 없음")


# ---------- (4) 날짜·요일 ----------
def check_dates(r: Run) -> None:
    g, n, bad = "날짜", 0, 0
    hol, nxt = r.settings.extra_holidays, next_trading_day(r.day, r.settings.extra_holidays)
    source = {ln for _, ln in blog.material_lines(r.mat)}
    for ln in body_lines(r):
        for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})\(([월화수목금토일])\)", ln):
            n += 1
            try:
                d = date(blog._near(int(m[1]), int(m[2]), r.day).year, int(m[1]), int(m[2]))
            except ValueError:
                d = None
            if d is None or WEEKDAYS[d.weekday()] != m[3]:
                bad += 1
                r.add("❌", g, f"{m[0]}: " + (f"실제로는 {WEEKDAYS[d.weekday()]}요일" if d else "없는 날짜") + f" ← {ln[:60]}")
            before = ln[max(0, m.start() - 8):m.start()]
            word = re.search(r"(오늘|내일|다음 거래일)\s?\(?$", before)
            want = {"오늘": r.day, "내일": r.day + timedelta(days=1), "다음 거래일": nxt}.get(word[1]) if word else None
            if want and d and d != want and r.kind != "us_close":
                bad += 1
                r.add("❌", g, f"'{word[1]} {m[0]}': {word[1]}은 {blog.short(want)} ← {ln[:60]}")
        if r.kind == "kr_close" and "내일" in ln and not is_trading_day(r.day + timedelta(days=1), hol) and not re.search(r"휴장|쉬|쉽|열리지", ln):
            copied = any(ln.lstrip("• ") in s or s in ln for s in source if len(s) > 5)
            r.add("⚠️" if copied else "❌", g, f"내일({blog.short(r.day + timedelta(days=1))})은 휴장일, 다음 거래일은 {blog.short(nxt)} ← {ln[:60]}")
            bad += 1
    if not bad:
        r.add("✅", g, f"날짜·요일 {n}개가 달력과 맞음")


# ---------- (5) 일정 ----------
def check_calendar(r: Run) -> None:
    items = r.mat["data"].get("items") or []
    if r.kind not in ("calendar", "outlook") or not items:
        return
    g, both, calc = "일정", 0, 0
    start, end = date.fromisoformat(items[0]["date"]), date.fromisoformat(items[-1]["date"])
    nq, e1 = r.get("nasdaq_items", "나스닥 경제 캘린더", start, end)
    ff, e2 = r.get("ff_items", "ForexFactory 캘린더", start, end)
    fomc, _ = r.get("fomc_days", "연준 공식 일정") if any("FOMC" in i["name"] or "연준 의장" in i["name"] for i in items) else (set(), "")
    unknown: dict[str, list[str]] = {}
    for i in items:
        d = date.fromisoformat(i["date"])
        what = f"{blog.short(d)} {i['time']} {i['name']}".replace("  ", " ")
        if i.get("manual"):
            r.add("⚠️", g, f"{blog.short(d)} {i['text']}: 직접 등록한 일정(자동 출처 대조 없음)")
            continue
        if i["earnings"]:
            continue
        if i["src"] != "econ":
            calc += 1
            continue
        found, gaps = {}, []
        for src, got, err in (("나스닥", nq, e1), ("ForexFactory", ff, e2)):
            rows, bad = got or ([], set())
            hit = [x for x in rows if x["name"] == i["name"] and abs((date.fromisoformat(x["date"]) - d).days) <= 1]
            if hit:
                same = next((x for x in hit if (x["date"], x["time"]) == (i["date"], i["time"])), hit[0])
                found[src] = same["time"] if same["date"] == i["date"] else f"{blog.short(date.fromisoformat(same['date']))} {same['time']}".strip()
            elif err or i["date"] in bad or (d - timedelta(days=1)).isoformat() in bad and i["time"] < "12:00":
                gaps.append(src)
        wrong = {s: t for s, t in found.items() if t and i["time"] and t != i["time"]}
        if wrong:
            r.add("⚠️" if i.get("varies") else "❌", g, f"{what}: 시각이 다름 ({', '.join(f'{s} {t}' for s, t in wrong.items())})")
        elif len(found) == 2 or (found and fomc and i["src"] == "econ" and any(abs((d - x).days) <= 1 for x in fomc) and re.search(r"FOMC|연준 의장", i["name"])):
            both += 1
        elif found and gaps:
            unknown.setdefault(f"{next(iter(found))}에만 있고 {gaps[0]} 쪽은 그날을 확인 못 함", []).append(what)
        elif found:
            r.add("⚠️", g, f"{what}: {next(iter(found))}에만 있음")
        elif len(gaps) == 2:
            unknown.setdefault("두 출처 모두 그날을 확인 못 함", []).append(what)
        else:
            r.add("⚠️", g, f"{what}: 다시 조회한 두 출처에서 찾지 못함")
    for why, rows in unknown.items():
        r.add("❔", g, f"{why}: {len(rows)}건 ({', '.join(rows[:4])}{' …' if len(rows) > 4 else ''})")
    if both:
        r.add("✅", g, f"{both}건은 두 출처에 같은 시각으로 있음")
    if calc:
        r.add("✅", g, f"휴장·만기 등 {calc}건은 거래소 달력으로 계산한 일정")
    if n := sum(bool(i["earnings"]) for i in items):
        r.add("⚠️", g, f"실적 일정 {n}건은 나스닥 한 곳에만 있음 (ForexFactory 는 실적을 다루지 않음)")


# ---------- (6) 실적·공시 ----------
def check_company(r: Run) -> None:
    for c in r.mat["data"].get("companies") or [] if r.kind == "bigtech" else []:
        act, et = c.get("actual"), date.fromisoformat(c["et_day"]) if c.get("et_day") else r.day
        if act is None or not c["symbol"]:
            r.add("❔", "실적", f"{c['name']}: 스냅샷에 실제 EPS 가 없음")
            continue
        yh, e1 = r.get("yahoo_eps", f"야후 {c['symbol']} 분기 실적", c["symbol"], et)
        if not yh:
            r.add("❔", "실적", f"{c['name']} 야후 분기 실적 {e1 or '아직 없음'}")
        elif abs(yh[0] - float(act)) < 0.006:
            r.add("✅", "실적", f"{c['name']} EPS {act} = 야후 {yh[0]} ({yh[1]} 분기)")
        else:
            r.add("⚠️", "실적", f"{c['name']} EPS 본문 {act} / 야후 희석 EPS {yh[0]} ({yh[1]} 분기, 회계 기준이 다를 수 있음)")
        rows, e2 = r.get("nasdaq_eps", f"나스닥 {c['symbol']} 실적 표", c["symbol"])
        hit = next((x for x in rows or [] if str(x.get("dateReported", "")).replace(" ", "") in (f"{et.month}/{et.day}/{et.year}", f"{et:%m/%d/%Y}")), None)
        if not hit:
            r.add("❔", "실적", f"{c['name']} 나스닥 실적 표 {e2 or '그날 발표분 없음'}")
        else:
            v = float(str(hit.get("eps")).replace("$", "") or 0)
            r.add("✅" if abs(v - float(act)) < 0.006 else "❌", "실적", f"{c['name']} EPS 본문 {act} / 나스닥 {v}")
    for i in r.mat["data"].get("items") or [] if r.kind == "kr_corp" else []:
        got, e = r.get("dart_item", "DART 공시 목록", r.settings, i)
        if e:
            r.add("❔", "공시", f"{i['company']} {i['title']}: DART {e}")
        elif not got:
            r.add("❌", "공시", f"{i['company']} {i['title']}: 접수번호 {i['no']} 를 DART 에서 찾지 못함")
        else:
            wrong = [w for w, a, b in (("회사명", got.get("corp_name"), i["company"]), ("접수일", got.get("rcept_dt"), i["date"].replace("-", "")),
                                       ("제목", " ".join(str(got.get("report_nm")).split()), i["title"])) if a != b]
            wrong += [] if i["no"] in i["link"] and i["link"] in r.text else ["원문 링크"]
            r.add("❌" if wrong else "✅", "공시", f"{i['company']} {i['title']}: " + (f"{', '.join(wrong)} 다름" if wrong else "회사명·접수일·링크 일치"))


# ---------- (7) 금지 표현·형식 ----------
TITLE = {"kr_close": r"\[국내 마감\] \d\d/\d\d\([월화수목금]\) 코스피 [+-]\d+\.\d\d% [\d,]+\.\d\d 마감 \| .+",
         "weekly": r"\[주간 시황\] \d\d/\d\d~\d\d/\d\d 코스피 .+ \| .+", "calendar": r"\[경제 일정\] \d\d/\d\d~\d\d/\d\d .+ \| .+",
         "release": r"\[경제 지표\] \d\d/\d\d\(.\) .+ \| .+", "us_close": r"\[미국 마감\] \d\d/\d\d\(.\) .+ \| .+",
         "kr_corp": r"\[국내 기업\] \d\d/\d\d~\d\d/\d\d .+ \| .+", "bigtech": r"\[빅테크 실적\] .+ \| .+",
         "outlook": r"\[월간 전망\] \d{4}년 \d{1,2}월 결산·\d{1,2}월 전망 \| .+"}


def check_form(r: Run) -> None:
    g, bad = "형식", 0
    source = " ".join(ln for _, ln in blog.material_lines(r.mat))
    for ln in body_lines(r):
        for m in blog.MARKDOWN.finditer(ln):
            bad += 1
            r.add("❌", g, f"마크다운 기호 '{m[0].strip()}' ← {ln[:60]}")
        for m in blog.ADVICE.finditer(ln):
            bad += 1
            r.add("⚠️" if m[0] in source else "❌", g, f"권유·단정 표현 '{m[0]}'" + (" (발송본에서 옮긴 줄)" if m[0] in source else "") + f" ← {ln[:60]}")
    if not re.fullmatch(TITLE[r.kind], r.text.split("\n", 1)[0]):
        bad += 1
        r.add("❌", g, f"제목 형식이 다름: {r.text.split(chr(10), 1)[0][:80]}")
    for what, s in (("텔레그램 안내", blog.PROMO), ("텔레그램 링크", blog.CHANNEL_LINK), ("면책 문구", blog.DISCLAIMER), ("#경분이네", "#경분이네")):
        if s not in r.text:
            bad += 1
            r.add("❌", g, f"{what} 없음")
    if not bad:
        r.add("✅", g, "제목·면책·텔레그램 링크·해시태그 있음, 금지 표현·마크다운 없음")


CHECKS = (check_numbers, check_index, check_fx, check_us, check_flows, check_streaks, check_dates, check_calendar, check_company, check_form)


def run(mat: dict, text: str, settings, now: datetime | None = None, deps: dict | None = None) -> tuple[list[dict], list[str]]:
    r = Run(mat, text, settings, now or datetime.now(KST), deps)
    for fn in CHECKS:
        try:
            fn(r)
        except Exception as e:  # noqa: BLE001 - 검사 하나가 실패해도 나머지 결과는 보냄
            log.exception("blog check failed: %s", fn.__name__)
            r.add("❔", fn.__name__.removeprefix("check_"), f"검사 도중 오류 ({type(e).__name__})")
    return r.out, [f"{k} — {v}" for k, v in r.stamp.items()]
