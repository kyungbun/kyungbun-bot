"""한마디의 '사실 후보' (2027-01-01 정비 [B]).

숫자를 고르고 비교하는 일은 코드가, 문장으로 옮기는 일만 AI 가 한다.
1) candidates(snap): 스냅샷에서 후보를 계산. 만들 때 이미 검증한다 - 비교하는 값은 기준 시점(at)·기간(span)이 같아야 하고(_same),
   같다/반대는 부호로 계산하고(relation), 지수 성격(대형주·중소형주·업종)은 CHARACTER 표로만 붙이고, 기타법인은 항상 '(추정)'.
2) select(): 본문에 이미 있는 사실, 최근 5개 한마디와 같은 틀+같은 주체, 전날 같은 시간대와 같은 틀을 뺀다.
3) problems(): AI 가 옮긴 문장을 고른 후보와 대조. 두 번 어긋나면 후보의 text(코드가 만든 문장)를 그대로 쓴다.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from . import basis, remarks, tidy

# 지수 성격 (요청 [B]1): 같은 성격끼리, 또는 성격을 정확히 붙여서만 비교
CHARACTER = {"^GSPC": "대형주", "^DJI": "대형주", "^RUT": "중소형주", "KOSDAQ": "중소형주", "^KQ11": "중소형주", "^SOX": "업종"}
SHORT = {"^RUT": "러셀2000", "^SOX": "필라델피아 반도체", "^KS11": "코스피", "^KQ11": "코스닥", "KOSPI": "코스피", "KOSDAQ": "코스닥",
         "^GSPC": "S&P500", "^DJI": "다우", "^IXIC": "나스닥", "NQ=F": "나스닥100 선물", "ES=F": "S&P500 선물", "YM=F": "다우 선물"}
OTHER = "기타법인(추정)"
FLAT = 0.05               # 이보다 작게 움직인 값은 방향·배수 비교에 쓰지 않음 (%p)
RATIO_MIN, RATIO_BASE = 1.5, 0.1
RECENT = 5


@dataclass(frozen=True)
class Part:
    """비교에 쓰는 값 하나. at·span 이 같은 것끼리만 한 후보에 들어간다."""
    who: str
    value: float
    shown: str
    at: str               # 기준 시점 (어느 종가·시각의 값을 무엇과 비교했나)
    span: str             # 기간 ('하루', '이번 주', '지난주', 'N거래일')
    field: str            # 원천 필드


@dataclass(frozen=True)
class Fact:
    type: str
    who: tuple            # 문장에 꼭 나와야 하는 주체
    nums: tuple           # 문장에 쓸 수 있는 숫자 (이 밖의 숫자는 실패)
    at: str
    span: str
    fields: tuple
    text: str             # 코드가 만든 문장 (AI 가 두 번 어긋나면 이것을 씀)
    relation: str = ""    # 'same' / 'opposite' / ''
    sign: int = 0         # 모든 값이 오름(+1)·내림(-1), 섞이거나 방향이 아니면 0
    label: str = ""       # 문장에 꼭 있어야 하는 기간 말 ('이번 주')
    id: str = ""

    def dump(self) -> dict:
        return asdict(self)


# ---------- 계산 도구 ----------
def _same(*parts: Part) -> bool:
    """기준 시점과 기간이 모두 같을 때만 한 문장에서 비교할 수 있다."""
    return len({(p.at, p.span) for p in parts}) == 1


def relation(*parts: Part) -> str:
    signs = {(p.value > 0) - (p.value < 0) for p in parts}
    return "opposite" if signs == {1, -1} else "same" if signs in ({1}, {-1}) else ""


def _sign(*parts: Part) -> int:
    return (1 if parts[0].value > 0 else -1) if relation(*parts) == "same" else 0


def _fact(type_: str, parts: list[Part], text: str, who=None, nums=None, label: str = "", rel: str | None = None) -> Fact | None:
    if not parts or not _same(*parts):
        return None
    return Fact(type_, tuple(who if who is not None else dict.fromkeys(p.who for p in parts)),
                tuple(nums if nums is not None else [p.shown for p in parts]), parts[0].at, parts[0].span,
                tuple(dict.fromkeys(p.field for p in parts)), text, relation(*parts) if rel is None else rel, _sign(*parts), label)


def topic(name: str) -> str:
    """'외국인' → '외국인은', 'S&P500' → 'S&P500은'."""
    from . import josa
    bare = re.sub(r"\([^)]*\)$", "", name)
    ch, num = bare[-1:], re.search(r"\d+$", bare)
    if num:
        return name + ("는" if josa.final(num.group(0)) == josa.NONE else "은")
    return name + ("은" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "는")


def _pct(v: float) -> str:
    return f"{v:+.2f}%"


def _rows(rows, field: str, span: str, only=None) -> dict[str, Part]:
    """시세 줄 → {기호: Part}. 기준 시점 = 값의 종류(미국 종가·실시간) + 비교한 종가 날짜."""
    out = {}
    for r in rows or []:
        sym = r.get("symbol") or r.get("code")
        if sym not in SHORT or r.get("change_pct") is None or (only and sym not in only):
            continue
        at = "|".join(str(r.get(k) or "") for k in ("basis", "base_date", "prev_close_date", "pinned_to", "week_ago_date"))
        out[sym] = Part(SHORT[sym], r["change_pct"], _pct(r["change_pct"]), at, span, field)
    return out


def _named(sym: str, part: Part) -> str:
    c = CHARACTER.get(sym)
    if c == "업종":
        return f"업종 지수인 {part.who}"
    return f"{c} 지수인 {part.who}" if c and sym.startswith("^") and sym not in ("^KQ11",) else part.who


def _pair(rows: dict[str, Part], a: str, b: str, when: str, label: str = "", character: bool = False) -> list[Fact]:
    """두 지수의 반대 방향, 또는 같은 방향일 때 등락률 배수."""
    if a not in rows or b not in rows:
        return []
    x, y = rows[a], rows[b]
    if not _same(x, y) or min(abs(x.value), abs(y.value)) < FLAT:
        return []
    nx, ny = (_named(a, x), _named(b, y)) if character else (x.who, y.who)
    lead = f"{when} " if when else ""
    if relation(x, y) == "opposite":
        return [_fact("split", [x, y], f"{lead}{topic(nx)} {x.shown}, {topic(ny)} {y.shown}로 방향이 반대입니다.", label=label)]
    big, small, nb, ns = (x, y, nx, ny) if abs(x.value) >= abs(y.value) else (y, x, ny, nx)
    times = round(abs(big.value) / abs(small.value), 1)
    if abs(small.value) < RATIO_BASE or times < RATIO_MIN:
        return []
    word = "상승률" if x.value > 0 else "하락률"
    return [_fact("ratio", [big, small], f"{lead}{nb} {word}({big.shown})은 {ns}({small.shown})의 {times:.1f}배입니다.",
                  nums=[big.shown, small.shown, f"{times:.1f}배"], label=label)]


def _count(rows, field: str, what: str, unit: str, at: str, least: int, when: str = "", label: str = "", noun: str = "종목") -> list[Fact]:
    vals = [r["change_pct"] for r in rows or [] if isinstance(r, dict) and r.get("change_pct") is not None]
    if len(vals) < least:
        return []
    up, total = sum(v > 0 for v in vals), f"{len(vals)}{unit}"
    lead = f"{when} " if when else ""
    if up == len(vals):
        text, nums = f"{lead}{what} {total} 모두 올랐습니다.", [total]
    elif not up:
        text, nums = f"{lead}{what} {total} 가운데 오른 {topic(noun)} 없습니다.", [total]
    else:
        text, nums = f"{lead}{what} {total} 가운데 오른 {topic(noun)} {up}개입니다.", [total, f"{up}개"]
    return [_fact("count", [Part(what, up, total, at, label or "하루", field)], text, nums=nums, label=label, rel="")]


# ---------- 후보 ----------
def _korea_flows(snap: dict) -> list[Fact]:
    from .closingctx import INDEX_NAME, _other, fmt_eok
    live = not snap.get("investor_flows")
    src = "investor_flows_intraday" if live else "investor_flows"
    flows, at = snap.get(src) or {}, str(snap.get("as_of"))
    when, out = ("장중 " if live else ""), []
    if {"KOSPI", "KOSDAQ"} <= set(flows):
        for a in ("외국인", "기관", "개인", OTHER):
            v = {c: (_other(flows[c]) if a == OTHER else (flows[c] or {}).get(f"{a}(억원)")) for c in ("KOSPI", "KOSDAQ")}
            if any(not x for x in v.values()):
                continue
            p, q = (Part(INDEX_NAME[c], v[c], fmt_eok(v[c]), at, "하루", src) for c in ("KOSPI", "KOSDAQ"))
            if relation(p, q) == "opposite":
                side = lambda x: "순매수" if x.value > 0 else "순매도"                            # noqa: E731
                out.append(_fact("two_markets", [p, q], f"{when}{topic(a)} 코스피에서 {p.shown} {side(p)}, 코스닥에서 {q.shown} {side(q)}입니다.",
                                 who=[a, "코스피", "코스닥"]))
    runs: dict[tuple, list] = {}
    field = "flow_streaks" if snap.get("flow_streaks") else "flow_runs"
    recs = list(snap.get("flow_streaks") or snap.get("flow_runs") or [])
    recs += [{**r, "code": c, "actor": OTHER} for c, r in (snap.get("other_streak") or {}).items()]
    for r in recs:
        if r.get("ended") != "cap" and (r.get("days") or 0) >= 3:
            runs.setdefault((r["code"], r["days"]), []).append({**r, "actor": OTHER if r["actor"].startswith("기타법인") else r["actor"]})
    for (code, days), rs in runs.items():
        name, span = INDEX_NAME.get(code, code), f"{days}거래일"
        parts = [Part(r["actor"], 1 if r["side"] == "순매수" else -1, span, at, span, field) for r in rs]
        if len(parts) >= 2:
            pair = " · ".join(f"{r['actor']} {r['side']}" for r in rs[:3])
            out.append(_fact("streak_same", parts[:3], f"{name}에서 {pair}가 똑같이 {span}째 이어졌습니다.", who=[name, *(p.who for p in parts[:3])],
                             nums=[span], label=span))
        for r, p in zip(rs, parts):
            out.append(_fact("streak", [p], f"{name}에서 {r['actor']} {r['side']}가 {span}째 이어졌습니다.", who=[name, r["actor"]], nums=[span], label=span))
    for t in snap.get("flow_turns") or []:
        name, span = INDEX_NAME.get(t.get("code"), t.get("code") or ""), f"{t['days']}거래일"
        a = OTHER if t["actor"].startswith("기타법인") else t["actor"]
        out.append(_fact("turn", [Part(a, 1 if t["side"] == "순매수" else -1, span, at, span, "flow_turns")],
                         f"{name}에서 {span} 이어진 {a} {t['prev_side']}가 {when}{t['side']}로 바뀌었습니다.", who=[name, a], nums=[span], rel=""))
    return [f for f in out if f]


def _week_wrap(snap: dict) -> list[Fact]:
    """그 주 마지막 거래일: 이번 주 지수 등락, 주체별 이번 주 합계 (week_wrap 값 그대로)."""
    from .closingctx import fmt_eok
    ww, out = snap.get("week_wrap") or {}, []
    parts = [Part(i["name"], i["pct"], _pct(i["pct"]), str(ww.get("base_date")), "이번 주", "week_wrap.indexes") for i in ww.get("indexes") or []]
    if len(parts) == 2:
        a, b = parts
        tail = "로 방향이 반대입니다." if relation(a, b) == "opposite" else "입니다."
        out.append(_fact("week_pct", parts, f"{a.who} 이번 주 {a.shown}, {b.who} 이번 주 {b.shown}{tail}", label="이번 주"))
    elif parts:
        out.append(_fact("week_pct", parts, f"{parts[0].who} 이번 주 {parts[0].shown}로 한 주 거래를 마칩니다.", label="이번 주"))
    live = snap.get("kind") in ("early", "midday")
    for f in ww.get("flows") or []:
        ps = [Part(a, f[a], fmt_eok(f[a]), str(ww.get("base_date")), "이번 주", "week_wrap.flows") for a in ("외국인", "기관", "개인") if f.get(a) is not None]
        if ps:
            out.append(_fact("week_sum", ps, f"{'오늘 장중까지 더한 ' if live else ''}이번 주 {f['name']} 수급 합계는 "
                             + ", ".join(f"{p.who} {p.shown}" for p in ps) + "입니다.", who=[f["name"], *(p.who for p in ps)], label="이번 주"))
    return [f for f in out if f]


def _extremes(snap: dict) -> list[Fact]:
    """두 지수의 장중 고점·저점이 같은 시각 (마감)."""
    path, out = snap.get("intraday_path") or {}, []
    for side, word in (("low", "저점"), ("high", "고점")):
        t = {c: ((path.get(c) or {}).get(side) or {}).get("time") for c in ("KOSPI", "KOSDAQ")}
        if t["KOSPI"] and t["KOSPI"] == t["KOSDAQ"]:
            ps = [Part(n, 1, t["KOSPI"], t["KOSPI"], "하루", "intraday_path") for n in ("코스피", "코스닥")]
            out.append(_fact("same_time", ps, f"코스피와 코스닥의 장중 {word}이 {t['KOSPI']} 같은 시각에 나왔습니다.",
                             nums=re.findall(r"\d{1,2}:\d{2}", t["KOSPI"]), rel="same"))
    return [f for f in out if f]


def _semis(snap: dict) -> list[Fact]:
    """같은 업종(반도체) 미국·국내 반대 방향. 두 값의 날이 다르므로 각 값에 때를 붙여 따로 말한다 (한 시점으로 묶지 않음)."""
    mv = snap.get("morning_vs_close") or {}
    semi = (snap.get("morning_followup") or {}).get("semis") or {}
    sox = mv.get("sox") if mv.get("sox") is not None else semi.get("sox_change_pct")
    kr = {k: v for k, v in (mv.get("semis") or {}).items() if v is not None} or {
        r["name"]: r["change_pct"] for r in snap.get("watch_stocks") or [] if r.get("name") in ("삼성전자", "SK하이닉스") and r.get("change_pct") is not None}
    if sox is None or not kr or abs(sox) < FLAT or any(abs(v) < FLAT or (v > 0) == (sox > 0) for v in kr.values()):
        return []
    label = (snap.get("us_session") or {}).get("label") or semi.get("session_label") or "직전"
    us = label if "미국" in label else f"{label} 미국장"
    ps = [Part(n, v, _pct(v), str(snap.get("as_of")), "하루", "watch_stocks") for n, v in kr.items()]
    text = f"{us}에서 필라델피아 반도체는 {_pct(sox)}, 오늘 국내에서 " + ", ".join(f"{topic(p.who)} {p.shown}" for p in ps) + "로 같은 업종의 방향이 반대입니다."
    f = _fact("sector_us_kr", ps, text, who=["필라델피아 반도체", *(p.who for p in ps)], nums=[_pct(sox), *(p.shown for p in ps)], rel="opposite")
    return [Fact(**{**asdict(f), "sign": 0})] if f else []


def _us_rows(rows, field: str, span: str, when: str, label: str = "") -> list[Fact]:
    r = _rows(rows, field, span)
    out = _pair(r, "^GSPC", "^RUT", when, label, True) + _pair(r, "^SOX", "^GSPC", when, label, True) + _pair(r, "^IXIC", "^DJI", when, label)
    major = [{"change_pct": r[s].value} for s in ("^GSPC", "^IXIC", "^DJI", "^RUT") if s in r]
    if len(major) == 4 and _same(*(r[s] for s in ("^GSPC", "^IXIC", "^DJI", "^RUT"))) and 0 < sum(m["change_pct"] > 0 for m in major) < 4:
        out += _count(major, field, "S&P500·나스닥·다우·러셀2000", "개 지수", r["^GSPC"].at, 4, when, label, noun="지수")
    return out


def _opening_gap(snap: dict) -> list[Fact]:
    """미국 프리뷰: 개장 전 첫 발표가 정규장 개장보다 얼마나 앞서나."""
    op = str((snap.get("us_open") or {}).get("open_kst") or "")
    if not re.fullmatch(r"\d{1,2}:\d{2}", op):
        return []
    mins = lambda t: int(t.split(":")[0]) * 60 + int(t.split(":")[1])                              # noqa: E731
    for e in snap.get("tonight_events") or []:
        m = re.match(r"(\d{1,2}:\d{2})\s+(.+)", str(e))
        gap = mins(op) - mins(m.group(1)) if m else 0
        if not m or not 0 < gap <= 180 or "변동" in e:
            continue
        name = re.split(r"\s*[(·:]|\s(?:예상|이전|전년비|전월비)", m.group(2))[0].strip()
        h, mm = divmod(gap, 60)
        shown = [x for x in (f"{h}시간" if h else "", f"{mm}분" if mm else "") if x]
        p = Part(name, gap, " ".join(shown), op, "하루", "tonight_events")
        return [f for f in [_fact("opening_gap", [p], f"{name} 발표는 정규장 개장 {' '.join(shown)} 전인 {m.group(1)}입니다.",
                                  nums=[*shown, m.group(1), op], rel="")] if f and name]
    return []


def candidates(snap: dict) -> list[Fact]:
    """스냅샷에서 계산한 사실 후보 (앞에 있을수록 우선). 값이 없으면 그 후보는 만들지 않는다."""
    kind, at = snap.get("kind"), str(snap.get("as_of"))
    out: list[Fact] = []
    if kind in ("early", "midday", "closing"):
        kr = _rows(snap.get("kr_indexes"), "kr_indexes", "하루")
        cap = next((v for k, v in (snap.get("rankings") or {}).items() if "시가총액" in k and "KOSPI" in k), None)
        out += _week_wrap(snap) + _extremes(snap) + _pair(kr, "KOSPI", "KOSDAQ", "오늘" if kind == "closing" else "")
        out += _count(cap, "rankings", "코스피 시가총액 상위", "종목", at, 5)
        out += _korea_flows(snap) + _semis(snap)
    elif kind == "morning":
        us = snap.get("us_session") or {}
        when = f"{us['label']} 미국장에서" if us.get("label") else "직전 미국장에서"
        closes = [r for r in snap.get("global_markets") or [] if r.get("basis") != "실시간"]
        prev = (snap.get("kr_previous_session") or {}).get("label") or (snap.get("after_break") or {}).get("prev_day") or "지난 거래일"
        if not us.get("intraday"):
            out += _us_rows(closes, "global_markets", "하루", when)
        out += _pair(_rows(snap.get("kr_previous_close"), "kr_previous_close", "하루"), "KOSPI", "KOSDAQ", prev)
        out += _pair(_rows(snap.get("last_week_kr"), "last_week_kr", "지난주"), "KOSPI", "KOSDAQ", "지난주", "지난주")
    elif kind == "weekly":
        week = _rows(snap.get("last_week"), "last_week", "지난주")
        out += _pair(week, "^KS11", "^KQ11", "지난주", "지난주") + _pair(week, "^GSPC", "^RUT", "지난주", "지난주", True)
        last = snap.get("us_last_session") or {}
        when = f"{last['session_date']} 미국장에서" if last.get("session_date") else "마지막 미국장에서"
        out += _count(last.get("sectors"), "us_last_session.sectors", "미국 업종 ETF", "개", at, 8, when, noun="업종")
        out += _us_rows(last.get("indexes"), "us_last_session.indexes", "하루", when)
    elif kind == "us_close":
        out += _us_rows(snap.get("us_indexes"), "us_indexes", "하루", "")
        out += _count(snap.get("us_sectors"), "us_sectors", "업종 ETF", "개", at, 8, noun="업종")
        out += _count(snap.get("us_watch"), "us_watch", "빅테크·관심주", "종목", at, 5)
    elif kind == "us_pre":
        fut = _rows(snap.get("us_futures"), "us_futures", "하루")
        out += _opening_gap(snap)
        for a, b in (("NQ=F", "YM=F"), ("NQ=F", "ES=F")):
            out += _pair(fut, a, b, "")
        out += _count(snap.get("us_premarket"), "us_premarket", "프리마켓 시세가 있는", "종목", at, 5)
    elif kind == "us_weekly":
        out += _us_rows(snap.get("us_week_indexes"), "us_week_indexes", "지난주", "지난주", "지난주")
        out += _count(snap.get("us_week_sectors"), "us_week_sectors", "업종 ETF", "개", at, 8, "지난주", "지난주", noun="업종")
        out += _count(snap.get("us_week_watch"), "us_week_watch", "빅테크·관심주", "종목", at, 5, "지난주", "지난주")
    seen, uniq = set(), []
    for f in out:
        if f and f.text not in seen:
            seen.add(f.text)
            uniq.append(Fact(**{**asdict(f), "who": f.who, "nums": f.nums, "id": f"c{len(uniq) + 1}"}))
    return uniq


# ---------- 거르기 ----------
def _norm(t: str) -> str:
    return re.sub(r"[\s+🔺🔽]", "", t or "")


def in_body(f: Fact, body: str) -> bool:
    """본문 한 줄에 같은 주체와 숫자가 모두 있으면 이미 말한 사실."""
    who = [_norm(w.replace("(추정)", "")) for w in f.who]
    for ln in (body or "").splitlines():
        flat = _norm(ln)
        if remarks.MARK.replace(" ", "") not in flat and all(w in flat for w in who) and all(_norm(n) in flat for n in f.nums):
            return True
    return False


TOPICS = re.compile(remarks.SUBJECTS.pattern + r"|다우|러셀2000|프리마켓|빅테크|관심주|업종|시가총액|시총|개장")


def _subjects(t: str) -> set[str]:
    return set(TOPICS.findall(t))


def repeats(f: Fact, past: str, any_subject: bool = False) -> bool:
    """같은 비교 틀이고 (any_subject 가 아니면) 주체도 겹치는가. 틀은 remarks.frames 하나로 판단."""
    return bool(remarks.frames(f.text) & remarks.frames(past)) and (any_subject or bool(_subjects(f.text) & _subjects(past)))


def recent_for(snap: dict) -> list[str]:
    """이 스냅샷 시각보다 앞서 나간 같은 채널 한마디 5개 (재현 때 뒤의 발송본을 보지 않게)."""
    if "recent_sent_remarks" in snap:
        return list(snap.get("recent_sent_remarks") or [])[-RECENT:]
    from .config import market_of
    now = basis.as_of_dt(snap)
    market = market_of(snap.get("kind", ""))
    if not now:
        return remarks.sent_recent(RECENT, market=market)
    return remarks.sent_recent(RECENT, market=market, before=f"{now:%Y-%m-%dT%H:%M}")


def select(snap: dict, body: str = "", recent: list[str] | None = None) -> tuple[list[Fact], list[str]]:
    """(쓸 수 있는 후보, 뺀 까닭)."""
    recent = recent_for(snap) if recent is None else recent[-RECENT:]
    before = ((snap or {}).get("previous_sent") or {}).get("remark") or ""
    keep, out = [], []
    for f in candidates(snap):
        why = ("본문에 이미 있음" if in_body(f, body) else
               "본문에 두 번 나온 사실" if body and tidy.stale(f.text, body, snap) else
               "최근 5개 한마디와 같은 유형·주체" if any(repeats(f, r) for r in recent) else
               "전날 같은 시간대와 같은 유형" if before and repeats(f, before, any_subject=True) else "")
        if why:
            out.append(f"{f.type} {'·'.join(f.who)}: {why}")
        else:
            keep.append(f)
    return keep, out


# ---------- AI 에게 주는 목록 ----------
DATE = re.compile(r"\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?")


def figures(f: Fact) -> list[str]:
    """문장에 쓸 수 있는 숫자: 후보의 값 + 코드 문장에 든 날짜."""
    return list(dict.fromkeys([*f.nums, *DATE.findall(f.text)]))


def table(facts: list[Fact]) -> dict[str, str]:
    """{'c1.1': '+0.30%'}: 숫자는 자리표시자로만."""
    return {f"{f.id}.{i}": n for f in facts for i, n in enumerate(figures(f), 1)}


def listing(facts: list[Fact]) -> list[str]:
    out = []
    for f in facts[:8]:
        nums = ", ".join(f"{{{f.id}.{i}}} = {n}" for i, n in enumerate(figures(f), 1))
        rel = {"same": " / 방향: 같음", "opposite": " / 방향: 반대"}.get(f.relation, "")
        out.append(f"{f.id}: 주체 {', '.join(f.who)} / 기간 {f.label or f.span}{rel} / 값 {nums} / 사실: {f.text}")
    return out


# ---------- 검증 ----------
FIG = re.compile(r"\d{1,2}:\d{2}|[+-]?\d[\d,]*(?:\.\d+)?\s?(?:조(?:\s?[\d,]+\s?억)?|억|%|배|거래일|종목|개|시간|분|bp)?")
SAME_WORD = re.compile(r"(?:방향|흐름)(?:이|은|도)?\s?같|나란히|함께\s?(?:올|내|상승|하락)|같은\s?방향")
OPPOSITE_WORD = re.compile(r"반대|엇갈|갈렸|갈립|갈린|달랐|다른\s?방향")
UP_WORD, DOWN_WORD = re.compile(r"상승|올랐|오르|강세|순매수"), re.compile(r"하락|내렸|내리|약세|순매도")


def problems(text: str, f: Fact) -> list[str]:
    """고른 후보와 어긋난 점 (비면 통과)."""
    from .slots import NAMES
    out = []
    allowed = {_norm(n) for n in f.nums} | {_norm(x) for n in f.nums for x in FIG.findall(n)}
    bare = text
    for w in sorted(f.who, key=len, reverse=True):       # 이름에 든 숫자(S&P500 등)는 숫자가 아님
        bare = bare.replace(w, " ") if re.search(r"\d", w) else bare
    for d in DATE.findall(f.text):
        bare = bare.replace(d, " ")
    for m in FIG.finditer(NAMES.sub(" ", bare)):
        if _norm(m.group(0)) not in allowed:
            out.append(f"고른 사실에 없는 숫자 '{m.group(0).strip()}'")
    for w in f.who:
        if _norm(w) not in _norm(text):
            out.append(f"고른 사실의 주체 '{w}' 가 없음")
    if f.label and _norm(f.label) not in _norm(text):
        out.append(f"고른 사실의 기간 '{f.label}' 이 없음")
    if not any(_norm(n) in _norm(text) for n in f.nums):
        out.append("고른 사실의 숫자가 하나도 없음")
    if f.relation != "same" and SAME_WORD.search(text):
        out.append("방향이 같지 않은데 같다고 씀")
    if f.relation != "opposite" and OPPOSITE_WORD.search(text):
        out.append("방향이 반대가 아닌데 반대·엇갈림으로 씀")
    if f.sign > 0 and DOWN_WORD.search(text) or f.sign < 0 and UP_WORD.search(text):
        if not re.search("|".join((DOWN_WORD if f.sign > 0 else UP_WORD).pattern.split("|")), f.text):
            out.append("값의 방향과 말이 반대")
    if len(remarks._sentences(text)) > 2:
        out.append("한마디가 두 문장을 넘음")
    if "기타법인" in text and OTHER not in text:
        out.append("기타법인에 '(추정)' 표시 없음")
    return list(dict.fromkeys(out))
