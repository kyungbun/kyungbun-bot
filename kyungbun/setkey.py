"""nano 없이 .env 의 키를 바꾸는 입력 도우미.  사용: .venv/bin/python -m kyungbun setkey

입력한 값은 화면에 보이지 않고, 명령 기록(history)에도 남지 않습니다.
"""
from __future__ import annotations

import getpass
import os
import re
from pathlib import Path

from .config import ROOT

KEYS = [
    ("TELEGRAM_BOT_TOKEN", "텔레그램 봇 토큰 (BotFather)"),
    ("ANTHROPIC_API_KEY", "Claude API 키"),
    ("NAVER_CLIENT_ID", "네이버 API HUB Client ID"),
    ("NAVER_CLIENT_SECRET", "네이버 API HUB Client Secret"),
    ("DART_API_KEY", "DART 공시 키"),
    ("BLS_API_KEY", "BLS(미국 노동통계국) API 등록 키"),
]


def set_values(path: Path, values: dict[str, str]) -> None:
    """있는 줄은 값만 바꾸고, 없는 키는 맨 아래에 추가. 다른 줄과 주석은 그대로."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for key, value in values.items():
        line = f"{key}={value}"
        pattern = re.compile(rf"^{re.escape(key)}=.*$", re.M)
        if pattern.search(text):
            text = pattern.sub(lambda _: line, text, count=1)
        else:
            text = text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)


def main(path: Path = ROOT / ".env", ask=getpass.getpass, say=print) -> dict[str, str]:
    say("바꿀 키만 붙여넣고 Enter, 그대로 둘 키는 그냥 Enter 를 누르세요.")
    say("(붙여넣기: PowerShell 창에서 마우스 오른쪽 클릭. 입력한 글자는 보안상 화면에 안 보입니다.)\n")
    values = {}
    for key, label in KEYS:
        v = ask(f"{label} [{key}]: ").strip().strip('"').strip("'")
        if v:
            values[key] = v
    if values:
        set_values(path, values)
        say("\n✅ 저장했습니다: " + ", ".join(f"{k} (끝 4자리 …{v[-4:]})" for k, v in values.items()))
        say("이제  systemctl restart kyungbun  으로 재시작하세요.")
    else:
        say("\n바뀐 것이 없습니다.")
    return values
