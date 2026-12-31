"""그날 저장된 스냅샷으로 브리핑을 새 코드로 다시 만들어 '수정 전/후'를 비교합니다.

  python -m kyungbun regen 2026-12-07            # 아침·10시·12시30분·마감 4개, 비교 보고서 파일 1개를 관리자 DM 으로
  python -m kyungbun regen 2026-12-07 --no-dm    # 화면에만 출력
  python -m kyungbun regen 2026-12-07 --no-ai    # AI 없이 숫자만 (비용 0)

- 수정 전: data/drafts.json 에 남은 그날 초안(발송본 우선)
- 수정 후: 같은 스냅샷에 새 후처리(upgrade)를 적용하고 새 작성 규칙으로 다시 씀
  · 일정(경제지표·FOMC·실적)과 지난주 성적표는 고친 계산으로 다시 받아옴 (그날 시점까지만)
  · 10년물 bp, 48시간·상대 날짜 기사 필터, 수급 4주체 검증, 아침 전일 종가 기준 통일
- 전문가 기사는 원문을 다시 열어 실제 발행일·발언 문장을 확인하고, 검색 날짜와 함께 보고서에 남깁니다.
- 결과는 data/regen/날짜_regen_report.txt 에도 저장. 채널에는 절대 보내지 않습니다.
"""
from __future__ import annotations

import asyncio
import re
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import freshness, newsclean, relevance, remarks, state, streaks, usage, validate
from .config import DATA_DIR, KIND_LABEL
from .mood import pick_mood
from .sources import experts, naver, yahoo

KINDS4 = ("morning", "early", "midday", "closing")
OUT = DATA_DIR / "regen"


def _as_of(snap: dict, tz) -> datetime:
    return datetime.strptime(snap["as_of"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)


def find_drafts(day: date, path: Path | None = None, kinds=KINDS4) -> dict[str, dict]:
    """그날 종류별 초안 하나씩 (발송본 > 최신)."""
    p = path or DATA_DIR / "drafts.json"
    raw = json.loads(p.read_text(encoding="utf-8") or "{}") if p.exists() else {}
    best: dict[str, dict] = {}
    for d in raw.values():
        if not str(d.get("created_at", "")).startswith(day.isoformat()) or d.get("kind") not in kinds:
            continue
        cur = best.get(d["kind"])
        rank = (d.get("status") == "published", d.get("created_at", ""))
        if not cur or rank > (cur.get("status") == "published", cur.get("created_at", "")):
            best[d["kind"]] = d
    return best


def _snap_minutes(p: Path) -> int | None:
    """'2026-12-07_0745_morning.json' → 7*60+45."""
    try:
        hm = p.name.split("_")[1]
        return int(hm[:2]) * 60 + int(hm[2:4])
    except (IndexError, ValueError):
        return None


def snapshot_candidates(day: date, kind: str, folder: Path | None = None) -> list[Path]:
    """그날 그 종류 스냅샷 전부 (data/snapshots/ 바로 아래만. 테스트 실행분 data/snapshots/test/ 는 제외)."""
    return sorted((folder or DATA_DIR / "snapshots").glob(f"{day.isoformat()}_*_{kind}.json"))


def find_snapshot(day: date, kind: str, draft: dict | None, folder: Path | None = None,
                  settings=None, drafts_file: Path | None = None) -> Path | None:
    """그날 그 시간대 스냅샷 하나.
    1) 초안이 가리키는 스냅샷  2) 그날 채널로 나간 초안의 스냅샷  3) 정해진 수집 시각(아침 07:45)에 가장 가까운 것.
    예전 코드는 밤에 /run 으로 돌린 것도 같은 폴더에 저장했기 때문에 '마지막 파일'을 고르면 안 됨
    (12/7 재현이 23:23 데이터를 07:45 라벨로 보여줄 수 있었음)."""
    if draft and draft.get("snapshot_path") and Path(draft["snapshot_path"]).exists():
        return Path(draft["snapshot_path"])
    found = snapshot_candidates(day, kind, folder)
    if not found:
        return None
    if drafts_file is None and folder is not None:
        drafts_file = folder.parent / "drafts.json"       # data/snapshots → data/drafts.json
    sent = find_drafts(day, drafts_file, (kind,)).get(kind)
    if sent and sent.get("status") == "published":
        sp = Path(sent.get("snapshot_path") or "")
        if sp.name in {f.name for f in found}:
            return next(f for f in found if f.name == sp.name)
    from .config import DEFAULT_TIMES, _parse_hm
    target = settings.briefings[kind].collect if settings and kind in settings.briefings else _parse_hm(DEFAULT_TIMES[kind][0])
    sc = settings.briefings.get(kind) if settings else None
    if sc is not None and getattr(sc, "tz", None) is not None:      # 미국 프리뷰: 뉴욕 08:45 → 그날 한국 시각(스냅샷 파일 이름 기준)
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo as _Z
        target = _dt.combine(day, target, sc.tz).astimezone(_Z("Asia/Seoul")).time()
    goal = target.hour * 60 + target.minute
    return min(found, key=lambda f: (abs((_snap_minutes(f) if _snap_minutes(f) is not None else 9999) - goal), f.name))


def upgrade(snap: dict, settings, prev_close: dict | None = None, refetch: bool = True,
            snap_dir: Path | None = None) -> dict:
    """예전 스냅샷에 새 코드의 후처리를 적용 (0-1~0-6)."""

    snap = json.loads(json.dumps(snap))
    now = _as_of(snap, settings.tz)
    snap["as_of_ts"] = now.timestamp()
    snap.setdefault("warnings", [])
    errors = snap.setdefault("errors", [])
    for r in (snap.get("global_markets") or []) + (snap.get("us_futures") or []):   # 나스닥 종합과 혼동 방지
        if r.get("symbol") == "NQ=F":
            r["name"] = "나스닥100 선물"
    # 0-4 금리 bp
    for r in snap.get("global_markets") or []:
        if r.get("symbol") in yahoo.RATE_SYMBOLS and r.get("change") is not None:
            r["change_bp"], r["change_pct"] = round(r["change"] * 100, 1), None
            if r.get("price") is not None:
                r["price"] = round(r["price"], 2)                 # 12/14 [D] 금리 소수 둘째 자리
            r["name"] = r["name"].replace("(%)", "")
    # 0-5 기사 필터 (뉴스) - 빠진 기사는 보고서에 남김
    if "news" in snap:
        kept, snap["news_audit"] = [], []
        for r in snap["news"]:
            if freshness.keep(r, now.timestamp()):
                kept.append(r)
            else:
                snap["news_audit"].append(f"제외: {r.get('title', '')} ({r.get('source', '')}, 발행 {_fmt_ts(r.get('published_ts'), settings.tz)})")
        snap["news"] = kept
    newsclean.clean(snap)
    # 전문가: 원문을 열어 실제 발행일·발언 문장 확인 (5·6·7)
    if "expert_views" in snap:
        max_age = 16 if snap["kind"] == "morning" else 6
        snap["expert_views"], snap["expert_audit"] = audit_experts(snap["expert_views"], now.timestamp(), max_age,
                                                                    settings.tz, refetch)
    if snap.get("expert_views") and snap["kind"] == "morning":           # 5: 오늘 시장과 관련 없는 코멘트 제외
        snap["expert_views"], audit = relevance.filter_views(snap["expert_views"], snap)
        snap.setdefault("expert_audit", []).extend(audit)
    if snap.get("expert_views") and snap.get("kr_indexes"):
        kospi = next((r.get("change_pct") for r in snap["kr_indexes"] if r.get("code") == "KOSPI"), None)
        snap["review_notes"] = freshness.direction_warnings(snap["expert_views"], kospi)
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
    if snap["kind"] == "morning":
        _upgrade_morning_basis(snap, settings.tz)
    # 일정은 다시 받지 않고 그날 스냅샷 값만 씀 (새로 받으면 발표 시각·예상치가 바뀐 값이 섞임). 없으면 [실제 값 없음]
    snap["reproduction"] = True          # 재현 전용 표시('[실제 값 없음]' 블록) 허용 - 실제 발송 경로에는 없음
    missing = snap.setdefault("missing_values", [])
    if snap["kind"] == "morning":
        if "today_events" not in snap and "tomorrow_events" not in snap:
            missing.append("오늘·내일 일정 (그날 수집 기록에 없음)")
        if snap.get("week_start") and not snap.get("last_week_kr"):
            missing.append("지난주 성적표 (그날 수집 기록에 없음)")
    # 수급 해석: 순매수 1위 주체 (10:00·12:30·마감)
    from . import closingctx
    flows = snap.get("investor_flows_intraday") if snap["kind"] in ("early", "midday") else snap.get("investor_flows")
    if flows and not snap.get("flow_lead"):
        snap["flow_lead"] = closingctx.flow_lead(flows)
    if snap["kind"] == "closing":
        _upgrade_closing(snap, settings, now.date(), snap_dir, errors)
    _upgrade_1221(snap, settings, now, snap_dir)
    _upgrade_1222(snap, settings, now, snap_dir)
    _upgrade_1223(snap, settings, now, snap_dir)
    _upgrade_1224(snap, settings, now, snap_dir)
    return snap


def _upgrade_us_1221(snap: dict, now: datetime) -> None:
    """12/21 [U1][U4] 미국 스냅샷 재현: 일정 자체를 못 받은 '결과 확인 못 함'은 본문에서 빼고 경고로,
    프리마켓 제목 기준은 '(M/D HH:MM 기준, M/D(요) 종가 대비)'. 예전 스냅샷 행에는 기준 종가 날짜(base_date)가 없음
    → 날짜를 지어내지 않고 missing_values 에 남김 [실제: 12/21 22:45 초안 값은 목요일 종가 기준으로 계산됨, verification_log]."""
    from .us_collect import drop_unnamed_unconfirmed, premarket_basis
    snap["releases"], snap["release_warnings"] = drop_unnamed_unconfirmed(snap.get("releases") or [],
                                                                          snap.get("release_warnings") or [])
    from .collect import hide_unconfirmed_releases
    hide_unconfirmed_releases(snap)
    if snap.get("kind") == "us_pre" and snap.get("us_premarket"):
        hm = f"{now.month}/{now.day} {now:%H:%M} 기준"
        rows = snap["us_premarket"]
        if all(r.get("base_date") for r in rows):
            snap.setdefault("basis", {})["premarket"] = premarket_basis(rows, hm)
        else:
            snap.setdefault("basis", {})["premarket"] = hm
            snap.setdefault("missing_values", []).append("프리마켓 기준 종가 날짜 (예전 스냅샷에 기록 없음, 그날 값은 직전 정규장 종가 기준이 아닐 수 있음)")


def _upgrade_1221(snap: dict, settings, now: datetime, snap_dir: Path | None) -> None:
    """12/21 검토 반영을 그날 스냅샷 값만으로 다시 적용 (외부 요청 없음).
    다시 만들 수 없는 것(비트코인 24시간 전 시세, 마감 일정의 새벽 발표 옮기기·같은 날 지표)은 값을 지어내지 않고
    기준만 사실대로 밝히거나 그대로 둠."""
    import re as _re

    from . import closingctx
    from .collect import (FUT_STALE_SEC, FUTURES_SYMBOLS, _day_label, kr_open_basis, previous_trading_day,
                          session_label, trading_context, btc_utc0_label, kr_open_line_vs)
    kind, today = snap.get("kind"), now.date()
    if kind == "weekly":
        return
    if kind in ("us_close", "us_pre"):
        _upgrade_us_1221(snap, now)
        return
    for k, v in trading_context(today, settings.extra_holidays, kind).items():
        snap.setdefault(k, v)
    prev_td = previous_trading_day(today, settings.extra_holidays)
    if (today - prev_td).days > 1 and "after_break" not in snap:
        word = session_label(prev_td, today, "전일")
        snap["after_break"] = {"prev_day": word, "text": f"오늘은 휴장 뒤 첫 거래일: '{word}'처럼 실제 날짜"}
    from .collect import hide_unconfirmed_releases
    hide_unconfirmed_releases(snap)
    for r in snap.get("fx") or []:
        if str(r.get("vs", "")).startswith("오늘 서울 종가, "):
            r["vs"] = r["vs"].removeprefix("오늘 서울 종가, ")
    fx = (snap.get("since_morning") or {}).get("fx")
    if fx and fx.get("morning") is not None and fx.get("now") is not None:
        fx["text"] = f"원/달러 아침 {fx['morning']:,.2f}원 → 지금 {fx['now']:,.2f}원 ({fx['now'] - fx['morning']:+,.2f}원)"
    if kind == "morning":
        rows = snap.get("global_markets") or []
        label = (snap.get("us_session") or {}).get("label") or "간밤"
        for r in rows:
            if r.get("symbol") == "BTC-USD" and (not r.get("vs") or "UTC 0시" in str(r["vs"])):
                r["vs"] = btc_utc0_label(now)        # 그날 값의 실제 기준 (24시간 전 시세는 다시 받지 않음), '12/20 09:00 대비'
            if r.get("symbol") in FUTURES_SYMBOLS and r.get("vs") and "휴장 전" not in r["vs"]:
                vs = r["vs"]
                if label != "간밤":
                    vs = _re.sub(r"미국 정규장 마감 \d{1,2}:\d{2} 이후", f"{label} 미국 정규장 마감 이후", vs)
                pts = r.get("price_ts")
                if pts and now.timestamp() - pts > FUT_STALE_SEC:
                    pt = datetime.fromtimestamp(pts, now.tzinfo)
                    vs = f"휴장 전 마지막 시세 {_day_label(pt.date())} {pt:%H:%M}, " + _re.sub(r" · \d{1,2}:\d{2} 시세$", "", vs)
                r["vs"] = vs
        if (snap.get("us_session") or {}).get("date"):
            snap.setdefault("basis", {})["kr_open"] = kr_open_basis(
                snap["us_session"]["date"], now, [r for r in rows if r.get("section") == "kr_open"])
        kr_open_line_vs(rows)
    if kind == "early":
        semis = (snap.get("morning_followup") or {}).get("semis")
        if semis and not semis.get("session_label"):
            mp = find_snapshot(today, "morning", None, snap_dir, settings)
            m = json.loads(mp.read_text(encoding="utf-8")) if mp else {}
            semis["session_label"] = (m.get("us_session") or {}).get("label") or "간밤"
    if kind in ("early", "midday") and snap.get("investor_flows_intraday") and "flow_blocks" not in snap:
        snap["flow_blocks"] = closingctx.flow_blocks(snap["investor_flows_intraday"], live=True,
                                                     turns=snap.get("flow_turns") or [], runs=snap.get("flow_runs") or [])
    if kind == "closing":
        for code, r in list((snap.get("other_streak") or {}).items()):         # 12/8~12/9 마감 스냅샷은 방향을 저장하지 않음 → 오늘 금액 부호 (오늘까지 이어진 기록)
            if isinstance(r, dict) and not r.get("side"):
                v = streaks.value((snap.get("investor_flows") or {}).get(code), dict(streaks.ACTORS)["기타법인"])
                if v:
                    r["side"] = streaks.side_of(v)
                else:                                                          # 방향을 모르면 일수를 쓰지 않음
                    snap["other_streak"].pop(code)
        if snap.get("investor_flows") and "flow_blocks" not in snap:
            snap["flow_blocks"] = closingctx.flow_blocks(snap["investor_flows"], live=False,
                                                         streaks=snap.get("flow_streaks") or [],
                                                         other=snap.get("other_streak") or {},
                                                         turns=snap.get("flow_turns") or [])
        if snap.get("after_break"):
            for r in snap.get("us_futures") or []:
                if str(r.get("vs", "")).startswith("전일 "):
                    r["vs"] = r["vs"].replace("전일", snap["after_break"]["prev_day"], 1)
        snap["bigcap"] = closingctx.bigcap_pool(snap)
        _restore_closing_events(snap, settings, today, snap_dir)
        if snap.get("checkpoint_title") == "내일 체크포인트" and not snap.get("tomorrow_events"):
            snap["checkpoint_title"] = "이번 주 남은 일정"


def _load_snap(day: date, kind: str, settings, snap_dir: Path | None) -> dict | None:
    sp = find_snapshot(day, kind, None, snap_dir, settings)
    if not sp:
        return None
    try:
        return json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _upgrade_1223(snap: dict, settings, now: datetime, snap_dir: Path | None) -> None:
    """12/22 밤~12/23 검토 반영을 그날 스냅샷 값만으로 다시 적용 (외부 요청 없음).
    못 만드는 값(프리마켓 재료 기사 재검색, 금리·달러 실시간, 국내 대형주 종가, 내일 밤 일정, 아침 발표 결과 실제치)은
    지어내지 않고 missing_values 에 남김."""
    kind, today = snap.get("kind"), now.date()
    missing = snap.setdefault("missing_values", [])
    if kind == "us_pre":
        from . import uspre_extra as ux
        if "us_premarket_movers" not in snap:
            snap["us_premarket_movers"] = ux.premarket_movers(snap.get("us_premarket") or [], snap.get("news") or [], now)
        if "futures_since_closing" not in snap:
            snap["futures_since_closing"] = ux.since_closing(snap.get("us_futures") or [],
                                                             _load_snap(today, "closing", settings, snap_dir), now)
        for key, what in (("us_macro", "미국 10년물·달러인덱스 실시간 값"), ("kr_link", "국내 대형주 종가(같은 업종)"),
                          ("next_night_events", "내일 밤 미국 일정")):
            if key not in snap:
                missing.append(f"{what} (예전 스냅샷에 없음, 재현은 외부 요청 없음)")
        return
    if kind == "morning" and not snap.get("released_before_brief"):
        from .collect import split_released_today
        moved = split_released_today(snap, now)
        if moved:
            missing.append("아침 전에 발표된 지표 실제치 ("
                           + ", ".join(m["name"] for m in moved) + ": 재현은 외부 요청 없음 → 일정에서만 뺌)")
    if kind in ("early", "midday") and snap.get("news"):
        from .newsclean import drop_bond_news
        snap["news"], notes = drop_bond_news(snap["news"])
        if notes:
            snap.setdefault("news_audit", []).extend(notes)
    sm = snap.get("since_morning") or {}
    sig = sm.get("signal")
    if sig and sig.get("ewy") is not None and sig.get("kospi") is not None:
        kword = "코스피" if sig.get("agree") is None else "코스피도" if sig.get("agree") else "코스피는 오히려"
        sig["text"] = f"아침 EWY {sig['ewy']:+.2f}% → {kword} {sig['kospi']:+.2f}%"
    if kind == "midday" and sm and "flow_changes" not in sm:
        from .collect import flow_changes_since
        early = _load_snap(today, "early", settings, snap_dir)
        if early:
            sm["flow_changes"] = flow_changes_since(early, snap)
        else:
            missing.append("10:00 스냅샷 (수급 방향 전환 비교 못 함)")
    if kind == "closing" and snap.get("tonight_us"):
        _enrich_tonight_us(snap)


def _upgrade_1224(snap: dict, settings, now: datetime, snap_dir: Path | None) -> None:
    """12/24 검토 반영을 그날 기록만으로 다시 적용 (외부 요청 없음).
    [3] 아침 EWY·필라델피아 반도체 재계산(앞선 스냅샷 종가) → 10:00 반도체 줄·12:30 신호·마감 아침 신호 대비
    [5] 12:30 코스피 외국인 변화 / [6] 개별 종목 기사 표시 / [8] 미국 일정 시각 먼저 / [9] 거래일 문장 / [10] 주간 정리."""
    from . import collect as _c
    kind, today = snap.get("kind"), now.date()
    if kind in ("early", "midday", "closing"):
        m, notes = _c.load_morning(today, settings, snap_dir, bars_of=None)
        if notes:
            snap.setdefault("review_notes", []).extend(notes)
        if m:
            sox = next((r for r in m.get("global_markets") or [] if r.get("symbol") == "^SOX"), None)
            semis = (snap.get("morning_followup") or {}).get("semis")
            gone = lambda what: snap.setdefault("missing_values", []).append(f"{what} (직전 거래일 종가를 확인 못 함 → 그날 값도 쓰지 않음)")    # noqa: E731
            if semis and sox and sox.get("change_pct") is not None:
                semis["sox_change_pct"] = round(sox["change_pct"], 2)
            elif semis:                       # 안정화 사례 3: 기준을 모르는 옛 값(-2.91%)을 남기지 않음
                snap["morning_followup"].pop("semis")
                gone("아침 필라델피아 반도체 등락률")
            sm = snap.get("since_morning")
            if sm:
                sig = _c.morning_signal(m, snap)
                if sig:
                    sm["signal"] = sig
                elif sm.pop("signal", None):
                    gone("아침 국장 출발 신호 등락률")
                early = _load_snap(today, "early", settings, snap_dir) if kind == "midday" else None
                if early:
                    sm["flow_changes"] = _c.flow_changes_since(early, snap)
            if kind == "closing" and snap.get("morning_vs_close"):
                from .closingctx import morning_vs_close
                semis_close = (snap["morning_vs_close"] or {}).get("semis") or {}
                snap["morning_vs_close"] = morning_vs_close(m.get("global_markets") or [], snap.get("kr_indexes"), semis_close)
                if not snap["morning_vs_close"]:
                    gone("아침 신호 등락률")
    if kind in ("early", "midday") and snap.get("news"):
        from .newsclean import mark_stock_only
        notes = mark_stock_only(snap["news"])
        if notes:
            snap.setdefault("news_audit", []).extend(notes)
    if snap.get("tonight_us"):
        snap["tonight_us"] = [_c.time_first(x) for x in snap["tonight_us"]]
    if kind not in ("weekly",) and kind in ("morning", "early", "midday", "closing"):
        ctx = _c.trading_context(today, settings.extra_holidays, kind)
        snap["trading_days_say"] = ctx.get("trading_days_say") or snap.get("trading_days_say")
    if kind in ("early", "midday", "closing") and "week_wrap" not in snap:
        try:
            snap["week_wrap"] = _c.week_wrap(today, snap, settings.extra_holidays, snap_dir)
        except Exception as e:  # noqa: BLE001
            snap.setdefault("missing_values", []).append(f"주간 정리 ({type(e).__name__})")


def _enrich_tonight_us(snap: dict) -> None:
    """12/23 [18]: 예전 마감 스냅샷의 tonight_us('근원 PCE 물가 12/23(수) 22:30')에 같은 시각 미국 지표와 예상·이전치를
    그날 일정 목록(today_events·tomorrow_events 문자열)에서만 붙임."""
    pool = [t for t in list(snap.get("today_events") or []) + list(snap.get("tomorrow_events") or []) if isinstance(t, str)]
    out: list[str] = []
    for entry in snap["tonight_us"]:
        m = re.search(r"(\d{2}:\d{2})$", entry)
        if not m:
            out.append(entry)
            continue
        hm, base = m.group(1), entry[: m.start()].strip()
        rows = []
        for t in pool:
            em = re.search(rf"(?:^|\) ){hm} 🇺🇸 (?:미국 )?(.+?)(?: \(((?:예상|이전)[^()]*)\))?(?: \(시각 변동 가능\))?$", t)
            if em and "실적" not in t:
                rows.append((em.group(1).strip(), em.group(2)))
        own = next((x for x in rows if x[0] and x[0] in base), None)
        out.append(entry + (f" ({own[1]})" if own and own[1] else ""))
        for name, extra in rows:
            if own and name == own[0]:
                continue
            line = f"{name} {hm}" + (f" ({extra})" if extra else "")
            if line not in out:
                out.append(line)
    from .collect import time_first
    snap["tonight_us"] = list(dict.fromkeys(time_first(x) for x in out))   # 12/24 [8]: 시각 먼저


def _us_last_close_day(now: datetime) -> date:
    """지금 기준 직전 미국 정규장 마감 날짜(뉴욕 날짜). 주말·미국 휴장일은 건너뜀."""
    from zoneinfo import ZoneInfo

    from .sources.econcal import us_holiday
    et = now.astimezone(ZoneInfo("America/New_York"))
    d = et.date() if et.hour >= 16 else et.date() - timedelta(days=1)
    while d.weekday() >= 5 or us_holiday(d):
        d -= timedelta(days=1)
    return d


def _upgrade_1222(snap: dict, settings, now: datetime, snap_dir: Path | None) -> None:
    """12/22 검토 반영을 그날 스냅샷 값만으로 다시 적용 (외부 요청 없음).
    [1] 장중 연속 흐름: 전 거래일 마감 수급(상태 파일·마감 스냅샷)으로 20거래일까지 다시 셈
    [2] 원/달러·미국 선물 기준 '전일' → 실제 날짜
    [4] 이번 주 남은 경제지표: 그 주 첫 거래일 아침 스냅샷의 이번 주 일정(그날 수집 값)으로 복구
    [8] 매체명을 모르는 전문가 출처(도메인) → 그 코멘트 뺌"""
    from . import closingctx
    from .collect import _day_label, previous_trading_day
    from .sources import experts as _ex
    kind, today = snap.get("kind"), now.date()
    if kind not in ("morning", "early", "midday", "closing"):
        return
    notes = snap.setdefault("review_notes", [])
    for r in snap.get("fx") or []:
        if str(r.get("vs", "")).startswith("전일 서울 종가"):
            base = date.fromisoformat(r["base_date"]) if r.get("base_date") else previous_trading_day(today, settings.extra_holidays)
            r["vs"] = f"{_day_label(base)} 서울 종가 대비"
    for r in list(snap.get("us_futures") or []) + list(snap.get("global_markets") or []):
        if str(r.get("vs", "")).startswith("전일 미국 정규장"):
            r["vs"] = r["vs"].replace("전일", _day_label(_us_last_close_day(now)), 1)
    if snap.get("expert_views"):
        keep, dropped = _ex.drop_unknown_press(snap["expert_views"])
        if dropped:
            snap["expert_views"] = keep
            notes += [f"전문가 출처 매체명 없음 → 뺌: {d}" for d in dropped]
        said = lambda v: f"{v.get('headline', '')}\n{v.get('summary', '')}"                    # noqa: E731
        odd = [v for v in keep if _ex.valuation_problems(said(v), "지수")]
        if odd:                                    # 안정화 사례 10: 수집과 같은 규칙
            keep = [v for v in keep if v not in odd]
            snap["expert_views"] = keep
            notes += [f"지수 밸류에이션 이상값이 든 전문가 발언 뺌: {v.get('firm', '')} {v.get('name', '')} {_ex.valuation_problems(said(v), '지수')[0]}" for v in odd]
        for v in keep:
            val = _ex.valuation_problems(said(v))
            if val:
                v["valuation_warnings"] = val
    flows = snap.get("investor_flows_intraday")
    if kind in ("early", "midday") and flows:
        if not closingctx._closing_flows(previous_trading_day(today, settings.extra_holidays), snap_dir):
            snap.setdefault("missing_values", []).append("전 거래일 마감 수급 (장중 연속 흐름을 셀 수 없어 일수는 쓰지 않음)")
        snap["flow_turns"], snap["flow_runs"] = [], []        # 그날 저장된 옛 일수는 쓰지 않음 (안정화 사례 4)
        try:
            snap["flow_turns"] = closingctx.flow_turns(today, flows, settings.extra_holidays, snap_dir=snap_dir, notes=notes)
            snap["flow_runs"] = closingctx.flow_runs(today, flows, settings.extra_holidays, snap_dir=snap_dir, notes=notes)
        except Exception as e:  # noqa: BLE001
            notes.append(f"장중 연속 흐름 다시 세기 실패: {type(e).__name__}: {e}")
        snap["flow_blocks"] = closingctx.flow_blocks(flows, live=True, turns=snap["flow_turns"], runs=snap["flow_runs"])
    if kind in ("morning", "closing") and not snap.get("week_start"):
        _restore_week_econ(snap, settings, today, snap_dir, kind)


def _restore_week_econ(snap: dict, settings, today: date, snap_dir: Path | None, kind: str) -> None:
    """12/22 [4]: 이번 주 남은 경제지표(실적·휴장 제외)를 upcoming_key 에. 그 주 첫 거래일 아침 스냅샷의
    this_week_events(그날 수집 값)만 씀 [실제: 사용자 전달 12/22 아침·마감에 12/24(목) 22:30 신규 실업수당 청구건수 없음]."""
    from .collect import NIGHT_UNTIL_HOUR, next_trading_day
    monday = today - timedelta(days=today.weekday())
    week = None
    for i in range(5):
        sp = find_snapshot(monday + timedelta(days=i), "morning", None, snap_dir, settings)
        if sp and monday + timedelta(days=i) <= today:
            try:
                week = json.loads(sp.read_text(encoding="utf-8")).get("this_week_events")
            except Exception:  # noqa: BLE001
                week = None
            if week:
                break
    if not week:
        snap.setdefault("missing_values", []).append("이번 주 남은 경제지표 (그 주 아침 스냅샷에 이번 주 일정 없음)")
        return
    tomorrow = next_trading_day(today, settings.extra_holidays) if kind == "closing" else today + timedelta(days=1)
    friday = monday + timedelta(days=4)
    wd = "월화수목금토일"
    up = list(snap.get("upcoming_key") or [])
    have = {_ev_core(u) for u in up + list(snap.get("tomorrow_events") or []) + list(snap.get("today_events") or [])}
    added = []
    for day in week:
        d = date.fromisoformat(day["date"])
        for it in day.get("items") or []:
            m = re.match(r"(\d{1,2}):(\d{2}) ", it)
            night = d == friday + timedelta(days=1) and m and int(m.group(1)) < NIGHT_UNTIL_HOUR
            if not (tomorrow < d <= friday or night):
                continue
            core = _ev_core(it)
            if "🇺🇸" not in it or "실적" in it or "휴장" in it or "폐장" in it or not core or core in have:
                continue
            have.add(core)
            up.append(f"{d.month}/{d.day}({wd[d.weekday()]}) {it} (D-{(d - today).days})")
            added.append(up[-1])

    def key(u):
        m = re.match(r"(\d{1,2})/(\d{1,2})\([^)]*\)\s*(\d{1,2}:\d{2})?", u)
        return (int(m.group(1)), int(m.group(2)), m.group(3) or "99:99") if m else (99, 99, u)
    if added:
        snap["upcoming_key"] = sorted(up, key=key)
        snap.setdefault("review_notes", []).extend(f"이번 주 남은 경제지표 복구(그 주 아침 스냅샷): '{a}'" for a in added)


_EV_CORE = re.compile(r"🇺🇸\s*([^()]+?)\s*(?:\(|$)")


def _ev_core(text: str) -> str:
    m = _EV_CORE.search(text or "")
    return m.group(1).strip() if m else ""


def _restore_closing_events(snap: dict, settings, today: date, snap_dir: Path | None) -> None:
    """12/21 regen [K7]⑤: 예전 마감 스냅샷(12/21 [11] 반영 전 코드)은 다음 거래일 다음 날 새벽 발표(12/23 00:00 소비자신뢰지수)를
    다음 거래일 일정으로 옮기지 않았고, 주요 일정(근원 PCE)과 같은 날 미국 지표(GDP)를 넣지 않았음
    [실제: 12/21 regen 마감 '이번 주 남은 일정'에 아침의 미국 GDP(12/23 22:30) 없음 - 의도 아님, 새 코드 실시간 마감에는 들어감].
    같은 날 아침 스냅샷의 이번 주 일정(this_week_events, 그날 수집 값)으로만 복구 (외부 요청 없음)."""
    from .collect import NIGHT_UNTIL_HOUR, next_trading_day
    sp = find_snapshot(today, "morning", None, snap_dir, settings)
    if not sp:
        return
    try:
        week = json.loads(sp.read_text(encoding="utf-8")).get("this_week_events") or []
    except Exception:  # noqa: BLE001
        return
    by_day = {d["date"]: d.get("items") or [] for d in week if d.get("date")}
    if not by_day:
        return
    wd = "월화수목금토일"
    nxt = next_trading_day(today, settings.extra_holidays)
    after = nxt + timedelta(days=1)
    notes = snap.setdefault("review_notes", [])
    tom = list(snap.get("tomorrow_events") or [])
    for it in by_day.get(after.isoformat(), []):
        m = re.match(r"(\d{1,2}):(\d{2}) ", it)
        if m and int(m.group(1)) < NIGHT_UNTIL_HOUR and "🇺🇸" in it and _ev_core(it) and \
                not any(_ev_core(it) == _ev_core(t) for t in tom + list(snap.get("upcoming_key") or [])):
            tom.append(f"{after.month}/{after.day}({wd[after.weekday()]}) {it}")
            notes.append(f"마감 일정 복구(아침 스냅샷 이번 주 일정): 다음 거래일 밤 일정으로 '{tom[-1]}'")
    if tom != list(snap.get("tomorrow_events") or []):
        snap["tomorrow_events"] = tom
        snap.setdefault("tomorrow_label", f"{nxt.month}/{nxt.day}({wd[nxt.weekday()]})")
        if snap.get("checkpoint_title") == "이번 주 남은 일정":
            snap["checkpoint_title"] = "내일 체크포인트"
    up = list(snap.get("upcoming_key") or [])
    days = {}
    for u in up:
        m = re.match(r"(\d{1,2})/(\d{1,2})\(", u)
        if m:
            days[(int(m.group(1)), int(m.group(2)))] = True
    have = {_ev_core(u) for u in up + tom}
    for iso, items in sorted(by_day.items()):
        d = date.fromisoformat(iso)
        if (d.month, d.day) not in days:
            continue
        for it in items:
            core = _ev_core(it)
            if "🇺🇸" not in it or "실적" in it or "휴장" in it or "폐장" in it or not core or core in have:
                continue
            have.add(core)
            up.append(f"{d.month}/{d.day}({wd[d.weekday()]}) {it} (D-{(d - today).days})")
            notes.append(f"마감 일정 복구(아침 스냅샷 이번 주 일정): 같은 날 미국 지표 '{up[-1]}'")

    def key(u):
        m = re.match(r"(\d{1,2})/(\d{1,2})\([^)]*\)\s*(\d{1,2}:\d{2})?", u)
        return (int(m.group(1)), int(m.group(2)), m.group(3) or "99:99") if m else (99, 99, u)
    if len(up) != len(snap.get("upcoming_key") or []):
        snap["upcoming_key"] = sorted(up, key=key)


def _upgrade_closing(snap: dict, settings, day: date, snap_dir: Path | None, errors: list[str]) -> None:
    """P1-4 재료를 그날 기록(10:00·12:30·아침 스냅샷, 속보 기록)으로 다시 만듦. 실시간 시세는 받지 않음
    (장중 고저·종목 종가를 지금 받으면 그날 값이 아님) → 없는 값은 missing_values 에 [실제 값 없음]."""
    from . import closingctx
    missing = snap.setdefault("missing_values", [])
    if "intraday_path" not in snap:
        built = closingctx.build(day, snap, settings, snap_dir, fetch_range=None, fetch_stock=None, errors=errors)
        for k, v in built.items():
            snap.setdefault(k, v)
        missing.append("장중 고가·저가 (그날 수집 기록에 없음, 지금 다시 받으면 그날 값이 아님)")
    if not snap.get("tomorrow_events") and not snap.get("upcoming_key"):
        missing.append("다음 거래일 일정 (그날 마감 수집 기록에 없음)")
    if not (snap.get("theme_outcome") or {}).get("lines"):
        missing.append("오늘 테마의 결말 (그날 10:00·12:30 발송 종목 기록 또는 종가 없음)")
    if not snap.get("alert_outcome"):
        missing.append("속보 결말 (그날 속보 기록 없음: 속보가 없었거나 기록을 못 찾음)")


def _upgrade_morning_basis(snap: dict, tz) -> None:
    """예전 스냅샷 재현용: 값마다 시점을 새 규칙으로 다시 계산 (예전 코드는 VIX·10년물을 날짜와 상관없이
    '미국 종가'로 표시). 지난주 성적표는 월요일 아침에서 빠졌으므로 코스피·코스닥 한 줄 데이터로 바꿈."""
    from .collect import (FUTURES_SYMBOLS, KR_OPEN_SYMBOLS, LAST_WEEK_KR, _us_session_date, apply_us_intraday,
                          mark_basis)

    rows = snap.get("global_markets") or []
    us_day = _us_session_date(rows)
    if rows and us_day:
        mark_basis(rows, us_day, tz)
        apply_us_intraday(snap, rows, _as_of(snap, tz), tz)
    # 예전 스냅샷의 선물은 일간 등락(현물과 같음)뿐이라 '마감 이후 변화'를 알 수 없음 → 뺌 (이유는 dropped_rows 에)
    dropped = snap.setdefault("dropped_rows", {})
    keep = []
    for r in rows:
        if r.get("symbol") in FUTURES_SYMBOLS and not r.get("vs"):
            dropped[r["symbol"]] = "예전 스냅샷: 미국 마감 이후 변화 기록 없음(일간 등락만 있음)"
            continue
        if r.get("symbol") == "KRW=X" and not r.get("vs"):
            r["vs"] = "야후 직전 종가 대비"            # 예전 스냅샷은 서울 종가 기준이 아님 → 그대로 표시
        if r.get("symbol") in KR_OPEN_SYMBOLS or (r.get("symbol") in FUTURES_SYMBOLS and r.get("vs")):
            r["section"] = "kr_open"
        keep.append(r)
    if rows:
        snap["global_markets"] = keep
    if snap.get("us_session", {}).get("date") and "kr_open" not in snap.setdefault("basis", {}):
        from .collect import kr_open_basis
        snap["basis"]["kr_open"] = kr_open_basis(snap["us_session"]["date"], _as_of(snap, tz))
    old = snap.pop("last_week", None) or []
    snap.pop("last_week_live", None)
    snap.pop("last_week_kospi", None)
    if snap.get("week_start") and not snap.get("last_week_kr"):
        want = [s for s, _ in LAST_WEEK_KR]
        snap["last_week_kr"] = sorted([r for r in old if r.get("symbol") in want], key=lambda r: want.index(r["symbol"]))


def _fmt_ts(ts, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%m/%d %H:%M") if ts else "알 수 없음"


def audit_experts(views: list[dict], now_ts: float, max_age: float, tz, refetch: bool = True) -> tuple[list, list[str]]:
    """전문가 기사마다: 검색 API 날짜 vs 원문 발행일, 사용/제외 사유를 기록."""
    kept, audit = [], []
    for v in views:
        api_ts = v.get("api_published_ts", v.get("published_ts"))
        who = f"{v.get('firm')} {v.get('name')} - {v.get('headline', '')[:40]}"
        if not refetch and not v.get("quote"):
            reason = "원문 확인 안 함(--no-refetch)"
        else:
            reason = experts.verify(v) if not v.get("quote") else None
        if not reason and not freshness.keep(v, now_ts, max_age):
            reason = f"원문 발행일 기준 {max_age:g}시간 초과이거나 '다음 주' 같은 표현이 지금과 맞지 않음"
        page = _fmt_ts(v.get("published_ts"), tz) if v.get("quote") else "확인 못 함"
        audit.append(f"{'사용' if not reason else '제외'}: {who} | 검색 날짜 {_fmt_ts(api_ts, tz)} / 원문 발행 {page}"
                     + (f" | 사유: {reason}" if reason else ""))
        if not reason:
            kept.append(v)
    return kept, audit


def morning_prev_close(snap: dict, day: date) -> dict:
    prev = state.prev_close_from_indexes(snap.get("kr_previous_close") or [], day)
    prev.update({r["symbol"]: r["prev_close"] for r in snap.get("global_markets") or []
                 if r.get("symbol") == yahoo.FX_SYMBOL[0] and r.get("prev_close")})
    return prev


def replay(settings, day: date, kind: str, folder: Path | None = None) -> tuple[dict, Path] | None:
    """테스트 모드: 그날 그 시간대 스냅샷을 새 코드로 다시 처리 (실시간 데이터 대신). 없으면 None.
    기사 원문은 다시 열지 않습니다(그때 확인한 결과 그대로) → 같은 입력으로 재현."""
    sp = find_snapshot(day, kind, None, folder, settings)
    if not sp:
        return None
    old = json.loads(sp.read_text(encoding="utf-8"))
    prev = None
    if kind != "morning" and kind not in ("us_close", "us_pre"):      # 미국 종류는 국내 전일 종가 기준 없음
        mp = find_snapshot(day, "morning", None, folder, settings)
        if mp:
            prev = morning_prev_close(json.loads(mp.read_text(encoding="utf-8")), day)
    snap = upgrade(old, settings, prev, refetch=False, snap_dir=folder)
    snap["replay_of"] = sp.name
    return snap, sp


def run(settings, day: date, writer, dm: bool = True, refetch: bool = True, say=print, kinds=KINDS4) -> list[dict]:
    drafts = find_drafts(day, kinds=kinds)
    results, prev = [], None
    meter = usage.Meter()
    # 다시 쓰는 동안 '최근 한마디' 기록을 건드리지 않도록 임시 파일 사용
    real_file = remarks.FILE
    with tempfile.TemporaryDirectory() as tmp:
        tmp_file = Path(tmp) / "recent.json"
        if real_file.exists():
            tmp_file.write_text(real_file.read_text(encoding="utf-8"), encoding="utf-8")
        remarks.FILE = tmp_file
        try:
            with usage.metering(meter):
                for kind in kinds:
                    d = drafts.get(kind)
                    sp = find_snapshot(day, kind, d, settings=settings)
                    if not sp:
                        say(f"[{kind}] 그날 스냅샷이 없어 건너뜀")
                        continue
                    old = json.loads(sp.read_text(encoding="utf-8"))
                    if kind == "morning":
                        prev = morning_prev_close(old, day)
                    snap = upgrade(old, settings, prev if kind != "morning" else None, refetch)
                    mood = pick_mood(snap, settings.mood_threshold_pct)
                    after = writer.write(snap, mood)
                    # 12/21 [K6]: 전문가 대조 실패 줄만 빼고 다시 검증 (봇 검수 흐름과 같게)
                    after, expert_notes, judge = validate.drop_failed_experts(after, snap, getattr(writer, "judge_experts", None))
                    before = (d or {}).get("text", "")
                    res = {"kind": kind, "before": before, "after": after, "expert_notes": expert_notes,
                           "before_checks": validate.check(before, snap, getattr(writer, "judge_experts", None), getattr(writer, "judge_attribution", None)) if before else ["(그날 초안 없음)"],
                           "after_checks": validate.check(after, snap, judge, getattr(writer, "judge_attribution", None)),
                           "expert_audit": snap.get("expert_audit") or [], "news_audit": snap.get("news_audit") or [],
                           "review_notes": snap.get("review_notes") or []}
                    results.append(res)
                    OUT.mkdir(parents=True, exist_ok=True)
                    (OUT / f"{day.isoformat()}_{kind}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1),
                                                                        encoding="utf-8")
                    say(format_result(res))
        finally:
            remarks.FILE = real_file
    if results:
        report = write_report(day, results, meter.line().replace("이번 실행", "이번 regen"))
        say(f"보고서: {report}")
        if dm and settings.telegram_token and settings.admin_chat_id:
            asyncio.run(_dm(settings, day, results, report, meter))
            say("관리자 DM 으로 보고서 파일을 보냈습니다.")
    return results


def _checks(label: str, checks: list[str]) -> str:
    if not checks:
        return f"{label}: ✅ 검증 통과"
    return f"{label}: 🚫 검증 실패 {len(checks)}건\n" + "\n".join(f" - {c}" for c in checks[:10])


def format_result(r: dict) -> str:
    bar = "=" * 40
    parts = [f"\n{bar}\n{KIND_LABEL[r['kind']]}\n{bar}",
             f"[수정 전]\n{r['before'] or '(없음)'}", _checks("수정 전", r["before_checks"]),
             f"[수정 후]\n{r['after']}", _checks("수정 후", r["after_checks"])]
    if r.get("expert_notes"):
        parts.append("\n".join(f"✂️ {n}" for n in r["expert_notes"]))
    if r.get("review_notes"):
        parts.append("확인 필요(발송은 막지 않음):\n" + "\n".join(f" - {n}" for n in r["review_notes"]))
    if r.get("expert_audit"):
        parts.append("전문가 기사 점검 (검색 날짜 vs 원문 발행일):\n" + "\n".join(f" - {a}" for a in r["expert_audit"]))
    if r.get("news_audit"):
        parts.append("제외된 뉴스:\n" + "\n".join(f" - {a}" for a in r["news_audit"]))
    return "\n\n".join(parts) + "\n"


def write_report(day: date, results: list[dict], cost_line: str = "") -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{day.isoformat()}_regen_report.txt"
    head = [f"경분이 브리핑 재생성 비교 보고서 - {day.isoformat()}", "",
            "요약 (검증 실패 건수: 수정 전 → 수정 후)"]
    head += [f" - {KIND_LABEL[r['kind']]}: {len(r['before_checks'])} → {len(r['after_checks'])}" for r in results]
    if cost_line:
        head += ["", cost_line]
    path.write_text("\n".join(head) + "\n" + "".join(format_result(r) for r in results), encoding="utf-8")
    return path


async def _dm(settings, day: date, results: list[dict], report: Path, meter: usage.Meter | None = None):
    """비교 결과를 메시지 여러 개 대신 파일 하나로 보냅니다."""
    from telegram import Bot

    summary = " / ".join(f"{KIND_LABEL[r['kind']].split('(')[0]} {len(r['before_checks'])}→{len(r['after_checks'])}"
                         for r in results)
    async with Bot(settings.telegram_token) as bot:
        with open(report, "rb") as f:
            await bot.send_document(settings.admin_chat_id, document=f, filename=report.name,
                                    caption=(f"🔁 {day.isoformat()} 재생성 비교 (검증 실패 수정 전→후: {summary}). "
                                             f"채널에는 보내지 않았습니다."
                                             + (f"\n{meter.line().replace('이번 실행', '이번 regen')}" if meter else ""))[:1000])
