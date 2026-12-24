"""P1-4 마감시황 재료 (2026-12-08 요청).

- flow_lead: 외국인·기관·개인·기타법인 중 순매수 규모가 가장 큰 주체 (해석의 중심)
- other_streak: 기타법인 순매수(순매도)가 며칠 연속인지 (원인은 근거 기사 있을 때만 → 글쓰기 규칙)
- intraday_path: 장중 저점·고점(시각은 속보 점검 기록에 있을 때만) + 10:00·12:30 스냅샷 + 마감
- theme_outcome: 그날 10:00·12:30·속보에서 다룬 종목의 마감 등락률 (테마로 묶을 수 있으면 묶음)
- morning_vs_close: 아침 EWY·필라델피아 반도체 vs 코스피·반도체 대형주 마감
- alert_outcome: 그날 속보를 보낸 지수의 첫 속보 → 마지막 속보 → 마감
값을 못 구하면 그 항목은 비워 둡니다 (글에서 빠짐).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from . import state
from .sources import yahoo

INDEX_NAME = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}
FLOW_ACTORS = (("외국인", "외국인(억원)"), ("기관", "기관(억원)"), ("개인", "개인(억원)"))
# 12/17 [G]6: 기타법인 연속 기록은 금액 기준 없이 방향(순매수/순매도)만으로 센다.
# 전엔 하루 5,000억 이상일 때만 이어져(OTHER_BIG, '큰 순매수' 표현의 남은 기준) 12/17 +216억에서 끊겼음
# [실제: 12/16 8거래일 연속, 12/17 기타법인(추정) +216억, 12/17 마감에 줄 없음]
STREAK_LOOKBACK = 20            # 12/15 [E]: 기타법인은 5일만 거슬러 6거래일에서 끊겼음 (12/07 누락) → 외국인 등과 같게 20일
SEMIS = ("삼성전자", "SK하이닉스")
SLOT_LABEL = {"early": "10:00", "midday": "12:30", "morning": "아침", "closing": "마감", "alert": "속보"}
# 테마로 묶을 종목 (그날 다룬 종목 중 2개 이상 같은 테마면 한 줄로)
THEMES = {
    "2차전지": ("LG에너지솔루션", "삼성SDI", "에코프로", "에코프로비엠", "포스코퓨처엠", "LG화학", "엘앤에프", "SK이노베이션"),
    "반도체": ("삼성전자", "SK하이닉스", "한미반도체", "DB하이텍", "리노공업", "이오테크닉스"),
    "바이오": ("삼성바이오로직스", "셀트리온", "알테오젠", "유한양행", "HLB"),
    "자동차": ("현대차", "기아", "현대모비스"),
    "조선": ("HD현대중공업", "한화오션", "삼성중공업", "HD한국조선해양"),
    "방산": ("한화에어로스페이스", "LIG넥스원", "현대로템", "한국항공우주"),
    "금융": ("KB금융", "신한지주", "하나금융지주", "우리금융지주", "메리츠금융지주"),
    "인터넷": ("네이버", "NAVER", "카카오"),
}


def _other(f: dict) -> float | None:
    """기타법인(실제 값, 없으면 3주체 합의 반대로 추정)."""
    if f.get("기타법인(억원)") is not None:
        return f["기타법인(억원)"]
    if f.get("기타법인 등(억원, 추정)") is not None:
        return f["기타법인 등(억원, 추정)"]
    vals = [f.get(k) for _, k in FLOW_ACTORS]
    return None if any(v is None for v in vals) else round(-sum(vals))


def _other_est(f: dict | None) -> bool:
    """기타법인 값이 실제가 아니라 3주체 합의 반대로 추정한 값인가 (네이버는 3주체만 줌)."""
    return bool(f) and f.get("기타법인(억원)") is None


def _actor_label(actor: str, key, f: dict | None, prev_fs=()) -> str:
    """기타법인이 추정 값이면 '기타법인(추정)' (12/14 [D]: 10:00·12:30·마감 연속 기록 줄에 (추정) 누락)."""
    if key is None and (_other_est(f) or any(_other_est(p) for p in prev_fs)):
        return f"{actor}(추정)"
    return actor


def flow_lead(flows: dict) -> dict:
    """{code: {lead, amount, others: [(이름, 억원)], text}} 순매수 규모가 가장 큰 주체."""
    out = {}
    for code, f in (flows or {}).items():
        actors = [(n, f.get(k)) for n, k in FLOW_ACTORS if f.get(k) is not None]
        other = _other(f)
        if other is not None:
            actors.append(("기타법인" + ("" if f.get("기타법인(억원)") is not None else "(추정)"), other))
        buyers = sorted([a for a in actors if a[1] > 0], key=lambda a: -a[1])
        if not buyers:
            continue
        lead, amt = buyers[0]
        text = f"{INDEX_NAME.get(code, code)} 순매수 1위 {lead} {fmt_eok(amt)}"
        if len(buyers) > 1:
            text += f" (2위 {buyers[1][0]} {fmt_eok(buyers[1][1])}, {amt / buyers[1][1]:.1f}배)"
        out[code] = {"lead": lead.replace("(추정)", ""), "amount": amt, "buyers": buyers, "text": text}
    return out


def _prev_days(today: date, n: int, holidays=()) -> list[date]:
    from .market_calendar import previous_trading_day
    out, d = [], today
    for _ in range(n):
        d = previous_trading_day(d, holidays)
        out.append(d)
    return out


def _closing_flows(day: date, snap_dir: Path | None) -> dict | None:
    """그날 마감 수급: 상태 파일(closing_flows) → 없으면 그날 마감 스냅샷."""
    st = state.load(day).get("closing_flows")
    if st:
        return st
    from . import regen
    sp = regen.find_snapshot(day, "closing", None, folder=snap_dir)
    if not sp:
        return None
    try:
        return json.loads(sp.read_text(encoding="utf-8")).get("investor_flows") or None
    except Exception:  # noqa: BLE001
        return None


def fmt_eok(v: float) -> str:
    """억원 → '+2조 7,553억' / '-9,143억'."""
    sign = "+" if v >= 0 else "-"
    n = int(round(abs(v)))
    jo, eok = divmod(n, 10000)
    if jo:
        return f"{sign}{jo}조" + (f" {eok:,}억" if eok else "")
    return f"{sign}{eok:,}억"


def other_streak(today: date, flows: dict, snap_dir: Path | None = None, holidays=(),
                 load=None) -> dict:
    """{code: {"days": N, "side": 순매수|순매도, "amounts": [(날짜, 억원), ...], "total": 누적}}
    기타법인 순매수(또는 순매도)가 오늘까지 N거래일 연속 (N>=2만, 금액 기준 없음). 누적 합계와 날짜별 값을 함께."""
    load = load or (lambda d: _closing_flows(d, snap_dir))
    out = {}
    for code, f in (flows or {}).items():
        v = _other(f)
        if not v:
            continue
        sign = 1 if v > 0 else -1
        amounts = [(today.isoformat(), v)]
        used = [f]
        capped = True                            # 거슬러 본 기간 끝까지 이어지면 'N거래일 이상'
        for d in _prev_days(today, STREAK_LOOKBACK, holidays):
            pf = (load(d) or {}).get(code)
            pv = _other(pf) if pf else None
            if pv is None or pv * sign <= 0:
                capped = False
                break
            amounts.append((d.isoformat(), pv))
            used.append(pf)
        if len(amounts) >= 2:
            side = "순매수" if sign > 0 else "순매도"
            total = round(sum(a for _, a in amounts), 1)
            days = " · ".join(f"{d[5:].replace('-', '/')} {fmt_eok(a)}" for d, a in reversed(amounts))
            est = any(_other_est(x) for x in used)
            # 12/14 [D]: '큰' 삭제 (기준 없는 수식어), 추정 값이 섞이면 '기타법인(추정)'
            out[code] = {"days": len(amounts), "side": side, "amounts": amounts, "total": total, "estimated": est,
                         "text": f"{INDEX_NAME.get(code, code)} 기타법인{'(추정)' if est else ''} {len(amounts)}거래일{' 이상' if capped else ''} 연속 {side}, "
                                 f"누적 {fmt_eok(total)} ({days})"}
    return out


ACTOR_STREAK_MIN_DAYS = 3     # 외국인·기관·개인: 3거래일 이상 같은 방향일 때만 (매일 나오는 소음 방지)


def flow_streaks(today: date, flows: dict, holidays=(), load=None, snap_dir: Path | None = None) -> list[dict]:
    """외국인·기관·개인 연속 순매수·순매도 기록 (하루 확정치 = 마감 수급 기준, 장중 값은 쓰지 않음. 12/10 요청).
    [{code, actor, days, side, amounts, total, text}]
    text: '코스피 외국인 4거래일 연속 순매도, 누적 -2조 9,758억 (12/07 -5,863억 · 12/08 -10,048억 · ...)'"""
    load = load or (lambda d: _closing_flows(d, snap_dir))
    prev = [(d, load(d) or {}) for d in _prev_days(today, STREAK_LOOKBACK, holidays)]
    out = []
    for code, f in (flows or {}).items():
        for actor, key in FLOW_ACTORS:
            v = f.get(key)
            if not v:
                continue
            sign = 1 if v > 0 else -1
            amounts = [(today.isoformat(), float(v))]
            for d, pf in prev:
                pv = (pf.get(code) or {}).get(key)
                if not pv or pv * sign <= 0:
                    break
                amounts.append((d.isoformat(), float(pv)))
            if len(amounts) < ACTOR_STREAK_MIN_DAYS:
                continue
            side = "순매수" if sign > 0 else "순매도"
            total = round(sum(a for _, a in amounts), 1)
            days = " · ".join(f"{d[5:].replace('-', '/')} {fmt_eok(a)}" for d, a in reversed(amounts))
            out.append({"code": code, "actor": actor, "days": len(amounts), "side": side, "amounts": amounts,
                        "total": total,
                        "text": f"{INDEX_NAME.get(code, code)} {actor} {len(amounts)}거래일 연속 {side}, "
                                f"누적 {fmt_eok(total)} ({days})"})
    return out


KOR_DAYS = {2: "이틀", 3: "사흘", 4: "나흘", 5: "닷새", 6: "엿새", 7: "이레", 8: "여드레", 9: "아흐레", 10: "열흘"}
# 12/22 [1]: 장중 연속 흐름·전환이 10거래일만 거슬러 봐 11일에서 막힘(오늘 포함 최대 11) → 마감 연속 기록과 같은 20일
# [실제: 사용자 전달 12/22 10:00·12:30 코스피 외국인·기타법인(추정) '11일 연속', 마감 '12일 연속', 코스닥 기타법인 3일은 둘 다 같음]
TURN_LOOKBACK = STREAK_LOOKBACK
TURN_MIN = 2              # 이 거래일 이상 같은 방향이었을 때만 '연속 기록'


def flow_turns(today: date, flows: dict, holidays=(), load=None, snap_dir: Path | None = None,
               live: bool = True) -> list[dict]:
    """연속 순매수·순매도 기록이 있던 주체가 오늘 방향을 바꿨는가 (12/10: 나흘 연속 팔던 외국인이 10:00 +661억).
    [{code, actor, days, prev_side, side, amount, text}] - 전 거래일까지 마감 수급(closing_flows)으로 연속 일수를 셈."""
    load = load or (lambda d: _closing_flows(d, snap_dir))
    prev = [(d, load(d) or {}) for d in _prev_days(today, TURN_LOOKBACK, holidays)]
    out = []
    for code, f in (flows or {}).items():
        for actor, key in FLOW_ACTORS + (("기타법인", None),):
            now_v = _other(f) if key is None else f.get(key)
            if not now_v:
                continue
            sign = 1 if now_v > 0 else -1
            days, used = 0, []
            for _, pf in prev:
                pv = (_other(pf[code]) if key is None else pf[code].get(key)) if code in pf else None
                if not pv or pv * sign > 0:          # 값 없음·0·오늘과 같은 방향이면 기록 끝
                    break
                days += 1
                used.append(pf[code])
            name = _actor_label(actor, key, f, used)
            if days < TURN_MIN:
                continue
            prev_side, side = ("순매도", "순매수") if sign > 0 else ("순매수", "순매도")
            when = "오늘 장중" if live else "오늘"
            out.append({"code": code, "actor": actor, "days": days, "prev_side": prev_side, "side": side,
                        "amount": now_v,
                        "text": f"{INDEX_NAME.get(code, code)} {name}: {days}거래일 연속 "
                                f"{prev_side} 뒤 {when} {fmt_eok(now_v)} {side}로 전환"})
    return out


RUN_MIN = 3               # 오늘 포함 이 거래일 이상 같은 방향이면 장중에도 'N거래일 연속 흐름'


def flow_runs(today: date, flows: dict, holidays=(), load=None, snap_dir: Path | None = None) -> list[dict]:
    """장중(10:00·12:30): 전 거래일까지 마감 수급 연속 기록 + 오늘 장중 같은 방향 → 'N거래일 연속 흐름' (12/11 요청).
    오늘 값은 장중 잠정이라 '흐름'으로만, 확정은 마감 기준. [{code, actor, days, side, amount, text}]"""
    load = load or (lambda d: _closing_flows(d, snap_dir))
    prev = [(d, load(d) or {}) for d in _prev_days(today, TURN_LOOKBACK, holidays)]
    out = []
    for code, f in (flows or {}).items():
        for actor, key in FLOW_ACTORS + (("기타법인", None),):
            now_v = _other(f) if key is None else f.get(key)
            if not now_v:
                continue
            sign = 1 if now_v > 0 else -1
            days, used = 0, []
            for _, pf in prev:
                pv = (_other(pf[code]) if key is None else pf[code].get(key)) if code in pf else None
                if not pv or pv * sign < 0:          # 값 없음·0·반대 방향이면 기록 끝
                    break
                days += 1
                used.append(pf[code])
            name = _actor_label(actor, key, f, used)
            if days + 1 < RUN_MIN:
                continue
            side = "순매수" if sign > 0 else "순매도"
            out.append({"code": code, "actor": actor, "days": days + 1, "side": side, "amount": now_v,
                        "text": f"{INDEX_NAME.get(code, code)} {name} {days + 1}거래일 연속 {side} 흐름 "
                                f"(오늘 장중 {fmt_eok(now_v)})"})    # 12/21 [8]: '잠정, 확정은 마감 기준' 중복 삭제
    return out


def _slot_pct(day: date, kind: str, code: str, snap_dir: Path | None, settings) -> float | None:
    from . import regen
    sp = regen.find_snapshot(day, kind, None, folder=snap_dir, settings=settings)
    if not sp:
        return None
    try:
        rows = json.loads(sp.read_text(encoding="utf-8")).get("kr_indexes") or []
    except Exception:  # noqa: BLE001
        return None
    return next((r.get("change_pct") for r in rows if r.get("code") == code), None)


YAHOO_INDEX = {"KOSPI": "^KS11", "KOSDAQ": "^KQ11"}


def bar_extremes(ranges: dict, bars_of=None) -> dict:
    """장중 고점·저점 시각을 5분봉으로 (12/14 [D]: 코스피는 속보 기록이 없어 시각 없음).
    5분봉의 최저·최고가 네이버 장중 고저와 같을 때(0.02 이내)만 그 봉 구간 'HH:MM~HH:MM'.
    [실제: 12/14 야후 ^KS11 5분봉 저점 5,115.62(14:40 봉)·고점 5,192.72(10:05 봉) = 네이버 고저]"""
    if bars_of is None:
        from .sources import yahoo

        def bars_of(sym):
            d = yahoo.get_json(yahoo.URL.format(symbol=sym), params={"range": "1d", "interval": "5m"})
            r = d["chart"]["result"][0]
            q = (r.get("indicators", {}).get("quote") or [{}])[0]
            return [(t, lo, hi) for t, lo, hi in zip(r.get("timestamp") or [], q.get("low") or [], q.get("high") or [])
                    if lo is not None and hi is not None]
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    kst = ZoneInfo("Asia/Seoul")
    out = {}
    for code, rg in (ranges or {}).items():
        if code not in YAHOO_INDEX or not rg or not rg.get("prev_close"):
            continue
        try:
            bars = bars_of(YAHOO_INDEX[code]) or []
        except Exception:  # noqa: BLE001
            continue
        if not bars:
            continue
        ex = {}
        for side, pick, idx in (("low", min, 1), ("high", max, 2)):
            b = pick(bars, key=lambda x: x[idx])
            if abs(b[idx] - rg[side]) <= 0.02:
                t = _dt.fromtimestamp(b[0], kst)
                t2 = _dt.fromtimestamp(b[0] + 300, kst)
                ex[side] = {"pct": round((rg[side] - rg["prev_close"]) / rg["prev_close"] * 100, 2),
                            "time": f"{t:%H:%M}~{t2:%H:%M}"}
        if ex:
            out[code] = ex
    return out


def intraday_path(day: date, kr_indexes: list[dict], ranges: dict, extremes: dict,
                  slots: dict, bar_ex: dict | None = None) -> dict:
    """{code: {points: [(라벨, %)], low, high, text}}
    ranges: {code: {prev_close, high, low}} (네이버) / extremes: 속보 점검 기록 {code: {low:{pct,time}, high:{...}}}
    bar_ex: 5분봉으로 찾은 시각 (속보 기록이 없거나 값이 다를 때) / slots: {code: {"10:00": %, "12:30": %}}
    12/14 [D]: 고점·저점 시각은 모든 지수·양쪽 모두 있을 때만 쓰고, 하나라도 없으면 전부 생략."""
    out = {}
    for r in kr_indexes or []:
        code = r.get("code")
        if code not in INDEX_NAME or r.get("change_pct") is None:
            continue
        pts = [(t, p) for t, p in sorted((slots.get(code) or {}).items()) if p is not None]
        item: dict = {"points": pts + [("마감", r["change_pct"])]}
        rg = ranges.get(code)
        for side in ("low", "high"):
            if rg and rg.get("prev_close"):
                pct = round((rg[side] - rg["prev_close"]) / rg["prev_close"] * 100, 2)
                t = None
                for src in (extremes, bar_ex or {}):
                    seen = (src.get(code) or {}).get(side)
                    if seen and seen.get("time") and abs(seen["pct"] - pct) <= 0.05:
                        t = seen["time"]
                        break
                item[side] = {"pct": pct, "time": t}
        out[code] = item
    sides = [it[x] for it in out.values() for x in ("low", "high") if it.get(x)]
    if sides and not all(x.get("time") for x in sides):
        for x in sides:
            x["time"] = None
    for code, item in out.items():
        seq = [f"{t} {p:+.2f}%" for t, p in item["points"]]
        extra = []
        for side, label in (("low", "장중 저점"), ("high", "장중 고점")):
            if item.get(side):
                sd = item[side]
                extra.append(f"{label} {sd['pct']:+.2f}%" + (f"({sd['time']})" if sd.get("time") else ""))
        item["text"] = f"{INDEX_NAME[code]}: " + " → ".join(seq) + (f" ({', '.join(extra)})" if extra else "")
    return out


def _theme_of(name: str) -> str | None:
    return next((t for t, names in THEMES.items() if name in names), None)


THEME_MAX_LINES = 3
THEME_MAX_STOCKS = 3      # 한 줄에 3종목 이하


def _move(i: dict) -> float:
    """처음 소개 → 마감 사이 변화 폭 (처음 값이 없으면 마감 등락률 크기)."""
    return abs(i["close"] - i["pct"]) if i.get("pct") is not None else abs(i["close"])


def theme_outcome(mentions: dict[str, dict], closes: dict[str, float], peers: dict[str, float] | None = None) -> dict:
    """mentions: {종목: {"pct": 처음 소개한 등락률, "slot": '10:00'}} / closes: {종목: 마감 등락률}
    peers: (12/9 피드백으로 쓰지 않음) 그날 처음 나온 같은 테마 종목은 테마 묶음에 넣지 않는다
    → {"items", "themes", "lines", "names", "missing"} 줄 순서 = 변화 폭이 큰 순 (같은 테마는 한 줄·3종목 이하, 최대 3줄)
    그날 10:00·12:30·속보에서 다룬 종목만 대상."""
    items = [{"name": n, "slot": m.get("slot", ""), "pct": m.get("pct"), "close": closes[n], "theme": _theme_of(n)}
             for n, m in mentions.items() if closes.get(n) is not None]
    missing = [n for n in mentions if closes.get(n) is None]       # 마감 등락률을 못 구한 종목 (검수 경고용)
    groups: dict[str, list] = {}
    for it in items:
        if it["theme"]:
            groups.setdefault(it["theme"], []).append(it)
    groups = {t: g for t, g in groups.items() if len(g) >= 2}

    def one(i):
        first = f"{i['slot']} {i['pct']:+.2f}% → " if i.get("pct") is not None and i.get("slot") else ""
        return f"{i['name']} {first}마감 {i['close']:+.2f}%"
    units = []          # (점수, 줄, 종목들)
    for t, g in groups.items():
        g = sorted(g, key=lambda i: -_move(i))[:THEME_MAX_STOCKS]          # 변화 큰 순, 3종목 이하
        groups[t] = g
        score = max(_move(i) for i in g) + 0.5                              # 같은 테마로 묶이면 우선
        units.append((score, f"{t}: " + " · ".join(one(i) for i in g), [i["name"] for i in g]))
    grouped = {i["name"] for i in items if i["theme"] in groups}      # 4번째 이후 같은 테마 종목도 따로 줄 만들지 않음
    units += [(_move(i), one(i), [i["name"]]) for i in items if i["name"] not in grouped]
    units.sort(key=lambda u: -u[0])
    units = units[:THEME_MAX_LINES]
    themes = [{"theme": t, "stocks": [i["name"] for i in g]} for t, g in groups.items()]
    return {"items": items, "themes": themes, "lines": [u[1] for u in units],
            "names": [n for u in units for n in u[2]], "missing": missing}


def morning_vs_close(morning_rows: list[dict], kr_indexes: list[dict], semis_close: dict[str, float]) -> dict | None:
    """아침 EWY·필라델피아 반도체 vs 코스피·반도체 대형주 마감."""
    sig = {r.get("symbol"): r.get("change_pct") for r in morning_rows or []}
    ewy, sox = sig.get("EWY"), sig.get("^SOX")
    kospi = next((r.get("change_pct") for r in kr_indexes or [] if r.get("code") == "KOSPI"), None)
    if kospi is None or (ewy is None and sox is None):
        return None
    left = " · ".join(x for x in (f"EWY {ewy:+.2f}%" if ewy is not None else "",
                                   f"필라델피아 반도체 {sox:+.2f}%" if sox is not None else "") if x)
    right = [f"코스피 {kospi:+.2f}%"] + [f"{n} {p:+.2f}%" for n, p in semis_close.items() if p is not None]
    return {"ewy": ewy, "sox": sox, "kospi": kospi, "semis": semis_close,
            "text": f"아침 신호 {left} → 마감 {', '.join(right)}"}


def alert_outcome(hist: list[dict], kr_indexes: list[dict]) -> list[dict]:
    """그날 속보를 보낸 지수: 첫 속보 → 마지막 속보 → 마감."""
    close = {r.get("code"): r.get("change_pct") for r in kr_indexes or []}
    out = []
    for code, name in INDEX_NAME.items():
        hs = [h for h in hist or [] if h.get("code") == code and h.get("type", "index") == "index"]
        if not hs or close.get(code) is None:
            continue
        path = " → ".join(f"{h['change_pct']:+.2f}%" for h in (hs if len(hs) <= 2 else [hs[0], hs[-1]]))
        out.append({"code": code, "count": len(hs), "close": close[code], "times": [h["time"] for h in hs],
                    "text": f"{name} 속보({path})는 {close[code]:+.2f}%로 마감"})
    return out


def mentions_today(day: date, hist: list[dict]) -> dict[str, dict]:
    """10:00·12:30 발송본과 속보에서 다룬 종목 → {종목: {pct, slot, code}} (처음 소개한 값)."""
    sent = state.load(day).get("sent") or {}
    out: dict[str, dict] = {}
    for name, v in (sent.get("stocks") or {}).items():
        if v.get("kind") in ("early", "midday"):
            out[name] = {"pct": v.get("pct"), "slot": SLOT_LABEL[v["kind"]], "code": v.get("code")}
    for h in hist or []:                                    # 종목 속보 (있을 때)
        if h.get("type") == "stock" and h.get("name") and h["name"] not in out:
            out[h["name"]] = {"pct": h.get("change_pct"), "slot": SLOT_LABEL["alert"], "code": h.get("code")}
    return out


def build(day: date, snap: dict, settings, snap_dir: Path | None = None, fetch_range=None,
          fetch_stock=None, errors: list[str] | None = None, bars_of=None, close_of=None) -> dict:
    """마감 스냅샷에 넣을 P1-4 재료. 실패한 항목은 빼고 errors 에 남김."""
    from . import alerts
    errors = errors if errors is not None else []
    out: dict = {}
    flows = snap.get("investor_flows") or {}
    out["flow_lead"] = flow_lead(flows)
    try:
        out["other_streak"] = other_streak(day, flows, snap_dir, getattr(settings, "extra_holidays", ()))
    except Exception as e:  # noqa: BLE001
        errors.append(f"기타법인 연속: {type(e).__name__}: {e}")
    try:
        out["flow_streaks"] = flow_streaks(day, flows, getattr(settings, "extra_holidays", ()), snap_dir=snap_dir)
    except Exception as e:  # noqa: BLE001
        errors.append(f"수급 연속 기록: {type(e).__name__}: {e}")
    try:
        out["flow_turns"] = flow_turns(day, flows, getattr(settings, "extra_holidays", ()), snap_dir=snap_dir, live=False)
    except Exception as e:  # noqa: BLE001
        errors.append(f"수급 연속 기록 전환: {type(e).__name__}: {e}")
    out["flow_blocks"] = flow_blocks(flows, live=False, streaks=out.get("flow_streaks") or [],
                                     other=out.get("other_streak") or {}, turns=out.get("flow_turns") or [])
    ranges = {}
    for code in INDEX_NAME:
        try:
            r = fetch_range(code) if fetch_range else None
            if r:
                ranges[code] = r
        except Exception as e:  # noqa: BLE001
            errors.append(f"장중 고저 {code}: {type(e).__name__}: {e}")
    extremes = (alerts.load_state(day.isoformat()).get("extremes") or {})
    slots = {code: {"10:00": _slot_pct(day, "early", code, snap_dir, settings),
                    "12:30": _slot_pct(day, "midday", code, snap_dir, settings)} for code in INDEX_NAME}
    hist = alerts.history(day)
    for h in hist:                                   # 속보 시점도 흐름의 점으로
        if h.get("code") in slots and h.get("type", "index") == "index":
            slots[h["code"]][h["time"]] = h.get("change_pct")
    try:
        bar_ex = bar_extremes(ranges, bars_of) if ranges else {}
    except Exception as e:  # noqa: BLE001
        bar_ex = {}
        errors.append(f"장중 고저 시각(5분봉): {type(e).__name__}: {e}")
    out["intraday_path"] = intraday_path(day, snap.get("kr_indexes"), ranges, extremes, slots, bar_ex)
    out["alert_outcome"] = alert_outcome(hist, snap.get("kr_indexes"))
    # 마감 등락률: 순위 목록에서 찾고, 없으면 종목 시세 조회
    closes: dict[str, float] = {}
    rows = {r.get("name"): r for rs in (snap.get("rankings") or {}).values() for r in rs if r.get("name")}
    from .collect import KR_STOCK_CODES

    def close_of(name):
        if name in rows and rows[name].get("change_pct") is not None:
            return rows[name]["change_pct"]
        code = (KR_STOCK_CODES.get(name) or (rows.get(name) or {}).get("code")
                or (mentions.get(name) or {}).get("code"))          # 10:00·12:30 순위 목록에서 기록한 코드 (현대약품·NHN 등)
        if code and close_of:            # 12/23 [1]: 16:00 엔 네이버 시세가 넥스트레이드 애프터마켓 가격일 수 있음 → KRX 종가
            try:
                q, note = close_of(code, day)
            except Exception as e:  # noqa: BLE001
                q, note = None, f"{type(e).__name__}: {e}"
            if note:
                errors.append(f"종가 {name}: {note}")
            return (q or {}).get("change_pct")
        if code and fetch_stock:
            try:
                return (fetch_stock(code) or {}).get("change_pct")
            except Exception as e:  # noqa: BLE001
                errors.append(f"종가 {name}: {type(e).__name__}: {e}")
        return None
    mentions = mentions_today(day, hist)
    for n in mentions:
        closes[n] = close_of(n)
    out["theme_outcome"] = theme_outcome(mentions, closes)
    from .collect import load_morning                    # 12/24 [3]: 아침 EWY·반도체도 고친 계산으로 다시 (재현은 외부 요청 없이)
    m, notes = load_morning(day, settings, snap_dir, bars_of=None if fetch_range is None else yahoo.daily_bars)
    morning_rows = (m or {}).get("global_markets") or []
    if notes:
        out["review_notes_morning"] = notes
    out["morning_vs_close"] = morning_vs_close(morning_rows, snap.get("kr_indexes"), {n: close_of(n) for n in SEMIS})
    return out


BIGCAP_MAX = 6


def bigcap_pool(snap: dict) -> dict:
    """12/21 regen [K5]: 🏢 대형주 흐름은 같은 글의 다른 섹션(🌅 아침 신호 대비의 반도체 대형주, 🧩 테마의 결말,
    10:00·12:30 발송 종목)에 이미 나온 종목을 빼고 고름 [실제: 12/21 마감 수정 후 삼성전자·SK하이닉스를 같은 숫자로 반복].
    candidates: 시가총액 상위 목록에서 뺄 종목을 제외한 순서 그대로."""
    exclude: list[str] = []
    for n in ((snap.get("morning_vs_close") or {}).get("semis") or {}):
        exclude.append(n)
    exclude += list((snap.get("theme_outcome") or {}).get("names") or [])
    sent = (snap.get("already_sent") or {}).get("stocks") or {}
    exclude += [n for n, v in sent.items() if (v or {}).get("kind") in ("early", "midday")]
    exclude = list(dict.fromkeys(x for x in exclude if x))
    cands, seen = [], set()
    for key, rows in (snap.get("rankings") or {}).items():
        if "시가총액" not in key:
            continue
        for r in rows or []:
            n = r.get("name")
            if n and n not in exclude and n not in seen and r.get("change_pct") is not None:
                seen.add(n)
                cands.append({"name": n, "change_pct": r["change_pct"], "market": key.split()[0]})
    return {"exclude": exclude, "candidates": cands[:BIGCAP_MAX]}


# ---- 12/21 [16]: 수급 블록 (시장별, 주체마다 한 줄, 연속 흐름은 그 줄 끝 괄호) ----
BLOCK_STREAK_MIN = 3          # 연속 흐름 괄호는 3거래일 이상일 때만 (전환은 TURN_MIN 그대로)


def _amounts_text(amounts) -> str:
    return " · ".join(f"{d[5:].replace('-', '/')} {fmt_eok(a)}" for d, a in reversed(amounts))


def flow_blocks(flows: dict, live: bool = False, streaks=(), other=None, turns=(), runs=()) -> dict:
    """{code: {"title": '💰 코스피 수급', "lines": ['• 기관 +1조 2,983억 (6일 연속 순매수 · 누적 +3조 4,923억)', ...],
    "daily": ['코스피 기관 일별: 12/14 +… · …']}}  (daily 는 관리자 검수 메시지에만, 채널 본문엔 안 씀)
    - 주체 순서: 순매수 금액이 큰 순(매수 → 매도)
    - 마감: 연속 기록(flow_streaks·other_streak)이 3거래일 이상이면 '(N일 연속 순매수 · 누적 …)',
      전환(flow_turns)이면 '(N일 연속 순매수 뒤 매도 전환)'
    - 장중(live): 제목 '(장중 잠정)', 연속 흐름(flow_runs)은 '(N일 연속 순매도 흐름)', 전환은 마감과 같은 형식"""
    out = {}
    for code, f in (flows or {}).items():
        name = INDEX_NAME.get(code, code)
        actors = [(a, a, f.get(k)) for a, k in FLOW_ACTORS if f.get(k) is not None]
        ov = _other(f)
        if ov is not None:
            est = _other_est(f) or bool(((other or {}).get(code) or {}).get("estimated"))
            actors.append(("기타법인", "기타법인" + ("(추정)" if est else ""), ov))
        if not actors:
            continue
        tail, daily = {}, []
        for t in turns or ():
            if t.get("code") == code:
                tail[t["actor"]] = f"({t['days']}일 연속 {t['prev_side']} 뒤 {t['side'][-2:]} 전환)"
        if live:
            for r in runs or ():
                if r.get("code") == code and r["days"] >= BLOCK_STREAK_MIN and r["actor"] not in tail:
                    tail[r["actor"]] = f"({r['days']}일 연속 {r['side']} 흐름)"
        else:
            recs = [s for s in streaks or () if s.get("code") == code]
            if (other or {}).get(code):
                recs.append({**other[code], "actor": "기타법인"})
            for s in recs:
                if s["days"] >= BLOCK_STREAK_MIN and s["actor"] not in tail:
                    tail[s["actor"]] = f"({s['days']}일 연속 {s['side']} · 누적 {fmt_eok(s['total'])})"
                    if s.get("amounts"):
                        daily.append(f"{name} {s['actor']} {s['days']}거래일 일별: {_amounts_text(s['amounts'])}")
        lines = []
        lines = [f"• {label} {fmt_eok(v)}" + (f" {tail[actor]}" if actor in tail else "")
                 for actor, label, v in sorted(actors, key=lambda a: -a[2])]
        out[code] = {"title": f"💰 {name} 수급" + (" (장중 잠정)" if live else ""), "lines": lines, "daily": daily}
    return out


def flow_block_text(blocks: dict) -> list[str]:
    """채널 본문 줄 (블록 사이 빈 줄)."""
    out = []
    for b in (blocks or {}).values():
        out += [b["title"]] + b["lines"] + [""]
    return out
