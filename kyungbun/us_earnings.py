"""미국 빅테크(매그니피센트 7) 장 마감 뒤 실적 속보 (미국주식 채널 2단계, 2026-12-19).

- 뉴욕 개장일 16:00~20:00(서머타임 반영, 한국 시각으로 계산) 5분마다 나스닥 실적 일정에서 그날 '장 마감 후' 발표 종목을 보고,
  EPS 실제치가 나오면(나스닥 실적 일정 → 나스닥 실적 서프라이즈 표) 검수 요청 초안을 만든다. 승인하면 미국 채널로.
- 문구는 규칙만으로(AI 없음): EPS 실제·예상·서프라이즈 + 시간외 주가(야후 includePrePost, 정규장 종가 대비) + 면책.
  시간외 값이 없으면 그 줄은 생략 (추측 금지). 기사 이유·매출·가이던스는 넣지 않는다 (같은 출처로 확인 못 함).
- 상태: data/us_earnings_state.json (뉴욕 날짜별, 종목마다 초안 1번만).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import DATA_DIR

KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
STATE_FILE = DATA_DIR / "us_earnings_state.json"
MAG7 = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA"]
WINDOW = (time(16, 0), time(20, 0))          # 뉴욕 시간 (시간외 거래 시간)
WEEKDAYS = "월화수목금토일"
DISCLAIMER = "⚠️ 정보 제공 목적이며 투자 권유가 아닙니다."


def cfg(settings) -> dict:
    c = ((getattr(settings, "us", {}) or {}).get("earnings_flash") or {})
    return {"enabled": bool(c.get("enabled", True)), "symbols": [str(s) for s in (c.get("symbols") or MAG7)],
            "check_every_minutes": int(c.get("check_every_minutes", 5)), "review_minutes": int(c.get("review_minutes", 60))}


def in_window(now: datetime, extra_holidays: list | None = None) -> bool:
    from . import us_calendar
    et = now.astimezone(ET)
    return us_calendar.is_us_trading_day(et.date(), extra_holidays or []) and WINDOW[0] <= et.time() <= WINDOW[1]


def load_state(et_day: str, path: Path | None = None) -> dict:
    p = path or STATE_FILE
    try:
        st = json.loads(p.read_text(encoding="utf-8") or "{}")
        if st.get("date") == et_day:
            return st
    except (OSError, ValueError):
        pass
    return {"date": et_day, "done": {}, "missed": []}


def save_state(st: dict, path: Path | None = None) -> None:
    from .state import readonly
    if readonly():
        return
    p = path or STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def after_close_items(rows: list[dict], et_day: date, symbols: list[str]) -> list[dict]:
    """그날 '장 마감 후'(또는 시각 미정) 발표 예정인 대상 종목의 실적 일정 항목."""
    from .sources import econcal
    out = []
    for it in econcal.parse_earnings(rows, et_day, min_cap_billion=0, max_items=500):
        e = it.get("earnings") or {}
        if e.get("symbol") not in symbols:
            continue
        rel = e.get("release_kst")
        if rel is not None and rel.astimezone(ET).time() < time(16, 0):     # 장 시작 전 발표는 대상 아님
            continue
        out.append(e)
    return out


def postmarket(symbol: str, et_day: date, get=None) -> dict | None:
    """그날 시간외(16:00~20:00 ET) 마지막 가격과 정규장 종가 대비 등락. 없으면 None (줄 생략)."""
    from .sources import yahoo
    data = (get or yahoo.get_json)(yahoo.URL.format(symbol=symbol),
                                   params={"range": "1d", "interval": "5m", "includePrePost": "true"})
    r = data["chart"]["result"][0]
    meta = r.get("meta") or {}
    per = meta.get("currentTradingPeriod") or {}
    post, reg = per.get("post") or {}, per.get("regular") or {}
    if not post.get("start") or datetime.fromtimestamp(post["start"], ET).date() != et_day:
        return None
    ts = r.get("timestamp") or []
    closes = ((r.get("indicators", {}).get("quote") or [{}])[0].get("close")) or []
    bars = [(t, c) for t, c in zip(ts, closes) if c is not None and post["start"] <= t < post["end"]]
    base = None
    rmt = meta.get("regularMarketTime")
    if rmt and datetime.fromtimestamp(rmt, ET).date() == et_day:
        base = yahoo.to_float(meta.get("regularMarketPrice"))
    if base is None and reg.get("start"):
        regs = [c for t, c in zip(ts, closes) if c is not None and reg["start"] <= t < reg["end"]]
        base = regs[-1] if regs else None
    if not bars or not base:
        return None
    t, price = bars[-1]
    return {"price": price, "regular_close": base, "change": price - base, "change_pct": (price - base) / base * 100,
            "price_ts": t}


def _pct(v: float) -> str:
    return f"{'🔺' if v > 0 else '🔽' if v < 0 else '➖'}{v:+.2f}%"


def render(e: dict, actual: float, source: str, post: dict | None, now: datetime) -> tuple[str, list[str]]:
    """(본문, 대조용 숫자 문자열). 숫자는 모두 이 함수가 받은 값에서만."""
    from . import releases
    d = date.fromisoformat(e["et_day"])
    line, _sup = releases.earnings_line(e, actual)
    line = line.replace(f"{e['name']}({e['symbol']}) 실적: ", "")
    head = (f"🇺🇸 ⚡ {e['name']}({e['symbol']}) 실적 발표 "
            f"(미국 {d.month}/{d.day}({WEEKDAYS[d.weekday()]}) 장 마감 후, 한국 {now.astimezone(KST):%H:%M} 기준)")
    lines = [head, "", f"• {line} ({source})"]
    if post:
        at = datetime.fromtimestamp(post["price_ts"], KST).strftime("%H:%M") if post.get("price_ts") else ""
        lines.append(f"• 시간외 {post['price']:,.2f}달러 {_pct(post['change_pct'])} "
                     f"(정규장 종가 {post['regular_close']:,.2f}달러 대비" + (f", {at} 시세)" if at else ")"))
    lines += ["", DISCLAIMER]
    text = "\n".join(lines)
    return text, numbers(text)


NUM = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> list[str]:
    body = "\n".join(text.splitlines()[1:])            # 제목 줄(날짜·시각)은 빼고
    return sorted(set(NUM.findall(body.replace(DISCLAIMER, ""))))


def check(text: str, allowed: list[str]) -> list[str]:
    """수정본 검사: 원래 값에 없던 숫자, 면책 문구 빠짐."""
    fails = []
    extra = [n for n in numbers(text) if n not in set(allowed)]
    if extra:
        fails.append("원래 데이터에 없는 숫자: " + ", ".join(extra[:6]))
    if DISCLAIMER not in text:
        fails.append("면책 문구 빠짐")
    return fails


def scan(settings, now: datetime, st: dict, get=None, surprise_of=None, post_of=None) -> tuple[list[dict], list[str]]:
    """발표된(EPS 실제치 확인) 새 실적 → [{symbol, text, nums, source, e}]. 이미 초안을 만든 종목은 뺌.
    (결과 목록, 오류)."""
    from . import releases
    from .sources import econcal
    c = cfg(settings)
    et_day = now.astimezone(ET).date()
    errors: list[str] = []
    try:
        rows = (get or econcal._get)(econcal.EARN_URL, et_day)
    except Exception as ex:  # noqa: BLE001
        return [], [f"나스닥 실적 일정 {et_day}: {type(ex).__name__}: {ex}"]
    out = []
    for e in after_close_items(rows, et_day, c["symbols"]):
        if e["symbol"] in st["done"]:
            continue
        actual, src = releases.earnings_actual(e, rows, surprise_of)
        if actual is None:
            continue
        try:
            post = (post_of or postmarket)(e["symbol"], et_day)
        except Exception as ex:  # noqa: BLE001
            errors.append(f"야후 시간외 {e['symbol']}: {type(ex).__name__}: {ex}")
            post = None
        text, nums = render(e, actual, src, post, now)
        out.append({"symbol": e["symbol"], "text": text, "nums": nums, "source": src, "earnings": e,
                    "actual": actual, "post": post})
    return out, errors


def pending_names(settings, now: datetime, st: dict, get=None) -> list[str]:
    """창이 끝날 때(뉴욕 20:00 뒤) 결과를 못 구한 대상 종목 → 관리자 알림용."""
    from .sources import econcal
    try:
        rows = (get or econcal._get)(econcal.EARN_URL, now.astimezone(ET).date())
    except Exception:  # noqa: BLE001
        return []
    return [f"{e['name']}({e['symbol']})" for e in after_close_items(rows, now.astimezone(ET).date(), cfg(settings)["symbols"])
            if e["symbol"] not in st["done"]]


def window_end_kst(now: datetime) -> datetime:
    et = now.astimezone(ET)
    return datetime.combine(et.date(), WINDOW[1], ET).astimezone(KST) + timedelta(minutes=0)


def replay_text(settings, get=None, surprise_of=None) -> str:
    """서버 확인용(읽기만, AI 없음, 발송 안 함): 대상 종목마다 나스닥 실적 서프라이즈 표의 가장 최근 발표일을 찾아
    그날 실적 일정으로 속보 문구를 다시 만든다. 지난 날짜라 시간외 주가는 없음(줄 생략)."""
    from . import releases
    from .sources import econcal
    surprise_of = surprise_of or releases.surprise_rows
    out = ["🧪 미국 빅테크 실적 속보 재현 (최근 발표분, 시간외 주가는 지난 날짜라 생략, 발송 안 함)"]
    for sym in cfg(settings)["symbols"]:
        try:
            srows = surprise_of(sym)
        except Exception as ex:  # noqa: BLE001
            out.append(f"\n• {sym}: 나스닥 실적 서프라이즈 조회 실패 ({type(ex).__name__})")
            continue
        days = []
        for r in srows:
            try:
                days.append(datetime.strptime(str(r.get("dateReported")), "%m/%d/%Y").date())
            except ValueError:
                continue
        if not days:
            out.append(f"\n• {sym}: 최근 발표일 없음")
            continue
        d = max(days)
        try:
            rows = (get or econcal._get)(econcal.EARN_URL, d)
        except Exception as ex:  # noqa: BLE001
            out.append(f"\n• {sym} {d}: 나스닥 실적 일정 조회 실패 ({type(ex).__name__})")
            continue
        items = [e for e in after_close_items(rows, d, [sym])]
        if not items:
            out.append(f"\n• {sym} {d}: 그날 일정에 '장 마감 후' 발표로 없음 (장 시작 전 발표였거나 일정에 없음) → 속보 대상 아님")
            continue
        e = items[0]
        actual, src = releases.earnings_actual(e, rows, lambda s: srows)
        if actual is None:
            out.append(f"\n• {sym} {d}: EPS 실제치 없음 → 초안 안 만듦")
            continue
        at = datetime.combine(d, time(16, 30), ET).astimezone(KST)
        text, nums = render(e, actual, src, None, at)
        out.append(f"\n[{sym} {d} 발표, 검사: {'; '.join(check(text, nums)) or '통과'}]\n{text}")
    return "\n".join(out)
