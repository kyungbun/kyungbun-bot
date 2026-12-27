"""네이버 블로그 '경분이네' 글 초안 (2026-12-27 요청). 관리자 DM 전용, 채널로는 보내지 않는다.

- 재료: 채널 실제 발송본(drafts.json status=published), 자동 속보 기록(flash_state), 상태 파일·스냅샷, 일정·공시 수집값.
- 숫자 줄은 코드가 발송본에서 그대로 옮기고, AI 는 문장 칸(SLOTS)만 쓴다. AI 문장 속 숫자는 {L3.1} 자리표시자로만 (docs/writer_slots.md 와 같은 원칙).
- 계산한 값(주간·월간 등락률, 합계)은 mat['calcs'] 에 식을 남기고 blog_check 가 다시 계산한다.
- 저장: data/blog/YYYY-MM-DD_kind.txt / .json (30일). 켜고 끄기: data/blog/settings.json (config.yaml 은 서버에서 고치면 자동 배포가 막힘).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import flash, phrases, slots, state, us_calendar
from .basis import WEEKDAYS, is_trading_day, next_trading_day, previous_trading_day
from .config import DATA_DIR, KIND_LABEL
from .mood import MOODS
from .writer import normalize_arrows

log = logging.getLogger(__name__)
DIR = DATA_DIR / "blog"
DRAFTS = DATA_DIR / "drafts.json"
KEEP_DAYS = 30
LIMIT = 3800
SEP = "━━━━━━━━━━━━━━━"
CHANNEL_LINK = "https://t.me/kyungbun_kr"
PROMO = ("📢 매일 아침·점심·마감 브리핑은 텔레그램에서!\n"
         "경분이가 평일 아침 브리핑, 장중 속보, 마감 시황을 텔레그램 채널로 전해드리고 있어요.\n"
         f"👉 경분이네 국내주식 브리핑: {CHANNEL_LINK}\n"
         "도움이 되셨다면 공감❤️과 이웃 추가 부탁드려요! 🐾")
DISCLAIMER = ("⚠️ 이 글은 정보 제공을 목적으로 작성되었으며, 특정 종목의 매수·매도를 권유하지 않습니다. 투자 판단과 그 결과에 대한 책임은 "
              "투자자 본인에게 있습니다. 수급 수치는 경분이 텔레그램 채널 집계 기준이며, 한국거래소 확정치와 다를 수 있습니다.")

KINDS = {   # 종류: (이름, 블로그 카테고리, 고정 해시태그 3개, 단계)
    "kr_close": ("국내 마감", "시황 → 국내 마감", ("코스피", "코스닥", "마감시황"), 1),
    "weekly": ("주간 시황", "시황 → 주간 시황", ("주간시황", "코스피", "국내증시"), 1),
    "calendar": ("경제 일정", "경제 일정·지표", ("경제일정", "경제지표", "증시일정"), 1),
    "release": ("경제 지표", "경제 일정·지표", ("경제지표", "미국증시", "지표발표"), 1),
    "us_close": ("미국 마감", "시황 → 미국 마감", ("미국증시", "나스닥", "뉴욕증시"), 2),
    "kr_corp": ("국내 기업", "실적·공시 → 국내 기업", ("공시", "국내주식", "기업공시"), 2),
    "bigtech": ("빅테크 실적", "실적·공시 → 빅테크", ("빅테크", "미국주식", "실적발표"), 2),
    "outlook": ("월간 전망", "전망·이슈 정리", ("증시전망", "월간시황", "코스피전망"), 2),
}
DEFAULTS = {"kr_close": ("20:40", "trading"), "weekly": ("11:40", ["sat"]), "calendar": ("21:40", ["sun"]),
            "release": ("07:50", "tier1_release"), "us_close": ("07:40", "us_trading_next"), "kr_corp": ("21:00", ["fri"]),
            "bigtech": ("07:50", "us_earn_sent"), "outlook": ("15:00", "last_sun")}
RULE_DAYS = ("trading", "us_trading_next", "last_sun", "tier1_release", "us_earn_sent")
DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WAIT_FOR = {"weekly": "us_weekly", "calendar": "weekly"}      # 이 발송본이 승인된 뒤에 만듦 (늦으면 승인 직후)
WAIT_UNTIL = time(23, 50)
LATE_LIMIT = timedelta(hours=3)                               # 봇이 꺼져 있다 켜져도 이 안이면 만듦


class NoMaterial(RuntimeError):
    """재료(발송본)가 없거나 휴장일: 관리자에게 이 한 줄만 보내고 끝."""


# ---------- 설정 ----------
def _overrides() -> dict:
    try:
        return json.loads((DIR / "settings.json").read_text(encoding="utf-8")).get("kinds") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def enabled(settings) -> bool:
    """전체 스위치 (config blog.enabled). 꺼져 있으면 봇은 예약·명령·버튼을 모두 쉬게 함."""
    return bool(((getattr(settings, "raw", {}) or {}).get("blog") or {}).get("enabled", False))


def cfg(settings) -> dict:
    raw = (getattr(settings, "raw", {}) or {}).get("blog") or {}
    if str(raw.get("deliver_to", "admin")) != "admin":
        raise ValueError("config blog.deliver_to 는 admin 만 됨 (채널 발송 안 함)")
    over, kinds = _overrides(), {}
    for k, (at, days) in DEFAULTS.items():
        c = (raw.get("kinds") or {}).get(k) or {}
        when = c.get("trigger") or c.get("days") or days
        if not (when in RULE_DAYS if isinstance(when, str) else when and all(d in DOW for d in when)):
            raise ValueError(f"config blog.kinds.{k}: 모르는 요일·조건 {when!r}")
        h, m = map(int, str(c.get("at") or at).split(":"))
        kinds[k] = {"enabled": bool(over.get(k, c.get("enabled", False))), "at": time(h, m), "when": when}
    return {"enabled": enabled(settings), "kinds": kinds}


def set_enabled(kind: str, on: bool) -> None:
    kinds = {**_overrides(), kind: on}
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "settings.json").write_text(json.dumps({"kinds": kinds}, ensure_ascii=False), encoding="utf-8")


def day_matches(when, day: date, settings) -> bool:
    if isinstance(when, list):
        return DOW[day.weekday()] in when
    if when == "trading":
        return is_trading_day(day, settings.extra_holidays)
    if when == "us_trading_next":                  # 한국 아침 = 방금 끝난 뉴욕 세션(전날)이 개장일이었나
        return us_calendar.is_us_trading_day(day - timedelta(days=1), (settings.us or {}).get("extra_holidays") or [])
    if when == "last_sun":
        return day.weekday() == 6 and (day + timedelta(days=7)).month != day.month
    return True                                    # 사건 조건(tier1_release·us_earn_sent)은 재료가 있는지로 판단


# ---------- 발송본 읽기 ----------
def label(d: date) -> str:
    return f"{d.month:02d}/{d.day:02d}({WEEKDAYS[d.weekday()]})"


def short(d: date) -> str:
    return f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]})"


def published(path: Path | None = None) -> list[dict]:
    """채널로 나간 초안 (작성 시각 순)."""
    try:
        raw = json.loads((path or DRAFTS).read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return []
    return sorted((d for d in raw.values() if d.get("status") == "published" and d.get("text") and not d.get("test")),
                  key=lambda d: str(d.get("created_at")))


def sent_on(day: date, kind: str, rows: list[dict]) -> dict | None:
    got = [d for d in rows if d.get("kind") == kind and str(d.get("created_at"))[:10] == day.isoformat()]
    return got[-1] if got else None


def _source(d: dict) -> dict:
    return {"kind": d["kind"], "at": str(d["created_at"])[:16].replace("T", " "), "text": d["text"]}


def _snapshot(d: dict | None) -> dict:
    try:
        return json.loads(Path((d or {}).get("snapshot_path") or "").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def flash_sent(start: datetime, end: datetime, rows: list[dict], settings) -> list[dict]:
    """(start, end] 에 발표된 지표 가운데 채널로 나간 속보: 자동 발송(flash_state)과 승인 발송. [{at, tier, names, text, reaction}]"""
    out, c = [], flash.cfg(settings)
    st = flash.load_state()
    approved = {}
    for d in rows:
        if d.get("kind") == "flash":
            snap = _snapshot(d)
            if snap.get("event") and snap.get("stage") in ("①", "②"):
                approved[(snap["event"], snap["stage"])] = d["text"]
    for day in st["days"].values():
        for iso, ev in (day.get("events") or {}).items():
            at = datetime.fromisoformat(iso)
            if not start < at <= end:
                continue
            names = [r["name"] for r in ev.get("sent_rows") or []]
            text = ev.get("text") if ev.get("first") == "sent" else approved.get((iso, "①"))
            rx = ev.get("reaction") or {}
            shown = rx.get("sent") or (rx.get("ok") and ev.get("first") == "sent")
            out.append({"at": iso, "tier": min((flash.tier(n, c) or 9 for n in names), default=9), "names": names, "text": text or "",
                        "reaction": rx.get("text", "") if shown else approved.get((iso, "②"), "")})
    return sorted(out, key=lambda x: x["at"])


BULLET = ("•", "-", "·")


def sections(text: str) -> list[tuple[str, list[str]]]:
    """발송본 → [(제목 줄, [본문 줄])]. 글머리표 없는 줄은 새 섹션의 제목 (한 줄짜리 '🌅 …'·'💱 …'도 제목만 있는 섹션)."""
    out: list[tuple[str, list[str]]] = []
    for ln in (s.strip() for s in text.splitlines()):
        if not ln or ln.startswith("⚠️"):
            continue
        if ln.startswith(BULLET) and out:
            out[-1][1].append(ln.lstrip("•-· ").strip())
        else:
            out.append((ln, []))
    return out


def pick(text: str, rx: str, *, titled: bool = False) -> list[str]:
    """제목이 rx 에 맞는 섹션들의 줄. 본문이 없는 한 줄 섹션은 제목 자체(앞 이모지 뺌). titled: 줄마다 ' (제목 괄호)' 기준을 붙이지 않고 그대로."""
    out = []
    for head, body in sections(text):
        if re.search(rx, head):
            out += body or ([] if titled else [re.sub(r"^[^\w가-힣]+", "", head)])
    return out


INDEX_RX = re.compile(r"(코스피|코스닥)\s+(\d[\d,]*\.\d+)\s*[🔺🔽➖]?\s*([+-]?\d+\.\d+)%")
FLOW_RX = re.compile(r"^(외국인|기관|개인|기타법인)(\(추정\))?\s+([+-](?:\d+조(?:\s?[\d,]+억)?|[\d,]+억))\s*(\(.*\))?$")


def eok(s: str) -> float:
    m = re.fullmatch(r"([+-]?)(?:(\d[\d,]*)조)?\s?(?:(\d[\d,]*)억)?", s.strip())
    v = float((m[2] or "0").replace(",", "")) * 10000 + float((m[3] or "0").replace(",", ""))
    return -v if m[1] == "-" else v


def indexes(text: str) -> dict[str, dict]:
    """마감 발송본의 지수: {'코스피': {price, pct}} (첫 번째 값 = 📊 지수 섹션)."""
    out: dict[str, dict] = {}
    for ln in pick(text, r"📊"):
        for n, p, c in INDEX_RX.findall(ln):
            out.setdefault(n, {"price": float(p.replace(",", "")), "pct": float(c)})
    return out


def flows(text: str) -> dict[str, dict[str, dict]]:
    """마감 발송본의 수급: {'코스피': {'외국인': {value, tail, est}}}."""
    out: dict[str, dict] = {}
    for head, body in sections(text):
        m = re.search(r"💰\s*(코스피|코스닥)", head)
        for ln in body if m else ():
            if f := FLOW_RX.match(ln):
                out.setdefault(m[1], {})[f[1]] = {"value": eok(f[3]), "text": f[3], "tail": f[4] or "", "est": bool(f[2])}
    return out


# ---------- 재료 모으기 ----------
def _mat(kind: str, day: date, **kw) -> dict:
    return {"kind": kind, "day": day.isoformat(), "sources": [], "lines": [], "calcs": [], "dates": [], "missing": [], "data": {}, **kw}


def _need(day: date, kind: str, rows: list[dict], blog_kind: str) -> dict:
    d = sent_on(day, kind, rows)
    if not d:
        raise NoMaterial(f"📝 {short(day)} {KIND_LABEL[kind]} 채널 발송본이 없어 {KINDS[blog_kind][0]} 초안 없음")
    return d


def _calc(mat: dict, op: str, name: str, args: list, text: str, note: str = "") -> str:
    mat["calcs"].append({"op": op, "name": name, "args": args, "text": text, "note": note})
    return text


def pct_text(a: float, b: float) -> str:
    v = round((a / b - 1) * 100, 2) + 0.0
    return f"{'🔺' if v > 0 else '🔽' if v < 0 else ''}{v:+.2f}%"


def _dates(mat: dict, *days: date) -> None:
    mat["dates"] += [d.isoformat() for d in days if d.isoformat() not in mat["dates"]]


def gather(kind: str, day: date, settings, now: datetime | None = None, deps: dict | None = None, final_flows: dict | None = None) -> dict:
    rows = published()
    now = now or datetime.now(settings.tz)
    mat = {"kr_close": _g_kr_close, "weekly": _g_weekly, "calendar": _g_calendar, "release": _g_release, "us_close": _g_us_close,
           "kr_corp": _g_kr_corp, "bigtech": _g_bigtech, "outlook": _g_outlook}[kind](day, settings, rows, now, deps or {})
    if final_flows:
        _use_final_flows(mat, final_flows)
    return mat


def _day_alerts(day: date, mat: dict, rows: list[dict], settings) -> None:
    """그날 장중 속보(지수·환율)와 지표 속보."""
    names = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}
    for a in state.load(day).get("alerts_sent") or []:
        if a.get("code") in names and a.get("change_pct") is not None:
            mat["sources"].append({"kind": "alert", "at": f"{day} {a.get('time', '')}",
                                   "text": f"🚨 장중 속보\n• {a.get('time', '')} {names[a['code']]} {a['change_pct']:+.2f}%"})
    start = datetime.combine(day, time(0, 0), settings.tz)
    for e in flash_sent(start, start + timedelta(hours=20), rows, settings):
        if e["text"]:
            mat["sources"].append({"kind": "flash", "at": e["at"][:16].replace("T", " "), "text": "\n".join(x for x in (e["text"], e["reaction"]) if x)})


def _g_kr_close(day, settings, rows, now, deps):
    if not is_trading_day(day, settings.extra_holidays):
        raise NoMaterial(f"📝 {short(day)} 오늘은 휴장일이라 국내 마감 초안 없음")
    closing = _need(day, "closing", rows, "kr_close")
    mat = _mat("kr_close", day)
    for k in ("morning", "early", "midday"):
        d = sent_on(day, k, rows)
        if d:
            mat["sources"].append(_source(d))
        else:
            mat["missing"].append(f"{KIND_LABEL[k]} 발송본 없음")
    mat["sources"].append(_source(closing))
    _day_alerts(day, mat, rows, settings)
    nxt = next_trading_day(day, settings.extra_holidays)
    _dates(mat, day, nxt)
    mat["next"] = nxt.isoformat()
    if not indexes(closing["text"]).get("코스피"):
        raise NoMaterial(f"📝 {short(day)} 마감 발송본에서 코스피 종가 줄을 찾지 못해 국내 마감 초안 없음")
    return mat


def text_of(mat: dict, kind: str) -> str:
    return next((s["text"] for s in reversed(mat["sources"]) if s["kind"] == kind), "")


def week_of(day: date, holidays=()) -> list[date]:
    """주간 글의 거래일: 토·일이면 그 주, 월~금이면 그 주 월요일 ~ 그날."""
    monday = day - timedelta(days=day.weekday())
    return [d for d in (monday + timedelta(days=i) for i in range(5)) if d <= day and is_trading_day(d, holidays)]


def _close_of(d: date, rows: list[dict]) -> tuple[dict, str]:
    """그날 지수 종가 {이름: 값}, 출처. 발송본 → 그날 마감 스냅샷."""
    sent = sent_on(d, "closing", rows)
    got = {n: v["price"] for n, v in indexes(sent["text"]).items()} if sent else {}
    if got:
        return got, "발송본"
    from . import daystate
    snap = daystate.load_snapshot(d, "closing") or {}
    return {r["name"]: float(r["price"]) for r in snap.get("kr_indexes") or [] if r.get("name") in ("코스피", "코스닥") and r.get("price")}, "스냅샷"


def _flow_of(d: date, rows: list[dict]) -> dict[str, dict[str, float]]:
    """그날 수급(억원). 발송본 → 상태 파일·스냅샷."""
    sent = sent_on(d, "closing", rows)
    got = {m: {a: v["value"] for a, v in f.items()} for m, f in flows(sent["text"]).items()} if sent else {}
    if got:
        return got
    from .closingctx import FLOW_ACTORS, INDEX_NAME, _closing_flows
    return {INDEX_NAME[c]: {a: float(f[k]) for a, k in FLOW_ACTORS if f.get(k) is not None}
            for c, f in (_closing_flows(d, None) or {}).items() if c in INDEX_NAME}


def _index_table(mat: dict, days: list[date], base_day: date, rows: list[dict], word: str) -> None:
    """요일별 종가 표와 기간 등락(재계산) → mat['data']['table'|'change'], 계산식."""
    table, closes = [], {}
    for d in days:
        got, src = _close_of(d, rows)
        closes[d] = got
        if not got:
            mat["missing"].append(f"{short(d)} 지수 종가 없음 (마감 발송본·스냅샷 없음)")
            continue
        if src != "발송본":
            mat["missing"].append(f"{short(d)} 마감 발송본 없음 → 스냅샷 종가 사용")
        table.append(f"{short(d)} " + " · ".join(f"{n} {got[n]:,.2f}" for n in ("코스피", "코스닥") if n in got))
        _dates(mat, d)
    base, src = _close_of(base_day, rows)
    if not base:
        mat["missing"].append(f"기준 {short(base_day)} 종가 없음 → {word} 등락률을 쓰지 않음")
    elif src != "발송본":
        mat["missing"].append(f"기준 {short(base_day)} 마감 발송본 없음 → 스냅샷 종가 사용")
    change, last = [], closes.get(days[-1]) or {}
    for n in ("코스피", "코스닥"):
        if base.get(n) and last.get(n):
            _dates(mat, base_day)
            t = _calc(mat, "pct", f"{n} {word} 등락률", [last[n], base[n]], pct_text(last[n], base[n]))
            change.append(f"{n} {last[n]:,.2f} {t} ({short(base_day)} 종가 {base[n]:,.2f} 대비)")
    mat["lines"] += table + change
    mat["data"].update(table=table, change=change, base_day=base_day.isoformat(), days=[d.isoformat() for d in days])


def _g_weekly(day, settings, rows, now, deps):
    from .closingctx import fmt_eok
    hol = settings.extra_holidays
    days = week_of(day, hol)
    sent = [sent_on(d, "closing", rows) for d in days]
    if not any(sent):
        raise NoMaterial(f"📝 {short(day)} 주간의 마감 발송본이 없어 주간 시황 초안 없음")
    mat = _mat("weekly", day)
    mat["sources"] += [_source(d) for d in sent if d]
    monday = day - timedelta(days=day.weekday())
    us = next((d for d in reversed(rows) if d["kind"] == "us_weekly" and monday + timedelta(days=5) <= date.fromisoformat(d["created_at"][:10])
               <= monday + timedelta(days=6)), None)
    if us:
        mat["sources"].append(_source(us))
    else:
        mat["missing"].append("미국 주간 브리핑 발송본 없음 → 미국 주간 섹션 생략")
    _index_table(mat, days, previous_trading_day(monday, hol), rows, "주간")
    per = {d: _flow_of(d, rows) for d in days}
    out = []
    for m in ("코스피", "코스닥"):
        for a in ("외국인", "기관", "개인"):
            vals = [per[d].get(m, {}).get(a) for d in days]
            if any(v is None for v in vals):
                mat["missing"].append(f"{m} {a} 수급이 빠진 날이 있어 주간 합계를 쓰지 않음")
                continue
            t = _calc(mat, "sum", f"{m} {a} 주간 합계", vals, fmt_eok(sum(vals)))
            out.append(f"{m} {a} {t}")
    mat["lines"] += out
    mat["data"]["flows"] = out
    mat["data"]["per_day"] = {d.isoformat(): f for d, f in per.items()}
    return mat


# 지표마다 '왜 중요한지' 한 줄 (고정 문장, 숫자 없음)
EXPLAIN = [
    (r"FOMC 금리|FOMC 기준금리", "미국 중앙은행(연준)이 기준금리를 정하는 회의예요. 전 세계 돈의 값을 정하는 셈이라 주식·환율·채권이 모두 반응해요."),
    (r"의사록", "지난 금리 회의에서 위원들이 나눈 이야기를 정리한 기록이에요. 금리를 보는 연준의 속마음을 엿볼 수 있어요."),
    (r"연준 의장", "금리 결정 뒤 의장의 말에서 앞으로의 금리 방향을 읽으려고 시장이 귀를 기울여요."),
    (r"근원 소비자물가|근원 CPI", "값이 출렁이는 식품·에너지를 뺀 물가예요. 물가의 큰 흐름을 보여줘서 연준이 눈여겨봐요."),
    (r"소비자물가|CPI", "장바구니 물가가 얼마나 올랐는지 보여주는 지표예요. 물가가 높으면 금리를 내리기 어려워져요."),
    (r"비농업", "미국에서 농업을 뺀 일자리가 한 달 동안 얼마나 늘었는지 보여줘요. 경기 체력을 재는 대표 지표예요."),
    (r"실업률", "일하고 싶은데 일자리가 없는 사람의 비율이에요. 연준이 물가와 함께 보는 두 기둥 가운데 하나예요."),
    (r"한국은행", "우리나라 기준금리를 정하는 회의예요. 대출 금리와 원/달러 환율, 은행주·건설주에 바로 닿아요."),
    (r"PCE", "연준이 물가 목표를 볼 때 기준으로 삼는 지표예요."),
    (r"실업수당", "일자리를 잃고 새로 수당을 신청한 사람 수예요. 매주 나와서 고용 분위기를 가장 빨리 보여줘요."),
    (r"미국 GDP", "미국 경제가 얼마나 컸는지 보여주는 성적표예요."),
]


def explain(name: str) -> str:
    return next((t for rx, t in EXPLAIN if re.search(rx, name)), "")


def _collect_calendar(start: date, end: date, settings, deps: dict) -> tuple[list[dict], list[str]]:
    if deps.get("calendar"):
        return deps["calendar"](start, end)
    from .sources import econcal, fed
    try:
        fomc = fed.decision_days() or None
    except Exception:  # noqa: BLE001 - 연준 공식 일정 대조만 빠짐
        fomc = None
    c = (settings.raw or {}).get("calendar") or {}
    return econcal.collect(start, end, lambda d: is_trading_day(d, settings.extra_holidays),
                           c.get("earnings_min_market_cap_billion", 100), c.get("earnings_per_day", 6), fomc)


def _items(raw: list[dict]) -> list[dict]:
    from .sources.econcal import FOMC_NAMES
    out = []
    for i in sorted(raw, key=lambda i: (i["kst_date"], i["kst"] is None, i["kst"].isoformat() if i["kst"] else "")):
        out.append({"date": i["kst_date"].isoformat(), "time": i["kst"].strftime("%H:%M") if i["kst"] else "", "name": i.get("name") or "",
                    "text": i["text"], "priority": i.get("priority", 2), "holiday": bool(i.get("market_holiday")),
                    "earnings": (i.get("earnings") or {}).get("symbol", ""),
                    "src": "econ" if i.get("rows") or i.get("name") in FOMC_NAMES else "calendar", "varies": bool(i.get("time_varies"))})
    return out


def _tier1(name: str, settings) -> bool:
    return flash.tier(name, flash.cfg(settings)) == 1


def _g_calendar(day, settings, rows, now, deps):
    from . import events
    from .sources import econcal
    start, end = events.next_week_range(day)
    raw, errs = _collect_calendar(start, end, settings, deps)
    if econcal.CALENDAR_FAILED in errs:
        raise NoMaterial(f"📝 {short(start)}~{short(end)} 경제지표 일정을 받지 못해 경제 일정 초안 없음 (잠시 뒤 /blog calendar)")
    items = _items(raw)
    for m in events.between(start, end):
        items = [{"date": m["date"], "time": (t := re.match(r"\d{1,2}:\d{2}", x)) and t[0].zfill(5) or "", "name": "", "text": x, "priority": 1,
                  "holiday": False, "earnings": "", "src": "manual", "varies": False, "manual": True} for x in m["items"]] + items
    if not items:
        raise NoMaterial(f"📝 {short(start)}~{short(end)} 확인된 일정이 없어 경제 일정 초안 없음")
    items.sort(key=lambda i: (i["date"], not i.get("manual"), not i["time"], i["time"]))
    mat = _mat("calendar", day, start=start.isoformat(), end=end.isoformat())
    mat["data"]["items"] = items
    mat["missing"] += [f"{e.split(': ', 1)[1]} 경제지표 일정 수집 실패" for e in errs if e.startswith(econcal.DAY_FAILED)]
    mat["lines"] += [f"{short(date.fromisoformat(i['date']))} {i['text']}" for i in items]
    _dates(mat, *(start + timedelta(days=i) for i in range(7)))
    d = next((d for d in reversed(rows) if d["kind"] == "weekly" and d["created_at"][:10] == day.isoformat()), None)
    if d:
        mat["sources"].append(_source(d))
    rank = sorted((i for i in items if not i["earnings"]), key=lambda i: (not _tier1(i["name"], settings), i["holiday"], i["priority"], i["date"], i["time"]))
    mat["data"]["must"] = [f"{short(date.fromisoformat(i['date']))} {i['text']}" for i in rank[:3]]
    seen = dict.fromkeys(i["name"] for i in items if i["name"] and not i["holiday"] and explain(i["name"]) and (_tier1(i["name"], settings) or i["priority"] == 1 or i in rank[:3]))
    mat["data"]["explain"] = [f"{n}: {explain(n)}" for n in seen]
    return mat


def _next_schedule(day: date, rows: list[dict]) -> tuple[list[str], dict | None]:
    """가장 최근 발송본의 일정 줄 가운데 day 뒤의 것 ('MM/DD(요일)…')."""
    for d in reversed([d for d in rows if d["created_at"][:10] <= day.isoformat() and d["kind"] in ("morning", "closing", "weekly", "us_close")][-6:]):
        got = []
        for ln in pick(d["text"], r"📅|⏳", titled=True):
            m = re.match(r"(\d{1,2})/(\d{1,2})\(", ln)
            if m and _near(int(m[1]), int(m[2]), day) >= day:
                got.append(ln)
        if got:
            return got, d
    return [], None


def _near(m: int, d: int, ref: date) -> date:
    """MM/DD → ref 와 가장 가까운 해의 날짜."""
    best = []
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            best.append(date(y, m, d))
        except ValueError:
            continue
    return min(best, key=lambda x: abs((x - ref).days)) if best else ref


def _g_release(day, settings, rows, now, deps):
    end = datetime.combine(day, cfg(settings)["kinds"]["release"]["at"], settings.tz)
    ev = [e for e in flash_sent(end - timedelta(days=1), end, rows, settings) if e["tier"] == 1]
    if not ev:
        raise NoMaterial(f"📝 {short(day)} 아침까지 하루 동안 발표된 1등급 지표가 없어 지표 초안 없음")
    sent = [e for e in ev if e["text"]]
    if not sent:
        raise NoMaterial(f"📝 1등급 지표({', '.join(n for e in ev for n in e['names']) or '이름 모름'})가 있었지만 채널로 나간 속보가 없어 지표 초안 없음")
    mat = _mat("release", day)
    for e in sent:
        mat["sources"].append({"kind": "flash", "at": e["at"][:16].replace("T", " "), "text": "\n".join(x for x in (e["text"], e["reaction"]) if x)})
        if not e["reaction"]:
            mat["missing"].append("시장 반응(15분) 속보가 채널로 나가지 않음 → 섹션 생략")
        _dates(mat, datetime.fromisoformat(e["at"]).date())
    mat["data"].update(names=[n for e in sent for n in e["names"]], events=sent)
    nxt, src = _next_schedule(day, rows)
    if src:
        mat["sources"].append(_source(src))
        mat["data"]["next"] = nxt[:6]
    else:
        mat["missing"].append("다음 일정 줄이 있는 최근 발송본 없음 → 섹션 생략")
    _dates(mat, day)
    return mat


def _g_us_close(day, settings, rows, now, deps):
    session = day - timedelta(days=1)
    us = settings.us or {}
    if not us_calendar.is_us_trading_day(session, us.get("extra_holidays") or []):
        raise NoMaterial(f"📝 미국 {short(session)} 장은 휴장({us_calendar.closed_reason(session, us.get('extra_holidays') or [])})이라 미국 마감 초안 없음")
    main = _need(day, "us_close", rows, "us_close")
    mat = _mat("us_close", day, session=session.isoformat())
    pre = sent_on(session, "us_pre", rows)
    if pre:
        mat["sources"].append(_source(pre))
    else:
        mat["missing"].append("미국장 프리뷰 발송본 없음")
    mat["sources"].append(_source(main))
    for d in rows:                                 # 밤사이 승인된 빅테크 실적 속보
        if d["kind"] == "us_earn" and f"{session}T20:00" <= d["created_at"][:16] <= f"{day}T09:00":
            mat["sources"].append(_source(d))
    _dates(mat, session, day)
    return mat


def _g_bigtech(day, settings, rows, now, deps):
    end = datetime.combine(day, cfg(settings)["kinds"]["bigtech"]["at"], settings.tz)
    got = [d for d in rows if d["kind"] == "us_earn" and end - timedelta(days=1) < datetime.fromisoformat(d["created_at"]) <= end]
    if not got:
        raise NoMaterial(f"📝 {short(day)} 아침까지 하루 동안 채널로 나간 빅테크 실적 속보가 없어 빅테크 초안 없음")
    mat, cos, about = _mat("bigtech", day), [], []
    for d in got:
        snap = _snapshot(d)
        e = snap.get("earnings") or {}
        mat["sources"].append(_source(d))
        cos.append({"symbol": snap.get("symbol") or e.get("symbol", ""), "name": e.get("name") or snap.get("symbol", ""), "actual": snap.get("actual"),
                    "et_day": e.get("et_day", ""), "forecast": e.get("eps_forecast", "")})
    names = [c["name"] for c in cos if c["name"]]
    for k in ("us_close", "morning", "early", "midday", "closing"):       # 매출·가이던스·국내 관련주는 채널 글에 나온 줄만
        d = sent_on(day, k, rows)
        hit = [ln for h, body in sections((d or {}).get("text", "")) for ln in body if any(n in ln for n in names)]
        if hit:
            mat["sources"].append(_source(d))
            about += hit
    mat["data"].update(companies=cos, about=list(dict.fromkeys(about)))
    if not any(re.search(r"매출|가이던스", x) for x in about):
        mat["missing"].append("매출·가이던스는 채널 글에 나오지 않아 싣지 않음")
    _dates(mat, day, *(date.fromisoformat(c["et_day"]) for c in cos if c["et_day"]))
    return mat


def _g_kr_corp(day, settings, rows, now, deps):
    from . import blog_dart
    days = week_of(day, settings.extra_holidays)
    if not settings.dart_api_key and not deps.get("dart"):
        raise NoMaterial("📝 DART_API_KEY 가 없어 국내 기업 공시 초안 없음")
    if not days:
        raise NoMaterial(f"📝 {short(day)} 주간에 거래일이 없어 국내 기업 공시 초안 없음")
    items, missing = (deps.get("dart") or blog_dart.collect)(settings, days[0], days[-1])
    if not items:
        raise NoMaterial(f"📝 {short(days[0])}~{short(days[-1])} 조건에 맞는 공시가 없어 국내 기업 초안 없음" + (f" ({'; '.join(missing[:2])})" if missing else ""))
    mat = _mat("kr_corp", day, start=days[0].isoformat(), end=days[-1].isoformat())
    mat["missing"] += missing
    mat["data"]["items"] = items
    for i in items:
        for f in i["facts"]:
            if f.get("won") is not None:
                _calc(mat, "won_eok", f"{i['company']} {f['name']}", [f["won"]], f["text"])
        mat["lines"].append(blog_dart.line(i))
    _dates(mat, *days)
    return mat


def _g_outlook(day, settings, rows, now, deps):
    first = day.replace(day=1)
    hol = settings.extra_holidays
    weeklies = [d for d in rows if d["kind"] == "weekly" and first.isoformat() <= d["created_at"][:10] <= day.isoformat()]
    if not weeklies:
        raise NoMaterial(f"📝 {day.year}년 {day.month}월 주간 브리핑 발송본이 없어 월간 전망 초안 없음")
    mat = _mat("outlook", day)
    mat["sources"] += [_source(d) for d in weeklies]
    days = [d for d in (first + timedelta(days=i) for i in range((day - first).days + 1)) if is_trading_day(d, hol)]
    fridays = [d for d in days if next_trading_day(d, hol).isocalendar()[:2] != d.isocalendar()[:2]]
    if fridays:                                     # 표는 주마다 마지막 거래일만
        _index_table(mat, fridays, previous_trading_day(first, hol), rows, "월간")
    nstart = (first + timedelta(days=32)).replace(day=1)
    nend = (nstart + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    raw, errs = _collect_calendar(nstart, nend, settings, deps)
    keep = [i for i in _items(raw) if i["holiday"] or _tier1(i["name"], settings)]
    if errs:
        mat["missing"].append(f"다음 달 일정 수집 메모 {len(errs)}건 (빠진 날짜가 있을 수 있음)")
    mat["data"]["items"], mat["data"]["next_month"] = keep, nstart.isoformat()
    mat["lines"] += [f"{short(date.fromisoformat(i['date']))} {i['text']}" for i in keep]
    _dates(mat, *(date.fromisoformat(i["date"]) for i in keep))
    views = []
    for d in rows:
        if first.isoformat() <= d["created_at"][:10] <= day.isoformat() and d["kind"] in ("morning", "midday"):
            views += [f"{short(date.fromisoformat(d['created_at'][:10]))} {ln}" for ln in pick(d["text"], r"🎙", titled=True)]
    mat["data"]["views"] = views[-15:]
    mat["lines"] += views[-15:]
    if not views:
        mat["missing"].append("이번 달 발송본에 전문가 시각 줄이 없음 → 증권가 시각 생략")
    return mat


# ---------- 수급을 네이버 확정치로 (관리자 버튼) ----------
def _use_final_flows(mat: dict, final: dict[str, dict[str, float]]) -> None:
    """마감 발송본 재료의 수급 줄을 확정치로 바꿈. 연속 일수는 방향이 같을 때만 남기고, 16:00 값으로 더한 누적은 지움."""
    from .closingctx import fmt_eok
    for s in mat["sources"]:
        if s["kind"] != "closing":
            continue
        out, market = [], ""
        for ln in s["text"].splitlines():
            if m := re.search(r"💰\s*(코스피|코스닥)", ln):
                market = m[1]
            elif ln.strip() and not ln.strip().startswith(BULLET):
                market = ""
            f = FLOW_RX.match(ln.strip().lstrip("•-· ").strip()) if market else None
            new = (final.get(market) or {}).get(f[1]) if f else None
            if new is not None:
                same = new * eok(f[3]) > 0
                tail = re.sub(r"\s*·\s*누적[^)]*", "", f[4] or "") if same else ""
                ln = f"• {f[1]}{f[2] or ''} {fmt_eok(new)}" + (f" {tail}" if tail else "")
            out.append(ln)
        s["text"], s["flows"] = "\n".join(out), "네이버 확정치"
    mat["final_flows"] = final


# ---------- AI 문장 칸 ----------
HOOK = "제목 끝에 붙일 핵심 한 줄 (30자 안팎, 마침표 없이, 검색할 만한 말을 앞에)"
INTRO = "인사 다음에 올 요약 2~3문장"
OUTRO = "마무리 인사 1~2문장"
TAGS = "그날 다룬 종목·이슈 해시태그 낱말 (# 없이, 숫자 없이)"
SLOTS: dict[str, dict[str, tuple[str, int]]] = {      # 칸: (설명, 목록이면 최대 개수 / 0 = 한 덩어리)
    "kr_close": {"hook": (HOOK, 0), "intro": (INTRO, 0), "summary": ("오늘 장 3줄 요약 (지수·수급·주도 업종)", 3),
                 "flow": ("아침 신호(EWY·필라델피아 반도체)와 실제 장이 어떻게 같거나 달랐는지 2~3문장", 0),
                 "theme": ("그날의 주인공 업종·테마와 이유 2~4문장 (재료에 나온 이유만)", 0),
                 "money": ("누가 사고 누가 팔았는지 1~2문장", 0),
                 "expert": ("재료의 전문가 시각 가운데 한 명만, 증권사와 이름을 밝히고 뜻을 바꾸지 않게 요약. 없으면 빈 문자열", 0),
                 "checkpoints": ("다음 거래일에 볼 것 3개, 한 줄씩", 3), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "weekly": {"hook": (HOOK, 0), "intro": (INTRO, 0), "issues": ("이번 주 이슈 3~4개, 각 1~2문장 (무슨 일이 있었고 시장이 어떻게 움직였는지)", 4),
               "money": ("주간 수급 해설 1~2문장", 0), "us": ("미국 주간 흐름 1~2문장. 재료가 없으면 빈 문자열", 0), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "calendar": {"hook": (HOOK, 0), "intro": (INTRO, 0), "must": ("이번 주 꼭 볼 것 3개: [꼭 볼 일정] 순서대로 왜 봐야 하는지 한 문장씩", 3), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "release": {"hook": (HOOK, 0), "intro": (INTRO, 0), "versus": ("예상과 비교해 어땠는지 1~3문장", 0),
                "market": ("발표 뒤 시장 반응을 풀어서 1~2문장 (원인 단정 금지). 반응 줄이 없으면 빈 문자열", 0), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "us_close": {"hook": (HOOK, 0), "intro": (INTRO, 0), "summary": ("간밤 미국장 3줄 요약", 3), "flow": ("개장 전 신호와 마감이 어떻게 달랐는지 2문장", 0),
                 "theme": ("주인공 업종·종목 2~3문장", 0), "checkpoints": ("오늘 국내 장·오늘 밤에 볼 것 3개", 3), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "kr_corp": {"hook": (HOOK, 0), "intro": (INTRO, 0), "notes": ("공시 종류를 처음 보는 사람을 위한 설명 2~3줄 (이번 글에 나온 종류만)", 3), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "bigtech": {"hook": (HOOK, 0), "intro": (INTRO, 0), "good": ("좋았던 점 1~3개 (재료에 있는 것만)", 3), "bad": ("아쉬운 점 1~3개 (재료에 있는 것만, 없으면 빈 목록)", 3),
                "guide": ("가이던스 요약. 재료에 없으면 빈 문자열", 0), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
    "outlook": {"hook": (HOOK, 0), "intro": (INTRO, 0), "issues": ("이번 달 이슈 TOP3, 각 1~2문장", 3), "views": ("증권가 시각 2~4줄, 증권사·이름을 밝히고 요약", 4),
                "checkpoints": ("다음 달 경분이 체크포인트 3개", 3), "outro": (OUTRO, 0), "tags": (TAGS, 6)},
}
SYSTEM = """너는 네이버 블로그 '경분이네'의 작가 '경분이'다. 경분이는 경제분석을 하는 안경 쓴 치즈냥 애널리스트 고양이다. 독자는 주식이 아직 낯선 개인 투자자다.
반드시 지킬 규칙:
1. 친근한 해요체로 짧게 쓴다. 어려운 말은 바로 풀어 준다. 마크다운 기호(**, #, 표, 백틱)는 쓰지 않는다.
2. 숫자는 한 글자도 직접 쓰지 않는다. 필요한 숫자·날짜·시각은 재료 안의 {L3.1} 같은 자리표시자를 그대로 넣는다. 예: '코스피는 {L3.2} 오른 {L3.1}에 마쳤어요'.
3. 부호와 말을 맞춘다. +가 붙은 값에 '하락'·'순매도'를, -가 붙은 값에 '상승'·'순매수'를 쓰지 않는다. 다른 줄의 이름에 숫자를 붙이지 않는다.
4. 재료에 있는 사실만 쓴다. 이유가 재료에 없으면 이유를 지어내지 않는다. 기사 문장을 베끼지 않고 뜻만 요약한다.
5. 매수·매도를 권하지 않고, 앞으로 오르거나 내린다고 단정하지 않는다. 독자의 마음을 짐작하지 않는다.
6. 수급·시세 줄은 코드가 따로 싣는다. 그 줄을 나열하지 말고 뜻을 설명한다. 같은 내용을 두 칸에 되풀이하지 않는다.
7. '재료', '발송본', '자리표시자', '데이터' 같은 작업 낱말을 글에 쓰지 않는다.
JSON 하나만 출력한다."""


def material_lines(mat: dict) -> list[tuple[str, str]]:
    """[(출처 표시, 줄)] 검사와 AI 프롬프트가 같이 쓰는 재료 줄. 수급 줄에는 시장 이름을 붙인다."""
    out, src_name = [], {"alert": "장중 속보", **KIND_LABEL}
    for s in mat["sources"]:
        for head, body in sections(s["text"]):
            m = re.search(r"💰\s*(코스피|코스닥)", head)
            where = f"{src_name.get(s['kind'], s['kind'])} {s['at'][5:]}"
            out.append((where, head))
            out += [(where, f"{m[1]} {ln}" if m else ln) for ln in body]
    return out + [("계산·수집", ln) for ln in mat["lines"]]


def build_prompt(mat: dict, brief: bool = False, retry: list[str] | None = None) -> tuple[str, dict[str, str]]:
    kind, table, last = mat["kind"], {}, ""
    day = date.fromisoformat(mat["day"])
    lines = [f"글 종류: {KINDS[kind][0]} (블로그 카테고리 {KINDS[kind][1]}), 기준 날짜 {{day={short(day)}}}", "", "[재료]"]
    table["day"] = short(day)
    if mat.get("next"):
        table["next"] = short(date.fromisoformat(mat["next"]))
        lines.insert(1, f"다음 거래일 {{next={table['next']}}}" + ("" if date.fromisoformat(mat["next"]) == day + timedelta(days=1)
                                                             else " (내일이 아니다. '내일' 대신 이 날짜를 쓴다)"))
    for i, (where, ln) in enumerate(material_lines(mat), 1):
        if where != last:
            lines.append(f"◇ {where}")
            last = where
        lines.append(slots.mark(f"L{i}", ln, table))
    for title, key in (("꼭 볼 일정", "must"), ("채널에 나온 관련 줄", "about")):
        if mat["data"].get(key):
            lines += ["", f"[{title}]"] + [slots.mark(f"{key[0].upper()}{i}", x, table) for i, x in enumerate(mat["data"][key], 1)]
    lines += ["", "아래 칸을 채운 JSON 하나를 출력한다:"]
    lines += [f'"{k}": {d}' + (f" → 문자열 목록, 최대 {n}개" if n else " → 문자열") for k, (d, n) in SLOTS[kind].items()]
    if brief:
        lines.append("짧은 글이다. 모든 칸을 한 문장으로 줄인다.")
    if retry:
        lines += ["", "앞서 낸 답의 이 문장들이 규칙에 어긋났다. 고쳐서 JSON 전체를 다시 낸다:"] + [f"- {r}" for r in retry[:10]]
    return "\n".join(lines), table


ADVICE = re.compile(r"(?:매수|매도|담아|사|팔아)\s?(?:하세요|보세요|두세요|야\s?(?:해요|할\s?때))|추천(?:해요|드려요|합니다|주|종목)|목표가|무조건|(?:오를|내릴|상승할|하락할|반등할)\s?(?:거예요|것(?:이에요|입니다|으로)|게\s?(?:확실|분명))|"
                    r"지금이\s?기회|매수\s?기회|저가\s?매수|비중\s?(?:확대|축소)")
MARKDOWN = re.compile(r"\*\*|`|^#{1,6}\s|^\s*\|.*\|\s*$|^\s*[-*]\s", re.M)
SIGN_WORD = re.compile(r"([+-])\d[\d,.]*\s?(?:%p?|조(?:\s?[\d,]+억)?|억|bp|원)?(?:을|를|이|가|로|씩|\s|,)*(하락|내렸|내린|밀렸|밀린|떨어|순매도|팔았|상승|올랐|오른|뛰었|순매수|사들)")


def sign_conflict(text: str) -> list[str]:
    """부호와 말이 어긋난 곳: '+0.44% 하락', '-3,987억 순매수'."""
    down = ("하락", "내렸", "내린", "밀렸", "밀린", "떨어", "순매도", "팔았")
    return [m[0] for m in SIGN_WORD.finditer(text) if (m[1] == "+") == (m[2] in down)]


def tone_fails(text: str) -> list[str]:
    out = [f"권유·단정 표현 '{m[0]}'" for m in ADVICE.finditer(text)]
    out += [f"마크다운 기호 '{m[0].strip()}'" for m in MARKDOWN.finditer(text)]
    out += [f"부호와 말이 다름 '{x}'" for x in sign_conflict(text)]
    return out + [h.text for h in phrases.check(text) if h.cls in ("G", "H")]


def ask(mat: dict, writer, brief: bool = False) -> tuple[dict, list[str]]:
    """AI 칸 → (채운 칸, 규칙을 어겨 뺀 문장). 어긋나면 한 번만 다시 묻는다. 두 번 다 JSON 이 아니면 예외."""
    kind, retry, got, bad = mat["kind"], None, None, []
    for _ in range(2):
        user, table = build_prompt(mat, brief, retry)
        raw = writer._ask(user, f"blog_{kind}", system=SYSTEM)
        try:
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m[0]) if m else None
            if not isinstance(data, dict):
                raise ValueError("JSON 없음")
        except ValueError as e:
            retry = [f"JSON 하나만 출력 ({str(e)[:60]})"]
            continue
        got, bad = {}, []

        def put(v):
            text, why = slots.fill(v if isinstance(v, str) else "", table)
            why = [why] if why else tone_fails(text)
            bad.extend(why)
            return "" if why else normalize_arrows(text)
        for k, (_, n) in SLOTS[kind].items():
            v = data.get(k)
            if k == "tags":
                got[k] = [t for x in (v if isinstance(v, list) else []) if (t := re.sub(r"[^\w가-힣]", "", str(x)))][:n]
            elif n:
                got[k] = [t for x in (v if isinstance(v, list) else [])[:n] if (t := put(x))]
            else:
                got[k] = put(v)
        if not bad:
            break
        retry = bad
    if got is None:
        raise RuntimeError("AI 가 문장 칸(JSON)을 주지 않음")
    return got, bad


# ---------- 글 만들기 ----------
def _sec(title: str, *body, keep: int | None = None) -> dict | None:
    """keep: '짧게'에서 글머리표 줄을 이만큼까지 줄여도 되는 섹션 (None = 줄이지 않음)."""
    lines = []
    for b in body:
        if isinstance(b, str):
            lines += [b] if b else []
        else:
            lines += [f"• {x}" for x in b]
    return {"title": title, "lines": lines, "keep": keep} if lines else None


def _numbered(rows: list[str]) -> str:
    return "\n".join(f"{i}. {r}" for i, r in enumerate(rows, 1))


def _with(rows, title_rx: str, text: str) -> str:
    """원래 섹션 제목 끝 괄호(기준 시각)."""
    head = next((h for h, b in sections(text) if re.search(title_rx, h)), "")
    m = re.search(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$", head)
    return f"기준: {m[1]}" if m and rows else ""


def _tidy(v: str) -> str:
    return re.sub(r"^🔺|^🔽", "", v)


def compose(mat: dict, s: dict | None = None) -> str:
    """재료 + AI 칸 → 블로그 글. s 가 없으면(AI 없음·실패) 코드 문장만으로."""
    s = {**{k: ([] if n else "") for k, (_, n) in SLOTS[mat["kind"]].items()}, **(s or {})}
    title, secs = globals()[f"_c_{mat['kind']}"](mat, s, date.fromisoformat(mat["day"]))
    secs = [x for x in secs if x]
    if mat.get("brief"):
        full = mat.get("full_len") or len(render(mat, title, secs, s))
        for sec in sorted((x for x in secs if x["keep"] is not None), key=lambda x: -len(x["lines"])):
            while len(render(mat, title, secs, s)) > full * 0.6 and sum(ln.startswith("•") for ln in sec["lines"]) > sec["keep"]:
                sec["lines"].pop(max(i for i, ln in enumerate(sec["lines"]) if ln.startswith("•")))
        secs = [x for x in secs if x["lines"]]
        for sec in [x for x in reversed(secs) if x["keep"] is not None]:     # 그래도 길면 줄일 수 있는 섹션을 뒤에서부터 통째로 뺌
            if len(render(mat, title, secs, s)) > full * 0.6:
                secs.remove(sec)
        text = render(mat, title, secs, s)
        mat["ratio"] = round(len(text) / full * 100)
        return text
    text = render(mat, title, secs, s)
    mat["full_len"] = len(text)
    return text


def render(mat: dict, title: str, secs: list[dict], s: dict) -> str:
    kind = mat["kind"]
    tags = list(dict.fromkeys(["경분이네", *KINDS[kind][2], *(s.get("tags") or mat["data"].get("tags") or [])]))[:10]
    blocks = ["\n".join(([x["title"], ""] if x["title"] else []) + x["lines"]) for x in secs]
    blocks += [PROMO, DISCLAIMER, " ".join(f"#{t}" for t in tags)]
    return re.sub(r"[ \t]+\n", "\n", title + "\n\n" + f"\n\n\n{SEP}\n\n".join(blocks))


def _hello(s: dict, fallback: str) -> dict:
    return {"title": "", "lines": ["안녕하세요, 경분이예요! 🐱", s["intro"] or fallback], "keep": None}


def _bye(s: dict) -> dict:
    return _sec("🐱 경분이의 마무리", s["outro"] or "오늘도 끝까지 읽어 주셔서 고마워요. 다음 글에서 또 만나요!")


def _idx_text(n: str, v: dict) -> str:
    return f"{n} {v['price']:,.2f} {'🔺' if v['pct'] > 0 else '🔽' if v['pct'] < 0 else ''}{v['pct']:+.2f}%"


def _top_flow(fl: dict) -> str:
    rows = fl.get("코스피") or {}
    if not rows:
        return ""
    a, v = max(((a, v) for a, v in rows.items() if a != "기타법인"), key=lambda x: abs(x[1]["value"]), default=("", None))
    return f"코스피에서는 {a} {v['text']}원으로 움직임이 가장 컸어요." if v else ""


def _c_kr_close(mat, s, day):
    close, morning, mid = text_of(mat, "closing"), text_of(mat, "morning"), text_of(mat, "midday") or text_of(mat, "early")
    idx, fl = indexes(close), flows(close)
    k = idx["코스피"]
    fx = pick(close, r"💱")
    feats, themes = pick(close, r"🔥", titled=True), pick(close, r"🧩", titled=True)
    top = _top_flow(fl)
    hook = s["hook"] or (f"{max(fl['코스피'], key=lambda a: fl['코스피'][a]['value'])}이 가장 많이 산 날" if fl.get("코스피") else "오늘 장 정리")
    mat["data"]["tags"] = [re.sub(r"[^\w가-힣]", "", re.split(r"\s[🔺🔽+-]", f)[0]) for f in feats][:5]
    signal = [ln for ln in pick(morning, r"미국장|국장 출발 신호|해외 시장") if re.match(r"필라델피아 반도체|한국 ETF|EWY", ln)]
    semis = [ln for ln in pick(close, r"🏢|🔥", titled=True) if re.search(r"삼성전자|SK하이닉스", ln)]
    if not semis:
        semis = [f"{ln} (장중 브리핑)" for ln in pick(mid, r"📊|🔄|🏢") if re.search(r"삼성전자|SK하이닉스", ln)][:2]
    fl_lines = [f"{m} 수급: " + " · ".join(f"{a}{'(추정)' if v['est'] else ''} {v['text']}" for a, v in rows.items()) for m, rows in fl.items()]
    nxt = date.fromisoformat(mat["next"])
    tomorrow = "내일" if nxt == day + timedelta(days=1) else f"다음 거래일 {short(nxt)}"
    points = s["checkpoints"] if len(s["checkpoints"]) == 3 else (s["checkpoints"] + pick(close, r"👀", titled=True))[:3]
    summary = s["summary"] if len(s["summary"]) == 3 else [x for x in (" · ".join(_idx_text(n, v) for n, v in idx.items()), top, (fx or [""])[0]) if x]
    us = [ln for ln in pick(morning, r"🇺🇸|해외 시장", titled=True)]
    tonight = pick(close, r"🌙", titled=True)
    flow_rows = []
    for m, rows in fl.items():
        flow_rows += [f"[{m}]"] + [f"• {a}{'(추정)' if v['est'] else ''} {v['text']} {v['tail']}".rstrip() for a, v in rows.items()]
    return f"[국내 마감] {label(day)} 코스피 {k['pct']:+.2f}% {k['price']:,.2f} 마감 | {hook}", [
        _hello(s, f"{short(day)} 코스피는 {_idx_text('', k).strip()}로 장을 마쳤어요. {top}".strip()),
        _sec("📌 오늘의 3줄 요약", _numbered(summary)),
        _sec("📊 오늘의 성적표", [_idx_text(n, v) for n, v in idx.items()] + fx + fl_lines),
        _sec("🔄 아침 신호와 실제 장은 어땠을까?", s["flow"], [f"아침 신호: {x}" for x in signal] + pick(close, r"🌅|🚨") + pick(close, r"📈", titled=True)
             + [f"반도체 대형주: {x}" for x in semis], keep=3),
        _sec("🏆 그날의 주인공", s["theme"], themes, keep=2),
        _sec("🔥 특징주", feats, keep=3),
        _sec("💰 수급 들여다보기", s["money"], "\n".join(flow_rows), f"🎙 전문가 시각: {s['expert']}" if s["expert"] else ""),
        _sec("🇺🇸 간밤 미국장 & 오늘 밤 선물", _with(us, r"🇺🇸|해외 시장", morning), us, "🌙 오늘 밤" if tonight else "", tonight, keep=5),
        _sec("📅 남은 일정", pick(close, r"📅|⏳", titled=True), keep=3),
        _sec(f"👀 {tomorrow} 체크포인트", _numbered(points)),
        _bye(s)]


def _span(mat: dict) -> str:
    ds = [date.fromisoformat(d) for d in mat["data"].get("days") or [mat.get("start"), mat.get("end")]]
    return f"{ds[0].month:02d}/{ds[0].day:02d}~{ds[-1].month:02d}/{ds[-1].day:02d}"


def _key_events(lines: list[str]) -> list[str]:
    from .sources.econcal import TOP_EVENTS
    rows = [ln for ln in lines if re.match(r"\d{1,2}/\d{1,2}\(", ln)]
    return sorted(sorted(rows, key=lambda x: not any(t in x for t in TOP_EVENTS))[:3], key=rows.index)


def _c_weekly(mat, s, day):
    d, us = mat["data"], text_of(mat, "us_weekly")
    k = next((c for c in mat["calcs"] if c["name"] == "코스피 주간 등락률"), None)
    by = {m: [x.split(" ", 1)[1] for x in d["flows"] if x.startswith(m)] for m in ("코스피", "코스닥")}
    top = max((c for c in mat["calcs"] if c["name"].startswith("코스피") and c["op"] == "sum"), key=lambda c: abs(sum(c["args"])), default=None)
    fact = f"이번 주 코스피에서는 {top['name'].split()[1]} 합계가 {top['text']}원으로 가장 크게 움직였어요." if top else ""
    head = f"코스피 {_tidy(k['text'])}" if k else "코스피 주간 정리"
    issues = s["issues"] or [f"{x['at'][5:10].replace('-', '/')} {h}" for x in mat["sources"] if x["kind"] == "closing"
                             for h in [re.sub(r"^[^\w가-힣]+", "", (sections(x["text"]) + [("", [])] * 2)[1][0])]
                             if h and h not in {m["line"] for m in MOODS.values()}][-4:]
    return f"[주간 시황] {_span(mat)} {head} | {s['hook'] or '이번 주 증시 한눈에'}", [
        _hello(s, f"이번 주 국내 증시를 숫자로 정리했어요. {fact}".strip()),
        _sec("📊 주간 성적표", d["change"], "요일별 종가", d["table"]),
        _sec("💰 주간 수급 합계", s["money"] or fact, [f"{m}: " + " · ".join(v) for m, v in by.items() if v]),
        _sec("🔥 이번 주 이슈", _numbered(issues)),
        _sec("🇺🇸 미국 주간", s["us"], pick(us, r"🇺🇸|💎|🏢|💵", titled=True), keep=4),
        _sec("📅 다음 주 핵심 이벤트", _key_events(pick(us, r"📅 다음", titled=True))),
        _bye(s)]


def _by_day(items: list[dict]) -> str:
    out = []
    for d in dict.fromkeys(i["date"] for i in items):
        out.append(("\n" if out else "") + f"▶ {short(date.fromisoformat(d))}")
        out += [f"• {i['text']}" for i in items if i["date"] == d]
    return "\n".join(out)


def _c_calendar(mat, s, day):
    d = mat["data"]
    must = [f"{x}" + (f"\n   → {s['must'][i]}" if i < len(s["must"]) else "") for i, x in enumerate(d["must"])]
    first = re.sub(r"^\S+\s(?:\d{2}:\d{2}\s)?", "", d["must"][0]).split(" (")[0] if d["must"] else ""
    hook = s["hook"] or re.sub(r"[^\w가-힣/·()\s]", "", first).strip()
    off = [f"{short(date.fromisoformat(i['date']))} {i['text']}" for i in d["items"] if i["holiday"]]
    return f"[경제 일정] {_span(mat)} 이번 주 증시 일정 | {hook}", [
        _hello(s, "다가오는 한 주의 경제 일정을 한국 시간으로 정리했어요."),
        _sec("⭐ 이번 주 꼭 볼 것", _numbered(must)),
        _sec("📅 날짜별 일정 (한국 시간)", _by_day([i for i in d["items"] if not i["earnings"]])),
        _sec("🏢 실적 발표", _by_day([i for i in d["items"] if i["earnings"]])),
        _sec("📖 이 지표, 왜 중요할까?", d["explain"]),
        _sec("🛌 휴장·조기 폐장", off),
        _bye(s)]


def _c_release(mat, s, day):
    d, res, rx, src = mat["data"], [], [], []
    for e in d["events"]:
        for ln in e["text"].splitlines():
            t = ln.strip().lstrip("🚨•📊 ").strip()
            (src if t.startswith("(") else res).append(t)
        rx += [t for ln in e["reaction"].splitlines() if (t := ln.strip().lstrip("•📊 ").strip())]
    at = datetime.fromisoformat(d["events"][0]["at"]).date()
    main = " · ".join(dict.fromkeys(flash.INDICATORS[n][0] for n in d["names"] if n in flash.INDICATORS and "근원" not in n)) or "경제지표"
    versus = s["versus"] or " ".join(dict.fromkeys(f"결과는 '{m[1].strip()}'으로 정리돼요." for r in res if (m := re.search(r"→\s*(.+)$", r))))
    return f"[경제 지표] {label(at)} {main} 발표 결과 | {s['hook'] or '예상과 비교해 봤어요'}", [
        _hello(s, f"{short(at)}에 나온 {main} 결과를 정리했어요."),
        _sec("📖 어떤 지표일까?", list(dict.fromkeys(x for n in d["names"] if (x := explain(n))))),
        _sec("📢 발표 결과", res, "\n".join(src)),
        _sec("🔍 예상과 비교하면", versus),
        _sec("📈 시장 반응", s["market"], rx),
        _sec("📅 다음 일정", d.get("next") or [], keep=2),
        _bye(s)]


def _c_us_close(mat, s, day):
    main, pre = text_of(mat, "us_close"), text_of(mat, "us_pre")
    idx = pick(main, r"🇺🇸", titled=True)
    session = date.fromisoformat(mat["session"])
    sp = next((ln for ln in idx if ln.startswith("S&P")), idx[0] if idx else "")
    m = re.match(r"(\S+)\s+([\d,.]+)\s*[🔺🔽]?([+-][\d.]+%)", sp)
    earn = [ln for x in mat["sources"] if x["kind"] == "us_earn" for h, b in sections(x["text"]) for ln in b]
    return f"[미국 마감] {label(session)} {f'{m[1]} {m[3]} {m[2]} 마감' if m else '뉴욕증시 마감'} | {s['hook'] or '간밤 미국장 정리'}", [
        _hello(s, f"미국 {short(session)} 장 마감을 정리했어요."),
        _sec("📌 3줄 요약", _numbered(s["summary"] if len(s["summary"]) == 3 else idx[:3])),
        _sec("📊 미국 지수 성적표", _with(idx, r"🇺🇸", main), idx),
        _sec("🔄 개장 전 신호와 비교하면", s["flow"], [f"개장 전: {x}" for x in pick(pre, r"📈", titled=True)], keep=1),
        _sec("🏆 주인공 업종·종목", s["theme"], pick(main, r"🏢", titled=True)),
        _sec("💎 빅테크 등락", pick(main, r"💎", titled=True), keep=4),
        _sec("🔥 특징주", pick(main, r"🔥", titled=True) + earn, keep=2),
        _sec("💵 금리·달러·원자재", pick(main, r"💵", titled=True), keep=2),
        _sec("📢 발표 결과", pick(main, r"📢", titled=True), keep=2),
        _sec("📅 오늘 밤 일정", pick(main, r"📅", titled=True), keep=3),
        _sec("👀 체크포인트", _numbered(s["checkpoints"])),
        _bye(s)]


def _c_kr_corp(mat, s, day):
    from . import blog_dart
    items = mat["data"]["items"]
    mat["data"]["tags"] = [re.sub(r"[^\w가-힣]", "", i["company"]) for i in items][:6]
    return f"[국내 기업] {_span(mat)} 주간 공시 정리 | {s['hook'] or items[0]['company'] + ' ' + items[0]['type']}", [
        _hello(s, "이번 주 눈에 띄는 기업 공시를 모았어요."),
        _sec("📌 이번 주 주요 공시", "\n\n".join(f"{i}. {blog_dart.line(x)}\n   원문: {x['link']}" for i, x in enumerate(items, 1))),
        _sec("📖 공시, 이렇게 읽어요", s["notes"] or [t for k, t in blog_dart.TYPE_HELP.items() if any(i["type"] == k for i in items)]),
        _bye(s)]


def _c_bigtech(mat, s, day):
    d, first = mat["data"], mat["data"]["companies"][0]
    rows = [ln for x in mat["sources"] if x["kind"] == "us_earn" for h, b in sections(x["text"]) for ln in [re.sub(r"^[^\w가-힣]+", "", h)] + [f"• {y}" for y in b]]
    names = "·".join(c["name"] for c in d["companies"])
    mat["data"]["tags"] = [c["name"] for c in d["companies"]]
    et = f" {label(date.fromisoformat(first['et_day']))} 발표" if first["et_day"] else ""
    kr = [x for x in d["about"] if re.search(r"삼성전자|SK하이닉스|관련주|국내", x)]
    return f"[빅테크 실적] {names}{et} EPS 결과 | {s['hook'] or '예상과 비교해 봤어요'}", [
        _hello(s, f"{names} 실적을 정리했어요."),
        _sec("📊 실적 성적표", "\n".join(rows)),
        _sec("👍 좋았던 점", s["good"]),
        _sec("🤔 아쉬운 점", s["bad"]),
        _sec("🧭 가이던스", s["guide"] if any("가이던스" in x for x in d["about"]) else ""),
        _sec("🇰🇷 국내 관련주", kr, keep=2),
        _bye(s)]


def _c_outlook(mat, s, day):
    d = mat["data"]
    nm = date.fromisoformat(d["next_month"])
    return f"[월간 전망] {day.year}년 {day.month}월 결산·{nm.month}월 전망 | {s['hook'] or '한 달 증시 한눈에'}", [
        _hello(s, f"{day.month}월 증시를 돌아보고 {nm.month}월 일정을 미리 챙겨 봤어요."),
        _sec(f"📊 {day.month}월 결산", d.get("change") or [], "주별 마지막 거래일 종가", d.get("table") or [], keep=2),
        _sec("🔥 이번 달 이슈 TOP3", _numbered(s["issues"])),
        _sec(f"📅 {nm.month}월 주요 일정 (한국 시간)", _by_day(d["items"])),
        _sec("🎙 증권가 시각", s["views"] or d["views"][-3:], keep=2),
        _sec("👀 경분이 체크포인트", _numbered(s["checkpoints"])),
        _bye(s)]


# ---------- 나눠 보내기·저장 ----------
WARN_LINE = re.compile(r"^⚠️ 확인 필요: \d+건\n+")


def with_warning(text: str, fails: int) -> str:
    text = WARN_LINE.sub("", text)
    return f"⚠️ 확인 필요: {fails}건\n\n{text}" if fails else text


def split(text: str, limit: int = LIMIT) -> list[str]:
    """[1/3] 표시를 붙여 나눔. 구분선(섹션 경계)에서만 자르고, 한 섹션이 한도를 넘을 때만 줄 단위로."""
    room, parts, cur = limit - 8, [], ""
    blocks = [b if i == 0 else SEP + b for i, b in enumerate(text.split(SEP))]
    for b in blocks:
        if cur and len(cur) + len(b) > room:
            parts.append(cur)
            cur = ""
        while len(cur) + len(b) > room:                 # 섹션 하나가 한도보다 김
            cut = b.rfind("\n", 0, room)
            cut = cut if cut > 0 else room
            parts.append(b[:cut])
            b = b[cut:]
        cur += b
    parts = [p.strip("\n") for p in parts + [cur] if p.strip()]
    return [f"[{i}/{len(parts)}]\n{p}" for i, p in enumerate(parts, 1)]


def file_of(day: date, kind: str, ext: str = "txt") -> Path:
    return DIR / f"{day.isoformat()}_{kind}.{ext}"


def save(result: dict) -> None:
    if state.readonly():
        return
    day, kind = date.fromisoformat(result["mat"]["day"]), result["mat"]["kind"]
    DIR.mkdir(parents=True, exist_ok=True)
    file_of(day, kind).write_text(result["text"], encoding="utf-8")
    file_of(day, kind, "json").write_text(json.dumps({k: v for k, v in result.items() if k != "text"}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    old = (datetime.fromisoformat(result["at"]).date() - timedelta(days=KEEP_DAYS)).timetuple()
    for p in DIR.glob("????-??-??_*.*"):                # 만든 지 30일 지난 것 (지난 날짜로 다시 만든 글도 만든 날 기준)
        if datetime.fromtimestamp(p.stat().st_mtime).timetuple() < old:
            p.unlink(missing_ok=True)


def load(day: date, kind: str) -> dict | None:
    try:
        return {**json.loads(file_of(day, kind, "json").read_text(encoding="utf-8")), "text": file_of(day, kind).read_text(encoding="utf-8")}
    except (OSError, ValueError):
        return None


def generate(kind: str, day: date, settings, writer, now: datetime | None = None, *, brief: bool = False, mat: dict | None = None,
             deps: dict | None = None, final_flows: dict | None = None, keep: bool = True) -> dict:
    """재료 → 글 → 교차검증 → 저장. {text, mat, checks, stamp, notes, at}. 재료가 없으면 NoMaterial."""
    from . import blog_check
    now = now or datetime.now(settings.tz)
    mat = mat or gather(kind, day, settings, now, deps, final_flows)
    mat["brief"] = brief
    notes, got = [], None
    if hasattr(writer, "_ask"):
        try:
            got, bad = ask(mat, writer, brief)
            notes += [f"AI 문장 규칙 위반으로 뺀 칸: {b}" for b in bad]
        except Exception as e:  # noqa: BLE001 - AI 가 안 돼도 숫자 초안은 나가야 함
            log.exception("blog ask failed")
            notes.append(f"AI 작성 실패로 숫자만 넣은 비상 초안 ({type(e).__name__}: {str(e)[:120]})")
    else:
        notes.append("AI 없이 숫자와 고정 문장만 넣은 초안")
    text = compose(mat, got)
    if brief:
        notes.append(f"짧게: 원래 글의 {mat['ratio']}% (목표 60%, 고정 문구 포함)")
    if mat.get("final_flows"):
        notes.append("수급은 네이버 확정치로 바꿈 (16:00 값으로 더한 누적은 뺌)")
    checks, stamp = blog_check.run(mat, text, settings, now, deps)
    out = {"text": with_warning(text, blog_check.fails(checks)), "mat": mat, "checks": checks, "stamp": stamp, "notes": notes + mat["missing"],
           "at": now.isoformat(timespec="seconds")}
    if keep:
        save(out)
    return out


# ---------- 일정 (1분마다 확인, 재시작해도 이어짐) ----------
def load_runs() -> dict:
    try:
        return json.loads((DIR / "runs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark(day: date, kind: str, **kw) -> None:
    if state.readonly():
        return
    runs = load_runs()
    runs.setdefault(day.isoformat(), {}).setdefault(kind, {}).update(kw)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "runs.json").write_text(json.dumps(dict(sorted(runs.items())[-KEEP_DAYS:]), ensure_ascii=False, indent=1), encoding="utf-8")


def due(now: datetime, settings, pid: int) -> list[tuple[str, str]]:
    """지금 할 일 [(종류, 'run' | 'holiday' | 'waiting' | 'gave_up')]."""
    c, day, out = cfg(settings), now.date(), []
    if not c["enabled"]:
        return []
    runs, rows = load_runs().get(day.isoformat()) or {}, None
    for kind, k in c["kinds"].items():
        r = runs.get(kind) or {}
        at = datetime.combine(day, k["at"], now.tzinfo)
        if not k["enabled"] or now < at or r.get("status") in ("done", "skipped", "failed") or (r.get("status") == "running" and r.get("pid") == pid):
            continue
        if not day_matches(k["when"], day, settings):
            if kind == "kr_close" and day.weekday() < 5 and now <= at + LATE_LIMIT:      # 주말마다 알리지는 않음
                out.append((kind, "holiday"))
            continue
        need = WAIT_FOR.get(kind)
        if r.get("tries", 0) >= 2:                                    # 만들다 봇이 죽는 일이 되풀이되면 멈춤 (/blog 로 직접)
            continue
        if need:
            rows = published() if rows is None else rows
            if not sent_on(day, need, rows):
                if now.time() >= WAIT_UNTIL:
                    out.append((kind, "gave_up"))
                elif r.get("status") != "waiting":
                    out.append((kind, "waiting"))
                continue
        elif now > at + LATE_LIMIT:
            continue
        out.append((kind, "run"))
    return out


def status_line(settings, now: datetime) -> str:
    if not enabled(settings):
        return "• 📝 블로그 초안: 꺼짐 (Claude 앱 예약 작업 사용)"
    c, runs = cfg(settings), load_runs().get(now.date().isoformat()) or {}
    word = {"done": "✅ 보냄", "skipped": "➖ 없음", "waiting": "⏳ 승인 대기", "running": "✍️ 작성 중", "failed": "🚨 실패"}
    parts = []
    for kind, k in c["kinds"].items():
        r = runs.get(kind)
        if r:
            parts.append(f"{KINDS[kind][0]} {word.get(r['status'], r['status'])} {r.get('at', '')[11:16]}"
                         + (f"(❌{r['fails']}·⚠️{r['warns']})" if "fails" in r else ""))
        elif k["enabled"] and k["when"] not in ("tier1_release", "us_earn_sent") and day_matches(k["when"], now.date(), settings):
            parts.append(f"{KINDS[kind][0]} {k['at']:%H:%M} " + ("예정" if now.time() < k["at"] else "안 만들어짐"))
    off = [KINDS[k][0] for k, v in c["kinds"].items() if not v["enabled"]]
    return "• 📝 오늘 블로그 초안: " + (" · ".join(parts) or "예정 없음") + (f" · 꺼짐: {', '.join(off)}" if off else "")


RUNS_PER_MONTH = {"kr_close": 21, "weekly": 4.3, "calendar": 4.3, "release": 6, "us_close": 21, "kr_corp": 4.3, "bigtech": 2.3, "outlook": 1}


def cost_report(entries: list[dict] | None = None) -> str:
    """usage 기록의 blog_* 로 종류별 1회 평균 토큰·비용과 월 예상액. 기록이 없는 종류는 '기록 없음'."""
    from . import usage
    out, total = ["블로그 초안 비용 (usage 기록 기준, 다시 묻기는 1회로 셈)"], 0.0
    entries = usage._entries() if entries is None else entries
    for k, n in RUNS_PER_MONTH.items():
        got = [e for e in entries if e.get("purpose") == f"blog_{k}"]
        if not got:
            out.append(f"- {KINDS[k][0]}: 기록 없음")
            continue
        i = sum(int(e.get("input") or 0) + int(e.get("cache_write") or 0) + int(e.get("cache_read") or 0) for e in got) / len(got)
        o, usd = sum(int(e.get("output") or 0) for e in got) / len(got), sum(float(e.get("usd") or 0) for e in got) / len(got)
        total += usd * n
        out.append(f"- {KINDS[k][0]}: 호출 {len(got)}회, 평균 입력 {i:,.0f}·출력 {o:,.0f} 토큰, 1회 {usage.money(usd)} → 월 {n:g}회 약 {usage.money(usd * n)}")
    return "\n".join(out + [f"기록 있는 종류의 월 합계: 약 {usage.money(total)}"])


def report_text(result: dict) -> str:
    """검증 메시지."""
    from . import blog_check
    c, mat = result["checks"], result["mat"]
    n = {m: sum(x["mark"] == m for x in c) for m in ("✅", "⚠️", "❌", "❔")}
    head = f"🔎 교차검증 | {KINDS[mat['kind']][0]} {short(date.fromisoformat(mat['day']))}\n❌ {n['❌']} · ⚠️ {n['⚠️']} · ✅ {n['✅']} · 확인 못 함 {n['❔']}"
    body = [f"{'❔ 확인 못 함:' if x['mark'] == '❔' else x['mark']} [{x['group']}] {x['text']}" for x in sorted(c, key=lambda x: "❌⚠️❔✅".index(x["mark"][0]))]
    notes = ["", "📎 참고"] + [f"• {x}" for x in result["notes"]] if result["notes"] else []
    return "\n".join([head, "", *body, *notes, "", "출처·조회 시각", *(f"• {x}" for x in result["stamp"] or [blog_check.NO_SOURCE])])
