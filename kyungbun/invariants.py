"""발송 전 불변 조건 검사 (2026-12-24 안정화 3단계). 모든 초안(국내·미국)과 audit 이 같은 함수를 쓴다.

글을 저장된 값(값·기준값·기준 날짜·시세 시각)으로 다시 계산해 대조한다. 결과는 Finding(종류, 실패/경고, 사유, 붙여넣기 명령).
명령(= 바꿀 → 새, - 줄)은 맞는 값이 확실할 때만 만들고, quickedit.apply 로 실제 적용되는지 확인한 것만 내보낸다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import basis, numuse, phrases, quickedit, streaks
from .config import market_of
from .sources import yahoo

UNSURE = " (이 숫자가 당일 값인지 확실하지 않음 → 직접 확인)"
TOL = 0.05                    # %p
STALE_MIN = 30
FAIL, WARN = "fail", "warn"
PCT_AFTER = re.compile(r"^\s*(?:[🔺🔽➖]\s*)?([+-]?\d+\.\d+)%(?!p)")
DATED = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})\(([월화수목금토일])\)")
DN = re.compile(r"\(D-(\d+)\)")
HHMM = re.compile(r"^(?:\d{1,2}/\d{1,2}\([월화수목금토일]\)\s*)?(\d{1,2}):(\d{2})(?!\d)")
FLOW_LINE = re.compile(r"^[•·-]\s*(외국인|기관|개인|기타법인)(?:\(추정\))?\s+([+-][\d,조억 ]*억|0억|[+-]\d+조)")
RUN = re.compile(r"(\d+)(?:거래)?일\s?(?:째\s?)?연속\s?(순매수|순매도)(?!\s?뒤)(?:[^)\n]*?누적\s?([+-][\d,조억 ]*억|[+-]\d+조))?")
TURN = re.compile(r"(\d+)(?:거래)?일\s?연속\s?(순매수|순매도)\s?뒤")
SENT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Finding:
    cls: str
    level: str
    why: str
    command: str = ""
    proven: bool = False          # 저장된 값·달력으로 다시 계산해 틀렸다고 확인됨 (audit 의 오탐 의심에서 뺌)


def eok(s: str) -> int | None:
    """'+1조 2,983억' → 12983, '-4,240억' → -4240."""
    m = re.match(r"\s*([+-]?)\s*(?:(\d+)조)?\s*(?:([\d,]+)\s*억)?\s*$", s or "")
    if not m or not (m[2] or m[3]):
        return None
    v = int(m[2] or 0) * 10000 + int((m[3] or "0").replace(",", ""))
    return -v if m[1] == "-" else v


class Swap(str):
    """'= 옛 글 → 새 글' 명령 + 바꾸는 조각 (같은 줄을 두 번 고칠 때 합치려고)."""
    old = new = body = ""


def _swap(line: str, old: str, new: str) -> str:
    """그 줄만 가리키는 '= 옛 줄 → 새 줄' 명령 (화살표가 든 줄은 명령 형식과 부딪혀 바뀌는 조각만)."""
    body = line.strip().lstrip("•·- ")
    if re.search(r"→|->", body):
        i = body.find(old)
        a, b = body.rfind("→", 0, i) + 1, body.find("→", i)
        body = body[a: b if b > 0 else None].strip()
    cmd = Swap(f"= {body} → {body.replace(old, new, 1)}")
    cmd.old, cmd.new, cmd.body = old, new, body
    return cmd


def _sections(text: str):
    """(제목, 줄) 들. 제목 줄 자체도 (제목, 제목)."""
    head, first = "", True
    for ln in (text or "").splitlines():
        st = ln.strip()
        if not st:
            continue
        if st[0] not in "•·-":
            head = st
        yield head, st, first
        first = False


# ---------- A·B 기준일·등락률 ----------
def us_day(r: dict) -> date | None:
    """이 값이 어느 미국 거래일 것인가 (고정한 날짜, 없으면 시세 시각의 뉴욕 날짜)."""
    if r.get("pinned_to"):
        return date.fromisoformat(str(r["pinned_to"])[:10])
    return datetime.fromtimestamp(r["market_time"], basis.ET).date() if r.get("market_time") else None


def _expected_base(key: str, r: dict) -> date | None:
    """이 줄의 기준 날짜가 달력상 어느 날이어야 하나 (모르면 None)."""
    if key.startswith(("last_week", "us_week")):
        return None
    if r.get("basis") == "실시간" and r.get("symbol") in basis.LIVE_DAILY and r.get("market_time"):
        return basis.live_base_day(r["symbol"], r["market_time"])
    day = us_day(r) if r.get("basis") == "미국 종가" else None
    return basis.previous_us_trading_day(day) if day else None


UNDATED_FROM = "2026-12-24"            # 이날 전 스냅샷에는 기준 날짜를 저장하지 않았음 → 경고만
US_KEYS = ("global_markets", "us_indexes", "us_sectors", "us_watch", "us_movers", "us_macro", "us_futures", "us_stock_quotes")
OWN_BASE = {"BTC-USD", "KRW=X"}        # 24시간 전·서울 종가 대비 (자기 기준 문구가 줄에 있음)


def undated_findings(snap: dict, closes=None) -> list[Finding]:
    """미국 값인데 등락은 있고 무엇과 비교했는지(기준 날짜)가 없음 → 하루 밀린 등락률일 수 있음 (안정화 사례 1)."""
    old, out = str((snap or {}).get("as_of", ""))[:10] < UNDATED_FROM, []
    for key, r in basis.rows_of(snap or {}):
        if not (key in US_KEYS or key.startswith("us_last_session")) or not r.get("symbol") or r["symbol"] in OWN_BASE:
            continue
        if (r.get("change_pct") is None and r.get("change_bp") is None) or _right_base(key, r, r.get("quote") or basis.quote_of(r), closes)[1]:
            continue                                    # 날짜가 적혔거나, 따로 저장된 그날 종가로 등락률을 대조할 수 있음
        shown = f"{r['change_bp']:+.1f}bp" if r.get("change_bp") is not None else f"{r['change_pct']:+.2f}%"
        out.append(Finding("A", WARN if old else FAIL, f"기준 날짜 모름: {r.get('name') or r['symbol']} {shown} (무엇과 비교한 값인지 확인 못 함)"))
    return out


def _right_base(key: str, r: dict, q: dict, closes) -> tuple[float | None, str | None, date | None]:
    """(기준값, 기준 날짜, 맞는 기준 날짜). 기준 날짜가 안 적혔거나 틀린 줄은 따로 저장된 그날 종가로 (날짜가 맞는 줄은 분배금 반영값이라 그대로)."""
    want, base, src = _expected_base(key, r), q["base"], q["base_date"]
    if want and closes and src != want.isoformat() and r.get("symbol") not in basis.COMMODITY:      # 원자재는 스냅샷 값이 정산가가 아님
        known = closes(r.get("symbol"), want)
        if known:
            return known, want.isoformat(), want
    return base, src, want


def coverage_findings(snap: dict, text: str | None = None) -> list[Finding]:
    """있어야 할 섹션이 수집 실패나 작성 중에 조용히 빠졌는가 (안정화 L)."""
    from . import coverage
    fails, warns = coverage.problems(snap, text)
    return [Finding("L", FAIL, w) for w in fails] + [Finding("L", WARN, w) for w in warns]


def snapshot_findings(snap: dict, closes=None) -> list[Finding]:
    """글이 아니라 저장된 값 자체의 오류: 등락률 ≠ 값/기준값, 기준 날짜, 수급 합계, 오래된 시세, 발표 결과 경고."""
    out = []
    for key, r in basis.rows_of(snap or {}):
        q = r.get("quote") or basis.quote_of(r)
        base, src, want = _right_base(key, r, q, closes)
        if q["base_date"] and want and q["base_date"][:10] != want.isoformat():
            out.append(Finding("A", FAIL, f"기준 날짜가 직전 거래일이 아님: {r.get('name')} 기준 {q['base_date']} (맞는 날 {want.isoformat()})"))
        right = basis.pct(q["value"], base)
        if right is not None and r.get("change_pct") is not None and abs(right - r["change_pct"]) > TOL + 0.005:
            out.append(Finding("A", FAIL, f"저장된 등락률이 다시 계산한 값과 다름: {r.get('name')} {r['change_pct']:+.2f}% → {right:+.2f}%"
                                          + (f" (기준 {src})" if src else "")))
    out += undated_findings(snap or {}, closes) + flow_findings("", snap or {}) + stale_findings(snap or {}) + coverage_findings(snap or {})
    out += [Finding("D", WARN, w) for w in (snap or {}).get("release_warnings") or []]
    return out


def base_findings(text: str, snap: dict, closes=None, holidays=()) -> list[Finding]:
    """글의 '이름 가격 등락률'을 값·기준값으로 다시 계산 (0.05%p 넘으면 실패). 기준 날짜가 직전 거래일이 아니면 실패.
    closes(symbol, 날짜) → 따로 저장된 그날 종가 (있으면 줄의 기준값보다 이것을 믿음)."""
    from .writer import _fmt_num
    out, by, now = [], {}, basis.as_of_dt(snap)
    for key, r in basis.rows_of(snap):
        q = r.get("quote") or basis.quote_of(r)
        if q["value"] is None or yahoo.is_rate(r):
            continue
        base, src, want = _right_base(key, r, q, closes)
        if want and q["base_date"] and q["base_date"][:10] != want.isoformat():
            out.append(Finding("A", FAIL, f"기준 날짜가 직전 거래일이 아님: {r['name']} 기준 {q['base_date']} (맞는 날 {want.isoformat()})"))
        right = basis.pct(q["value"], base)
        stored = r.get("change_pct")
        if right is None and stored is None:
            continue
        by.setdefault((_short(r["name"]), _fmt_num(q["value"])), []).append((right if right is not None else stored, r, src, right is not None, key))
    for head, ln, _ in _sections(text):
        for (name, price), all_cands in by.items():
            for m in re.finditer(re.escape(name) + r"(?:\([^)]*\))?\s+" + re.escape(price) + r"(?:원|달러)?", ln):
                p, cands = PCT_AFTER.match(ln[m.end():]), all_cands
                if not p:
                    continue
                shown, i = float(p.group(1)), m.end()
                days, bases = zip(*(_own_days(c[4], c[1], c[2], now) for c in cands)) if now else ((), ())
                use, span = numuse.percent(ln, (m.start(), m.start() + len(name)), (i + p.start(1), i + p.end()), "" if head == ln else head,
                                           sum(days, []), sum(bases, []), _names())
                if use == numuse.PERIOD:                         # 기간·프리마켓 등락률은 같은 기간의 저장값하고만 대조
                    cands = [c for c in all_cands if _span_of(c[4]) == span]
                    if not cands:
                        continue
                if any(abs(shown - c[0]) <= TOL + 0.005 for c in cands):
                    continue
                sure = {round(c[0], 2) for c in cands if c[3]}
                right, _, src, *_ = cands[0]
                why = f"등락률이 다시 계산한 값과 다름: {name} {price} {shown:+.2f}% → {right:+.2f}%" + (f" (기준 {src})" if src else "")
                cmd = ""
                if len(sure) == 1 and use != numuse.UNKNOWN:
                    mark = lambda v: ("🔺" if v > 0 else "🔽" if v < 0 else "") + f"{v:+.2f}%"            # noqa: E731
                    old = ln[m.start(): m.end() + p.end()]
                    cmd = f"= {old} → {ln[m.start(): m.end()]} {mark(right)}"
                out.append(Finding("A", FAIL if use != numuse.UNKNOWN else WARN, why + ("" if use != numuse.UNKNOWN else UNSURE), cmd))
    return out


def _short(n: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", n or "").replace(" 환율", "").strip()


def label_findings(text: str, snap: dict) -> list[Finding]:
    """'(12/23(수) 서울 종가 대비)' 표기 날짜가 그 줄의 실제 기준 날짜와 다르면 실패."""
    out, now = [], basis.as_of_dt(snap)
    if not now:
        return out
    rows = [(r, r.get("quote") or basis.quote_of(r)) for k, r in basis.rows_of(snap) if not k.startswith(("last_week", "us_week"))]
    for head, ln, _ in _sections(text):
        m = re.search(r"\(([^()]*(?:\([^()]*\)[^()]*)*(?:종가|정규장 마감) 대비)\)", ln)
        shown = basis.label_date(m.group(1), now.date()) if m else None
        if not shown:
            continue
        for r, q in rows:
            if q["base_date"] and re.search(rf"(?<![가-힣A-Za-z]){re.escape(_short(r['name']))}\s+[\d,]+\.\d", ln):
                real = date.fromisoformat(q["base_date"][:10])
                if real != shown:
                    old = basis.VS_DATE.search(m.group(1)).group(0)
                    out.append(Finding("A", FAIL, f"기준 표기와 실제 기준이 다름: {_short(r['name'])} '{m.group(1)}' ↔ 실제 {basis.day_label(real)}",
                                       _swap(ln, old, basis.day_label(real))))
                break
    return out


MORNING_NAMES = (("EWY", "EWY", r"EWY"), ("^SOX", "필라델피아 반도체", rf"필라델피아\s?반도체|필반|(?:아침|{basis.OVERNIGHT})\s?반도체"))
MORNING_GAP = r"(?P<gap>[^\n%→;]{0,40}?)"            # 쉼표 든 가격·괄호를 건너뜀. 쓰임은 numuse.percent 가 정함
SIGNED = r"(?P<mark>[🔺🔽]?)\s?(?P<pct>[+-]\d+\.\d+)%(?!p)"
OTHER_NAME = re.compile(r"코스피|코스닥|나스닥|S&P|다우|러셀|원/달러|환율|선물|VIX|유가|(?<![가-힣])금(?![가-힣])|EWY|필라델피아")


def _names() -> list[str]:
    from . import usnews
    from .collect import KR_STOCK_CODES
    return [*KR_STOCK_CODES, *usnews.us_names(), "S&P500", "나스닥100", "나스닥", "코스피", "코스닥", "다우", "필라델피아 반도체", "EWY"]


def _other_name(gap: str) -> bool:
    """이름과 등락률 사이에 다른 이름이 있거나, 쉼표 뒤에 (숫자·기준 문구가 아닌) 다른 이야기가 시작됨."""
    return (bool(OTHER_NAME.search(gap)) or any(n in gap for n in _names())
            or bool(re.search(r"(?:,(?!\d{3})|·)\s?(?!(?:전일|전날|직전|종가|전\s?거래일)|[\d🔺🔽+\-]|$)\S", gap)))


def _own_days(key: str, r: dict, base: str | None, now: datetime) -> tuple[list[date], list[date]]:
    """(이 값의 거래일로 불러도 되는 날짜, 맞는 비교 기준 날짜). 미국 거래일 12/23 은 한국 12/24 새벽에 끝남."""
    day = us_day(r) if key.startswith("us") or r.get("basis") == "미국 종가" else None
    return [d for d in (day, now.date()) if d], [date.fromisoformat(base[:10])] if base else []


def _span_of(key: str) -> str:
    return "week" if key.startswith(("last_week", "us_week")) else "pre" if key == "us_premarket" else "day"


def _morning_right(sym: str, morning: dict | None, closes, now: datetime) -> tuple[float | None, str]:
    """(맞는 아침 등락률, 근거): 기준 날짜가 맞는 아침 줄(분배금 반영) → 없으면 저장된 종가끼리 → 없으면 None."""
    for r in (morning or {}).get("global_markets") or []:
        if r.get("symbol") == sym and r.get("change_pct") is not None:
            want, have = _expected_base("global_markets", r), (r.get("quote") or basis.quote_of(r))["base_date"]
            if want and str(have or "")[:10] == want.isoformat():
                return r["change_pct"], f"{want:%m/%d} 종가 대비"
    day = basis.previous_us_trading_day(now.date())
    prev = basis.previous_us_trading_day(day)
    a, b = (closes(sym, day), closes(sym, prev)) if closes else (None, None)
    return (basis.pct(a, b), f"{day:%m/%d} ÷ {prev:%m/%d} 종가") if a and b else (None, "")


def morning_findings(text: str, snap: dict, closes=None, morning: dict | None = None) -> list[Finding]:
    """장중·마감 글이 옮긴 아침 값(EWY·필라델피아 반도체): 이름 뒤 첫 등락률이 당일 값으로 쓰였으면(numuse.percent) 맞는 값과 대조.
    기간·프리마켓 등락률은 보지 않고, 쓰임을 모르면 경고만(명령 없음).
    맞는 값을 확인할 수 없는데 숫자가 있으면 실패 (앞선 초안의 틀린 값 재사용 막기)."""
    now, out = basis.as_of_dt(snap), []
    if not (closes or morning) or not now or snap.get("kind") not in ("early", "midday", "closing"):
        return out
    old_data = str(snap.get("as_of", ""))[:10] < UNDATED_FROM
    for sym, name, alias in MORNING_NAMES:
        rx, known = re.compile(rf"(?:{alias})" + MORNING_GAP + SIGNED), None
        for head, ln, _ in _sections(text):
            for m in rx.finditer(ln):
                if _other_name(m["gap"]):
                    continue
                known = known or _morning_right(sym, morning, closes, now)
                right, src = known
                session = basis.previous_us_trading_day(now.date())
                stale = any(r.get("symbol") == sym and v is not None and abs(float(m["pct"]) - v) < 0.005
                            for r in (morning or {}).get("global_markets") or [] for v in (r.get("change_pct"), r.get("rechecked_from")))
                use, _ = numuse.percent(ln, (m.start(), m.start("gap")), (m.start("pct"), m.end()), "" if head == ln else head,
                                        (session, now.date()), (basis.previous_us_trading_day(session),), _names(), reused=stale)
                if use == numuse.PERIOD or (right is not None and abs(float(m["pct"]) - right) <= TOL + 0.005):
                    continue
                if use == numuse.UNKNOWN:
                    out.append(Finding("B", WARN, f"아침 값과 다름: {name} {m['pct']}%" + (f" (아침 값 {right:+.2f}%, {src})" if right is not None else "") + UNSURE))
                elif right is None:
                    out.append(Finding("B", WARN if old_data else FAIL, f"아침 값 기준 확인 못 함: {name} {m['pct']}% (기준 날짜·종가 기록 없음) → 직접 확인하거나 빼기"))
                else:
                    old = m["mark"] + m["pct"] + "%" if m["mark"] + m["pct"] in ln else m["pct"] + "%"
                    new = (("🔺" if right > 0 else "🔽") if old[0] in "🔺🔽" else "") + f"{right:+.2f}%"
                    out.append(Finding("B", FAIL, f"아침 값이 틀림(앞선 값 재사용): {name} {m['pct']}% → {right:+.2f}% ({src})",
                                       _swap(ln, old, new)))
    return out


# ---------- C 수급 ----------
def flow_findings(text: str, snap: dict, prev_records: dict | None = None) -> list[Finding]:
    """시장별 합계 0, 본문 금액 = 데이터, 연속 일수·누적 = 전날 마감 기록 + 오늘."""
    from .closingctx import INDEX_NAME, fmt_eok
    out, closing = [], bool(snap.get("investor_flows"))
    flows = snap.get("investor_flows") or snap.get("investor_flows_intraday") or {}
    prev_records = prev_records if prev_records is not None else snap.get("flow_records_prev") or {}
    for code, f in flows.items():
        vals = [streaks.value(f, k) for _, k in streaks.ACTORS]
        if all(v is not None for v in vals) and abs(sum(vals)) > 5:
            out.append(Finding("C", FAIL, f"{INDEX_NAME.get(code, code)} 수급 합계가 0이 아님: {sum(vals):+,.0f}억"))
    code = None
    for head, ln, _ in _sections(text):
        code = next((c for c, n in INDEX_NAME.items() if head.startswith("💰") and n in head), None)
        m = FLOW_LINE.match(ln)
        if not code or not m or code not in flows:
            continue
        actor, shown = m.group(1), eok(m.group(2))
        real = streaks.value(flows[code], dict(streaks.ACTORS)[actor])
        name = f"{INDEX_NAME[code]} {actor}"
        if not numuse.amount_is_daily(head, ln[m.end():]):            # '이번 주 합계' 같은 기간 금액
            continue
        if real is not None and shown is not None and abs(shown - real) >= 1:
            out.append(Finding("C", FAIL, f"수급 금액이 데이터와 다름: {name} {m.group(2).strip()} → {fmt_eok(real)}",
                               _swap(ln, m.group(2).strip(), fmt_eok(real))))
        rec = (prev_records.get(code) or {}).get(actor)
        if not rec or real is None:
            continue
        sure = rec.get("ended") in ("flip", "start")
        run, turn = RUN.search(ln), TURN.search(ln)
        if rec.get("ended") == "missing" and rec.get("gap") and (turn or (run and rec["side"] == streaks.side_of(real))):
            out.append(Finding("C", FAIL, f"연속 일수 확인 못 함: {name} '{(turn or run).group(0)}' - {rec['gap'][5:].replace('-', '/')} 마감 수급 기록 없음 → 일수 빼기"))
            continue
        days, total = streaks.expected(rec, real)
        if turn and (int(turn.group(1)) != rec["days"] or turn.group(2) != rec["side"]):
            out.append(Finding("C", FAIL if sure else WARN, f"전환 전 연속 일수가 전날 마감 기록과 다름: {name} {turn.group(1)}일 → {rec['days']}일",
                               _swap(ln, f"{turn.group(1)}일", f"{rec['days']}일") if sure and turn.group(2) == rec["side"] else ""))
        if run and int(run.group(1)) != days:
            out.append(Finding("C", FAIL if sure else WARN, f"연속 일수가 전날 마감 기록과 이어지지 않음: {name} {run.group(1)}일 → {days}일 "
                                                            f"(전날 {rec['days']}일 {rec['side']})",
                               _swap(ln, run.group(0).split("연속")[0], run.group(0).split("연속")[0].replace(run.group(1), str(days), 1))
                               if sure and run.group(2) == streaks.side_of(real) else ""))
        elif run and run.group(3) and closing and abs(eok(run.group(3)) - total) > 5:
            out.append(Finding("C", FAIL if sure else WARN, f"누적이 전날 누적 + 오늘과 다름: {name} {run.group(3).strip()} → {fmt_eok(total)}",
                               _swap(ln, run.group(3).strip(), fmt_eok(total)) if sure else ""))
    return out


# ---------- D 발표 결과 ----------
RESULT_VAL = re.compile(r"(?:^|[\s(·])(예상|이전)\s?([+-]?\$?[\d,]+(?:\.\d+)?\s?[KMB%]?)")


# 지표 이름(한글) 바로 뒤의 값 = 또 다른 지표의 실제치 ('계속 1,671K'). 예상·이전·수정치는 아님
ACTUAL_VAL = re.compile(r"[가-힣)](?<!예상)(?<!이전)(?<!수정)(?<!수정치)(?<!이전치)(?<!예상치)\s([\d,]+(?:\.\d+)?\s?[KM])(?![A-Za-z])")


def release_findings(text: str, snap: dict, scheduled: list[tuple[datetime, str]] | None = None) -> list[Finding]:
    """'📢 발표 결과' 줄의 실제·예상·이전 크기가 3배 넘게 차이, 값과 구조화 결과가 다름, 일정에 있던 핵심 지표 결과 없음(scheduled)."""
    from . import releases
    out, body = [], []
    acts = {x["indicator"]: [y for y in r.get("results") or []] for r in snap.get("releases") or [] for x in (r.get("results") or [])[:1]}
    for head, ln, _ in _sections(text):
        if not re.search(r"발표 결과|오늘 발표", head) or ln == head:
            continue
        body.append(ln)
        m = re.match(r"^[•·-]\s*(.+?)[:\s]\s*([+-]?[\d,]+(?:\.\d+)?\s?[KMB%])(?=\s|\(|$)", ln)
        for r in RESULT_VAL.finditer(ln) if m else ():
            # 한 줄에 지표가 둘이면(신규·계속 청구) 바로 앞에 나온 실제치와 비교
            k, near = r[1], [x[1] for x in ACTUAL_VAL.finditer(ln, m.end(2), r.start())]
            if "FOMC" not in ln and releases.far_apart(releases._mag(near[-1] if near else m.group(2)), releases._mag(r[2])):
                # 수준 지표(실업수당 건수 등)는 값이 뒤섞인 것 → 실패. %·증감 지표는 0.1% 대 0.4% 처럼 정상일 수 있어 경고
                out.append(Finding("D", FAIL if releases.is_level(ln, m.group(2)) else WARN, f"발표 결과 값 크기가 3배 넘게 차이: '{ln[:60]}' ({k}) → 직접 확인"))
                break
    joined = "\n".join(body)
    for rs in acts.values():
        for x in rs:
            if x["actual"] and x["actual"] not in joined and "FOMC" not in x["indicator"]:
                out.append(Finding("D", FAIL, f"발표 결과 줄에 실제치 {x['actual']} 가 없음: {x['indicator']} {x['label']}"))
    have = set().union(*(releases.indicators_in(ln) for ln in body)) if body else set()
    for at, name in scheduled or []:
        if any(releases.KEY_RESULTS.search(k) and k not in have for k in releases.indicators_in(name)):
            out.append(Finding("D", FAIL, f"핵심 지표 결과 없음: {at:%m/%d %H:%M} '{name[:40]}' 이 일정에 있었는데 발표 결과에 없음"))
    return out


# ---------- E 날짜·일정 ----------
def _date_known(ln: str, m: re.Match, d: date, text: str, snap: dict, now: datetime) -> bool:
    """날짜와 요일이 어긋날 때 날짜 쪽이 맞다고 확실한가: 요일이 이미 맞음 / 그날이 실제 휴장일인 휴장 줄 / 남은 날(D-N)이 날짜와 맞음 /
    같은 날짜가 맞는 요일로 글이나 데이터에 또 있음. 아니면 어느 쪽이 틀렸는지 몰라 명령을 만들지 않음."""
    if basis.WEEKDAYS[d.weekday()] == m.group(3):
        return True
    if "휴장" in ln and d.weekday() < 5 and not (basis.is_trading_day(d) and basis.is_us_trading_day(d)):
        return True
    dn = DN.search(ln)
    return bool(dn and (d - now.date()).days == int(dn[1])) or basis.day_label(d) in text or basis.day_label(d) in str(snap)


def date_findings(text: str, snap: dict) -> list[Finding]:
    now, out = basis.as_of_dt(snap), []
    if not now:
        return out
    for head, ln, first in _sections(text):
        for m in DATED.finditer(ln):
            d = basis.label_date(m.group(0), now.date())
            if re.search(r"작년|지난해|재작년|20\d\d년", ln[: m.start()]):      # 다른 해의 날짜: 요일을 올해 달력으로 볼 수 없음
                continue
            if d and basis.WEEKDAYS[d.weekday()] != m.group(3):
                out.append(Finding("E", FAIL, f"요일이 틀림: '{m.group(0)}' → {basis.day_label(d)}", _swap(ln, m.group(0), basis.day_label(d)) if _date_known(ln, m, d, text, snap, now) else ""))
        m = DN.search(ln)
        d = basis.label_date(ln[: m.start()], now.date()) if m else None
        if d and (d - now.date()).days != int(m.group(1)):
            right = (d - now.date()).days
            out.append(Finding("E", FAIL, f"남은 날짜가 틀림: '{ln[:40]}' {m.group(0)} → (D-{right})",
                               _swap(ln, m.group(0), f"(D-{right})") if (dm := DATED.search(ln[: m.start()])) and _date_known(ln, dm, d, text, snap, now) else ""))
        # 앞으로 일정인데 이미 지난 시각
        if "일정" not in head or ln == head or re.search(r"돌아보기|발표 결과", head):
            continue
        body = ln.lstrip("•·- ")
        t = HHMM.match(body)
        if not t or int(t.group(1)) > 23:
            continue
        day = basis.label_date(body, now.date()) if DATED.match(body) else None
        if not day:
            day = basis.label_date(head, now.date()) if DATED.search(head) else now.date()
            if re.search(r"내일|다음 거래일", head) and not DATED.search(head):
                continue
            if "밤" in head and int(t.group(1)) < 12:                 # '오늘 밤 일정'의 새벽 시각은 다음 날
                day += timedelta(days=1)
        at = datetime.combine(day, datetime.min.time(), basis.KST) + timedelta(hours=int(t.group(1)), minutes=int(t.group(2)))
        if at <= now:
            out.append(Finding("E", FAIL, f"이미 지난 일정이 '{head[:14]}'에 있음: '{body[:45]}' (작성 {now:%m/%d %H:%M})", f"- {body}"))
    return out


# ---------- K 시세 시각 ----------
def _us_break(now: datetime, mins: float) -> bool:
    """미국 선물·환율이 쉬는 시간: 뉴욕 17~18시 휴식(2시간까지), 금 17시~일 19시, 미국 휴장일, 조기 폐장일 13시 이후."""
    from .us_calendar import is_early_close
    et = now.astimezone(basis.ET)
    if et.hour in (17, 18) and mins <= 120:
        return True
    if et.weekday() == 5 or (et.weekday() == 4 and et.hour >= 17) or (et.weekday() == 6 and et.hour < 19):
        return True
    return et.weekday() < 5 and (not basis.is_us_trading_day(et.date()) or (is_early_close(et.date()) and et.hour >= 13))


SLOW_QUOTE = ("^TNX", "^TYX", "^VIX", "DX-Y.NYB")            # 정규장이 끝나면 멈추는 값
NO_BREAK = ("BTC-USD",)


def stale_findings(snap: dict) -> list[Finding]:
    """본문에 실리는 실시간 시세가 작성 시각보다 30분 넘게 오래됨 → 실패. 그 시장이 쉬는 시간의 마지막 값과 '휴장 전' 표기는 제외.
    시세 시각이 없으면 경고."""
    now, out = basis.as_of_dt(snap), []
    if not now or snap.get("kind") in ("weekly", "us_weekly"):
        return out
    shown = set(snap.get("us_premarket_top") or []) | {m.get("name") for m in snap.get("us_premarket_movers") or []}
    for key, r in basis.rows_of(snap):
        q, sym = r.get("quote") or basis.quote_of(r), r.get("symbol")
        live = key in ("us_futures", "fx", "kr_indexes", "us_macro") or r.get("basis") == "실시간" or (key == "us_premarket" and r.get("name") in shown)
        if not live or sym in SLOW_QUOTE or (key == "kr_indexes" and snap.get("kind") == "closing"):
            continue
        if "휴장 전" in str(r.get("vs") or "") + str(r.get("quote_note") or ""):
            continue
        if not q["ts"]:
            if q["value"] is not None:
                out.append(Finding("K", WARN, f"시세 시각 모름: {r.get('name')} (언제 값인지 확인 못 함)"))
            continue
        mins = (now.timestamp() - q["ts"]) / 60
        if mins <= STALE_MIN or (key != "kr_indexes" and sym not in NO_BREAK and _us_break(now, mins)):
            continue
        out.append(Finding("K", FAIL, f"오래된 시세: {r.get('name')} {datetime.fromtimestamp(q['ts'], basis.KST):%m/%d %H:%M} 값 ({mins:.0f}분 전)", proven=True))
    return out


# ---------- J 내용 (자동으로 볼 수 있는 것만) ----------
def quality_findings(text: str, snap: dict) -> list[Finding]:
    """비정상 밸류에이션 숫자(지수는 실패, 개별 종목은 3~4배도 있을 수 있어 경고), 지금 코스피와 반대 방향으로 말하는 전문가 줄(장중)."""
    from . import freshness
    from .sources import experts
    out = []
    kospi = next((r.get("change_pct") for r in snap.get("kr_indexes") or [] if r.get("code") == "KOSPI"), None)
    for head, ln, _ in _sections(text):
        for scope, why in experts.valuation_checks(ln):
            out.append(Finding("J", FAIL if scope == "지수" else WARN, f"밸류에이션 숫자가 보통 범위 밖: {scope} {why} ← '{ln[:40]}' → 빼거나 원문 확인"))
        if head.startswith("🎙") and ln != head and snap.get("kind") in ("early", "midday") and kospi is not None and abs(kospi) >= 0.5:
            said = freshness.direction(ln)
            if said and said * kospi < 0:
                out.append(Finding("J", WARN, f"전문가 줄 방향이 지금 코스피({kospi:+.2f}%)와 반대: '{ln[:50]}'"))
    return out


# ---------- I·G·H 형식·문구 ----------
def _fix_format(h: phrases.Hit) -> str:
    """단위·1조 형식처럼 맞는 글이 하나로 정해지는 것만 명령으로."""
    if h.rule == "jo" and (v := eok(h.word if h.word[0] in "+-" else "+" + h.word)) is not None:
        new = (h.word[0] if h.word[0] in "+-" else "") + f"{abs(v) // 10000}조" + (f" {abs(v) % 10000:,}억" if abs(v) % 10000 else "")
        return _swap(h.line, h.word, new)
    if h.rule in ("fx_unit", "usd_unit", "usd_unit_round"):
        return _swap(h.line, h.word, h.word + ("원" if h.rule == "fx_unit" else "달러"))
    return ""


def phrase_findings(text: str) -> list[Finding]:
    return [Finding(h.cls, FAIL, h.text, _fix_format(h)) for h in phrases.check(text)]


def headline_findings(text: str) -> list[Finding]:
    from . import repeat
    n = len([s for s in SENT.split(repeat.opening(text)) if s.strip()])
    return [Finding("I", FAIL, f"헤드라인이 {n}문장 → 두 문장 이내")] if n > 2 else []


def check(text: str, snap: dict | None, closes=None, prev_records: dict | None = None, scheduled=None, ledger_before=None,
          holidays=(), morning: dict | None = None) -> list[Finding]:
    """모든 불변 조건. 명령은 이 글에 실제로 적용되는 것만 남긴다."""
    snap = snap or {}
    out = base_findings(text, snap, closes, holidays) + undated_findings(snap, closes) + label_findings(text, snap) + morning_findings(text, snap, closes, morning)
    if market_of(snap.get("kind", "")) == "kr":
        out += flow_findings(text, snap, prev_records)
    out += release_findings(text, snap, scheduled) + date_findings(text, snap) + stale_findings(snap)
    out += quality_findings(text, snap) + phrase_findings(text) + headline_findings(text) + coverage_findings(snap, text)
    if ledger_before is not None:
        from . import ledger
        out += [Finding("F", WARN, w) for w in ledger.check(text, ledger_before)]
    seen, uniq = set(), []
    for f in out:
        if (f.cls, f.why) in seen:
            continue
        seen.add((f.cls, f.why))
        f.proven = f.proven or (bool(f.command) and f.cls in ("A", "B", "C", "E"))      # 명령은 다시 계산한 값이 확실할 때만 만들어짐
        if f.command and not usable(text, f.command):
            f.command = ""
        uniq.append(f)
    return sorted(uniq, key=lambda f: f.level != FAIL)


def usable(text: str, command: str) -> bool:
    """명령이 이 글에 그대로 적용되고, 한 곳만 바꾸는가."""
    if "\n" in command or not quickedit.is_command(command):
        return False
    new, done, _ = quickedit.apply(text, command)
    return new is not None and new != text and not any(re.match(r"바꿈 (?!1곳)", d) for d in done)


def commands(text: str, found: list[Finding]) -> str:
    """한 번에 붙여넣을 수 있는 명령 묶음. 같은 줄의 두 군데를 고치면 명령 하나로 합치고, 차례로 적용해 보고 되는 것만."""
    merged: dict[str, str] = {}                       # 옛 글 → 새 글
    keep: list[str] = []
    for f in found:
        c = f.command
        if isinstance(c, Swap):
            merged[c.body] = merged.get(c.body, c.body).replace(c.old, c.new, 1)
        elif c and c not in keep:
            keep.append(c)
    out, cur = [], text
    for c in [f"= {a} → {b}" for a, b in merged.items()] + keep:
        if usable(cur, c):
            cur = quickedit.apply(cur, c)[0]
            out.append(c)
    return "\n".join(out)
