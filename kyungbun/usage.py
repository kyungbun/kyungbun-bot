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
