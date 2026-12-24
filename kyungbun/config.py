from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("KYUNGBUN_DATA_DIR") or ROOT / "data")      # 배포 전 audit 이 임시 폴더의 새 코드로 서버 데이터를 읽을 때만 바꿈
ASSETS_DIR = ROOT / "assets"

KINDS = ("morning", "early", "midday", "closing", "weekly")          # 국내 채널 (config.yaml briefings)
US_KINDS = ("us_close", "us_pre", "us_weekly")                                     # 미국 채널 (config.yaml us.briefings)
ALL_KINDS = KINDS + US_KINDS
KIND_LABEL = {"morning": "아침 브리핑", "early": "오전 장 시황 브리핑(10:00)", "midday": "오전장 브리핑(12:30)", "closing": "마감시황",
              "weekly": "일요일 주간 브리핑", "flash": "지표 속보",
              "us_close": "미국장 마감 브리핑", "us_pre": "미국장 프리뷰", "us_weekly": "미국 주간 브리핑",
              "us_earn": "미국 빅테크 실적 속보"}
DEFAULT_TIMES = {"morning": ("07:45", "08:30"), "early": ("10:00", "10:30"), "midday": ("12:30", "13:00"),
                 "closing": ("16:00", "17:30"), "weekly": ("21:00", "22:30"),
                 "us_close": ("06:30", "07:35"), "us_pre": ("08:45", "09:20"),
                 "us_weekly": ("10:00", "11:30")}
US_DEFAULT_TZ = {"us_close": "Asia/Seoul", "us_pre": "America/New_York", "us_weekly": "Asia/Seoul"}
MARKET_FLAG = {"kr": "🇰🇷", "us": "🇺🇸"}


def market_of(kind: str) -> str:
    """브리핑 종류의 시장: 미국 종류·미국 속보는 'us', 나머지(국내 브리핑·지표 속보·국내 속보)는 'kr'."""
    return "us" if kind in US_KINDS or kind in ("us_alert", "us_earn") else "kr"


def _parse_hm(value: str) -> time:
    h, m = str(value).split(":")
    return time(int(h), int(m))


@dataclass
class BriefingSchedule:
    collect: time
    deadline: time
    auto_publish_on_timeout: bool
    tz: ZoneInfo | None = None       # None = 설정 기본 시간대(한국). 미국 프리뷰는 뉴욕 시간으로 예약 (서머타임 자동)


@dataclass
class Settings:
    tz: ZoneInfo
    briefings: dict[str, BriefingSchedule]
    alerts: dict
    mood_threshold_pct: float
    claude_model: str
    claude_effort: str
    news: dict
    dart: dict
    extra_holidays: list[str]
    telegram_token: str = ""
    admin_chat_id: int | None = None
    channel_kr: str = ""
    anthropic_api_key: str = ""
    dart_api_key: str = ""
    naver_client_id: str = ""
    naver_client_secret: str = ""
    bls_api_key: str = ""     # BLS 무료 등록 키 (없으면 하루 25회, 있으면 500회)
    raw: dict = field(default_factory=dict)
    claude_judge_model: str = "claude-haiku-5-5"
    channel_us: str = ""                       # .env CHANNEL_US (data/channels.json 의 us 값이 있으면 그게 우선)
    us: dict = field(default_factory=dict)     # config.yaml us: 블록 (알림·관심 종목·업종·뉴스·휴장일)


def load_settings(config_path: Path | None = None) -> Settings:
    load_dotenv(ROOT / ".env")
    path = config_path or ROOT / "config.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    briefings = {}
    for kind in KINDS:
        b = cfg.get("briefings", {}).get(kind, {})
        briefings[kind] = BriefingSchedule(
            collect=_parse_hm(b.get("collect", DEFAULT_TIMES[kind][0])),
            deadline=_parse_hm(b.get("deadline", DEFAULT_TIMES[kind][1])),
            auto_publish_on_timeout=bool(b.get("auto_publish_on_timeout", False)),
        )

    us_cfg = cfg.get("us", {}) or {}
    for kind in US_KINDS:
        b = (us_cfg.get("briefings") or {}).get(kind)
        if b is None:                      # us 블록이 없으면 미국 브리핑 일정 없음
            continue
        briefings[kind] = BriefingSchedule(
            collect=_parse_hm(b.get("collect", DEFAULT_TIMES[kind][0])),
            deadline=_parse_hm(b.get("deadline", DEFAULT_TIMES[kind][1])),
            auto_publish_on_timeout=bool(b.get("auto_publish_on_timeout", False)),
            tz=ZoneInfo(str(b.get("tz") or US_DEFAULT_TZ[kind])),
        )

    admin = os.getenv("ADMIN_CHAT_ID", "").strip()
    return Settings(
        tz=ZoneInfo(cfg.get("timezone", "Asia/Seoul")),
        briefings=briefings,
        alerts=cfg.get("alerts", {}) or {},
        mood_threshold_pct=float(cfg.get("mood_threshold_pct", 0.3)),
        claude_model=cfg.get("claude", {}).get("model", "claude-sonnet-5-5"),
        claude_effort=cfg.get("claude", {}).get("effort", "medium"),
        claude_judge_model=cfg.get("claude", {}).get("judge_model") or cfg.get("claude", {}).get("model", "claude-sonnet-5-5"),
        news=cfg.get("news", {}) or {},
        dart=cfg.get("dart", {}) or {},
        extra_holidays=[str(d) for d in cfg.get("extra_holidays", []) or []],
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        admin_chat_id=int(admin) if admin.lstrip("-").isdigit() else None,
        channel_kr=os.getenv("CHANNEL_KR", "").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        dart_api_key=os.getenv("DART_API_KEY", "").strip(),
        naver_client_id=os.getenv("NAVER_CLIENT_ID", "").strip(),
        naver_client_secret=os.getenv("NAVER_CLIENT_SECRET", "").strip(),
        bls_api_key=os.getenv("BLS_API_KEY", "").strip(),
        channel_us=os.getenv("CHANNEL_US", "").strip(),
        us=us_cfg,
        raw=cfg,
    )
