"""출처 등급 (2027-01-01 정비 [E]). 목록은 config.yaml 의 news.major_sources·excluded_sources 하나뿐이고, 모든 섹션이 이 두 함수만 씀."""
from __future__ import annotations

import re
from functools import lru_cache


@lru_cache(maxsize=1)
def _lists() -> tuple[list[str], dict]:
    import yaml
    from ..config import ROOT
    c = (yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("news") or {}
    return list(c.get("major_sources") or []), dict(c.get("excluded_sources") or {})


def major_sources() -> list[str]:
    return _lists()[0]


def is_major(src: str, major: list[str] | None = None) -> bool:
    """통신사·주요 일간·경제지·방송, 해외 통신사·주요지. 제외 매체면 이름이 겹쳐도 아님 ('스포츠동아')."""
    s = (src or "").strip()
    major = major_sources() if major is None else major
    return bool(s) and not excluded_source(s) and any(m and (m == s or (len(m) >= 3 and m.lower() in s.lower()) or s.startswith(m + " ")) for m in major)


def excluded_source(src: str, url: str = "", title: str = "") -> str:
    """제외 매체면 사유, 아니면 ''."""
    name, where = (src or "").strip(), f"{src or ''} {url or ''}".lower()
    for kind, c in _lists()[1].items():
        hit = any(name == n[1:] if n.startswith("=") else n.lower() in name.lower() for n in c.get("names") or []) \
            or any(re.search(r"(?<![a-z])" + re.escape(d.lower()), where) for d in c.get("domains") or [])
        if hit and not (c.get("unless_topic") and re.search(c["unless_topic"], title or "")):
            return f"제외 매체({kind}): {name or url}"
    return ""
