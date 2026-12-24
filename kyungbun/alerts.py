"""장중 실시간 속보 판단 (지수 급변·환율 급변). 사실 정보만 다룹니다. AI 호출 없이 규칙으로 문구를 고릅니다.

- decide: 새 기준선(±2%, ±3% …)을 처음 넘은 항목
- stage: 그날 앞서 보낸 속보(발송 이력)와 비교해 문구 선택
    첫 속보 / 반전(장중 저점·고점과 그 시각 기준) / 확대(같은 방향, 단계 상승) / 유지 / 15:00 이후는 "마감을 앞두고" 한 문장
- context_lines: 하루 변동폭, 장중 잠정 수급, 시총 상위 주도 종목 2개, 다른 지수가 같은 방향인지.
  데이터를 못 받은 줄은 생략
- 보낸 속보는 data/state/YYYY-MM-DD.json 의 alerts_sent 에 기록 (다음 속보의 반전·확대 판단)
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import basis, state
from .config import DATA_DIR
from .writer import DISCLAIMER

STATE_FILE = DATA_DIR / "alerts_state.json"
INDEX_NAME = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}
LATE = "15:00"                 # 이 시각 이후 속보는 '마감을 앞두고' 문구


def load_state(today: str, path: Path = STATE_FILE) -> dict:
    if path.exists():
        st = json.loads(path.read_text(encoding="utf-8") or "{}")
        if st.get("date") == today:
            return st
    return {"date": today, "count": 0, "levels": {}}


def save_state(st: dict, path: Path = STATE_FILE) -> None:
    from .state import readonly
    if readonly():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def history(day: date, folder: Path | None = None) -> list[dict]:
    """그날 채널로 보낸 속보 기록."""
    return list(state.load(day, folder).get("alerts_sent") or [])


def record(day: date, item: dict, folder: Path | None = None) -> None:
    state.update(day, folder, alerts_sent=history(day, folder) + [item])


GAP_ALERT_MIN = 10          # 점검 간격이 이보다 벌어지면 관리자 알림


def checks(day: date, folder: Path | None = None) -> list[dict]:
    """그날 속보 점검 기록 [{time, ts, KOSPI, KOSDAQ, fx}] (등락률 %, 환율은 전일 대비 원)."""
    return list(state.load(day, folder).get("alert_checks") or [])


def record_check(day: date, hhmm: str, ts: float, indexes: list[dict], fx: dict | None,
                 folder: Path | None = None) -> dict:
    """매 점검 기록. 돌려주는 값: {"gap_min": 직전 점검과의 간격(분, 첫 점검이면 None), "prev": 직전 점검}"""
    before = checks(day, folder)
    item = {"time": hhmm, "ts": round(ts)}
    for r in indexes:
        if r.get("code") in INDEX_NAME:
            item[r["code"]] = r.get("change_pct")
    if fx and fx.get("change") is not None:
        item["fx"] = round(fx["change"], 2)
    state.update(day, folder, alert_checks=before + [item])
    prev = before[-1] if before else None
    gap = round((ts - prev["ts"]) / 60, 1) if prev and prev.get("ts") else None
    return {"gap_min": gap, "prev": prev}


def detection(ev: dict, prev_check: dict | None, hhmm: str, ts: float) -> dict:
    """기준 돌파 후 첫 점검까지 걸린 시간: 직전 점검은 기준 아래였으므로 돌파는 그 사이 어딘가 → 최대 간격."""
    pct = (prev_check or {}).get(ev["code"]) if ev["type"] == "index" else None
    if not prev_check or not prev_check.get("ts"):
        return {"lag_max_min": None, "text": f"{hhmm} 점검에서 감지 (직전 점검 기록 없음)"}
    lag = round((ts - prev_check["ts"]) / 60, 1)
    prev_txt = f"{pct:+.2f}%" if pct is not None else "값 없음"
    return {"lag_max_min": lag, "prev_time": prev_check["time"], "prev_pct": pct,
            "text": f"직전 점검 {prev_check['time']} {prev_txt} → {hhmm} 점검에서 감지: 기준 돌파 후 최대 {lag:g}분"}


def format_checks(day: date, start: str = "00:00", end: str = "23:59", folder: Path | None = None) -> str:
    rows = [c for c in checks(day, folder) if start <= c.get("time", "") <= end]
    sent = {h.get("time"): h for h in history(day, folder)}
    if not rows:
        return f"{day.isoformat()} {start}~{end} 속보 점검 기록 없음 (기록은 이 기능 배포 뒤부터 남습니다)"

    def v(x, unit="%"):
        return "-" if x is None else (f"{x:+.2f}%" if unit == "%" else f"{x:+.1f}원")
    out = [f"🔎 {day.isoformat()} 속보 점검 {start}~{end} ({len(rows)}회)"]
    prev_ts = None
    for c in rows:
        gap = f" ⚠️간격 {round((c['ts'] - prev_ts) / 60)}분" if prev_ts and c.get("ts") and \
            c["ts"] - prev_ts > GAP_ALERT_MIN * 60 else ""
        mark = f" 📣{sent[c['time']].get('name', '')} 속보" if c.get("time") in sent else ""
        out.append(f"{c['time']} 코스피 {v(c.get('KOSPI'))} · 코스닥 {v(c.get('KOSDAQ'))} · 원/달러 {v(c.get('fx'), '원')}{gap}{mark}")
        prev_ts = c.get("ts") or prev_ts
    for h in history(day, folder):
        if h.get("detect") and start <= h.get("time", "") <= end:
            out.append(f"📣 {h['time']} {h.get('name', '')}: {h['detect']}")
    return "\n".join(out)


def _crossed(st: dict, key: str, value: float | None, base: float, inc: float) -> float:
    """|value| 가 base, base+inc, base+2*inc ... 중 새 기준선을 (같은 방향으로) 처음 넘으면 그 기준선, 아니면 0."""
    if value is None or base <= 0 or abs(value) < base:
        return 0
    level = int((abs(value) - base) // inc) + 1
    k = f"{key}{'+' if value > 0 else '-'}"
    if level > st["levels"].get(k, 0):
        st["levels"][k] = level
        return base + (level - 1) * inc
    return 0


def _pct(v: float) -> str:
    return f"{'🔺' if v > 0 else '🔽' if v < 0 else ''}{v:+.2f}%"


def decide(st: dict, indexes: list[dict], fx: dict | None, cfg: dict) -> list[dict]:
    """새로 보낼 속보 목록(사건)을 돌려주고 st 를 갱신합니다.
    지수: index_move_pct(기본 2%)를 넘으면 알림, 이후 1%p 씩 더 움직일 때마다 (2%, 3%, 4% ...)
    환율: fx_move_won(기본 10원)을 넘으면 알림, 이후 같은 폭씩 (10원, 20원, 30원 ...)"""
    events: list[dict] = []
    max_per_day = int(cfg.get("max_per_day", 3))
    base = float(cfg.get("index_move_pct", 2.0))
    for r in indexes:
        if st["count"] + len(events) >= max_per_day:
            break
        line = _crossed(st, r["code"], r.get("change_pct"), base, 1.0)
        if line:
            events.append({"type": "index", "code": r["code"], "name": INDEX_NAME.get(r["code"], r["code"]),
                           "change_pct": r["change_pct"], "price": r["price"], "level": line,
                           "dir": 1 if r["change_pct"] > 0 else -1})
    fx_base = float(cfg.get("fx_move_won", 10))
    if fx and st["count"] + len(events) < max_per_day:
        line = _crossed(st, "USDKRW", fx.get("change"), fx_base, fx_base)
        if line:
            events.append({"type": "fx", "code": "USDKRW", "name": "원/달러", "change": fx["change"],
                           "price": fx["price"], "level": line, "dir": 1 if fx["change"] > 0 else -1})
    st["count"] += len(events)
    return events


def observe(st: dict, indexes: list[dict], hhmm: str) -> None:
    """매 점검(5분)마다 지수별 장중 최저·최고 등락률과 그 시각을 기록 (반전 기준점의 시각용)."""
    ex = st.setdefault("extremes", {})
    for r in indexes:
        pct = r.get("change_pct")
        if pct is None or not r.get("code"):
            continue
        e = ex.setdefault(r["code"], {})
        if "low" not in e or pct < e["low"]["pct"]:
            e["low"] = {"pct": pct, "time": hhmm}
        if "high" not in e or pct > e["high"]["pct"]:
            e["high"] = {"pct": pct, "time": hhmm}


TIME_MATCH = 0.05       # 네이버 저가·고가와 점검 때 본 최저·최고가 이만큼(%p) 안이면 그 시각을 씀


def turning_point(ev: dict, ctx: dict) -> dict | None:
    """반전 기준점: 상승 반전이면 장중 저점, 하락 반전이면 장중 고점. {pct, time(없으면 None)}.
    값은 네이버 저가·고가(정확), 시각은 5분 점검 기록이 그 값과 같을 때만 (점검 사이에 찍힌 저점이면 시각 생략)."""
    side = "low" if ev["dir"] > 0 else "high"
    seen = (ctx.get("observed") or {}).get(side)
    rg = ctx.get("range")
    if rg and rg.get("prev_close"):
        pct = round((rg[side] - rg["prev_close"]) / rg["prev_close"] * 100, 2)
        t = seen["time"] if seen and abs(seen["pct"] - pct) <= TIME_MATCH else None
        return {"pct": pct, "time": t}
    if seen:
        return {"pct": seen["pct"], "time": seen["time"]}
    return None


def stage(ev: dict, hist: list[dict], hhmm: str, ctx: dict | None = None) -> tuple[str, str]:
    """(단계 이름, 문장). 앞선 속보는 같은 지수의 것만 봅니다.
    - 첫 속보 / 반전(장중 저점·고점 기준) / 확대 / 유지(15:00 이후 단계 변화 없이 다시 보낼 때)
    - 15:00 이후는 '마감을 앞두고'를 앞에 붙여 한 문장으로"""
    word = "상승" if ev["dir"] > 0 else "하락"
    n = f"{ev['level']:g}"
    prev = [h for h in hist if h.get("code") == ev["code"] and h.get("type", "index") == "index"]
    late = hhmm >= LATE
    lead = "마감을 앞두고 " if late else ""
    last = prev[-1] if prev else None
    if not last:
        kind, s = "첫 속보", f"{lead}장중 {n}% 넘게 {word}하고 있습니다."
    elif last.get("dir") != ev["dir"]:
        kind = "반전"
        tp = turning_point(ev, ctx or {})
        if tp:
            label = "장중 저점" if ev["dir"] > 0 else "장중 고점"
            ref = f"{label} {tp['pct']:+.2f}%" + (f"({tp['time']})" if tp.get("time") else "")
        else:                                              # 저점·고점을 못 받으면 앞선 속보 기준
            ref = f"앞선 속보 {last['change_pct']:+.2f}%({last['time']})"
        s = f"{lead}{ref}에서 반전해 {word} 전환, {n}% 넘게 {word}하고 있습니다."
    elif ev["level"] > last.get("level", 0):
        kind = "확대"
        if late:
            s = f"마감을 앞두고 {word}폭이 {n}%대로 커졌습니다 ({last['time']} {last['change_pct']:+.2f}%)."
        else:
            s = f"{last['time']} {last['change_pct']:+.2f}%에서 {word}폭이 {n}%대로 확대됐습니다."
    else:
        kind, s = "유지", f"{lead}{n}%대 {word}을 유지하고 있습니다."
    if late:
        kind += "·마감 직전"
    return kind, s


RANGE_MIN = 2.0          # 첫 속보는 하루 변동폭이 이 값(%p) 이상일 때만 변동폭 줄 표시


def context_lines(ev: dict, ctx: dict, kind: str = "") -> list[str]:
    """맥락 줄. ctx 에 없는 값(수집 실패)은 그 줄을 뺍니다.
    하루 변동폭은 반전·확대 속보이거나 변동폭이 RANGE_MIN(%p) 이상일 때만.
    ctx: range {prev_close, high, low} / flows {외국인(억원), 기관(억원)} / leaders [{name, change_pct}] / other {name, change_pct}"""
    out = []
    rg = ctx.get("range")
    if rg and rg.get("prev_close"):
        pc = rg["prev_close"]
        lo, hi = (rg["low"] - pc) / pc * 100, (rg["high"] - pc) / pc * 100
        if kind.startswith(("반전", "확대")) or hi - lo >= RANGE_MIN:
            out.append(f"• 하루 변동폭: 저점 {rg['low']:,.2f}({lo:+.2f}%) ↔ 고점 {rg['high']:,.2f}({hi:+.2f}%), {hi - lo:.2f}%p")
    fl = ctx.get("flows")
    if fl and fl.get("외국인(억원)") is not None and fl.get("기관(억원)") is not None:
        from .closingctx import fmt_eok
        out.append(f"• 장중 수급(잠정): 외국인 {fmt_eok(fl['외국인(억원)'])} · 기관 {fmt_eok(fl['기관(억원)'])}")
    leaders = [x for x in ctx.get("leaders") or [] if x.get("change_pct") is not None][:2]
    if leaders:
        word = "상승" if ev["dir"] > 0 else "하락"
        out.append(f"• {word} 주도(시총 상위): " + " · ".join(f"{x['name']} {_pct(x['change_pct'])}" for x in leaders))
    for h in ctx.get("halts") or []:                   # 12/11: 사이드카·서킷브레이커 발동 (기사 2곳 이상)
        if h.get("market") == INDEX_NAME.get(ev.get("code", "")):
            out.append(f"• {h['text']}")
    other = ctx.get("other")
    if other and other.get("change_pct") is not None:
        same = (other["change_pct"] > 0) == (ev["dir"] > 0) and other["change_pct"] != 0
        out.append(f"• {other['name']} {_pct(other['change_pct'])} ({'같은 방향' if same else '반대 방향'})")
    return out


def render(ev: dict, hist: list[dict], ctx: dict | None, time_label: str) -> str:
    head = f"🚨 경분이 속보 ({time_label} 기준)\n\n"
    if ev["type"] == "fx":
        word = "급등(원화 약세)" if ev["change"] > 0 else "급락(원화 강세)"
        return (head + f"원/달러 환율 {ev['price']:,.1f}원 ({basis.PREV} 대비 {ev['change']:+.1f}원)\n"
                f"환율이 {basis.PREV}보다 {ev['level']:g}원 넘게 {word}했습니다.\n\n{DISCLAIMER}")
    kind, sentence = stage(ev, hist, time_label, ctx)
    lines = context_lines(ev, ctx or {}, kind)
    body = f"{ev['name']} {_pct(ev['change_pct'])} ({ev['price']:,.2f})\n{sentence}"
    return head + body + ("\n\n" + "\n".join(lines) if lines else "") + f"\n\n{DISCLAIMER}"


def leaders_from(rows: list[dict], direction: int, n: int = 2) -> list[dict]:
    """시총 상위 종목 중 속보 방향으로 가장 크게 움직인 n개."""
    rows = [r for r in rows or [] if r.get("change_pct") is not None and r["change_pct"] * direction > 0]
    return sorted(rows, key=lambda r: -r["change_pct"] * direction)[:n]


def fetch_context(ev: dict, indexes: list[dict], today: str, errors: list[str] | None = None,
                  naver_mod=None) -> dict:
    """속보를 보낼 때만 부르는 맥락 수집 (실패한 항목은 빼고 돌려줌)."""
    if naver_mod is None:
        from .sources import naver as naver_mod
    errors = errors if errors is not None else []
    ctx: dict = {}

    def attempt(label, fn, *a):
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {type(e).__name__}: {e}")
            return None
    ctx["range"] = attempt("range", naver_mod.index_range, ev["code"])
    fl = attempt("flows", naver_mod.index_trend, ev["code"])
    if fl and str(fl.get("date") or "").replace("-", "")[:8] == today.replace("-", ""):
        ctx["flows"] = fl                                  # 오늘 날짜 수급만 (전일 수치 섞임 방지)
    rows = attempt("leaders", naver_mod.ranking, "marketValue", ev["code"], 30)
    if rows:
        ctx["leaders"] = leaders_from(rows, ev["dir"])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from .sources import halts
    ctx["halts"] = attempt("halts", halts.detect, datetime.now(ZoneInfo("Asia/Seoul")))
    other = next((r for r in indexes if r.get("code") != ev["code"] and r.get("code") in INDEX_NAME), None)
    if other:
        ctx["other"] = {"name": INDEX_NAME[other["code"]], "change_pct": other.get("change_pct")}
    return {k: v for k, v in ctx.items() if v}


def evaluate(st: dict, indexes: list[dict], fx: dict | None, cfg: dict, time_label: str,
             hist: list[dict] | None = None, ctx: dict | None = None) -> list[str]:
    """맥락 없이 문장만 (테스트·호환용). 실제 발송은 bot.job_alerts 가 decide → fetch_context → render."""
    out, hist = [], list(hist or [])
    for ev in decide(st, indexes, fx, cfg):
        out.append(render(ev, hist, ctx, time_label))
        hist.append({**ev, "time": time_label})
    return out


# ---------- 미국 정규장 지수 속보 (미국 채널, 2026-12-19) ----------
# 규칙만으로 문구를 만들고(AI·검수 없음) 사실만: '⚡ 나스닥 🔽-2.04% (00:35 기준, 전일 종가 대비)' + 면책.
# 국내 속보와 상태·하루 횟수를 따로 셈 (data/us_alerts_state.json, 날짜 = 뉴욕 세션 날짜).
US_STATE_FILE = DATA_DIR / "us_alerts_state.json"
US_INDEX = {"^GSPC": "S&P500", "^IXIC": "나스닥", "^VIX": "VIX"}


def us_decide(st: dict, rows: list[dict], cfg: dict) -> list[dict]:
    """rows: [{symbol, price, change_pct}] (그 세션 시세만). S&P500 1.5%·나스닥 2.0%(이후 1%p 씩)를 처음 넘을 때,
    VIX 는 vix_level 을 처음 넘을 때 1회. 하루 최대 max_per_day."""
    events: list[dict] = []
    cap = int(cfg.get("max_per_day", 3))
    bases = {"^GSPC": float(cfg.get("sp500_move_pct", 1.5)), "^IXIC": float(cfg.get("nasdaq_move_pct", 2.0))}
    vix_level = float(cfg.get("vix_level", 30))
    for r in rows:
        if st["count"] + len(events) >= cap:
            break
        sym = r.get("symbol")
        if sym in bases:
            line = _crossed(st, sym, r.get("change_pct"), bases[sym], 1.0)
            if line:
                events.append({"type": "us_index", "code": sym, "name": US_INDEX[sym], "change_pct": r["change_pct"],
                               "price": r.get("price"), "level": line})
        elif sym == "^VIX" and r.get("price") is not None and r["price"] >= vix_level and not st["levels"].get("VIX"):
            st["levels"]["VIX"] = 1
            events.append({"type": "us_vix", "code": sym, "name": "VIX", "price": r["price"], "level": vix_level})
    st["count"] += len(events)
    return events


def us_render(ev: dict, hhmm: str) -> str:
    """hhmm: 한국 시각."""
    if ev["type"] == "us_vix":
        head = f"⚡ VIX {ev['price']:,.2f} ({ev['level']:g} 돌파, {hhmm} 기준)"
    else:
        head = f"⚡ {ev['name']} {_pct(ev['change_pct'])} ({hhmm} 기준, {basis.PREV} 종가 대비)"
    return f"{head}\n\n{DISCLAIMER}"


def us_silent(now_kst, cfg: dict) -> bool:
    """한국 시간 silent_hours(기본 00~07시)면 무음 발송."""
    a, b = (cfg.get("silent_hours") or [0, 7])[:2]
    return int(a) <= now_kst.hour < int(b)
