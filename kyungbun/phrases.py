"""문구 검사 하나로 (2026-12-24 안정화, error_catalog 종류 G·H·I + 흐린 숫자·도메인 출처).

금지 표현은 phrases.yaml 에만 있다. check() 는 섹션을 가리지 않고 모든 줄에 모든 규칙을 적용한다
(전에는 한마디·헤드라인·체크포인트마다 검사가 따로라, 검사 안 하는 자리로 같은 표현이 옮겨 다녔음).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import checks, numuse

FILE = Path(__file__).with_name("phrases.yaml")
REPORTED = re.compile(r"^(?:습니다|다)?\s?[\"'”’]?(?:고|며|는|면서|라고|라며)")      # 남의 말을 옮긴 꼴: '볼 필요가 있|다고'
SKIP = re.compile(r"^(?:🧪 스냅샷 재현|⚠️ 정보 제공 목적)")


@dataclass(frozen=True)
class Rule:
    id: str
    cls: str
    rx: re.Pattern
    why: str
    quote_ok: bool = False
    drop: bool = False
    bullet_only: bool = False
    need: re.Pattern | None = None
    allow: re.Pattern | None = None
    owner: re.Pattern | None = None          # 숫자 바로 앞 이름이 이것일 때만 (numuse.owner)


@dataclass(frozen=True)
class Hit:
    rule: str
    cls: str
    word: str
    line: str
    why: str

    @property
    def text(self) -> str:
        return f"{self.why}: '{self.word}' ← '{self.line[:45]}'"


@lru_cache(maxsize=1)
def rules() -> dict[str, Rule]:
    raw = yaml.safe_load(FILE.read_text(encoding="utf-8"))["rules"]
    c = lambda p: re.compile(p) if p else None                                            # noqa: E731
    out = {r["id"]: Rule(r["id"], r["class"], re.compile(r["pattern"], re.I if r["id"] == "domain" else 0), r["why"],
                         bool(r.get("quote_ok")), bool(r.get("drop")), bool(r.get("bullet_only")), c(r.get("need")),
                         c(r.get("except")), c(r.get("owner"))) for r in raw}
    assert len(out) == len(raw), "phrases.yaml id 중복"
    return out


def regex(rule_id: str) -> re.Pattern:
    return rules()[rule_id].rx


def line_hits(line: str, only: tuple[str, ...] = ()) -> list[Hit]:
    st = line.strip()
    if not st or SKIP.match(st):
        return []
    flat, out = re.sub(r" {2,}", " ", st), []
    for r in rules().values():
        if (only and r.id not in only) or (r.need and not r.need.search(flat)) or (r.bullet_only and flat[0] not in "•·-"):
            continue
        for m in r.rx.finditer(flat):
            if r.quote_ok and REPORTED.match(flat[m.end():m.end() + 8]):
                continue
            if r.allow and r.allow.search(flat[max(0, m.start() - 3):m.end()]):
                continue
            if r.owner and not r.owner.search(numuse.owner(flat, m.start())):
                continue
            out.append(Hit(r.id, r.cls, m.group(0).strip(), st, r.why))
            break
    return out


def check(text: str, only: tuple[str, ...] = ()) -> list[Hit]:
    return [h for ln in (text or "").splitlines() for h in line_hits(ln, only)]


def fails(text: str, only: tuple[str, ...] = ()) -> list[str]:
    """❌ 규칙에 걸린 것만 (등급은 checks.CHECKS). ⚠️ 규칙은 invariants 를 거쳐 경고로 나감."""
    return list(dict.fromkeys(h.text for h in check(text, only) if checks.CHECKS[f"phrase.{h.rule}"].level == checks.FAIL))


def drop_lines(text: str) -> str:
    """drop 규칙에 걸린 줄은 통째로 지움 ('재료 확인 안 됨', '생략' 등)."""
    ids = tuple(r.id for r in rules().values() if r.drop)
    return "\n".join(ln for ln in text.splitlines() if not line_hits(ln, ids))
