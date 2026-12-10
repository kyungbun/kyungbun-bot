"""Claude API 사용량·예상 비용 기록.

- 호출마다 data/usage.jsonl 에 한 줄: 시각(KST), 용도, 모델, 입력·출력·캐시 토큰, 예상 비용(USD)
- '이번 실행' 합계: metering(Meter()) 안에서 일어난 호출만 모읍니다 (초안 작성 + 검증용 판정 등).
  asyncio.to_thread 로 넘긴 작업도 같은 Meter 에 더해집니다 (contextvars 복사).
- 비용은 공개 단가(100만 토큰당 USD)로 계산한 '예상치'입니다. 실제 청구액은 Console 에서 확인하세요.
"""
from __future__ import annotations

import contextvars
import json
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import DATA_DIR

log = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")
FILE = DATA_DIR / "usage.jsonl"
_lock = threading.Lock()

# 100만 토큰당 USD: (입력, 출력, 캐시 읽기). 캐시 쓰기는 입력의 1.25배(5분 캐시).
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
DEFAULT_MODEL = "claude-sonnet-5-5"     # 모르는 모델이면 이 단가로 (기록에 unknown_price 표시)


def _price(model: str) -> tuple[tuple[float, float, float], bool]:
    for name in sorted(PRICES, key=len, reverse=True):       # 'claude-sonnet-5-5' 를 'claude-sonnet-5' 보다 먼저
        if str(model).startswith(name):
            return PRICES[name], True
    return PRICES[DEFAULT_MODEL], False


def cost(model: str, inp: int, out: int, cache_write: int = 0, cache_read: int = 0) -> float:
    (pi, po, pr), _ = _price(model)
    return (inp * pi + out * po + cache_write * pi * 1.25 + cache_read * pr) / 1_000_000


@dataclass
class Meter:
    calls: int = 0
    tokens: int = 0
    usd: float = 0.0
    items: list = field(default_factory=list)

    def add(self, e: dict) -> None:
        self.calls += 1
        self.tokens += e["tokens"]
        self.usd += e["usd"]
        self.items.append(e)

    def line(self) -> str:
        if not self.calls:
            return "💰 이번 실행: $0 (AI 호출 없음)"
        return f"💰 이번 실행: 약 {money(self.usd)} (토큰 {self.tokens:,}개)"


_meter: contextvars.ContextVar[Meter | None] = contextvars.ContextVar("kyungbun_meter", default=None)


@contextmanager
def metering(meter: Meter):
    token = _meter.set(meter)
    try:
        yield meter
    finally:
        _meter.reset(token)


def money(usd: float) -> str:
    return f"${usd:.2f}" if usd >= 0.01 or usd == 0 else f"${usd:.3f}"


def record(purpose: str, response) -> dict:
    """응답의 usage 를 기록하고 현재 Meter 에 더합니다. 기록 실패가 브리핑을 막지는 않습니다."""
    u = getattr(response, "usage", None)
    g = (lambda k: int(getattr(u, k, 0) or 0)) if u is not None else (lambda k: 0)
    inp, out = g("input_tokens"), g("output_tokens")
    cw, cr = g("cache_creation_input_tokens"), g("cache_read_input_tokens")
    model = str(getattr(response, "model", "") or DEFAULT_MODEL)
    _, known = _price(model)
    e = {"ts": datetime.now(KST).isoformat(timespec="seconds"), "purpose": purpose, "model": model,
         "input": inp, "output": out, "cache_write": cw, "cache_read": cr, "tokens": inp + out + cw + cr,
         "usd": round(cost(model, inp, out, cw, cr), 6)}
    if not known:
        e["unknown_price"] = True
    m = _meter.get()
    if m is not None:
        m.add(e)
    try:
        with _lock:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            with FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
    except OSError as ex:
        log.warning("사용량 기록 실패: %s", ex)
    return e


def totals(today: date | None = None) -> dict:
    """오늘·이번 달 누적 {"day": (usd, calls, tokens), "month": (...)} (KST 기준)."""
    today = today or datetime.now(KST).date()
    day, month = [0.0, 0, 0], [0.0, 0, 0]
    try:
        lines = FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        ts = str(e.get("ts", ""))
        for acc, prefix in ((day, today.isoformat()), (month, today.isoformat()[:7])):
            if ts.startswith(prefix):
                acc[0] += float(e.get("usd") or 0)
                acc[1] += 1
                acc[2] += int(e.get("tokens") or 0)
    return {"day": tuple(day), "month": tuple(month)}


# ---------- 잔액 추정 (12/10 요청: Anthropic 메일 잔액을 기준점으로) ----------
JUDGE_PURPOSES = ("전문가 판정", "뉴스 주어 판정", "전문가 관련성")
ALERT_FILE = DATA_DIR / "budget_alert.json"


def _entries() -> list[dict]:
    try:
        lines = FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _ts(e: dict) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(e.get("ts", "")))
        return t if t.tzinfo else t.replace(tzinfo=KST)
    except ValueError:
        return None


def balance(budget: dict, now: datetime | None = None, entries: list[dict] | None = None) -> dict | None:
    """{anchor_usd, anchor_at, spent, balance, per_day, days_left, low}. 기준점이 없으면 None.
    per_day: 최근 7일 중 기록이 있는 날의 하루 평균 (기록된 비용 기준 '예상치')."""
    if not budget or budget.get("anchor_usd") is None or not budget.get("anchor_at"):
        return None
    now = now or datetime.now(KST)
    anchor_at = datetime.fromisoformat(str(budget["anchor_at"]))
    entries = _entries() if entries is None else entries
    spent, by_day = 0.0, {}
    for e in entries:
        t = _ts(e)
        if t is None:
            continue
        usd = float(e.get("usd") or 0)
        if anchor_at < t <= now:
            spent += usd
        if (now - t).days < 7 and t <= now:
            by_day[t.astimezone(KST).date()] = by_day.get(t.astimezone(KST).date(), 0.0) + usd
    bal = float(budget["anchor_usd"]) - spent
    per_day = sum(by_day.values()) / len(by_day) if by_day else 0.0
    return {"anchor_usd": float(budget["anchor_usd"]), "anchor_at": anchor_at, "spent": spent, "balance": bal,
            "per_day": per_day, "days": len(by_day), "days_left": (bal / per_day) if per_day > 0 else None,
            "low": bal < float(budget.get("alert_below_usd", 1.0))}


def balance_line(b: dict | None) -> str:
    if not b:
        return "• 💳 크레딧 잔액: 기준점 없음 (config budget)"
    left = f"약 {b['days_left']:.0f}일" if b["days_left"] is not None else "계산 못 함(기록 없음)"
    return (f"• 💳 추정 잔액: {money(b['balance'])} ({b['anchor_at']:%m/%d %H:%M} 기준 {money(b['anchor_usd'])} - 이후 기록 "
            f"{money(b['spent'])}) · 하루 평균 {money(b['per_day'])}(최근 {b['days']}일) → 남은 일수 {left}"
            + (" ⚠️ $1 미만" if b["low"] else ""))


def judge_projection(entries: list[dict] | None = None, days: int = 7, now: datetime | None = None,
                     judge_model: str = "claude-haiku-5-5") -> dict:
    """최근 days 일 실제 기록으로 하루 평균: 지금 그대로 vs 판정 호출만 judge_model 단가로 다시 계산.
    {'days', 'write', 'judge', 'judge_as', 'before', 'after'} (하루 평균 USD)."""
    now = now or datetime.now(KST)
    entries = _entries() if entries is None else entries
    seen, write, judge, judge_as = set(), 0.0, 0.0, 0.0
    for e in entries:
        t = _ts(e)
        if t is None or t > now or (now - t).days >= days:
            continue
        seen.add(t.astimezone(KST).date())
        usd = float(e.get("usd") or 0)
        if e.get("purpose") in JUDGE_PURPOSES:
            judge += usd
            judge_as += cost(judge_model, int(e.get("input") or 0), int(e.get("output") or 0),
                             int(e.get("cache_write") or 0), int(e.get("cache_read") or 0))
        else:
            write += usd
    n = max(len(seen), 1)
    return {"days": len(seen), "write": write / n, "judge": judge / n, "judge_as": judge_as / n,
            "before": (write + judge) / n, "after": (write + judge_as) / n}


def should_alert(b: dict | None, today: date) -> bool:
    """잔액 부족 알림: 하루 한 번만."""
    if not b or not b["low"]:
        return False
    try:
        last = json.loads(ALERT_FILE.read_text(encoding="utf-8")).get("day")
    except (OSError, ValueError):
        last = None
    if last == today.isoformat():
        return False
    try:
        ALERT_FILE.parent.mkdir(parents=True, exist_ok=True)
        ALERT_FILE.write_text(json.dumps({"day": today.isoformat(), "balance": round(b["balance"], 4)}), encoding="utf-8")
    except OSError:
        pass
    return True


def report(budget: dict, days: int = 7, judge_model: str = "claude-haiku-5-5", now: datetime | None = None,
           entries: list[dict] | None = None) -> str:
    """`python -m kyungbun cost`: 기록(data/usage.jsonl)만으로 계산 - 모두 '기록 기준 예상치'."""
    now = now or datetime.now(KST)
    entries = _entries() if entries is None else entries
    out = [f"AI 비용 기록 ({now:%m/%d %H:%M}, 최근 {days}일, 기록 {len(entries)}건)"]
    by: dict[str, list] = {}
    seen = set()
    for e in entries:
        t = _ts(e)
        if t is None or t > now or (now - t).days >= days:
            continue
        seen.add(t.astimezone(KST).date())
        acc = by.setdefault(f"{e.get('purpose', '?')} [{e.get('model', '?')}]", [0, 0.0, 0, 0])
        acc[0] += 1
        acc[1] += float(e.get("usd") or 0)
        acc[2] += int(e.get("input") or 0) + int(e.get("cache_write") or 0) + int(e.get("cache_read") or 0)
        acc[3] += int(e.get("output") or 0)
    n = max(len(seen), 1)
    out.append(f"기록 있는 날: {len(seen)}일")
    for k, (c, usd, i, o) in sorted(by.items(), key=lambda x: -x[1][1]):
        out.append(f"- {k}: {c}회, 하루 평균 {money(usd / n)} (입력 {i // n:,} · 출력 {o // n:,} 토큰/일)")
    pj = judge_projection(entries, days, now, judge_model)
    out.append(f"하루 평균: 지금 {money(pj['before'])} (작성 {money(pj['write'])} + 판정 {money(pj['judge'])}) → "
               f"판정만 {judge_model} 단가로 {money(pj['after'])}")
    out.append(balance_line(balance(budget, now, entries)).lstrip("• "))
    return "\n".join(out)
