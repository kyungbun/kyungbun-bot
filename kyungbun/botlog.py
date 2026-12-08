"""봇 로그 파일(data/logs/bot.log)과 /log 명령용 필터.

- setup_file_log: 봇 실행 때 로그를 파일에도 남김 (1MB × 4개 돌려 쓰기)
- recent: 최근 N분 줄 중 시작·중지·수정·오류만, 키·토큰은 가림
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import DATA_DIR

LOG_FILE = DATA_DIR / "logs" / "bot.log"
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
# 시작·중지·수정·오류 줄
KEEP = re.compile(r"ERROR|CRITICAL|WARNING|Traceback|Exception|bot start|bot stop|출근|퇴근|restart|재시작|"
                  r"revise|수정|publish failed|발송 실패|deploy|배포|shutdown|Application started|stopping", re.I)
SECRET_PATTERNS = [
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"),                     # 텔레그램 봇 토큰
    re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"),                            # Anthropic 키
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._-]{12,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|crtfc_key|password)[\"']?\s*[=:]\s*[\"']?)[^\s&\"',]{6,}"),
]
MAX_MINUTES = 24 * 60


def setup_file_log(path: Path = LOG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter(FORMAT))
    logging.getLogger().addHandler(h)


def mask(line: str, env: dict | None = None) -> str:
    """키·토큰 가리기: 알려진 형식 + 환경변수 중 *_KEY/_TOKEN/_SECRET/_PASSWORD 값."""
    env = os.environ if env is None else env
    for k, v in env.items():
        if v and len(v) >= 8 and re.search(r"(KEY|TOKEN|SECRET|PASSWORD)$", k):
            line = line.replace(v, "***")
    for p in SECRET_PATTERNS:
        line = p.sub(lambda m: (m.group(1) if m.groups() else "") + "***", line)
    return line


def recent(minutes: int, now: datetime, path: Path = LOG_FILE, env: dict | None = None) -> list[str]:
    """최근 minutes 분 로그 중 시작·중지·수정·오류 줄 (Traceback 은 이어지는 줄까지 최대 6줄)."""
    minutes = max(1, min(int(minutes), MAX_MINUTES))
    since = (now - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    files = [p for p in (path.with_name(path.name + ".1"), path) if p.exists()]
    out, in_window, tb_left = [], False, 0
    for f in files:
        for raw in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = STAMP.match(raw)
            if m:
                in_window = m.group(1) >= since
                tb_left = 0
                if in_window and KEEP.search(raw):
                    out.append(mask(raw, env))
                    tb_left = 6 if "Traceback" in raw or "ERROR" in raw else 0
            elif in_window and tb_left > 0 and raw.strip():       # 오류의 이어지는 줄(Traceback)
                out.append("    " + mask(raw.strip(), env))
                tb_left -= 1
    return out
