"""그날 저장된 스냅샷으로 브리핑을 새 코드로 다시 만들어 '수정 전/후'를 비교합니다.

  python -m kyungbun regen 2026-12-07            # 아침·10시·12시30분·마감 4개, 관리자 DM 으로 비교 전송
  python -m kyungbun regen 2026-12-07 --no-dm    # 화면에만 출력
  python -m kyungbun regen 2026-12-07 --no-ai    # AI 없이 숫자만 (비용 0)

- 수정 전: data/drafts.json 에 남은 그날 초안(발송본 우선)
- 수정 후: 같은 스냅샷에 새 후처리(upgrade)를 적용하고 새 작성 규칙으로 다시 씀
  · 일정(경제지표·FOMC·실적)과 지난주 성적표는 고친 계산으로 다시 받아옴 (그날 시점까지만)
  · 10년물 bp, 48시간·상대 날짜 기사 필터, 수급 4주체 검증, 아침 전일 종가 기준 통일
- 결과는 data/regen/ 에도 저장. 채널에는 절대 보내지 않습니다.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import freshness, remarks, state, validate
from .config import DATA_DIR, KIND_LABEL
from .mood import pick_mood
from .sources import naver, yahoo

KINDS4 = ("morning", "early", "midday", "closing")
OUT = DATA_DIR / "regen"


def _as_of(snap: dict, tz) -> datetime:
    return datetime.strptime(snap["as_of"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)


def find_drafts(day: date, path: Path | None = None) -> dict[str, dict]:
    """그날 종류별 초안 하나씩 (발송본 > 최신)."""
    p = path or DATA_DIR / "drafts.json"
    raw = json.loads(p.read_text(encoding="utf-8") or "{}") if p.exists() else {}
    best: dict[str, dict] = {}
    for d in raw.values():
        if not str(d.get("created_at", "")).startswith(day.isoformat()) or d.get("kind") not in KINDS4:
            continue
        cur = best.get(d["kind"])
        rank = (d.get("status") == "published", d.get("created_at", ""))
        if not cur or rank > (cur.get("status") == "published", cur.get("created_at", "")):
            best[d["kind"]] = d
    return best


def find_snapshot(day: date, kind: str, draft: dict | None) -> Path | None:
    if draft and draft.get("snapshot_path") and Path(draft["snapshot_path"]).exists():
        return Path(draft["snapshot_path"])
    found = sorted((DATA_DIR / "snapshots").glob(f"{day.isoformat()}*_{kind}.json"))
    return found[-1] if found else None


def upgrade(snap: dict, settings, prev_close: dict | None = None, refetch: bool = True) -> dict:
    """예전 스냅샷에 새 코드의 후처리를 적용 (0-1~0-6)."""
    from .collect import _calendar  # 순환 import 방지

    snap = json.loads(json.dumps(snap))
    now = _as_of(snap, settings.tz)
    snap["as_of_ts"] = now.timestamp()
    snap.setdefault("warnings", [])
    errors = snap.setdefault("errors", [])
    # 0-4 금리 bp
    for r in snap.get("global_markets") or []:
        if r.get("symbol") in yahoo.RATE_SYMBOLS and r.get("change") is not None:
            r["change_bp"], r["change_pct"] = round(r["change"] * 100, 1), None
            r["name"] = r["name"].replace("(%)", "")
    # 0-5 기사 필터
    for key in ("news", "expert_views"):
        if key in snap:
            snap[key] = [r for r in snap[key] if freshness.keep(r, now.timestamp())]
    if snap.get("expert_views") and snap.get("kr_indexes"):
        kospi = next((r.get("change_pct") for r in snap["kr_indexes"] if r.get("code") == "KOSPI"), None)
        snap["expert_views"], w = freshness.drop_contradicting(snap["expert_views"], kospi)
        snap["warnings"] += w
    # 0-2 아침 전일 종가 기준
    if prev_close:
        for key in ("kr_indexes", "fx"):
            if snap.get(key):
                snap["warnings"] += state.apply_prev_close(snap[key], prev_close)
    # 0-3 수급
    if snap.get("investor_flows"):
        notes = []
        for code, f in snap["investor_flows"].items():
            c = naver.check_flows(f)
            if c["warning"]:
                snap["warnings"].append(f"{code} 수급: {c['warning']}")
            if c["note"]:
                notes.append(f"{code} {c['note']}")
        snap["flow_notes"] = notes
    if refetch and snap["kind"] == "morning":
        today = now.date()
        # 0-6 일정 다시 계산
        if snap.get("week_start"):
            snap["this_week_events"] = _calendar(settings, errors, today, today + timedelta(days=6 - today.weekday()))
            todays = [d for d in snap["this_week_events"] if d["date"] == today.isoformat()]
            # 0-1 지난주 성적표: 날짜 기준, 같은 스냅샷 시세, 그날 아침까지만
            live = {r["symbol"]: r["price"] for r in snap.get("global_markets") or [] if r.get("price") is not None}
            wk, errs = yahoo.weekly(yahoo.WEEKLY_SYMBOLS, live=live, today=today, until=today - timedelta(days=1))
            errors += errs
            if wk:
                snap["last_week"] = wk
        else:
            todays = _calendar(settings, errors, today, today)
        snap["today_events"] = todays[0]["items"] if todays else []
    return snap


def morning_prev_close(snap: dict, day: date) -> dict:
    prev = state.prev_close_from_indexes(snap.get("kr_previous_close") or [], day)
    prev.update({r["symbol"]: r["prev_close"] for r in snap.get("global_markets") or []
                 if r.get("symbol") == yahoo.FX_SYMBOL[0] and r.get("prev_close")})
    return prev


def run(settings, day: date, writer, dm: bool = True, refetch: bool = True, say=print) -> list[dict]:
    drafts = find_drafts(day)
    results, prev = [], None
    # 다시 쓰는 동안 '최근 한마디' 기록을 건드리지 않도록 임시 파일 사용
    real_file = remarks.FILE
    with tempfile.TemporaryDirectory() as tmp:
        tmp_file = Path(tmp) / "recent.json"
        if real_file.exists():
            tmp_file.write_text(real_file.read_text(encoding="utf-8"), encoding="utf-8")
        remarks.FILE = tmp_file
        try:
            for kind in KINDS4:
                d = drafts.get(kind)
                sp = find_snapshot(day, kind, d)
                if not sp:
                    say(f"[{kind}] 그날 스냅샷이 없어 건너뜀")
                    continue
                old = json.loads(sp.read_text(encoding="utf-8"))
                if kind == "morning":
                    prev = morning_prev_close(old, day)
                snap = upgrade(old, settings, prev if kind != "morning" else None, refetch)
                mood = pick_mood(snap, settings.mood_threshold_pct)
                after = writer.write(snap, mood)
                before = (d or {}).get("text", "")
                res = {"kind": kind, "before": before, "after": after,
                       "before_checks": validate.check(before, snap) if before else ["(그날 초안 없음)"],
                       "after_checks": validate.check(after, snap)}
                results.append(res)
                OUT.mkdir(parents=True, exist_ok=True)
                (OUT / f"{day.isoformat()}_{kind}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1),
                                                                    encoding="utf-8")
                say(format_result(res))
        finally:
            remarks.FILE = real_file
    if dm and results and settings.telegram_token and settings.admin_chat_id:
        asyncio.run(_dm(settings, day, results))
        say("관리자 DM 으로 비교 결과를 보냈습니다.")
    return results


def _checks(label: str, checks: list[str]) -> str:
    if not checks:
        return f"{label}: ✅ 검증 통과"
    return f"{label}: 🚫 검증 실패 {len(checks)}건\n" + "\n".join(f" - {c}" for c in checks[:10])


def format_result(r: dict) -> str:
    bar = "=" * 30
    return (f"\n{bar}\n{KIND_LABEL[r['kind']]}\n{bar}\n[수정 전]\n{r['before'] or '(없음)'}\n\n"
            f"{_checks('수정 전', r['before_checks'])}\n\n[수정 후]\n{r['after']}\n\n{_checks('수정 후', r['after_checks'])}\n")


async def _dm(settings, day: date, results: list[dict]):
    from telegram import Bot

    def cut(t: str) -> str:
        return t if len(t) <= 4000 else t[:3990] + "…"

    async with Bot(settings.telegram_token) as bot:
        await bot.send_message(settings.admin_chat_id, f"🔁 {day.isoformat()} 브리핑 재생성 비교 ({len(results)}건). "
                                                       f"채널에는 보내지 않았습니다.")
        for r in results:
            label = KIND_LABEL[r["kind"]]
            await bot.send_message(settings.admin_chat_id, cut(f"⬅️ [수정 전] {label}\n\n{r['before'] or '(없음)'}"))
            await bot.send_message(settings.admin_chat_id, cut(f"➡️ [수정 후] {label}\n\n{r['after']}"))
            await bot.send_message(settings.admin_chat_id,
                                   cut(_checks("수정 전", r["before_checks"]) + "\n\n" + _checks("수정 후", r["after_checks"])))
