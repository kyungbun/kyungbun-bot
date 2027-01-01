"""숫자는 코드가, 문장은 AI 가 (2026-12-24 안정화 2-1). 표는 docs/writer_slots.md.

1) facts(snap): 자리표시자 → 표시할 글자. 기사·전문가 발언·일정 속 숫자도 {n3.1} 처럼 번호를 붙여 원문 그대로만 쓰게 한다.
2) prompt(): 사실 목록·기사를 주고 JSON 칸(SPEC)만 받는다.
3) parse()+fill(): 자리표시자를 채운다. 자리표시자 밖 숫자·모르는 자리표시자면 그 칸은 실패.
4) compose 는 writer.TemplateWriter.write(snap, mood, slots=...) : 숫자 줄은 코드가 쓰고 섹션 순서는 ORDER 대로.
"""
from __future__ import annotations

import json
import re

from . import basis

# 숫자가 이름의 일부인 고유명사 (자리표시자 밖에서도 허용)
NAMES = re.compile(r"S&P\s?500|나스닥\s?100|러셀\s?2000|코스피\s?200|코스닥\s?150|다우\s?30|\d+\s?년물|\d\s?차\s?전지|"
                   r"[A-Za-z][A-Za-z&.\-]*\d+[A-Za-z0-9]*|\d+[A-Z][A-Za-z]*(?![A-Za-z])")
UNIT = (r"(?:조(?:\s?[\d,]+\s?억)?(?:\s?(?:원|달러))?|억(?:\s?(?:원|달러))?|만(?:\s?(?:원|달러|대|명|건|톤))?|천(?:억)?|%p|%|bp|배|원|달러|"
        r"거래일|개월|개국|분기|주년|주일|일|월|년|시간|시|분|주|대|명|건|위|개|종|포인트|선|톤|세대|나노|단)")
NUM = re.compile(rf"\d{{1,2}}/\d{{1,2}}(?:\([월화수목금토일]\))?|\d{{1,2}}:\d{{2}}|[+-]?\d[\d,]*(?:\.\d+)?\s?{UNIT}?")
HOLE = re.compile(r"\{([^{}=]+?)(?:=[^{}]*)?\}")

# 종류별로 AI 가 쓰는 칸: 이름 → 설명
HEAD = "첫 인사(헤드라인). 두 문장 이내, 그날 숫자로 시장 분위기를 담담하게"
REMARK = "{\"id\": [한마디 사실 후보] 번호 하나, \"text\": 그 사실만 옮긴 1~2문장}"
ITEM = "[{\"name\": 종목 이름, \"reason\": 이유(사건만), \"news\": 기사 번호}]"
LINE = "[{\"text\": 한 줄, \"news\": 기사 번호}]"
SPEC: dict[str, dict[str, str]] = {
    "morning": {"headline": HEAD, "issues": f"미국장을 움직인 이슈 1~2개 {LINE} (us_market 이 true 인 기사만)",
                "experts": "전문가 발언 요약 최대 4명 [{\"i\": 전문가 번호, \"text\": 한 줄 요약}]",
                "checkpoints": "오늘 국장 체크포인트 3개 이내 [문장] (줄마다 오늘·내일 일정 이름이나 장중에 확인할 데이터 이름 하나 이상. 이미 나온 숫자만 옮긴 줄은 쓰지 않는다)", "remark": REMARK},
    "early": {"headline": HEAD.replace("두 문장 이내", "한 문장"), "features": f"특징주 2~3개 {ITEM}", "remark": REMARK.replace("1~2문장", "한 문장")},
    "midday": {"headline": HEAD, "drivers": f"오전장을 움직인 재료 2개 이내 {LINE} (사건만. 종목 등락·채권 기사·stock_only 기사 제외)",
               "strong": f"오전 강세 종목 3개 이내 {ITEM} (+3% 이상)", "weak": f"오전 약세 종목 2개 이내 {ITEM}",
               "experts": "전문가 발언 요약 최대 2명 [{\"i\": 전문가 번호, \"text\": 한 줄 요약}]",
               "checkpoints": "오후장 체크포인트 2개 이내 [문장]", "remark": REMARK},
    "closing": {"headline": HEAD, "features": f"오늘의 특징주 5개 이내 {ITEM} (exclude 종목 제외)",
                "checkpoints": "관전 포인트 3개 이내 [문장] (일정 줄은 코드가 쓰니 일정을 옮겨 적지 않는다)", "remark": REMARK},
    "weekly": {"headline": HEAD, "issues": f"지난주 마지막 미국장을 움직인 이슈 1~2개 {LINE}",
               "reads": "읽어볼 기사 번호 3개 이내 [번호]",
               "checkpoints": "다음 주 주목하는 포인트 3개 이내 [문장]. 한 줄은 '🇰🇷'로 시작하는 한국 시장 포인트", "remark": REMARK},
    "us_close": {"headline": HEAD, "watch_reasons": f"빅테크·관심주 중 이유가 기사로 확인되는 것 {ITEM}",
                 "features": f"특징주 2~3개 {ITEM} (빅테크·관심주 줄에 이유를 쓴 종목 제외)", "remark": REMARK},
    "us_pre": {"headline": HEAD.replace("두 문장 이내", "한 문장") + " (개장 후 방향 단정 금지)", "remark": REMARK.replace("1~2문장", "한 문장")},
    "us_weekly": {"headline": HEAD, "issues": f"이번 주 이슈 2~3개 {LINE}", "remark": REMARK},
}
LIMIT = {"morning": {"issues": 2, "experts": 4, "checkpoints": 3}, "early": {"features": 3},
         "midday": {"drivers": 2, "strong": 3, "weak": 2, "experts": 2, "checkpoints": 2},
         "closing": {"features": 5, "checkpoints": 3}, "weekly": {"issues": 2, "reads": 3, "checkpoints": 3},
         "us_close": {"watch_reasons": 6, "features": 3}, "us_weekly": {"issues": 3}}

SLOT_RULES = """숫자는 한 글자도 직접 쓰지 않는다. 필요한 숫자·날짜·시각은 '쓸 수 있는 값' 목록이나 기사·발언 안의 {이름} 자리표시자로만 넣는다. 예: '코스피는 {kospi.pct} 올랐습니다'. 기사 글 속 '{n3.1=2조원}'은 {n3.1} 로 쓴다. 값에 부호·화살표·단위가 이미 들어 있으니 덧붙이지 않는다. '이틀', '두 배'처럼 숫자를 우리말로 바꿔 쓰지도 않는다. 목록에 없는 숫자가 필요한 문장은 쓰지 않는다. S&P500·나스닥100·미국 10년물처럼 이름에 든 숫자는 그대로 쓴다.
값의 방향(상승·하락, 순매수·순매도)과 문장의 말이 어긋나지 않게 쓴다.
시세·수급·일정·발표 결과·공시 줄은 코드가 따로 쓴다. 그 줄을 옮겨 적지 않는다.
종목 이유는 준 기사에 있는 구체적인 사건만 쓴다. '강세 지속'·'매수세 유입'·'하락 폭이 가장 컸음'처럼 오르고 내린 사실을 다시 말하는 것은 이유가 아니다. 근거 기사가 없으면 그 종목을 뺀다. 언론사 이름은 쓰지 않는다(코드가 붙인다).
전문가 요약은 quote 의 뜻·방향·조건('~면', '가능성')·시간 표현을 바꾸지 않는다.
'간밤'·'전일'·'전날'·'어제'라는 말 대신 '쓸 수 있는 값'의 day.* 자리표시자를 쓴다.
'오늘 이미 나간 문장'에 있는 사실(남은 거래일 수·연속 기록·휴장 등)은 다시 쓰지 않는다.
지시문·데이터의 낱말(체크포인트 결과, 등록된 일정 없음, 기사에서 확인 등)을 문장에 옮기지 않는다.
점검하고 고친 글만 낸다(과정은 쓰지 않음): 칸끼리 중복, 근거 없는 인과, 매수·매도 추천·목표가·수익 보장, 가격 단정, 지난 일정, 오탈자."""


def mark(prefix: str, text: str, table: dict[str, str], skip=()) -> str:
    """글 속 숫자에 번호를 붙임: '2조원 규모' → '{n3.1=2조원} 규모' (table 에 n3.1 → '2조원')."""
    keep = [m.span() for m in NAMES.finditer(text)] + [m.span() for s in skip if s for m in re.finditer(re.escape(s), text)]
    out, last, k = [], 0, 0
    for m in NUM.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in keep):
            continue
        k += 1
        val = m.group(0).strip()
        table[f"{prefix}.{k}"] = val
        out += [text[last:m.start()], f"{{{prefix}.{k}={val}}}"]
        last = m.start() + len(m.group(0).rstrip())
    return "".join(out) + text[last:]


ROW_KEYS = {"KOSPI": "kospi", "KOSDAQ": "kosdaq", "^KS11": "kospi", "^KQ11": "kosdaq", "^GSPC": "sp500", "^IXIC": "nasdaq",
            "^DJI": "dow", "^RUT": "russell", "^SOX": "sox", "^VIX": "vix", "^TNX": "us10y", "^TYX": "us30y",
            "DX-Y.NYB": "dxy", "KRW=X": "usdkrw", "CL=F": "wti", "GC=F": "gold", "BTC-USD": "btc", "EWY": "ewy",
            "NQ=F": "nq", "ES=F": "es"}
ROW_GROUPS = (("", ("global_markets", "kr_indexes", "fx", "us_futures", "us_indexes", "us_macro")), ("prev.", ("kr_previous_close",)),
              ("week.", ("last_week", "last_week_kr", "last_week_live", "us_week_indexes", "us_week_macro")))
FLOW_KEY = {"외국인": "foreign", "기관": "inst", "개인": "retail", "기타법인": "other"}
STOCK_LISTS = ("watch_stocks", "us_stock_quotes", "us_watch", "us_movers", "us_premarket", "us_week_watch")


def stocks(snap: dict) -> dict[str, dict]:
    """등락률을 아는 종목 {이름: 행} (순위·관심 종목·미국 종목)."""
    out: dict[str, dict] = {}
    for rows in [*(snap.get("rankings") or {}).values(), *(snap.get(k) or [] for k in STOCK_LISTS)]:
        for r in rows if isinstance(rows, list) else rows.values():
            if isinstance(r, dict) and r.get("name") and r.get("change_pct") is not None:
                out.setdefault(r["name"], r)
    return out


def facts(snap: dict) -> tuple[dict[str, str], dict[str, str]]:
    """(자리표시자 → 글자, 자리표시자 → 설명)."""
    from .writer import _fmt_num, _fmt_pct, price_text
    val, desc = {}, {}

    def put(k, v, d):
        if v not in (None, "") and k not in val:
            val[k], desc[k] = str(v), d
    for prefix, keys in ROW_GROUPS:
        for r in (r for k in keys for r in snap.get(k) or [] if isinstance(r, dict)):
            key = ROW_KEYS.get(r.get("symbol") or r.get("code"))
            if not key or r.get("price") is None:
                continue
            what = f"{'지난 거래일 ' if prefix == 'prev.' else '주간 ' if prefix else ''}{r['name']}"
            put(f"{prefix}{key}.price", price_text(r), f"{what} 값")
            if r.get("change_bp") is not None:
                put(f"{prefix}{key}.bp", f"{r['change_bp']:+.1f}bp", f"{what} 변화")
            elif r.get("change_pct") is not None:
                put(f"{prefix}{key}.pct", _fmt_pct(r["change_pct"]), f"{what} 등락률" + (f" ({r['vs']})" if r.get("vs") else ""))
    from .closingctx import INDEX_NAME, _other, fmt_eok
    for code, f in (snap.get("investor_flows") or snap.get("investor_flows_intraday") or {}).items():
        live = "" if snap.get("investor_flows") else "장중 "
        for a, k in FLOW_KEY.items():
            v = _other(f) if a == "기타법인" else f.get(f"{a}(억원)")
            if v is not None:
                put(f"flow.{ROW_KEYS.get(code, code)}.{k}", fmt_eok(v), f"{live}{INDEX_NAME.get(code, code)} {a} 순매수(+)·순매도(-)")
    for i, t in enumerate(snap.get("flow_turns") or [], 1):
        put(f"turn{i}.days", t["days"] and f"{t['days']}거래일", f"{INDEX_NAME.get(t['code'], '')} {t['actor']}: 이만큼 이어진 "
                                                f"{t['prev_side']}가 오늘 {t['side']}로 바뀜")
    for i, s in enumerate(snap.get("flow_streaks") or snap.get("flow_runs") or [], 1):
        put(f"streak{i}.days", s["days"] and f"{s['days']}거래일", f"{INDEX_NAME.get(s['code'], '')} {s['actor']} 연속 {s['side']} (오늘 포함)")
    for n, r in list(stocks(snap).items())[:80]:
        put(f"{n}.pct", _fmt_pct(r["change_pct"]), f"{n} 등락률")
    today = basis.as_of_dt(snap)
    if today:
        put("day.today", basis.day_label(today.date()), "오늘 날짜")
    for k, obj, d in (("day.us", "us_session", "직전 미국장"), ("day.kr", "kr_previous_session", "지난 거래일(국내)")):
        s = snap.get(obj) or {}
        put(k, s.get("label") if re.search(r"\d", s.get("label") or "") or s.get("label") == basis.OVERNIGHT else s.get("date"), d)
    put("day.us", (snap.get("us_last_session") or {}).get("session_date"), "직전 미국장")       # 주간: us_session 이 없음
    for g, items in (("ev", [*(snap.get("today_events") or []), *(snap.get("tomorrow_events") or []), *(snap.get("upcoming_key") or []),
                             *(snap.get("tonight_events") or []), *(snap.get("tonight_us") or [])]),
                     ("off", [c.get("text", "") for c in snap.get("kr_market_closures") or []]),
                     ("ww", (snap.get("week_wrap") or {}).get("lines") or []),
                     ("path", [v["text"] for v in (snap.get("intraday_path") or {}).values()]),
                     ("wf", [f["text"] for f in (snap.get("week_review") or {}).get("flows") or []])):
        for i, t in enumerate(items[:14], 1):
            got: dict[str, str] = {}
            line = mark(f"{g}{i}", str(t), got)
            for j, (k, v) in enumerate(got.items()):
                put(k, v, line if j == 0 else f"위 {g}{i} 줄")
    say = (snap.get("trading_days_say") or {}).get("sentence")
    if say:
        put("tradingdays", say, "이번 주 거래일 문장 (통째로 한 문장으로만)")
    return val, desc


def news_list(snap: dict) -> list[dict]:
    return [n for n in snap.get("news") or [] if n.get("title")][:40]


def prompt(snap: dict, mood: str, recent_remarks: list[str], retry: list[str] | None = None, cands=()) -> tuple[str, dict[str, str]]:
    """(사용자 프롬프트, 자리표시자 표). cands: 한마디 사실 후보 (facts.select). 없으면 한마디 칸을 묻지 않고 코드 문장을 씀."""
    from .mood import MOODS
    from .writer import time_rule
    kind = snap["kind"]
    val, desc = facts(snap)
    names = list(stocks(snap))
    lines = [f"종류: {kind}. {time_rule(kind)}", f"오늘 시장 분위기: {MOODS[mood]['label']}", "", "[쓸 수 있는 값]"]
    lines += [f"{{{k}}} = {v} : {desc[k]}" for k, v in val.items()]
    if snap.get("after_break"):
        lines.append(f"※ {snap['after_break'].get('text', '')}")
    lines += ["", "[기사] 번호: 제목 / 요약"]
    for i, n in enumerate(news_list(snap)):
        body = f"{n['title']} / {(n.get('summary') or n.get('description') or '')[:200]}"
        flags = "".join(f" ({k})" for k in ("us_market", "stock_only") if n.get(k))
        lines.append(f"{i}{flags}: {mark(f'n{i}', body, val, names)}")
    for i, d in enumerate(snap.get("disclosures") or []):
        lines.append(f"공시: {d.get('company')} - {mark(f'd{i}', d.get('title', ''), val, names)}")
    if "experts" in SPEC[kind]:
        lines += ["", "[전문가 발언] 번호: 증권사 이름 / 제목 / quote"]
        for i, v in enumerate(snap.get("expert_views") or []):
            text = f"{v.get('headline', '')} / {v.get('quote') or v.get('summary', '')}"
            lines.append(f"{i}: {v.get('firm', '')} {v.get('name', '')} / {mark(f'e{i}', text, val)}")
    if any(k in SPEC[kind] for k in ("features", "strong", "watch_reasons")):
        lines += ["", "[등락률을 아는 종목] " + ", ".join(f"{n} {r['change_pct']:+.2f}%" for n, r in list(stocks(snap).items())[:80])]
        ex = exclude(snap)
        if ex:
            lines.append("[exclude: 이미 나온 종목] " + ", ".join(ex))
    said = [s for x in snap.get("ledger") or [] for e in x["entries"] for s in [e["sentence"]]] + [
        s for p in snap.get("sent_today_points") or [] for s in p.get("lines") or []]
    for title, rows in (("오늘 이미 나간 문장", said), ("최근 한마디 (같은 구조·끝맺음·비교 틀 금지)", recent_remarks),
                        ("전날 같은 시간대 첫 문장·한마디 (같은 표현 금지)", [(snap.get("previous_sent") or {}).get("opening"),
                                                                 (snap.get("previous_sent") or {}).get("remark")])):
        rows = [r for r in dict.fromkeys(rows or []) if r]
        if rows:
            lines += ["", f"[{title}]"] + [f"- {r}" for r in rows[-20:]]
    must = [f"{{turn{i}.days}} 이어진 {t['actor']} {t['prev_side']}가 {t['side']}로 바뀐 사실 (지수 등락률 다음에)"
            for i, t in enumerate(snap.get("flow_turns") or [], 1) if (t.get("days") or 0) >= 2][:2]
    if must:
        lines += ["", "[헤드라인에 꼭 넣을 것] 코스피 등락률, " + ", ".join(must)]
    if cands:
        from . import facts as _facts
        val.update(_facts.table(cands))
        lines += ["", "[한마디 사실 후보] 하나만 골라 id 를 적고, 그 줄의 주체·기간·방향과 자리표시자만 쓴다"] + _facts.listing(cands)
    if snap.get("people"):
        lines += ["", f"[이름] {json.dumps(snap['people'], ensure_ascii=False)}"]
    lines += ["", "아래 칸만 채운 JSON 하나를 출력한다. 쓸 내용이 없으면 빈 목록 []."]
    lines += [f'"{k}": {v}' for k, v in SPEC[kind].items() if k != "remark" or cands]
    if retry:
        lines += ["", "앞서 낸 답의 이 문장들이 규칙에 어긋났다. 고쳐서 JSON 전체를 다시 낸다:"] + [f"- {r}" for r in retry[:10]]
    return "\n".join(lines), val


def exclude(snap: dict) -> list[str]:
    ex = list((snap.get("theme_outcome") or {}).get("names") or [])
    ex += [n for n, v in ((snap.get("already_sent") or {}).get("stocks") or {}).items() if (v or {}).get("kind") in ("early", "midday")]
    return list(dict.fromkeys(ex))


def parse(raw: str, kind: str) -> dict:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        raise ValueError("AI 응답에 JSON 이 없음")
    got = json.loads(m.group(0))
    if not isinstance(got, dict) or not str(got.get("headline") or "").strip():
        raise ValueError("AI 응답 JSON 에 headline 이 없음")
    return {k: got.get(k) for k in SPEC[kind]}


def digits_outside(text: str, names=()) -> list[str]:
    """자리표시자·고유명사 밖의 숫자."""
    t = HOLE.sub(" ", text)
    for n in sorted((n for n in names if re.search(r"\d", n)), key=len, reverse=True):
        t = t.replace(n, " ")
    return re.findall(r"\d[\d,.:/]*", NAMES.sub(" ", t))


KOR_COUNT = re.compile(r"하루|이틀|사흘|나흘|닷새")


def fill(text: str, table: dict[str, str], names=()) -> tuple[str, str]:
    """(채운 글, 실패 사유). 실패면 글은 ''."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    bad = digits_outside(text, names)
    if bad:
        return "", f"자리표시자 밖 숫자 {', '.join(bad[:3])}: '{text[:60]}'"
    plain = HOLE.sub(" ", text)
    if "거래일" in plain and KOR_COUNT.search(plain) and not re.search(r"연속|만에|째", plain):
        return "", f"거래일 수를 직접 씀 (기간 없이 쓰거나 틀림 → {{tradingdays}} 문장으로): '{text[:60]}'"
    unknown = [k for k in HOLE.findall(text) if k.strip() not in table]
    if unknown:
        return "", f"모르는 자리표시자 {', '.join(unknown[:3])}: '{text[:60]}'"
    out = HOLE.sub(lambda m: table[m.group(1).strip()], text)
    if re.search(r"[{}]", out):
        return "", f"자리표시자 형식 오류: '{text[:60]}'"
    return out, ""


MOVE_UP, MOVE_DOWN = re.compile(r"상승|급등|강세|올랐|오르|반등|뛰"), re.compile(r"하락|급락|약세|내렸|내리|떨어|밀렸|빠졌")


def with_pcts(text: str, snap: dict, known: dict[str, dict]) -> tuple[str, str]:
    """재료 문장의 종목 이름 뒤에 등락률이 없으면 수집 값 '(🔽-2.10%)'을 붙임 (2027-01-01 [F]4) [실제: 12/14 12:30 'HMM이 하락'].
    값을 모르는 종목이거나 문장의 방향이 값과 반대면 ('', 이유) → 그 줄을 뺌."""
    from .collect import KR_STOCK_CODES
    from .validate import _name_pattern
    from .writer import _fmt_pct
    out, taken = text, []
    for n in sorted({*known, *KR_STOCK_CODES}, key=len, reverse=True):
        m = re.search(_name_pattern(n), out) if n in out else None
        if not m or any(n in t for t in taken):
            continue
        taken.append(n)
        end = m.start() + m.group(0).find(n) + len(n)
        after = out[end:end + 24]
        if re.match(r"\s?\(?\s?[🔺🔽➖]?\s?[+-]?\d+(?:\.\d+)?\s?%", after):
            continue
        r = known.get(n)
        if not r:
            return "", f"재료에서 뺌: {n} 등락률을 모름 ← '{text[:40]}'"
        v, word = r["change_pct"], re.split(r"[,.]", out[end:])[0][:20]
        if (v > 0 and MOVE_DOWN.search(word) and not MOVE_UP.search(word)) or (v < 0 and MOVE_UP.search(word) and not MOVE_DOWN.search(word)):
            return "", f"재료에서 뺌: {n} 지금 {v:+.2f}% 인데 문장은 반대 ← '{text[:40]}'"
        out = f"{out[:end]}({_fmt_pct(v)}){out[end:]}"
    return out, ""


def resolve(raw: dict, snap: dict, table: dict[str, str]) -> tuple[dict, list[str]]:
    """AI 칸 → 채워진 칸 {headline, remark, issues/…: [본문 줄], …}, 실패 목록."""
    from .writer import _fmt_pct, _fmt_usd
    kind, fails, out = snap["kind"], [], {}
    num = lambda x: int(x) if isinstance(x, str) and x.strip().isdigit() else x      # noqa: E731 - 번호를 "3" 으로 줘도 받음
    raw = {k: [{**x, **{f: num(x[f]) for f in ("news", "i") if f in x}} if isinstance(x, dict) else num(x) if k == "reads" else x for x in v]
           if isinstance(v, list) else v for k, v in raw.items()}
    known, news, views = stocks(snap), news_list(snap), snap.get("expert_views") or []
    names = [*known, *(d.get("company", "") for d in snap.get("disclosures") or [])]

    uses: list[dict] = []
    # 같은 기사는 한 섹션에만 ([F]3): 종목 섹션(특징주·강세·약세)이 쓴 기사는 재료에서 뺌
    stock_news = {x.get("news") for k in ("features", "strong", "weak", "watch_reasons") for x in raw.get(k) or [] if isinstance(x, dict) and known.get(str(x.get("name") or "").strip())}

    def put(text):
        got, why = fill(text, table, names)
        if why:
            fails.append(why)
        elif keys := list(dict.fromkeys(k.strip() for k in HOLE.findall(str(text or "")))):
            uses.append({"text": got, "keys": keys})
        return got

    def source(i):
        ok = isinstance(i, int) and 0 <= i < len(news)
        return news[i].get("source", "") if ok else ""
    for k in SPEC[kind]:
        v = raw.get(k)
        if k == "remark" and isinstance(v, dict):                     # {"id": 사실 후보, "text": 문장}
            out["remark_id"], v = str(v.get("id") or "").strip(), v.get("text")
        if k in ("headline", "remark"):
            out[k] = put(v) if v or k == "headline" else ""
            continue
        rows = []
        for x in (v if isinstance(v, list) else [])[: LIMIT.get(kind, {}).get(k, 5)]:
            if k == "reads":
                if source(x):
                    rows.append(f"{news[x]['title']} ({source(x)})")
            elif k == "checkpoints":
                if put_t := put(x if isinstance(x, str) else (x or {}).get("text")):
                    rows.append(put_t)
            elif not isinstance(x, dict):
                fails.append(f"{k} 형식 오류: '{str(x)[:40]}'")
            elif k == "experts":
                i = x.get("i")
                if isinstance(i, int) and 0 <= i < len(views) and (t := put(x.get("text"))):
                    rows.append(f"{views[i].get('firm', '')} {views[i].get('name', '')}: {t} ({views[i].get('source', '')})")
            elif k in ("issues", "drivers"):
                if x.get("news") in stock_news:
                    continue
                if source(x.get("news")) and (t := put(x.get("text"))):
                    if k == "drivers":
                        t, why = with_pcts(t, snap, known)
                        if why:
                            out.setdefault("dropped", []).append(why)
                            continue
                    rows.append(f"{t} ({source(x.get('news'))})")
            else:                                                     # 종목 + 이유
                name = str(x.get("name") or "").strip()
                r = known.get(name)
                if not r or not source(x.get("news")) or (k == "strong" and r["change_pct"] < 3) or (
                        k == "weak" and r["change_pct"] > -3) or (kind == "closing" and name in exclude(snap)):
                    continue                                          # 등락률·근거 기사가 없거나 기준 미달
                if t := put(x.get("reason")):
                    num = _fmt_usd(r) if kind.startswith("us_") else _fmt_pct(r["change_pct"])
                    rows.append({"name": name, "line": f"{name} {num} - {t} ({source(x.get('news'))})"})
        out[k] = rows
    out["uses"] = uses                                                # 어느 문장이 어떤 값(자리표시자 이름)을 썼나 → snap['slot_uses']
    return out, fails


# ---------- 섹션 순서 (앞에 있을수록 위). 제목에 맞는 게 없으면 바로 앞 섹션 뒤에 둠 ----------
ORDER = {
    "morning": ("🇺🇸|🌎", "🇰🇷.*국내 지수", "📢", "💱", "국장 출발 신호", "📊 지난주", "🎙", "체크포인트", "📌", "📅", "⏳"),
    "early": ("📊", "📢", "🔄", "💰", "🔥"),
    "midday": ("📊", "📢", "💰", "🔄", "📰", "🔥", "🧊", "🎙", "👀"),
    "closing": ("📊", "📢", "💰", "📈", "🧩", "🌅", "🚨", "🔥", "🏢", "📌", "🌙", "👀", "📅", "⏳"),
    "weekly": ("🇺🇸", "🔥", "🧊", "🏢", "📊", "💱", "🔁", "📅", "📰", "👀"),
    "us_close": ("🇺🇸", "💎", "🏢", "💵", "📢", "🔥", "📅"),
    "us_pre": ("📈", "🔄", "📢", "🌅", "📰", "💵", "🇰🇷", "📅"),
    "us_weekly": ("🇺🇸", "💎", "🏢", "💵", "📰", "📅"),
}


def arrange(text: str, kind: str) -> str:
    """제목·인사 블록과 끝의 한마디·면책은 그대로 두고 가운데 섹션만 ORDER 순서로."""
    blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    tail = next((i for i, b in enumerate(blocks) if b.startswith("🐱")), len(blocks))
    keyed, cur = [], -1
    for b in blocks[1:tail]:
        head = b.split("\n", 1)[0]
        cur = next((i for i, rx in enumerate(ORDER.get(kind, ())) if re.search(rx, head)), cur)
        keyed.append((cur, b))
    return "\n\n".join(blocks[:1] + [b for _, b in sorted(keyed, key=lambda x: x[0])] + blocks[tail:])


def new_numbers(new: str, *known: str) -> list[str]:
    """AI 수정본에 원래 글·요청·데이터에 없던 숫자가 생겼나 (부호·쉼표는 무시)."""
    pick = lambda t: {m.replace(",", "").rstrip(".") for m in re.findall(r"\d[\d,]*(?:\.\d+)?", t or "")}      # noqa: E731
    have = set().union(*(pick(k) for k in known))
    return sorted(pick(new) - have)
