"""외부 데이터 수집기. 각 함수는 실패하면 예외를 던지고, collect.py 가 잡아서 기록합니다."""

import contextvars
import threading
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; kyungbun-bot/1.0)"}
TIMEOUT = 15
CONNECT, READ = 5, 10            # 요청마다 연결·읽기 제한 (12/13: 주간 미리보기 3분 초과)

# ---- 단계별 시간 예산 (12/13) ----
# run_budget 안에서 도는 요청은 남은 시간을 넘지 않는 timeout 을 쓰고, 예산이 끝나면 재시도·대기 없이 BudgetExceeded.
_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("deadline", default=None)


class BudgetExceeded(TimeoutError):
    pass


def time_left() -> float | None:
    d = _deadline.get()
    return None if d is None else d - time.monotonic()


def req_timeout(connect: float = CONNECT, read: float = READ) -> tuple[float, float]:
    """requests 의 (연결, 읽기) timeout. 예산 안이면 남은 시간으로 줄이고, 다 썼으면 예외."""
    left = time_left()
    if left is None:
        return (connect, read)
    if left <= 0.2:
        raise BudgetExceeded("시간 예산 초과")
    return (min(connect, left), min(read, left))


def sleep(seconds: float) -> None:
    """예산을 넘는 대기는 하지 않음 (재시도 대기용)."""
    left = time_left()
    if left is not None and left <= seconds:
        raise BudgetExceeded("시간 예산 초과 (재시도 대기 생략)")
    time.sleep(seconds)


def run_budget(fn, seconds: float, *args, **kwargs) -> tuple[bool, object]:
    """fn 을 시간 예산 안에서 실행 → (끝났나, 결과|예외). 예산을 넘기면 기다리지 않고 (False, None).
    별도 스레드(daemon)에서 돌고, 그 안의 요청·재시도는 남은 시간에 맞춰 스스로 멈춤. fn 은 공유 자료를 고치지 말고 값을 돌려줄 것."""
    ctx = contextvars.copy_context()
    box: dict = {}

    def target():
        def inner():
            _deadline.set(time.monotonic() + seconds)
            try:
                box["result"] = fn(*args, **kwargs)
            except BaseException as e:  # noqa: BLE001
                box["error"] = e
        ctx.run(inner)

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds + 2)
    if t.is_alive():
        return False, None
    if "error" in box:
        return True, box["error"]
    return True, box.get("result")


def get_json(url: str, params: dict | None = None) -> dict | list:
    r = requests.get(url, params=params, headers=UA, timeout=req_timeout())
    r.raise_for_status()
    return r.json()


def to_float(value) -> float | None:
    """'2,512.30' / '+1.2' / '-0.53%' / 12.3 / None -> float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).replace(",", "").replace("%", "").replace("+", "").strip()
    if s in ("", "-", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None
