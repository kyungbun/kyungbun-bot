import asyncio
from datetime import date
from types import SimpleNamespace

from kyungbun import usage


def resp(model="claude-sonnet-5-5", inp=10_000, out=2_000, cw=0, cr=0):
    return SimpleNamespace(model=model, usage=SimpleNamespace(
        input_tokens=inp, output_tokens=out, cache_creation_input_tokens=cw, cache_read_input_tokens=cr))


def test_cost_by_model():
    assert abs(usage.cost("claude-sonnet-5-5", 10_000, 2_000) - 0.04) < 1e-9          # 0.02 + 0.02
    assert abs(usage.cost("claude-sonnet-5-5", 0, 0, 1_000_000, 1_000_000) - 2.6) < 1e-9
    assert abs(usage.cost("claude-opus-5-5", 1_000_000, 0) - 4.0) < 1e-9
    assert usage._price("claude-sonnet-5")[0] == (2.0, 10.0, 0.20)                   # 5-5 와 구분


def test_meter_collects_through_threads_and_file_totals():
    m = usage.Meter()

    async def run():
        with usage.metering(m):
            await asyncio.to_thread(usage.record, "작성 morning", resp())
            usage.record("전문가 판정", resp(inp=1000, out=100))
    asyncio.run(run())
    usage.record("밖", resp())                       # Meter 밖 호출은 이번 실행에 안 들어감
    assert m.calls == 2 and m.tokens == 13_100
    assert m.line() == "💰 이번 실행: 약 $0.04 (토큰 13,100개)"
    t = usage.totals()
    assert t["day"][1] == 3 and abs(t["day"][0] - (0.04 * 2 + 0.003)) < 1e-6
    assert t["month"][1] == 3
    assert usage.totals(date(2000, 1, 1))["day"] == (0.0, 0, 0)
    assert usage.Meter().line() == "💰 이번 실행: $0 (AI 호출 없음)"
    assert usage.money(0.004) == "$0.004"


def test_unknown_model_marked():
    e = usage.record("x", resp(model="claude-new-9"))
    assert e["unknown_price"] and e["usd"] > 0
