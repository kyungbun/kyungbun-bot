"""/log: 최근 N분, 시작·중지·수정·오류 줄만, 키·토큰 가림. 로그 줄·토큰은 모두 [임의] (실제 키 아님)."""
from datetime import datetime

from kyungbun import botlog

FAKE_TG = "123456789:AAFakeTokenFakeTokenFakeTokenFake12345"   # [임의] 형식만 흉내
FAKE_ANT = "sk-ant-fakefakefakefake1234"                       # [임의]


def test_recent_filters_and_masks(tmp_path):
    f = tmp_path / "bot.log"
    f.write_text("\n".join([
        "2026-12-08 15:00:00,001 INFO kyungbun.bot: bot start (pid 11)",                       # 범위 밖
        "2026-12-08 16:05:00,001 INFO kyungbun.bot: alert check 16:05 KOSPI 2.0",              # 거름
        "2026-12-08 16:09:30,001 WARNING kyungbun.bot: bot stop (pid 11, 작성 중: revise)",
        f"2026-12-08 16:10:00,001 INFO httpx: POST https://api.telegram.org/bot{FAKE_TG}/getUpdates",  # 거름
        "2026-12-08 16:10:05,001 INFO kyungbun.bot: revise start #abcd1234 v1",
        f"2026-12-08 16:10:06,001 ERROR kyungbun.bot: publish failed key={FAKE_ANT}",
        "Traceback (most recent call last):",
        '  File "x.py", line 1, in <module>',
        f"RuntimeError: token {FAKE_TG}",
        "2026-12-08 16:11:00,001 INFO kyungbun.bot: bot start (pid 12)",
    ]), encoding="utf-8")
    out = botlog.recent(30, datetime(2026, 12, 8, 16, 20), f, env={"ANTHROPIC_API_KEY": FAKE_ANT})
    text = "\n".join(out)
    assert "pid 11)" not in text.split("bot stop")[0]          # 15:00 시작 줄은 30분 밖
    assert "bot stop" in text and "revise start" in text and "bot start (pid 12)" in text
    assert "alert check" not in text and "getUpdates" not in text
    assert "publish failed" in text and "Traceback" in text and "RuntimeError" in text
    assert FAKE_ANT not in text and FAKE_TG not in text and "***" in text


def test_minutes_clamped(tmp_path):
    assert botlog.recent(0, datetime(2026, 12, 8, 16, 0), tmp_path / "none.log") == []
