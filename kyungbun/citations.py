"""브리핑 줄별 출처 기록 (/sources, '📎 출처 보기').

본문 줄마다, 그 줄에 쓰인 기사(언론사·제목·발행·수집 시각·링크)를 스냅샷 기사 목록에서 찾아 기록합니다.
- 줄에 언론사 이름이 있고 기사 제목 단어가 1개 이상 겹치면 그 기사 (같은 언론사가 여럿이면 가장 많이 겹치는 것)
- 언론사 이름이 없어도 제목 단어가 3개 이상·절반 이상 겹치면 그 기사
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta

STALE_HOURS = 24
TOKEN = re.compile(r"[가-힣A-Za-z0-9]{2,}")
STOP = {"특징주", "종합", "속보", "단독", "오늘", "주가", "증시", "마감", "코스피", "코스닥", "상승", "하락"}


def _tokens(title: str) -> set[str]:
    return {t for t in TOKEN.findall(title or "") if t not in STOP and not t.isdigit()}


def articles(snap: dict) -> list[dict]:
    """스냅샷에서 브리핑에 쓰일 수 있는 기사·공시 목록 (같은 모양으로)."""
    as_of = snap.get("as_of_ts")
    out = []
    for n in (snap.get("news") or []) + (snap.get("releases_news") or []):
        out.append({"source": n.get("source", ""), "title": n.get("title", ""), "link": n.get("link", ""),
                    "published_ts": n.get("published_ts"), "collected_ts": n.get("collected_ts") or as_of})
    for v in snap.get("expert_views") or []:
        out.append({"source": v.get("source", ""), "title": v.get("headline", ""),
                    "link": v.get("verified_url") or v.get("link", ""), "published_ts": v.get("published_ts"),
                    "collected_ts": v.get("collected_ts") or as_of,
                    "extra": f"{v.get('firm', '')} {v.get('name', '')}".strip()})
    for x in snap.get("disclosures") or []:
        out.append({"source": "DART", "title": f"{x.get('company', '')} {x.get('title', '')}".strip(),
                    "link": x.get("link", ""), "published_ts": None, "collected_ts": as_of,
                    "date": x.get("date")})
    return [a for a in out if a["title"]]


def _score(line: str, a: dict) -> int:
    toks = _tokens(a["title"]) | ({a["extra"].split()[-1]} if a.get("extra") else set())
    hit = sum(t in line for t in toks)
    has_source = bool(a["source"]) and (f"({a['source']}" in line or a["source"] in line)
    if a["source"] == "DART":
        has_source = bool(re.search(r"공시|DART", line)) or hit >= 2
    if has_source and hit >= 1:
        return 100 + hit
    if hit >= 3 and hit * 2 >= len(toks):
        return hit
    return 0


def match(text: str, snap: dict | None) -> list[dict]:
    """본문 줄마다 쓰인 기사 → [{'line', 'source', 'title', 'published_ts', 'collected_ts', 'link'}]."""
    if not snap:
        return []
    arts = articles(snap)
    out = []
    for line in text.splitlines():
        st = line.strip()
        if len(st) < 6:
            continue
        best = max(arts, key=lambda a: _score(st, a), default=None)
        if best and _score(st, best) > 0:
            out.append({"line": st.lstrip("•·- ").strip()[:60], **{k: best.get(k) for k in
                        ("source", "title", "published_ts", "collected_ts", "link", "date")}})
    return out


def _fmt_ts(ts, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%m/%d %H:%M") if ts else "?"


def render(rows: list[dict], created_at: datetime, tz, header: str) -> str:
    """텔레그램 HTML: '• 본문 줄 일부 → 언론사 | 제목 | 발행 12/09 14:32 | 수집 15:58 | 링크'."""
    e = html.escape
    lines = [f"<b>{e(header)}</b>"]
    if not rows:
        lines.append("이 브리핑에 기사·공시 출처로 맞춘 줄이 없습니다.")
        return "\n".join(lines)
    for r in rows:
        pub = r.get("published_ts")
        if pub:
            published = _fmt_ts(pub, tz)
            stale = created_at.timestamp() - pub > STALE_HOURS * 3600
        elif r.get("date"):
            d = str(r["date"])
            published = f"{d[4:6]}/{d[6:8]} (공시일)"
            stale = (created_at.date() - datetime.strptime(d, "%Y%m%d").date()) > timedelta(days=1)
        else:
            published, stale = "?", False
        link = f'<a href="{e(r["link"], quote=True)}">링크</a>' if r.get("link") else "링크 없음"
        lines.append(f"• {e(r['line'])} → {e(r.get('source') or '?')} | {e(r.get('title') or '')} | "
                     f"발행 {published}{' ⚠️24시간 넘음' if stale else ''} | 수집 {_fmt_ts(r.get('collected_ts'), tz)[6:]} | {link}")
    return "\n".join(lines)
