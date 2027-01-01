"""브리핑 종류별로 필요한 데이터를 모아 하나의 스냅샷(dict)으로 만듭니다.

어떤 출처가 실패해도 나머지는 계속 모으고, 실패 내역은 snapshot["errors"] 에 남깁니다.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import events
from .config import DATA_DIR, Settings
from .basis import is_trading_day, next_trading_day, previous_trading_day
from zoneinfo import ZoneInfo

from . import basis, coverage, freshness, newsclean, relevance, state
from .sources import cnn, dart, econcal, experts, fed, naver, news, yahoo, halts

KR_INDEXES = ["KOSPI", "KOSDAQ"]


# 주간 브리핑 단계별 시간 예산(초). 넘으면 그 단계만 비우고 진행 (12/13: preview weekly 3분 초과)
WEEKLY_BUDGET = {"금요일 미국장": 40, "주간 등락": 40, "다음 주 일정": 60, "기사": 40, "지난주 돌아보기": 60}


def _stage_log(text: str) -> None:
    import logging
    import os
    import sys
    if os.environ.get("KYUNGBUN_STAGES") == "1":            # preview 가 켬: 단계 시작·끝을 바로 출력 (시간 초과 때도 남게)
        print(text, file=sys.stderr, flush=True)            # 12/14 [C]: 로그(INFO)와 같은 줄이 두 번 나오던 것 → 출력할 땐 로그 생략
    else:
        logging.getLogger(__name__).info(text)


def stage(snap: dict, errors: list[str], name: str, fn, budget: float | None = None, default=None):
    """fn(errs) 를 한 단계로 실행하고 시작 시각·걸린 초를 snap['timings'] 에. budget 이 있으면 그 안에 못 끝내면 default.
    fn 은 자기 오류 목록(errs)에만 쓰고 값을 돌려줌 (예산을 넘겨 버려진 스레드가 snap 을 건드리지 않게)."""
    import time as _t
    from .sources import BudgetExceeded, run_budget
    kst = ZoneInfo("Asia/Seoul")
    t0, start = _t.monotonic(), datetime.now(kst).strftime("%H:%M:%S")
    _stage_log(f"[단계] {start} {name} 시작" + (f" (예산 {budget:g}초)" if budget else ""))
    errs: list[str] = []
    status = "완료"
    if budget:
        done, res = run_budget(fn, budget, errs)
        if not done:
            res, status = default, f"예산 {budget:g}초 초과 → 생략"
            errors.append(f"{name}: 시간 예산 {budget:g}초 초과 → 이 부분 생략")
        elif isinstance(res, BaseException):
            status = "예산 초과로 중단 → 생략" if isinstance(res, BudgetExceeded) else f"실패 {type(res).__name__}"
            errors.append(f"{name}: {type(res).__name__}: {res}")
            res = default
        else:
            if any("BudgetExceeded" in e or "시간 예산" in e for e in errs):
                status = "일부 생략(시간 예산)"
            errors += errs
    else:
        try:
            res = fn(errs)
        except Exception as e:  # noqa: BLE001
            res, status = default, f"실패 {type(e).__name__}"
            errors.append(f"{name}: {type(e).__name__}: {e}")
        errors += errs
    sec = round(_t.monotonic() - t0, 1)
    snap.setdefault("timings", []).append({"stage": name, "start": start, "sec": sec, "status": status})
    _stage_log(f"[단계] {datetime.now(kst):%H:%M:%S} {name} 끝 {sec}초 ({status})")
    return res


def _try(errors: list[str], label: str, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        errors.append(f"{label}: {type(e).__name__}: {e}")
        return None


def _kr_indexes(errors):
    rows = []
    for code in KR_INDEXES:
        r = _try(errors, f"naver index {code}", naver.index_basic, code)
        if r:
            rows.append(r)
    return rows


def _fix_preopen(rows: list[dict], today: date, errors) -> list[dict]:
    """아침: 네이버가 장 시작 전(PREOPEN)이면 어제 종가를 오늘 날짜·등락 0.00%로 줌 → 일별 시세의 직전 거래일 종가로 바꿈.
    바꾸지 못하면 그 지수는 뺌 (오늘 날짜·0.00%를 전일 종가로 쓰지 않게)."""
    out = []
    for r in rows:
        stale = r.get("market_status") == "PREOPEN" or str(r.get("traded_at") or "")[:10] >= today.isoformat()
        if not stale:
            out.append(r)
            continue
        fixed = _try(errors, f"naver daily {r.get('code')}", naver.last_close, r.get("code"), r.get("name"),
                     today.isoformat())
        if fixed:
            out.append(fixed)
        else:
            errors.append(f"{r.get('name')}: 장 시작 전 시세라 직전 거래일 종가를 못 받아 뺌")
    return out


RECHECK_SYMBOLS = ("EWY", "^SOX", "^GSPC", "^IXIC", "^DJI")


def recheck_morning_us(m: dict, day: date, folder: Path | None = None, bars_of=None,
                       sent_text: str | None = None) -> list[str]:
    """12/24 [3]: 장중·마감이 아침 스냅샷의 미국 종가 등락률(EWY·필라델피아 반도체 등)을 다시 쓸 때, 고친 계산
    (그날 종가 ÷ 직전 미국 거래일 종가)으로 다시 구해 m 을 고침. 직전 거래일 종가는 앞선 스냅샷(외부 요청 없음),
    없으면 bars_of(야후 일봉, 그 날짜가 있을 때만). 0.05%p 넘게 바뀐 항목은 검수 경고 문구로 돌려줌
    [실제: 사용자 전달 12/24 10:00·12:30·마감 EWY -0.05%·반도체 -2.91% 그대로 → 맞는 값 +2.19%·+1.75%]."""
    notes = []
    if sent_text is None:
        sent_text = morning_text_today(day)
    for r in m.get("global_markets") or []:
        if r.get("symbol") not in RECHECK_SYMBOLS or r.get("basis") != "미국 종가" or not r.get("price") \
                or r.get("change_pct") is None:
            continue
        us_day = date.fromisoformat(r["pinned_to"]) if r.get("pinned_to") else _et_date(r)
        if not us_day:
            continue
        want = previous_us_trading_day(us_day)
        if r.get("base_date") == want.isoformat():
            continue                                  # 기준 날짜가 맞는 값은 분배금까지 반영됨 → 종가끼리 다시 계산하면 오히려 틀림
        prev = _prev_close_from_snapshots(r["symbol"], want, folder)
        if prev is None and bars_of is not None:
            try:
                bar = (bars_of(r["symbol"]) or {}).get(want)
                prev = bar[0] if bar else None
            except Exception:  # noqa: BLE001
                prev = None
        old = r["change_pct"]
        if not prev:                                  # 맞는지 알 수 없는 값은 옮겨 쓰지 않음 (안정화 사례 3)
            notes.append(f"아침 {r.get('name') or r['symbol']} {old:+.2f}%: {want:%m/%d} 종가를 못 찾아 확인 못 함 → 이 브리핑에서 쓰지 않음")
            basis.drop_change(r, f"{want:%m/%d} 종가 없음")
            continue
        new = (r["price"] / prev - 1) * 100
        if abs(new - old) <= 0.05:
            r["base_date"] = want.isoformat()         # 기준 날짜를 확인함
            continue
        r.update(change_pct=new, prev_close=prev, change=r["price"] - prev, prev_close_date=want.isoformat(), base_date=want.isoformat(),
                 rechecked_from=round(old, 2))
        name = r.get("name") or r["symbol"]
        shown = f"{old:+.2f}%" in (sent_text or "")
        notes.append(f"아침 {name} {old:+.2f}% → 다시 계산 {new:+.2f}% ({want:%m/%d} 종가 {prev:,.2f} 대비)"
                     + (" · 아침 발송본 숫자와 다름" if shown else ""))
    return notes


def load_morning(day: date, settings, folder: Path | None = None, bars_of=None) -> tuple[dict | None, list[str]]:
    """오늘 아침 스냅샷 + 미국 종가 등락률 재계산 (recheck_morning_us)."""
    from . import daystate
    m = daystate.load_snapshot(day, "morning", settings, folder)
    if m is None:
        return None, []
    try:
        before = {r.get("symbol"): r.get("change_pct") for r in m.get("global_markets") or []}
        notes = recheck_morning_us(m, day, folder, bars_of)
        for r in m.get("global_markets") or []:          # 고친 값을 저장소에 → 뒤 브리핑은 모두 고친 값
            old = before.get(r.get("symbol"))
            if r.get("rechecked_from") is not None and old is not None and old != r["change_pct"]:
                daystate.correct(day, "morning", r, old, f"{r.get('prev_close_date', '')} 종가 대비 재계산",
                                 folder.parent / "state" if folder else None)
    except Exception as e:  # noqa: BLE001
        notes = [f"아침 미국 종가 재계산 실패: {type(e).__name__}"]
    return m, notes


def since_morning(day: date, snap: dict, settings: Settings) -> dict | None:
    """12:30 '아침 이후 달라진 점': 오늘 아침 브리핑 스냅샷의 값과 지금 값, 아침에 이미 다룬 주제(반복 금지용)."""
    from . import daystate      # 순환 import 방지
    m, notes = load_morning(day, settings, bars_of=yahoo.daily_bars)
    if m is None:
        return None
    if notes:
        snap.setdefault("review_notes", []).extend(notes)
    out: dict = {"morning_as_of": m.get("as_of", "")}
    fx_m = next((r for r in m.get("global_markets") or [] if r.get("symbol") == yahoo.FX_SYMBOL[0]), None)
    fx_n = next((r for r in snap.get("fx") or [] if r.get("symbol") == yahoo.FX_SYMBOL[0]), None)
    if fx_m and fx_n and fx_m.get("price") and fx_n.get("price") is not None:
        diff = fx_n["price"] - fx_m["price"]
        out["fx"] = {"morning": round(fx_m["price"], 2), "now": round(fx_n["price"], 2), "change": round(diff, 2),
                     "text": f"원/달러 아침 {fx_m['price']:,.2f}원 → 지금 {fx_n['price']:,.2f}원 ({diff:+,.2f}원)"}
    us = [f"{r.get('name')} {r.get('change_pct'):+.2f}%" for r in m.get("global_markets") or []
          if r.get("basis") == "미국 종가" and r.get("change_pct") is not None][:4]
    out["morning_topics"] = ([f"미국장: {', '.join(us)}"] if us else []) + [n.get("title", "") for n in (m.get("news") or [])[:6]]
    sig = morning_signal(m, snap)
    if sig:
        out["signal"] = sig
    early = daystate.load_snapshot(day, "early", settings)     # 12/23 [16]: 10:00 이후 주체별 수급 방향 전환
    if early:
        turns = flow_changes_since(early, snap)
        if turns:
            out["flow_changes"] = turns
    return out


def flow_changes_since(early: dict, snap: dict) -> list[dict]:
    """10:00 스냅샷 장중 수급과 지금(12:30) 장중 수급: 방향(순매수↔순매도)이 바뀐 주체 + 코스피 외국인(방향이 같아도).
    [{code, actor, then, now, text}]  예: '코스피 외국인 10:00 +1,649억 → 12:30 -104억'
    [실제: 사용자 전달 12/23 외국인 10:00 +1,649억 → 12:30 -104억]."""
    from .closingctx import FLOW_ACTORS, INDEX_NAME, _other, fmt_eok
    then_f, now_f = early.get("investor_flows_intraday") or {}, snap.get("investor_flows_intraday") or {}
    then_hm, now_hm = str(early.get("as_of", ""))[11:16], str(snap.get("as_of", ""))[11:16]
    out = []
    for code, nf in now_f.items():
        tf = then_f.get(code)
        if not tf:
            continue
        for actor, key in FLOW_ACTORS + (("기타법인(추정)", None),):
            a = _other(tf) if key is None else tf.get(key)
            b = _other(nf) if key is None else nf.get(key)
            if not a or not b:
                continue
            # 12/24 [5]: 코스피 외국인은 방향이 같아도 변화를 넣음 [실제: 사용자 전달 12/24 외국인 10:00 -1,002억 → 12:30 -4,156억]
            if (a > 0) == (b > 0) and not (code == "KOSPI" and actor == "외국인"):
                continue
            out.append({"code": code, "actor": actor, "then": a, "now": b,
                        "text": f"{INDEX_NAME.get(code, code)} {actor} {then_hm} {fmt_eok(a)} → {now_hm} {fmt_eok(b)}"})
    return out


SIGNAL_FLAT = 0.3      # EWY 등락이 ±0.3% 안이면 '뚜렷한 방향 없음'


def morning_signal(morning: dict, snap: dict) -> dict | None:
    """아침 브리핑의 국장 출발 신호(EWY, 그 아래 미국 지수 선물)와 지금 코스피 비교.
    전문가 코멘트 속 지표(야간선물 등)는 쓰지 않는다 - 아침 스냅샷 kr_open 블록 값만."""
    rows = [r for r in morning.get("global_markets") or []
            if r.get("symbol") in KR_OPEN_SYMBOLS | FUTURES_SYMBOLS and r.get("change_pct") is not None]
    ewy = next((r for r in rows if r.get("symbol") == "EWY"), None)
    kospi = next((r for r in snap.get("kr_indexes") or [] if r.get("code") == "KOSPI"), None)
    if not ewy or not kospi or kospi.get("change_pct") is None:
        return None
    e, k = ewy["change_pct"], kospi["change_pct"]
    direction = "상승" if e >= SIGNAL_FLAT else "하락" if e <= -SIGNAL_FLAT else "보합"
    futs = [f"{r.get('name') or r['symbol']} {r['change_pct']:+.2f}%" for r in rows if r.get("symbol") in FUTURES_SYMBOLS]
    # 12/23 [15]: '(하락 신호) → 하락 신호와 달리'처럼 같은 말이 겹침 [실제: 사용자 전달 12/21·12/23 12:30]
    # → 'EWY -2.20% → 코스피는 오히려 +0.21%' / 'EWY -2.20% → 코스피도 -0.50%'
    if direction == "보합":
        agree, kword = None, "코스피"
    else:
        agree = (k > 0) == (direction == "상승") and k != 0
        kword = "코스피도" if agree else "코스피는 오히려"
    return {"ewy": round(e, 2), "futures": futs, "direction": direction, "kospi": round(k, 2), "agree": agree,
            "text": f"아침 EWY {e:+.2f}% → {kword} {k:+.2f}%"}


SEMI_MOVE = 2.0                                     # 간밤 필라델피아 반도체가 ±2% 넘게 움직이면 10:00에 반도체 대형주 한 줄
SEMI_STOCKS = ("삼성전자", "SK하이닉스")
# 아침 체크포인트에 나온 국내 종목 → 10:00 결과 한 줄용 시세 코드
KR_STOCK_CODES = {
    "삼성전자": "005930", "SK하이닉스": "000660", "LG에너지솔루션": "373220", "삼성바이오로직스": "207940",
    "현대차": "005380", "기아": "000270", "셀트리온": "068270", "네이버": "035420", "카카오": "035720",
    "한화에어로스페이스": "012450", "LG화학": "051910", "삼성SDI": "006400", "KB금융": "105560",
    "신한지주": "055550", "HD현대": "267250", "한미반도체": "042700", "에코프로": "086520", "알테오젠": "196170",
    "두산에너빌리티": "034020", "SK이노베이션": "096770", "LG전자": "066570", "삼성물산": "028260",
    "현대모비스": "012330", "HMM": "011200", "크래프톤": "259960",
}


def morning_text_today(day: date, drafts_file: Path | None = None) -> str:
    """오늘 채널로 나간 아침 브리핑 본문 (없으면 '')."""
    p = drafts_file or DATA_DIR / "drafts.json"
    if not p.exists():
        return ""
    raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    sent = [d for d in raw.values() if d.get("kind") == "morning" and d.get("status") == "published"
            and str(d.get("created_at", ""))[:10] == day.isoformat() and d.get("text")]
    return max(sent, key=lambda d: d.get("created_at", ""))["text"] if sent else ""


KRX_CHECK = {"삼성전자": "005930", "SK하이닉스": "000660"}


def krx_rank_check(snap: dict, day: date, close_of=None) -> list[str]:
    """12/23 [1]: 마감 순위 목록(네이버) 등락률을 KRX 정규장 종가와 대조 (시총 1·2위만). 다르면 검수 DM 경고만.
    [실제: 12/23 22:45 네이버 시총 순위 삼성전자 +1.90%·SK하이닉스 +0.42% = 넥스트레이드 반영 / KRX +1.06%·-0.42%]
    16:00 수집 때도 같은지는 확인 못 함 → 다르면 여기서 알림."""
    rows = {r.get("name"): r for rs in (snap.get("rankings") or {}).values() for r in rs if r.get("name")}
    out = []
    for name, code in KRX_CHECK.items():
        r = rows.get(name)
        if not r or r.get("change_pct") is None:
            continue
        try:
            q, _ = (close_of or naver.krx_close)(code, day)
        except Exception:  # noqa: BLE001
            q = None
        if q and abs(round(q["change_pct"], 2) - round(r["change_pct"], 2)) >= 0.01:
            out.append(f"순위 목록 {name} {r['change_pct']:+.2f}% ≠ KRX 종가 {q['change_pct']:+.2f}% "
                       "(넥스트레이드 애프터마켓 반영 의심) → 본문 종목 등락률 직접 확인")
    return out


def morning_followup(day: date, settings: Settings, errors, drafts_file: Path | None = None,
                     quote=None) -> dict | None:
    """10:00 '그날의 핵심 테마' 재료.
    - semis: 아침 스냅샷의 필라델피아 반도체가 ±SEMI_MOVE% 넘게 움직였으면 삼성전자·SK하이닉스 현재가 (10:00 필수 한 줄)
    - checkpoints: 오늘 발송된 아침 브리핑의 체크포인트 항목, 그 안에 나온 국내 종목의 현재가(watch)"""
    from . import repeat      # 순환 import 방지
    quote = quote or naver.stock_basic
    out: dict = {}
    m, notes = load_morning(day, settings, bars_of=yahoo.daily_bars)        # 12/24 [3]: 고친 계산으로 다시
    m = m or {}
    sox = next((r for r in m.get("global_markets") or [] if r.get("symbol") == "^SOX"), None)
    watch: dict[str, dict] = {}

    def add(name: str, why: str):
        if name in watch:
            watch[name]["why"].append(why)
            return
        r = _try(errors, f"naver stock {name}", quote, KR_STOCK_CODES[name])
        if r and r.get("change_pct") is not None:
            watch[name] = {"name": name, "price": r.get("price"), "change_pct": r.get("change_pct"),
                           "change": r.get("change"), "why": [why]}

    if sox and sox.get("change_pct") is not None and abs(sox["change_pct"]) >= SEMI_MOVE:
        for n in SEMI_STOCKS:
            add(n, "필라델피아 반도체")
        # stocks: 시세를 정상으로 받은 종목(글에 꼭 있어야 함) / failed: 시세 수집 실패(차단하지 않고 경고만)
        out["semis"] = {"sox_change_pct": round(sox["change_pct"], 2),
                        # 12/21 [5]: 월요일·휴장 다음 날엔 '간밤' 대신 '지난 금요일(12/18)' (아침 us_session.label)
                        "session_label": (m.get("us_session") or {}).get("label") or basis.OVERNIGHT,
                        "stocks": [n for n in SEMI_STOCKS if n in watch],
                        "failed": [n for n in SEMI_STOCKS if n not in watch],
                        "basis": (m.get("basis") or {}).get("us_close", "")}
    text = morning_text_today(day, drafts_file)
    cps = repeat.checkpoint_lines(text) if text else []
    if cps:
        out["checkpoints"] = cps
        for cp in cps:
            for n in sorted(KR_STOCK_CODES, key=len, reverse=True):
                if n in cp:
                    add(n, "아침 체크포인트")
    if watch:
        out["watch"] = list(watch.values())
    if notes:
        out["review_notes"] = notes
    return out or None


def _flows(errors):
    out = {}
    for code in KR_INDEXES:
        r = _try(errors, f"naver trend {code}", naver.index_trend, code)
        if r:
            out[code] = r
    return out


def _section_states(snap: dict, day: date, settings: Settings) -> dict[str, tuple[str, str]]:
    """비어 있는 섹션이 '해당 없음'인 경우와 실패 이유 (나머지 빈 섹션은 coverage 가 '값을 못 받음'으로 봄)."""
    kind, out = snap["kind"], {}
    if kind == "weekly":
        if snap.get("next_week_events_failed"):
            out["next_week"] = (coverage.FAILED, "일정을 못 받음")
        elif not snap.get("next_week_events"):
            out["next_week"] = (coverage.NONE, "일정 0건")
        return out
    if kind == "morning":
        return out
    if not is_trading_day(day, settings.extra_holidays):
        return {k: (coverage.NONE, "국내 휴장") for k in ("kr_indexes", "flows", "since_morning", "morning_signal")}
    if kind == "midday" and not snap.get("since_morning"):
        out["since_morning"] = (coverage.FAILED, "오늘 아침 스냅샷 없음")
    if kind == "closing" and not snap.get("morning_vs_close"):
        out["morning_signal"] = (coverage.FAILED, "아침 신호 값(EWY·필라델피아 반도체) 또는 코스피 종가 없음")
    return out


def _prev_flow_records(day: date, settings: Settings) -> dict:
    """전 거래일 마감 때 저장한 연속·누적 기록. 불변 조건이 장중·마감 글의 일수가 이 기록에서 이어지는지 봄 (안정화 사례 4)."""
    return state.load(previous_trading_day(day, settings.extra_holidays)).get("flow_records") or {}


def _same_prev_close(day: date, rows: list[dict]) -> list[str]:
    """아침에 저장한 전일 종가가 있으면 그 기준으로 등락을 맞추고, 없으면 지금 값으로 저장."""
    prev = state.load(day).get("prev_close") or {}
    missing = [r for r in rows if (r.get("code") or r.get("symbol")) not in prev]
    if missing:   # 아침 기록이 없는 항목은 지금 값으로 기준을 만들어 저장
        prev.update(state.prev_close_from_indexes(missing, day))
        state.update(day, prev_close=prev)
    return state.apply_prev_close([r for r in rows if r not in missing], prev)


FUTURES_SYMBOLS = {"ES=F", "NQ=F"}
KR_OPEN_SYMBOLS = {"EWY"}        # 국장 출발 신호 블록 (미국 종가 기준)


def apply_seoul_fx(rows: list[dict], today: date, kind: str, now: datetime, settings: Settings, errors) -> None:
    """원/달러 등락 기준을 '전일 서울 외환시장 종가(15:30)'로 통일 (아침·10시·12시30분·마감 모두 같은 기준).
    마감시황(15:30 이후)은 값도 오늘 서울 종가(15:30)로. 기준을 못 받으면 야후 전일 종가 대비라고 그대로 표시."""
    fx = next((r for r in rows if r.get("symbol") == yahoo.FX_SYMBOL[0]), None)
    if not fx or fx.get("price") is None:
        return
    prev_day = previous_trading_day(today, settings.extra_holidays)
    base = close_today = None
    try:
        base = yahoo.seoul_fx_close(prev_day)
        after_close = (now.hour, now.minute) >= yahoo.SEOUL_FX_CLOSE
        if kind == "closing" and after_close and is_trading_day(today, settings.extra_holidays):
            close_today = yahoo.seoul_fx_close(today)
    except Exception as e:  # noqa: BLE001
        errors.append(f"원/달러 서울 종가: {e}")
    if not base:
        errors.append(f"원/달러: {prev_day.month}/{prev_day.day} 서울 종가(15:30)를 못 받아 야후 직전 종가 대비로 표시")
        fx["vs"] = "야후 직전 종가 대비"
        return
    # 12/22 [2]: 요일과 상관없이 항상 실제 날짜 '12/21(월) 서울 종가 대비' (전엔 직전 개장일이 어제면 '전일')
    # [실제: 사용자 전달 12/22 아침·10:00·12:30·마감 모두 '전일 서울 종가 대비']
    vs = basis.vs_seoul(prev_day)
    if close_today:
        fx["price"] = close_today
    change = fx["price"] - base
    fx.update({"prev_close": base, "change": change, "change_pct": change / base * 100,
               "base_date": prev_day.isoformat(),
               "vs": vs})        # 12/21 [16]: '오늘 서울 종가,' 중복 삭제 (블록 제목이 이미 '종가 기준')


FUT_STALE_SEC = 3 * 3600     # 선물 시세가 이보다 오래됐으면 휴장(주말·연휴) 중 → '휴장 전 마지막 시세'


def _fut_halted(r: dict, now: datetime) -> bool:
    pts = r.get("price_ts")
    return bool(pts) and now.timestamp() - pts > FUT_STALE_SEC


def halted_label(ts: float, tz) -> str:
    t = datetime.fromtimestamp(ts, tz)
    return f"휴장 전 마지막 시세 {_day_label(t.date())} {t:%H:%M}"


def mark_halted(rows: list[dict], now: datetime, tz) -> None:
    """원자재(WTI·금 등)도 선물이라 주말·휴장 중에는 멈춘 값: 줄 괄호에 시세 시각 (안정화 사례 12).
    전에는 블록 제목의 수집 시각만 있어 [실제: 12/21(월) 아침 '12/21 07:45 기준'] 방금 시세처럼 보였음."""
    for r in rows:
        ts = r.get("market_time")
        if r.get("symbol") in basis.COMMODITY and r.get("price") is not None and ts and now.timestamp() - ts > FUT_STALE_SEC:
            tail = re.sub(r"^\d{1,2}/\d{1,2}\([월화수목금토일]\) 마감, ", "", r.get("vs") or "")
            r["vs"] = halted_label(ts, tz) + (f", {tail}" if tail else "")


def kr_open_basis(us_date: str, now: datetime, rows: list[dict] | None = None) -> str:
    """국장 출발 신호 블록 기준: EWY 는 미국 종가, 선물은 실시간 → 둘 다 밝힘 ('종가 기준' 블록으로 오인되지 않게).
    12/21: 선물은 실행 시각이 아니라 실제 시세 시각. 월요일·휴장 다음 날 07:45는 선물 재개(08:00) 전이라
    '선물 휴장 전 마지막 시세 12/19(토) 06:59' [실제: 12/21 아침 '선물 12/21 07:45'로 잘못 나옴]."""
    fut = [r for r in rows or [] if r.get("symbol") in FUTURES_SYMBOLS and r.get("price_ts")]
    if rows is not None and not fut:
        return f"EWY {us_date} 미국 종가"
    if not fut:
        return f"EWY {us_date} 미국 종가 · 선물 {now.month}/{now.day} {now:%H:%M}"
    t = datetime.fromtimestamp(max(r["price_ts"] for r in fut), now.tzinfo)
    if any(_fut_halted(r, now) for r in fut):
        return f"EWY {us_date} 미국 종가 · 선물 {halted_label(t.timestamp(), now.tzinfo)}"
    return f"EWY {us_date} 미국 종가 · 선물 {t.month}/{t.day} {t:%H:%M}"


FUT_TIME_PREFIX = re.compile(r"^휴장 전 마지막 시세 [^,]+, ")
FUT_TIME_SUFFIX = re.compile(r" · \d{1,2}:\d{2} 시세$")


def kr_open_line_vs(rows: list[dict]) -> None:
    """12/21 regen [K7]③: 국장 출발 신호는 제목(basis.kr_open)에 선물 시세 시각이 이미 있음 → 선물 줄 괄호에서는 시각을 뺌
    [실제: 12/21 아침 수정 후 제목 '선물 휴장 전 마지막 시세 12/19(토) 06:59'와 줄 괄호에 같은 시각 두 번].
    원래 문구는 quote_note 에 남김(검수·재현용)."""
    for r in rows or []:
        if r.get("section") != "kr_open" or r.get("symbol") not in FUTURES_SYMBOLS or not r.get("vs"):
            continue
        vs = FUT_TIME_SUFFIX.sub("", FUT_TIME_PREFIX.sub("", r["vs"]))
        if vs != r["vs"]:
            r.setdefault("quote_note", r["vs"])
            r["vs"] = vs


def apply_futures_since_close(rows: list[dict], now: datetime, tz, errors, since_close: bool = False) -> list[dict]:
    """아침 선물: 일간 등락(현물과 같아짐) 대신 미국 정규장 마감(06:00, 서머타임 05:00) 이후 변화.
    계산할 수 없으면 그 선물 줄은 뺌."""
    out = []
    for r in rows:
        if r.get("symbol") not in FUTURES_SYMBOLS:
            out.append(r)
            continue
        try:
            s = yahoo.since_us_close(r["symbol"], now.timestamp())
        except Exception as e:  # noqa: BLE001
            s = None
            errors.append(f"{r.get('name')}: 마감 이후 변화 계산 실패({e})")
        if not s:
            errors.append(f"{r.get('name')}: 미국 정규장 마감 이후 변화를 계산할 수 없어 뺌")
            continue
        # 12/24 [8]: 야후 5분봉이 늦게 끊기는 때가 있음 → 1일 시세(regularMarketTime)가 더 새로우면 그 값
        # [실제: 12/24 16:21 작업 환경 NQ=F 5분봉 마지막 13:55, 1일 시세 시각 16:11 → 16:00 마감시황에 '13:55 시세']
        mt, live = r.get("market_time"), r.get("price")
        if live and mt and mt > (s.get("price_ts") or 0) and mt <= now.timestamp() + 60 and s.get("base"):
            s = dict(s, price=live, change=live - s["base"], change_pct=(live - s["base"]) / s["base"] * 100, price_ts=mt,
                     from_quote=True)
        hm = datetime.fromtimestamp(s["base_ts"], tz).strftime("%H:%M")
        base_day = datetime.fromtimestamp(s["base_ts"], ZoneInfo("America/New_York")).date()
        today = now.astimezone(tz).date() if now.tzinfo else now.date()
        # 12/21 [5]: 월요일·휴장 다음 날에는 '전일' 대신 실제 날짜 ('지난 금요일(12/18) 미국 정규장 마감 대비')
        # 12/22 [2]: 바로 전날이어도 '전일' 대신 '12/21(월)' (since_close: 마감·프리뷰의 '… 대비', 아침은 '… 이후')
        adjacent = (today - base_day).days == 1
        label = (basis.vs_us_close(base_day, today) if since_close else
                 f"미국 정규장 마감 {hm} 이후" if adjacent else
                 f"{basis.us_session_label(base_day, today)} 미국 정규장 마감 이후")
        pts = s.get("price_ts")
        if pts and now.timestamp() - pts > FUT_STALE_SEC:  # 12/21 [1]: 선물 휴장 중(재개 08:00 전) → 마지막 시세 시각
            label = f"{halted_label(pts, tz)}, " + label
        elif pts and now.timestamp() - pts > 5 * 60:   # 야후 선물 5분봉은 10분쯤 늦음 (12/10 확인) → 시세 시각을 밝힘
            label += f" · {datetime.fromtimestamp(pts, tz):%H:%M} 시세"
        r.update({"price": s["price"], "prev_close": s["base"], "change": s["change"], "change_pct": s["change_pct"],
                  "basis": "실시간", "vs": label, "price_ts": pts,
                  "base_date": base_day.isoformat()})
        out.append(r)
    return out


BTC = "BTC-USD"


def btc_utc0_label(now: datetime) -> str:
    """야후 1일 시세의 '전일 종가' 시점 = 지금이 속한 UTC 날짜의 0시 → 한국 시각 'M/D 09:00 대비'.
    12/21 regen [K7]①: '(한국 09:00(UTC 0시) 대비)' 대신 날짜를 붙임 [실제: 12/21 07:45 아침 = UTC 12/20 22:45 → 12/20 09:00]."""
    from datetime import timezone
    utc0 = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo("Asia/Seoul"))
    return f"{utc0.month}/{utc0.day} {utc0:%H:%M} 대비"


def apply_btc_24h(rows: list[dict], now: datetime, errors, bars_of=None) -> None:
    """12/21 [4]: 비트코인 등락률 기준을 밝힘. 야후 1일 시세의 '전일 종가'는 UTC 0시(한국 09:00) 값이라
    [실제: 야후 BTC-USD 1d 5분봉 첫 봉 00:00 UTC, chartPreviousClose 12/21] → 24시간 전 5분봉 대비로 다시 계산.
    기준은 실제 기준 봉의 시각으로 '(12/20 07:45 대비)'. 못 구하면 값은 그대로 두고 '(12/20 09:00 대비)'(UTC 0시)."""
    bars_of = bars_of or (lambda sym: yahoo._bars(sym, "5d"))
    kst = ZoneInfo("Asia/Seoul")
    for r in rows:
        if r.get("symbol") != BTC or r.get("price") is None:
            continue
        when, base, base_t = now.timestamp() - 86400, None, None
        try:
            before = [(t, c) for t, c in bars_of(BTC) if t < when]
            if before and when - before[-1][0] <= 30 * 60:
                base_t, base = before[-1][0] + 300, before[-1][1]      # 5분봉 종가 = 봉 시작 + 5분 시점 값
        except Exception as e:  # noqa: BLE001
            errors.append(f"비트코인 24시간 전 시세: {type(e).__name__}: {e}")
        if base:
            bt = datetime.fromtimestamp(base_t, kst)
            r.update({"prev_close": base, "change": r["price"] - base, "base_ts": base_t,
                      "change_pct": (r["price"] - base) / base * 100, "vs": f"{bt.month}/{bt.day} {bt:%H:%M} 대비"})
        else:
            r["vs"] = btc_utc0_label(now)


def _rankings(errors, size=15):
    out = {}
    for market in KR_INDEXES:
        for kind, label in (("up", "상승률 상위"), ("down", "하락률 상위"), ("marketValue", "시가총액 상위")):
            r = _try(errors, f"naver {kind} {market}", naver.ranking, kind, market, size)
            if r:
                out[f"{market} {label}"] = r
    return out


def stock_flows(snap: dict, today: date, errors, fetch=None, limit: int = 12) -> None:
    """특징주 후보(순위 목록 종목 중 기사·공시에 이름이 나온 종목)의 종목별 투자자 순매수(주, 네이버 확정치).
    오늘 날짜 값만 snap['stock_flows'] 에 넣음 (없으면 그 종목 수급 주장은 쓰지 않음 → stockflow.fix)."""
    fetch = fetch or naver.stock_trend
    texts = " ".join([n.get("title", "") for n in snap.get("news") or []] +
                     [f"{x.get('company', '')} {x.get('title', '')}" for x in snap.get("disclosures") or []])
    seen, flows, missing = set(), {}, []
    for rows in (snap.get("rankings") or {}).values():
        for r in rows:
            name, code = r.get("name"), r.get("code")
            if not name or not code or name in seen or name not in texts:
                continue
            seen.add(name)
            if len(seen) > limit:
                break
            f = _try(errors, f"종목 수급 {name}", fetch, str(code))
            if f and f.get("date") == today.isoformat():
                flows[name] = f
            else:
                missing.append(name)
    snap["stock_flows"] = flows
    snap["stock_flows_missing"] = missing


def _dart(settings: Settings, errors, start, end):
    if not settings.dart_api_key:
        return []
    d = settings.dart
    return _try(errors, "dart", dart.disclosures, settings.dart_api_key, start, end,
                d.get("corp_cls", ["Y", "K"]), d.get("keywords", []), d.get("max_items", 10)) or []


def _experts(settings: Settings, kind: str, errors, now: datetime, max_age_hours: float,
             snap: dict | None = None) -> list[dict]:
    if not (settings.naver_client_id and settings.naver_client_secret):
        return []
    cfg = settings.raw.get("experts", {}) or {}
    queries = list(cfg.get("watch", [])) + list(cfg.get(kind, []))
    limit = int(cfg.get("max_items", 4))
    morning = kind == "morning" and snap is not None
    # 아침: 관련성 필터로 빠질 몫까지 넉넉히 모은 뒤 걸러서 limit 명
    rows, errs = experts.collect(queries, settings.naver_client_id, settings.naver_client_secret,
                                 now.timestamp(), max_age_hours, limit + 4 if morning else limit)
    errors += errs
    if morning:
        judge = None
        from . import aiguard
        if aiguard.no_ai():
            aiguard.skip("전문가 관련성 Claude 판정 (단어 규칙만 적용)")
        elif settings.anthropic_api_key:
            from .writer import ClaudeWriter
            judge = ClaudeWriter(settings.anthropic_api_key, settings.claude_model,
                                 judge_model=getattr(settings, "claude_judge_model", None)).judge_relevance
        rows, audit = relevance.filter_views(rows, snap, limit, judge)
        snap["expert_audit"] = audit          # 검수 DM '🎙 전문가 점검'에 표시 (필터가 실제로 돌았는지 확인용)
    return rows


def _calendar_items(settings: Settings, errors, start: date, end: date,
                    status: dict | None = None) -> tuple[list[dict], list[dict]]:
    """(자동 수집 일정 원본 목록[priority 포함], 직접 등록한 일정[날짜별]).
    status 를 넘기면 수집 자체가 실패했을 때 status['failed']=True ('일정 없음'과 구분, 12/14 요청)."""
    cfg = settings.raw.get("calendar", {}) or {}
    manual = events.between(start, end)
    if not cfg.get("auto", True):
        return [], manual
    fomc_days = _try(errors, "fed calendar", fed.decision_days)
    try:
        items, errs = econcal.collect(start, end, lambda d: is_trading_day(d, settings.extra_holidays),
                                      float(cfg.get("earnings_min_market_cap_billion", 100)),
                                      int(cfg.get("earnings_per_day", 6)), fomc_days=fomc_days)
    except Exception as e:  # noqa: BLE001
        items, errs = [], [f"{econcal.CALENDAR_FAILED}: {type(e).__name__}: {e}"]
    if status is not None and any(e.startswith(econcal.CALENDAR_FAILED) for e in errs):
        status["failed"] = True
    if status is not None:                     # 12/16 [F]10: 하루만 실패한 날 (본문에 그 날짜 표시)
        status["failed_days"] = [econcal.failed_span(date.fromisoformat(e.split(": ", 1)[1]))
                                 for e in errs if e.startswith(econcal.DAY_FAILED)]
        status["failed_dates"] = [e.split(": ", 1)[1][:10] for e in errs if e.startswith(econcal.DAY_FAILED)]
        # 12/21 [U2]: 실적 일정 실패한 미국 동부 날짜 (조용히 빠지면 '일정 없음'처럼 보임)
        status["earnings_failed_dates"] = [m.group(1) for e in errs
                                           for m in [re.match(r"earnings calendar (\d{4}-\d{2}-\d{2}):", e)] if m]
    errors += [e for e in errs if not e.startswith(econcal.DAY_FAILED)]
    from . import releases
    from .sources import ffcal
    ff = _try(errors, "ForexFactory 일정(전년비·전월비 구분)", ffcal.fetch) or []
    releases.label_calendar(items, ff)
    return items, manual


_EV_TIME = re.compile(r"^(\d{2}):(\d{2}) (\S+) (.+?)(?: \(|$)")


def split_released_today(snap: dict, now: datetime) -> list[dict]:
    """12/23 [6]: 아침 '📅 오늘 일정'에서 브리핑 시각 전(00:00~지금)에 이미 발표된 지표를 빼고 snap['released_before_brief']에.
    이 이름들은 발표 결과 수집 대상에 더해져 실제치와 함께 📢 발표 결과로 감
    [실제: 사용자 전달 12/23 아침 '00:00 소비자신뢰지수'가 앞으로 나올 일정처럼 나옴]."""
    hm = now.strftime("%H:%M")
    moved = []

    def keep(t: str) -> bool:
        m = _EV_TIME.match(t if isinstance(t, str) else "")
        if m and f"{m.group(1)}:{m.group(2)}" <= hm and "실적" not in t and "휴장" not in t and "폐장" not in t:
            if not any(x["text"] == t for x in moved):
                moved.append({"time": f"{m.group(1)}:{m.group(2)}", "flag": m.group(3), "name": m.group(4).strip(), "text": t})
            return False
        return True
    snap["today_events"] = [t for t in snap.get("today_events") or [] if keep(t)]
    for d in snap.get("this_week_events") or []:
        if d.get("date") == now.date().isoformat():
            d["items"] = [t for t in d.get("items") or [] if keep(t)]
    if moved:
        snap["released_before_brief"] = moved
    return moved


def drop_released(items: list[dict], now: datetime | None) -> list[dict]:
    """이미 발표된 실적(발표 시각 지남)은 일정에서 뺌 → 📢 발표 결과에서 다룸 (12/10 요청)."""
    if now is None:
        return items
    return [i for i in items if not ((i.get("earnings") or {}).get("release_kst") and i["earnings"]["release_kst"] <= now)]


PREV_CELL = re.compile(r"(?:^|\s)(?:🇰🇷|🇺🇸|🇨🇳|🇯🇵|🇪🇺|🇩🇪)\s(?P<name>.+?)(?:\s\(|$)")


def changed_previous(rows: list[dict], before: list[tuple[str, list[dict]]]) -> list[str]:
    """2027-01-01 [H]7: 같은 발표(이름·시각)의 '이전' 칸이 앞 브리핑이 받은 값과 달라졌으면 두 값과 원본 행을 관리자에게 [실제: 12/15 한국 수출 이전 100.2% → 93.9%].
    rows: 지금 calendar_rows, before: [(브리핑 이름, 그때 calendar_rows)] 최근 것부터."""
    def key(x):
        m = PREV_CELL.search(str(x.get("text") or ""))
        hm = re.search(r"\d{1,2}:\d{2}", str(x.get("text") or ""))
        return (m["name"], hm.group(0) if hm else "") if m else None

    def prevs(x):
        return {str(r.get("event")): str(r.get("previous")) for r in x.get("rows") or [] if r.get("previous")}
    out = []
    for x in rows or []:
        if not (k := key(x)):
            continue
        for label, old in before:
            y = next((o for o in old or [] if key(o) == k), None)
            if not y:
                continue
            for ev, was in prevs(y).items():
                new = prevs(x).get(ev)
                if new and new != was:
                    raw = next(r for r in x["rows"] if str(r.get("event")) == ev)
                    out.append(f"{k[0]} '이전' 값이 바뀜: {label} {was} → 지금 {new}. 원본 행: 발표 {raw.get('actual') or '-'}·예상 {raw.get('consensus') or '-'}·이전 {new} → 새 값을 씀, 공식 발표로 확인")
            break
    return out


def _calendar_rows_before(kind: str, today: date, settings) -> list[tuple[str, list[dict]]]:
    from . import daystate
    prev = previous_trading_day(today, settings.extra_holidays)
    wants = ([(today, "morning")] if kind == "closing" else []) + [(prev, "closing"), (prev, "morning")]
    out = []
    for d, k in wants:
        s = daystate.load_snapshot(d, k, settings)
        if s and s.get("calendar_rows"):
            out.append((f"{d.month}/{d.day} {'아침' if k == 'morning' else '마감'}", s["calendar_rows"]))
    return out


def calendar_warnings(items: list[dict]) -> list[str]:
    """검수 DM 경고: 예상=이전(수집 칸 섞임 의심), 기준(전년비·전월비) 모름으로 값 생략, 실적 EPS 이상치.
    본문 문구는 그대로 두고 관리자에게만 (12/13 주간 브리핑 '미시간 (예상 55.7, 이전 55.7)')."""
    out = []
    for i in items:
        if i.get("same_forecast_previous"):
            out.append(f"일정 예상치와 이전치가 같음(예상 {i.get('same_value', '?')}) → 본문엔 이전만: {i['text']}")
        for k in ("calendar_warning", "eps_warning"):
            if i.get(k):
                out.append(i[k])
    return out


def _calendar(settings: Settings, errors, start: date, end: date, now: datetime | None = None,
              warnings: list | None = None, status: dict | None = None) -> list[dict]:
    """직접 등록한 일정 + 자동 수집 일정(경제지표·미국 대형주 실적·국내 옵션만기)을 날짜별로.
    warnings 를 넘기면 실제로 싣는 일정의 검수 경고를 채움."""
    items, manual = _calendar_items(settings, errors, start, end, status)
    items = drop_released(items, now)
    cfg = settings.raw.get("calendar", {}) or {}
    picked = econcal.top(items, int(cfg.get("max_items", 14)))
    if warnings is not None:
        warnings += calendar_warnings(picked)
    return econcal.group(picked, manual)


UPCOMING_DAYS = 6          # 다가오는 주요 일정: 오늘부터 6일 뒤까지
UPCOMING_MAX = 4
UPCOMING_MAX_NEXT_WEEK = 6   # 금요일 마감: 다음 주 주요 일정


TONIGHT_UNTIL = (8, 0)        # '오늘 밤 미국장': 지금부터 다음 날 08:00 전까지


def tonight_us(items: list[dict], now: datetime) -> list[str]:
    """그날 밤~다음 날 새벽 주요 미국 이벤트 → ['FOMC 금리 결정 12/10(목) 04:00', '연준 의장 기자회견 04:30']
    (날짜가 앞 항목과 같으면 시각만)."""
    until = datetime.combine(now.date() + timedelta(days=1), time(*TONIGHT_UNTIL), tzinfo=now.tzinfo)
    us = [i for i in items if i.get("kst") and now <= i["kst"] < until and not i.get("earnings")
          and (i.get("flag") == "🇺🇸" or "🇺🇸" in i.get("text", ""))]
    # 12/23 [18]: 주요 일정과 같은 시각의 다른 미국 지표도 함께, 예상치·이전치 포함
    # [실제: 사용자 전달 12/23 마감 '근원 PCE 물가 12/23(수) 22:30'만 있고 같은 시각 GDP 빠짐]
    top_times = {i["kst"] for i in us if i.get("priority", 2) <= 1}
    picked = sorted([i for i in us if i["kst"] in top_times], key=lambda i: (i["kst"], i.get("priority", 2)))
    out, last = [], None
    for i in picked:
        d = i["kst"].date()
        when = i["kst"].strftime("%H:%M") if d == last else f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]}) {i['kst']:%H:%M}"
        name = re.sub(r"(?<=\S)\((뉴욕 \d{1,2}:\d{2})\)", r" (\1)", str(i.get("name") or "").removeprefix("미국 "))
        m = re.search(r"\(((?:예상|이전)[^()]*)\)", str(i.get("text", "")))
        # 12/24 [8]: 시각을 먼저 '12/25(금) 03:00 🇺🇸 뉴욕증시 조기 폐장 (뉴욕 13:00)'
        line = f"{when} 🇺🇸 {name}" + (f" ({m.group(1)})" if m else "")
        if line not in out:
            out.append(line)
        last = d
    return out


_OLD_TONIGHT = re.compile(r"^(?P<name>.+?) (?P<when>(?:\d{1,2}/\d{1,2}\([월화수목금토일]\) )?\d{2}:\d{2})(?P<extra> \((?:예상|이전)[^()]*\))?$")


def time_first(entry: str) -> str:
    """예전 형식 '근원 PCE 물가 12/23(수) 22:30 (예상 …)' → '12/23(수) 22:30 🇺🇸 근원 PCE 물가 (예상 …)' (이미 새 형식이면 그대로)."""
    if re.match(r"^(?:\d{1,2}/\d{1,2}\([월화수목금토일]\) )?\d{2}:\d{2} ", entry):
        return entry
    m = _OLD_TONIGHT.match(entry)
    if not m:
        return entry
    name = re.sub(r"(?<=\S)\((뉴욕 \d{1,2}:\d{2})\)", r" (\1)", m.group("name"))
    return f"{m.group('when')} 🇺🇸 {name}{m.group('extra') or ''}"


TONIGHT_EVENT_WORDS = ("FOMC", "연준 의장", "파월", "CPI", "PCE", "고용보고서", "비농업", "점도표", "기준금리")
US_ONLY_WORDS = ("FOMC", "연준 의장", "파월", "점도표")


def _save_halts(day: date, found: list[dict]) -> None:
    """그날 확인된 사이드카·서킷브레이커를 상태 파일에 누적 (같은 문구는 한 번)."""
    if not found:
        return
    have = list(state.load(day).get("market_halts") or [])
    texts = {h.get("text") for h in have}
    have += [h for h in found if h.get("text") not in texts]
    state.update(day, market_halts=have)


def checkpoint_title(today: date, next_day: date) -> str:
    """마감시황 체크포인트 제목: 다음 거래일이 다음 주(금요일, 또는 공휴일로 주를 넘김)면 '다음 주 체크포인트' (12/13 요청)."""
    return "다음 주 체크포인트" if next_day.isocalendar()[:2] != today.isocalendar()[:2] else "내일 체크포인트"


def drop_tonight_dups(tomorrow: list, upcoming: list, tonight: list[str]) -> tuple[list, list]:
    """마감시황: '오늘 밤 미국장 미리보기'에 나온 이벤트(FOMC 등)는 '내일 체크포인트' 일정에서 뺀다."""
    words = {w for w in TONIGHT_EVENT_WORDS if any(w in t for t in tonight)}
    if not words:
        return tomorrow, upcoming

    def text(x):
        return x if isinstance(x, str) else str(x.get("text") or x.get("name") or "")
    def dup(t):   # CPI·고용 같은 이름은 다른 나라 지표(중국 CPI 등)와 겹치므로 미국 일정일 때만
        return any(w in t and (w in US_ONLY_WORDS or "🇺🇸" in t or "미국" in t) for w in words)
    keep = lambda xs: [x for x in xs if not dup(text(x))]   # noqa: E731
    return keep(tomorrow), keep(upcoming)


DATED = re.compile(r"(?:내일|\d{1,2}/\d{1,2})\([월화수목금토일]\)")
NIGHT_UNTIL_HOUR = 6          # 12/21 [11]: 다음 날 00:00~05:59 발표는 그 전날 밤 일정 (12/23 00:00 소비자신뢰지수 → 12/22 밤)


def morning_events(settings: Settings, errors, today: date, week_start: bool, next_day: date | None = None,
                   now: datetime | None = None, closing: bool = False) -> dict:
    """아침 일정.
    - 월요일(주 첫 개장일): 이번 주 일정 전체(this_week_events) + 오늘 일정
    - 화~금: 오늘 일정 + 내일 일정 + 모레 이후 1주일 안의 주요 이벤트(FOMC·CPI 등)는 'D-2'처럼 남은 날짜와 함께
    D-N 표시는 '다가오는 주요 일정'에만 (내일 일정에는 붙이지 않음)."""
    if week_start:
        warns: list[str] = []
        st: dict = {}
        week = _calendar(settings, errors, today, today + timedelta(days=6 - today.weekday()), now=now, warnings=warns,
                         status=st)
        todays = [d for d in week if d["date"] == today.isoformat()]
        return {"this_week_events": week, "today_events": todays[0]["items"] if todays else [],
                "tomorrow_events": [], "upcoming_key": [], "calendar_warnings": warns,
                "calendar_failed": bool(st.get("failed"))}
    tomorrow = next_day or today + timedelta(days=1)     # 마감시황은 다음 거래일 (금요일 → 월요일)
    st: dict = {}
    # 12/18 [H3]3: 다음 거래일이 다음 주면(금요일 마감) 다음 주 금요일까지 주요 일정 D-N
    # [실제: 12/18 금요일 '다음 주 체크포인트'에 12/23 PCE 없음]
    next_week = tomorrow.isocalendar()[:2] != today.isocalendar()[:2]
    until = tomorrow + timedelta(days=4 - tomorrow.weekday()) if next_week else today + timedelta(days=UPCOMING_DAYS)
    up_max = UPCOMING_MAX_NEXT_WEEK if next_week else UPCOMING_MAX
    items, manual = _calendar_items(settings, errors, today, max(tomorrow, until), st)
    items = drop_released(items, now)
    cfg = settings.raw.get("calendar", {}) or {}

    def dday(it):
        return (it["kst_date"] - today).days

    # 12/18 [H3]2: 다음 거래일이 내일이 아니면(금요일 등) 오늘 밤~내일 새벽(08시 전) 일정은 '오늘 일정'에 '내일(토) 00:00'으로
    # [실제: 12/18 아침 '오늘 일정'에 '00:00 미국 미시간대' - 실제로는 12/19(토) 00:00]
    nxt_day = today + timedelta(days=1)
    if tomorrow != nxt_day:
        for i in items:
            if i.get("kst") and i["kst_date"] == nxt_day and i["kst"].hour < 8:
                i["kst_date"] = today
                i["text"] = re.sub(r"^\d{1,2}:\d{2} ", f"내일({WEEKDAYS[nxt_day.weekday()]}) {i['kst']:%H:%M} ", i["text"])
    if closing:
        # 12/21 [11] 마감 체크포인트: 다음 거래일 다음 날 00:00~05:59 발표는 다음 거래일 밤 일정으로, 실제 날짜를 붙임
        # [실제: 12/21 마감 '내일 체크포인트'에 12/23 00:00 미국 소비자신뢰지수 없음]
        after = tomorrow + timedelta(days=1)
        for i in items:
            if i.get("kst") and i["kst_date"] == after and i["kst"].hour < NIGHT_UNTIL_HOUR:
                i["kst_date"] = tomorrow
                i["text"] = re.sub(r"^\d{1,2}:\d{2} ", f"{after.month}/{after.day}({WEEKDAYS[after.weekday()]}) {i['kst']:%H:%M} ", i["text"])
    # 2027-01-01 [H]2: 오늘이 아닌 일정은 그 줄에 날짜. 아침 '내일 일정 (12/31(목))'은 제목에 날짜가 있어 자정~새벽 시각만 '내일(목) 04:00',
    # 마감 체크포인트는 전부 '12/31(목) …' [실제: 12/30 체크포인트 '04:00 FOMC 의사록' 날짜 없음]
    for i in items:
        if i["kst_date"] != tomorrow or tomorrow == today or DATED.match(i["text"]):
            continue
        if closing:
            i["text"] = f"{tomorrow.month}/{tomorrow.day}({WEEKDAYS[tomorrow.weekday()]}) {i['text']}"
        elif tomorrow == nxt_day and i.get("kst") and i["kst"].hour < NIGHT_UNTIL_HOUR:
            i["text"] = f"내일({WEEKDAYS[tomorrow.weekday()]}) {i['text']}"
    near = econcal.top([i for i in items if i["kst_date"] <= tomorrow], int(cfg.get("max_items", 14)))
    grouped = econcal.group(near, [m for m in manual if m["date"] <= tomorrow.isoformat()])
    by_day = {d["date"]: d["items"] for d in grouped}
    far = sorted([i for i in items if i["kst_date"] > tomorrow and i.get("priority", 2) <= 1],
                 key=lambda i: (i["kst_date"], i["kst"] is None, i["kst"] or datetime.min.replace(tzinfo=settings.tz)))
    # 12/21 [11]: 주요 일정(1순위)이 있는 날의 다른 미국 지표(GDP 등 2순위, 실적 제외)도 같이 [실제: 12/23 PCE 와 같은 날 GDP 빠짐]
    # 12/22 [4]: 아침·마감 모두 이번 주(다음 거래일이 다음 주면 그 주) 남은 경제지표(2순위, 실적 제외)를 전부
    # [실제: 사용자 전달 12/22 아침·마감에 12/24(목) 22:30 신규 실업수당 청구건수 없음]
    days_ = {i["kst_date"] for i in far[:up_max]}
    week_end = tomorrow + timedelta(days=4 - tomorrow.weekday()) if next_week else today + timedelta(days=4 - today.weekday())

    def _this_week(i):
        d = i["kst_date"]       # 금요일 밤 → 토요일 새벽(06시 전) 발표까지 이번 주
        return d <= week_end or (d == week_end + timedelta(days=1) and i.get("kst") and i["kst"].hour < NIGHT_UNTIL_HOUR)
    extra = [i for i in items if i["kst_date"] > tomorrow and i.get("priority", 2) == 2 and not i.get("earnings")
             and i not in far and (i["kst_date"] in days_ or _this_week(i))]
    far = sorted(far[:up_max] + extra, key=lambda i: (i["kst_date"], i["kst"] is None,
                                                      i["kst"] or datetime.min.replace(tzinfo=settings.tz)))
    up_max = len(far)
    upcoming = []
    for i in far[:up_max]:
        d = i["kst_date"]
        upcoming.append(f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]}) {i['text']} (D-{dday(i)})")
    return {"today_events": by_day.get(today.isoformat(), []), "tomorrow_events": by_day.get(tomorrow.isoformat(), []),
            "tomorrow_label": f"{tomorrow.month}/{tomorrow.day}({WEEKDAYS[tomorrow.weekday()]})",
            "upcoming_key": upcoming,
            "tonight_us": tonight_us(items, now) if now else [],
            # 수집 원본(예상·이전 칸 그대로)과 예상=이전 경고 → 파싱·출처 문제를 나중에 스냅샷으로 대조
            "calendar_rows": [{"text": i["text"], "rows": i.get("rows", [])} for i in near + far[:up_max]
                              if i.get("rows")],
            "calendar_warnings": calendar_warnings(near + far[:up_max]),
            "calendar_failed": bool(st.get("failed"))}


def _us_last_session(errors) -> dict:
    """가장 최근 미국장(일요일에 실행하면 지난주 마지막 세션) 지수·업종·빅테크·공포탐욕 지수."""
    out: dict = {}
    idx, errs = yahoo.quotes(yahoo.US_INDEX_SYMBOLS)
    errors += errs
    out["indexes"] = idx
    ts = next((r.get("market_time") for r in idx if r.get("market_time")), None)
    if ts:
        d = datetime.fromtimestamp(ts, ZoneInfo("America/New_York")).date()
        out["session_date"] = f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]})"
    sectors, errs = yahoo.quotes(yahoo.SECTOR_SYMBOLS)
    errors += errs
    out["sectors"] = sorted([r for r in sectors if r.get("change_pct") is not None],
                            key=lambda r: r["change_pct"], reverse=True)
    big, errs = yahoo.quotes(yahoo.BIGTECH_SYMBOLS)
    errors += errs
    out["bigtech"] = big
    if ts:                                               # 안정화 A: 일요일 글의 미국장도 날짜 붙은 일봉 기준으로
        rows = idx + sectors + big
        for r in rows:
            if _et_date(r) == d:
                r["basis"] = "미국 종가"
        pin_us_close(rows, d, errors)
        out["sectors"] = sorted([r for r in sectors if r.get("change_pct") is not None],
                                key=lambda r: r["change_pct"], reverse=True)
        out["bigtech"] = [r for r in big if r.get("change_pct") is not None]
    out["fear_greed"] = _try(errors, "cnn fear&greed", cnn.fear_greed)
    return out


WEEKDAYS = "월화수목금토일"


session_label = basis.session_label          # 표기는 basis.py 한곳에서만 (안정화 A)


def _us_session_date(rows: list[dict]) -> date | None:
    ts = next((r.get("market_time") for r in rows if r.get("symbol") == "^GSPC" and r.get("market_time")), None)
    return datetime.fromtimestamp(ts, ZoneInfo("America/New_York")).date() if ts else None


US_CLOSE_SYMBOLS = {"^GSPC", "^IXIC", "^DJI", "^SOX", "^VIX", "EWY", "^TNX", "^RUT", "DX-Y.NYB"}


EWY_PRICE_TOL = 0.05          # 전날 발송 가격 × (1+등락률) 과 5% 넘게 다르면 가격 빼고 관리자 경고 (12/17 [G]1)
EWY_SENT = re.compile(r"EWY\)?\s*([\d,]+\.\d+)\s*(?:달러)?")


def _prev_sent_ewy(today: date) -> tuple[float, str] | None:
    """가격이 있는 마지막 아침 발송본의 EWY 가격과 그 발송 날짜.
    12/18 [H4]2: 직전 발송본에 가격이 없으면(12/16 '한국 ETF(EWY) 🔽-3.30%') 거슬러 올라감 (최근 10개)."""
    from . import repeat
    sent = [d for d in repeat._published(None) if d.get("kind") == "morning" and str(d.get("created_at", ""))[:10] < today.isoformat()]
    for last in sorted(sent, key=lambda d: d.get("created_at", ""), reverse=True)[:10]:
        m = EWY_SENT.search(last.get("text") or "")
        if m:
            return float(m.group(1).replace(",", "")), str(last.get("created_at", ""))[:10]
    return None


def _ewy_factor(r: dict, sent_day: str, bars_of) -> tuple[float, str]:
    """발송 때 본 미국 거래일 → 지금 미국 거래일 사이 수정 종가 비율(분배금 제외 수익률)과 설명.
    일봉을 못 받거나 날짜를 못 맞추면 (1+오늘 등락률)."""
    one = (1 + r["change_pct"] / 100, f"(1{r['change_pct']:+.2f}%)")
    us_day = date.fromisoformat(r["pinned_to"]) if r.get("pinned_to") else _et_date(r)
    try:
        bars = bars_of("EWY")
    except Exception:  # noqa: BLE001
        return one
    before = [d for d in bars if d < date.fromisoformat(sent_day)]
    if not before or not us_day or us_day not in bars:
        return one
    s0 = max(before)
    if s0 >= us_day:
        return one
    f = bars[us_day][1] / bars[s0][1]
    return f, f"({s0.month}/{s0.day}→{us_day.month}/{us_day.day} 수정 종가 {(f - 1) * 100:+.2f}%)"


def ewy_price_check(rows: list[dict], today: date, tz, prev=None, events_of=None, bars_of=None) -> tuple[str, list[str]]:
    """(결과 한 줄, 관리자 경고). 기대 가격 = 전날 발송 가격 × (1+등락률). 5% 넘게 다르면 분배금·분할로 설명되는지 보고,
    설명되면 가격 유지 + 줄에 '(M/D 분배금 X달러 반영)', 아니면 가격을 빼서(본문 '가격 확인 못 함') 경고."""
    r = next((x for x in rows if x.get("symbol") == "EWY"), None)
    if not r or r.get("price") is None or r.get("change_pct") is None:
        return "EWY 가격 검사: 가격·등락률 없음 → 검사 안 함", []
    prev = prev if prev is not None else _prev_sent_ewy(today)
    if not prev:
        return "EWY 가격 검사: 가격 있는 아침 발송본 없음(최근 10개) → 검사 안 함", []
    p0, sent_day = prev
    factor, how = _ewy_factor(r, sent_day, bars_of or yahoo.daily_bars)
    exp = p0 * factor
    gap = abs(r["price"] - exp) / exp
    head = (f"EWY 가격 검사: 지금 {r['price']:,.2f} vs 가격 있는 마지막 발송({sent_day[5:].replace('-', '/')}) {p0:,.2f}×{how}"
            f"={exp:,.2f}, 차이 {gap * 100:.1f}%")
    if gap <= EWY_PRICE_TOL:
        return head + " → 통과", []
    since = datetime.combine(date.fromisoformat(sent_day), time(0), tzinfo=tz).timestamp()
    ev = (events_of or yahoo.corporate_events)("EWY", since)
    adj = (p0 - ev["div"]) / ev["split"] * factor
    if (ev["div"] or ev["split"] != 1) and abs(r["price"] - adj) / adj <= EWY_PRICE_TOL:
        what = []
        if ev["div"]:
            d = datetime.fromtimestamp(ev["div_dates"][0], tz)
            what.append(f"{d.month}/{d.day} 분배금 {ev['div']:,.2f}달러")          # 출처: 야후 일봉 events(div)
        if ev["split"] != 1:
            what.append(f"분할 {ev['split']:g}:1")
        r["vs"] = " · ".join(what) + " 반영"
        msg = f"{head} → {', '.join(what)} 반영하면 {adj:,.2f} (차이 {abs(r['price'] - adj) / adj * 100:.1f}%) → 가격 유지, 줄에 반영 표시"
        return msg, [msg]
    r["as_of"] = r.get("as_of") or ""
    r["price"] = None                                  # 본문: '가격 확인 못 함 (시세 시각)'
    msg = f"{head} → 5% 초과, 분배금·분할로도 설명 안 됨 → 본문에서 가격 뺌"
    return msg, [msg]


def _stamp(ts, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%m/%d %H:%M") if ts else ""


def _et_date(r: dict) -> date | None:
    ts = r.get("market_time")
    return datetime.fromtimestamp(ts, ZoneInfo("America/New_York")).date() if ts else None


previous_us_trading_day = basis.previous_us_trading_day


def _prev_close_from_snapshots(symbol: str, day: date, folder: Path | None = None) -> float | None:
    """그 미국 거래일(day) 종가를 앞서 저장한 스냅샷(다음 날 한국 아침·미국 마감)에서 찾음. 시세 시각이 뉴욕 day 인 값만."""
    folder = folder or DATA_DIR / "snapshots"
    for f in sorted(folder.glob(f"{day + timedelta(days=1)}_*.json")) + sorted(folder.glob(f"{day}_*.json")):
        try:
            snap = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for k in ("global_markets", "us_indexes", "us_sectors"):
            for r in snap.get(k) or []:
                if r.get("symbol") == symbol and r.get("price") and r.get("basis") != "미국 장중" and (
                        r.get("pinned_to") == day.isoformat() or _et_date(r) == day):
                    return float(r["price"])
    return None


def pin_us_close(rows: list[dict], us_day: date, errors: list[str], bars_of=None, prev_close_of=None) -> None:
    """12/18 [H4]1: 미국 종가 항목의 등락률을 그 미국 거래일 일봉(수정 종가)으로 고정.
    장 시간 밖 실행 때 야후 1일 시세의 '전일 종가'가 바뀌어 등락률이 달라졌음
    [실제: 12/17 23:05 배포 뒤 점검 DM - S&P500 아침 +1.17% vs 미리보기 -0.15%, 다우 +0.43% vs -1.20%, 지수 값은 같음]."""
    bars_of = bars_of or yahoo.daily_bars
    for r in rows:
        if r.get("basis") != "미국 종가":
            continue
        want = previous_us_trading_day(us_day)
        r["expected_prev_date"] = want.isoformat()
        try:
            bars = bars_of(r["symbol"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"미국 종가 기준 고정 {r['symbol']}: {type(e).__name__}: {e}")
            bars = {}
        if us_day not in bars:                        # 그날 일봉이 아직 없음 → 1일 시세의 가격 + 앞선 스냅샷의 직전 종가
            prev = (prev_close_of or _prev_close_from_snapshots)(r["symbol"], want)
            if prev and r.get("price"):
                basis.set_change(r, r["price"], prev, want, rate=r["symbol"] in yahoo.RATE_SYMBOLS)
                r["prev_close_source"] = "앞선 스냅샷"
            else:                                     # 야후 등락률은 무엇과 비교한 것인지 모름 → 비움 (12/24 사례 1)
                errors.append(f"미국 종가 기준 {r['symbol']}: {want:%m/%d} 종가 없음 → 등락률을 쓰지 않음")
                basis.drop_change(r, f"{want:%m/%d} 종가 없음")
            continue
        try:
            # 12/24 긴급: 야후 일봉에 직전 거래일이 빠지면 그 전날과 비교해 등락률이 하루 밀렸음
            # [실제: 12/24 작업 환경 야후 ^GSPC 1개월 일봉 12/18·12/21·12/23 (12/22 없음) → S&P500 +0.40%(12/21 7,349.16 대비)]
            c, base, base_day, src = basis.dated_base(r["symbol"], bars, us_day, prev_close_of or _prev_close_from_snapshots)
        except basis.BaseMissing as e:
            errors.append(f"미국 종가 기준 {r['symbol']}: {e} → 등락률을 쓰지 않음")
            basis.drop_change(r, f"{e.want:%m/%d} 종가 없음")       # 안정화 A: 틀린 +0.40% 보다 빈칸이 낫다
            continue
        if src != "일봉":
            r["prev_close_source"] = src
        basis.set_change(r, c, base, base_day, rate=r["symbol"] in yahoo.RATE_SYMBOLS)
        r["pinned_to"] = us_day.isoformat()


def _us_stock_quotes(rows: list[dict], us_day: date, session: dict, errors: list[str], bars_of=None, prev_close_of=None) -> dict:
    """기사에 나온 미국 종목 {이름: 줄}: 다른 미국 종가와 같은 규칙으로 기준 날짜를 고정 (안정화 사례 1)."""
    for r in rows:
        r["basis"] = "미국 종가" if _et_date(r) == us_day else "실시간"
    pin_us_close(rows, us_day, errors, bars_of, prev_close_of)
    live = [r for r in rows if r["basis"] == "실시간"]
    errors += basis.rebase_live(live, {r.get("symbol") for r in live}, bars_of or yahoo.daily_bars,
                                prev_close_of=prev_close_of or _prev_close_from_snapshots)
    if session.get("intraday"):
        for r in rows:
            r["basis"] = "미국 장중"
    keep = ("symbol", "name", "price", "prev_close", "change", "change_pct", "base_date", "pinned_to", "market_time", "basis",
            "prev_unverified")
    return {r["name"]: {**{k: r[k] for k in keep if k in r}, "session": session.get("date", "")} for r in rows}


def mark_basis(rows: list[dict], us_day: date, tz) -> None:
    """값마다 시각(as_of)과 기준(basis)을 붙임: 미국 종가 종목이면서 마지막 시세가 그 미국 거래일(us_day)이면
    '미국 종가', 아니면(주말·장전 거래로 날짜가 바뀐 VIX·10년물 등) '실시간'."""
    for r in rows:
        r["as_of"] = _stamp(r.get("market_time"), tz)
        r["basis"] = "미국 종가" if r.get("symbol") in US_CLOSE_SYMBOLS and _et_date(r) == us_day else "실시간"


ET = ZoneInfo("America/New_York")


def us_market_open(now: datetime, us_day: date | None) -> bool:
    """미국 정규장이 열려 있는 시간인지 (뉴욕 시각 평일 09:30~16:00, 한국시간 23:30~06:00 / 서머타임 22:30~05:00)
    이면서 마지막 S&P500 시세가 오늘(뉴욕) 거래일 것. 휴장일이면 시세 날짜가 달라 False."""
    et = now.astimezone(ET)
    return (et.weekday() < 5 and (9, 30) <= (et.hour, et.minute) < (16, 0) and us_day == et.date())


def apply_us_intraday(snap: dict, rows: list[dict], now: datetime, tz) -> bool:
    """미국 장중에 돌린 아침 브리핑(/run morning live): '미국 종가'가 아니라 '미국 장중 (HH:MM 기준)'."""
    us_day = _us_session_date(rows)
    if not us_market_open(now, us_day):
        return False
    ts = next((r.get("market_time") for r in rows if r.get("symbol") == "^GSPC" and r.get("market_time")), None)
    hm = datetime.fromtimestamp(ts, tz).strftime("%H:%M") if ts else now.astimezone(tz).strftime("%H:%M")
    for r in rows:
        if r.get("basis") == "미국 종가":
            r["basis"] = "미국 장중"
    snap["us_session"] = {**(snap.get("us_session") or {}), "label": "미국 장중", "intraday": True}
    snap.setdefault("basis", {})["us_close"] = f"{hm} 기준"
    return True


_day_label = basis.day_label


def _week_base(r: dict) -> date | None:
    """주간 줄의 비교 기준일. 옛 스냅샷처럼 날짜가 없으면 None."""
    d = r.get("week_ago_date") or r.get("want_base_date")
    return date.fromisoformat(str(d)[:10]) if d else None


def _split_weekly(snap: dict, rows: list[dict], now: datetime) -> None:
    """지난주 성적표: 종가 기준 값(last_week)과 주말에도 움직이는 실시간 값(last_week_live)을 다른 블록으로.
    블록 제목 날짜는 실제 값의 날짜로 붙입니다 ('12/24(목) 종가, 12/18(금) 종가 대비').
    비교 기준일이 시장마다 다르면(연말 국내 12/30·미국 12/31) 줄마다 '(12/30(수) 종가 대비)' 를 붙입니다."""
    # 주말에도 움직이는 종목(비트코인·환율)은 실시간 값을 못 받았어도 종가 블록에 넣지 않음
    lives = [r for r in rows if "실시간" in str(r.get("basis", "")) or r.get("symbol") in yahoo.ALWAYS_OPEN]
    closes = [r for r in rows if r not in lives]
    for r in lives:
        if "실시간" not in str(r.get("basis", "")) and r.get("date"):     # 실시간 실패 → 마지막 시세 날짜 표시
            r["name"] = f"{r['name']} · {_day_label(date.fromisoformat(r['date']))} 기준"   # 12/14 [C]: 괄호 겹침 방지
    snap["last_week"], snap["last_week_live"] = closes, lives
    dates = sorted({r["date"] for r in closes if r.get("date")})
    bases = {_week_base(r) for r in closes} - {None}
    vs = "1주 전 대비" if not bases else basis.week_vs(min(bases)) if len(bases) == 1 else "시장별 지난주 마지막 종가 대비"
    for r in closes if len(bases) > 1 else ():
        if _week_base(r) and r.get("change_pct") is not None:
            r["vs"] = basis.week_vs(_week_base(r))
    if len(dates) == 1:
        snap["basis"]["last_week"] = f"{_day_label(date.fromisoformat(dates[0]))} 종가, {vs}"
    elif dates:      # 휴장 등으로 시장마다 마지막 종가 날짜가 다르면 줄마다 날짜를 붙임
        for r in closes:
            r["name"] = f"{r['name']} · {_day_label(date.fromisoformat(r['date']))}" if r.get("date") else r["name"]
        snap["basis"]["last_week"] = f"시장별 마지막 종가(이름 뒤 날짜), {vs}"
    if lives:
        # 12/13 요청: 설명문 축약. 시세 날짜가 다른 항목만 이름 뒤에 ' · 12/12(토) 기준'이 붙음 (위)
        snap["basis"]["last_week_live"] = "1주 전 대비"


LAST_WEEK_KR = [("^KS11", "코스피"), ("^KQ11", "코스닥")]


def _weekly_rows(symbols, closed: date, holidays, errors, us_holidays=(), **kw) -> list[dict]:
    """주간 등락 = 마지막 종가 ÷ 지난주 마지막 거래일 종가 (basis.week_base_day, 국내·미국 달력 따로). 비트코인·환율은 7일 전 대비.
    코스피·코스닥은 달력상 마지막 거래일(closed 까지) 종가가 야후 일봉에 비었으면 네이버의 같은 날짜 종가로 채움.
    못 채우면 want_date > date 로 남아 발송 전 ❌ (data.week_close). 기준일 종가가 비면 국내는 네이버, 미국은 앞선 스냅샷의
    같은 날짜 종가로 채우고, 못 채우면 등락을 비워 ❌ (data.week_base). 주중 일봉이 비면 고점·저점을 쓰지 않음.
    [실제: 12/25 08:30 야후 12/24 일봉이 비어 12/23 값 5,223.44 가 나옴, 네이버 12/24 종가 5,246.43]"""
    want, codes = basis.previous_trading_day(closed + timedelta(days=1), holidays), {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}

    off, asked = lambda sym: list(holidays if sym in codes else us_holidays), set()                          # noqa: E731

    def close_on(sym, day):
        if sym not in codes:
            return _prev_close_from_snapshots(sym, day)
        try:
            return naver_close_on(codes[sym], day)
        except Exception as e:  # noqa: BLE001
            errors.append(f"naver {codes[sym]} {day.isoformat()} 종가: {type(e).__name__}: {e}")
            return None

    def fill(sym, r):
        need = [want] if sym in codes and r["date"] < want.isoformat() else []
        if r.get("want_base_date") and r.get("week_ago") is None:
            need.append(date.fromisoformat(r["want_base_date"]))
        for day in need:
            if (sym, day) not in asked:                  # 같은 날짜는 한 번만 물음
                asked.add((sym, day))
                if price := close_on(sym, day):
                    return [(day, price)]
        return []
    rows, errs = yahoo.weekly(symbols, fill=fill, base_day=lambda sym, last: basis.week_base_day(sym, last, off(sym)), **kw)
    errors += errs
    for r in rows:
        if r["symbol"] in codes:
            r["want_date"] = want.isoformat()
        have = r.pop("week_days", None)
        if not r.get("want_base_date"):
            continue
        base = date.fromisoformat(r["want_base_date"])
        r["basis"] = f"종가, {basis.week_vs(base)}"
        if off(r["symbol"]):                             # 발송 전 검사가 같은 달력으로 다시 계산하게
            r["extra_holidays"] = off(r["symbol"])
        if r.get("week_ago") is None:
            errors.append(f"{r['name']} 주간 기준 {base.isoformat()} 종가 없음 → 등락률을 쓰지 않음")
        if gone := basis.missing_days(r["symbol"], base, date.fromisoformat(r["date"]), have or (), off(r["symbol"])):
            r["week_high"] = r["week_low"] = None
            errors.append(f"{r['name']} 일봉 {', '.join(f'{d:%m/%d}' for d in gone)} 없음 → 주간 고점·저점을 쓰지 않음")
    return rows


def _last_week_kr(errors, today: date, holidays=()) -> list[dict]:
    """월요일 아침 한 줄용: 지난주 코스피·코스닥 (마지막 종가, 그 전주 마지막 종가 대비)."""
    until = today - timedelta(days=1)
    wk = _weekly_rows(LAST_WEEK_KR, until, holidays, errors, until=until)
    for r in wk:
        vs = basis.week_vs(_week_base(r)) if _week_base(r) else "1주 전 대비"
        r["basis"] = f"{_day_label(date.fromisoformat(r['date']))} 종가, {vs}"
    return wk


def _hm(now: datetime) -> str:
    return f"{now.month}/{now.day} {now:%H:%M} 기준"


def hide_unconfirmed_releases(snap: dict) -> None:
    """2027-01-01 [D]1: '결과 확인 못 함'은 하나라도 채널 본문에 쓰지 않고 검수 경고로만 (전엔 전부일 때만). 장부(release_ledger)도 여기서."""
    from . import releases, validate
    try:
        prior = validate.earlier_today_and_yesterday(snap)
    except Exception:  # noqa: BLE001
        prior = []
    releases.settle(snap, prior)


CLOSURE_DAYS = 14


def trading_context(today: date, holidays=(), kind: str | None = None) -> dict:
    """12/21 [12]: 앞으로 2주 국내 증시 평일 휴장(실제 이름·날짜)과 이번 주 거래일.
    [실제: 12/21 한마디 '연말 휴장'(12/25 는 성탄절), '반영될 거래일은 24일 하루'(이번 주 범위 없이 28일 이후 빠짐)]
    12/21 regen [K1]: 아침 체크포인트가 '이번 주 국내 거래일은 12/22(화), 12/23(수), 12/24(목) 3일'이라고 씀
    [실제: 12/21 regen 보고서 아침 수정 후] → 오늘이 개장일이면 아침·10:00 은 오늘 포함(trading_days_this_week),
    12:30·마감은 오늘을 뺀 '남은 거래일'(trading_days_left_this_week). 글에 쓸 문장은 trading_days_say."""
    closures = []
    for k in range(1, CLOSURE_DAYS + 1):
        d = today + timedelta(days=k)
        if d.weekday() < 5 and not is_trading_day(d, holidays):
            name = econcal.kr_closed_reason(d)
            closures.append({"date": d.isoformat(), "name": name,
                             "text": f"{_day_label(d)} {name}" + ("" if name.endswith("휴장") else " 휴장")})
    week_end = today + timedelta(days=4 - today.weekday()) if today.weekday() < 5 else today
    left = [today + timedelta(days=k) for k in range(1, (week_end - today).days + 1)]
    left = [_day_label(d) for d in left if is_trading_day(d, holidays)]
    open_today = today.weekday() < 5 and is_trading_day(today, holidays)
    edges = {_day_label(d): e for d in (today + timedelta(days=k) for k in range((week_end - today).days + 1))
             if (e := econcal.year_edge(d, lambda x: is_trading_day(x, holidays)))}            # 2027-01-01 [H]3
    this_week = ([_day_label(today)] if open_today else []) + left
    head = "이번 주 국내 거래일" if today.weekday() == 0 else "이번 주 오늘 포함 남은 거래일"
    out = {"kr_market_closures": closures,
           "trading_days_this_week": {"days": this_week, "includes_today": open_today,
                                      "text": f"{head} {len(this_week)}일" + (f" ({', '.join(this_week)})" if this_week else "")},
           "trading_days_left_this_week": {"days": left, "text": f"이번 주 남은 거래일 {len(left)}일"
                                           + (f" ({', '.join(left)})" if left else "")}}
    if kind:
        use = "trading_days_this_week" if kind in ("morning", "early") and open_today else "trading_days_left_this_week"
        out["trading_days_say"] = {"key": use, "text": out[use]["text"],
                                   "sentence": trading_days_sentence(out[use]["days"], use == "trading_days_this_week",
                                                                     closures, edges)}
    out["year_edge"] = edges.get(_day_label(today), "")
    return out


WEEK_ACTORS = (("외국인", "외국인(억원)"), ("기관", "기관(억원)"), ("개인", "개인(억원)"))


def is_week_last_day(today: date, holidays=()) -> bool:
    """그 주의 마지막 국내 거래일 (금요일, 또는 뒤 평일이 모두 휴장인 날)."""
    return is_trading_day(today, holidays) and \
        next_trading_day(today, holidays).isocalendar()[:2] != today.isocalendar()[:2]


def _index_close_on(day: date, code: str, snap_dir: Path | None, fetch=None) -> float | None:
    """그날 지수 종가: 그날 마감 스냅샷(kr_indexes) → 없으면 fetch(code, day)."""
    from . import regen
    sp = regen.find_snapshot(day, "closing", None, folder=snap_dir)
    if sp:
        try:
            for r in json.loads(sp.read_text(encoding="utf-8")).get("kr_indexes") or []:
                if r.get("code") == code and r.get("price"):
                    return float(r["price"])
        except Exception:  # noqa: BLE001
            pass
    if fetch:
        try:
            return fetch(code, day)
        except Exception:  # noqa: BLE001
            return None
    return None


def naver_close_on(code: str, day: date) -> float | None:
    """네이버 지수 일별 시세에서 그날 종가."""
    rows = naver.get_json(f"{naver.BASE}/index/{code}/price", {"pageSize": 10, "page": 1})
    for d in rows or []:
        if str(d.get("localTradedAt", ""))[:10] == day.isoformat():
            return naver.parse_index_basic(d, code).get("price")
    return None


def week_wrap(today: date, snap: dict, holidays=(), snap_dir: Path | None = None, fetch_close=None,
              load_flows=None) -> dict | None:
    """12/24 [10]: 그 주 마지막 거래일의 한마디 = 주간 정리.
    - 지수 주간 등락: 직전 주 마지막 거래일 종가 → 지금(장중은 현재가, 마감은 종가)
    - 주체별 이번 주 합계: 이번 주 지난 거래일 마감 수급(상태 파일·마감 스냅샷) + 오늘(마감 수급, 장중이면 장중 누적)
      하루라도 빠지면 그 시장 합계는 쓰지 않음 (missing 에 날짜)
    [실제: 사용자 전달 12/24 10:00·12:30·마감 한마디가 모두 '두 주체 방향이 갈렸다'로 수급 블록을 되풀이]."""
    if not is_week_last_day(today, holidays):
        return None
    from .closingctx import INDEX_NAME, _closing_flows, fmt_eok
    monday = today - timedelta(days=today.weekday())
    base_day = previous_trading_day(monday, holidays)
    days, d = [], monday
    while d < today:
        if is_trading_day(d, holidays):
            days.append(d)
        d += timedelta(days=1)
    live = snap.get("kind") in ("early", "midday")
    today_f = snap.get("investor_flows_intraday" if live else "investor_flows") or {}
    load_flows = load_flows or (lambda day: _closing_flows(day, snap_dir))
    past = {d: load_flows(d) for d in days}
    out = {"base_date": base_day.isoformat(), "days": [x.isoformat() for x in days + [today]], "indexes": [], "flows": [],
           "missing": [f"{x.month}/{x.day} 마감 수급" for x, f in past.items() if not f], "lines": []}
    for r in snap.get("kr_indexes") or []:
        code = r.get("code")
        if code not in ("KOSPI", "KOSDAQ") or not r.get("price"):
            continue
        base = _index_close_on(base_day, code, snap_dir, fetch_close)
        if not base:
            out["missing"].append(f"{INDEX_NAME.get(code, code)} {base_day.month}/{base_day.day} 종가")
            continue
        pct = (r["price"] / base - 1) * 100
        name = INDEX_NAME.get(code, code)
        out["indexes"].append({"code": code, "name": name, "base": base, "now": r["price"], "pct": round(pct, 2)})
        out["lines"].append(f"{name} 이번 주 {pct:+.2f}% ({base_day.month}/{base_day.day} 종가 {base:,.2f} → "
                            f"{'지금' if live else '오늘 종가'} {r['price']:,.2f})")
    for code, tf in today_f.items():
        if not tf or any(not (past[x] or {}).get(code) for x in days):
            continue
        sums = {}
        for actor, key in WEEK_ACTORS:
            vals = [(past[x][code] or {}).get(key) for x in days] + [tf.get(key)]
            if any(v is None for v in vals):
                break
            sums[actor] = round(sum(vals))
        else:
            name = INDEX_NAME.get(code, code)
            span = f"{days[0].month}/{days[0].day}~{today.month}/{today.day}" if days else f"{today.month}/{today.day}"
            out["flows"].append({"code": code, "name": name, **sums})
            out["lines"].append(f"{name} 이번 주 합계({span}{', 오늘은 장중까지' if live else ''}): "
                                + " · ".join(f"{a} {fmt_eok(v)}" for a, v in sums.items()))
    return out if out["lines"] else None


def trading_days_sentence(days: list[str], with_today: bool, closures: list[dict], edges: dict | None = None) -> str:
    """12/24 [9]: 글에 쓸 자연스러운 문장 [실제: 사용자 전달 12/24 아침 '오늘은 이번 주 오늘 포함 남은 거래일 1일 (12/24(목))이며']."""
    # 휴장 날짜는 넣지 않음 (거래일 대조 검사가 문장 속 날짜를 거래일로 읽음, 휴장은 kr_market_closures 로 따로)
    edges = edges or {}
    if with_today and len(days) == 1 and days[0] in edges:
        return f"오늘 {days[0]}은 {edges[days[0]]}입니다."
    tail = "".join(f" {d}은 {edges[d]}입니다." for d in days if d in edges)
    if not days and econcal.YEAR_LAST in edges.values():
        return "올해 국내 증시는 오늘로 거래를 마칩니다(폐장일)."
    if with_today and len(days) == 1:
        return f"오늘 {days[0]}이 이번 주 마지막 거래일입니다."
    if with_today:
        return f"이번 주 거래일은 오늘을 포함해 {len(days)}일({', '.join(days)})입니다." + tail
    if not days:
        return "이번 주 국내 증시는 오늘로 거래를 마칩니다."
    return f"이번 주 남은 거래일은 {len(days)}일({', '.join(days)})입니다." + tail


def build_snapshot(kind: str, settings: Settings, now: datetime | None = None) -> dict:
    from .config import US_KINDS
    if kind in US_KINDS:                       # 미국주식 채널 (2026-12-19): 국내 수집 경로와 분리
        from . import us_collect
        return us_collect.build(kind, settings, now)
    now = now or datetime.now(settings.tz)
    errors: list[str] = []
    snap: dict = {"kind": kind, "as_of": now.strftime("%Y-%m-%d %H:%M KST"), "as_of_ts": now.timestamp(),
                  "weekday": "월화수목금토일"[now.weekday()],
                  "people": dict((getattr(settings, "raw", {}) or {}).get("people") or {})}   # 현재 연준 의장 등 (이름은 이 값만)
    nq = settings.news.get(kind, [])
    max_news = int(settings.news.get("max_items", 15))

    if kind == "morning":
        rows, errs = yahoo.quotes(yahoo.MORNING_SYMBOLS)
        errors += errs
        snap["global_markets"] = rows
        today = now.date()
        us_day = _us_session_date(rows) or today - timedelta(days=1)
        snap["us_session"] = {"date": f"{us_day.month}/{us_day.day}({WEEKDAYS[us_day.weekday()]})",
                              "label": basis.us_session_label(us_day, today, kr_break=(today - previous_trading_day(today, settings.extra_holidays)).days > 1)}
        snap["kr_previous_close"] = _fix_preopen(_kr_indexes(errors), today, errors)
        # 국내 '전일' 날짜는 실제 시세가 찍힌 날짜로 (정해진 시간 밖에 실행해도 라벨이 데이터와 맞게)
        traded = [str(r.get("traded_at") or "")[:10] for r in snap["kr_previous_close"]]
        traded = [t for t in traded if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t)]
        kr_day = date.fromisoformat(max(traded)) if traded else previous_trading_day(today, settings.extra_holidays)
        snap["kr_previous_session"] = {"date": f"{kr_day.month}/{kr_day.day}({WEEKDAYS[kr_day.weekday()]})",
                                       "label": basis.kr_session_label(kr_day, today)}
        # 값마다 시점을 붙이고, 블록 제목의 시점과 같은 값만 그 블록에 넣습니다.
        #  - 미국 종가 블록: 그 미국 거래일(us_day)에 마지막으로 찍힌 값만. 다른 날짜면 실시간 블록으로
        #  - 국내 전일 블록: kr_day 에 거래된 지수만
        mark_basis(rows, us_day, settings.tz)
        pin_us_close(rows, us_day, errors)
        snap["kr_previous_close"] = [r for r in snap["kr_previous_close"]
                                     if str(r.get("traded_at") or "")[:10] in ("", kr_day.isoformat())]
        snap["basis"] = {"us_close": f"{snap['us_session']['date']} 미국 종가 기준", "live": _hm(now),
                         "kr_previous": f"{snap['kr_previous_session']['date']} 종가 기준"}
        apply_us_intraday(snap, rows, now, settings.tz)       # 미국 장중 실행이면 '미국 장중 (HH:MM 기준)'
        notes = basis.rebase_live([r for r in rows if r.get("basis") == "실시간"], basis.LIVE_DAILY | US_CLOSE_SYMBOLS,
                                  yahoo.daily_bars, yahoo.RATE_SYMBOLS, prev_close_of=_prev_close_from_snapshots)
        errors += notes
        mark_halted(rows, now, settings.tz)
        rows = snap["global_markets"] = apply_futures_since_close(rows, now, settings.tz, errors)
        apply_seoul_fx(rows, today, kind, now, settings, errors)
        apply_btc_24h(rows, now, errors)
        for r in rows:
            if r.get("symbol") in KR_OPEN_SYMBOLS | FUTURES_SYMBOLS:
                r["section"] = "kr_open"                        # 국장 출발 신호 블록으로 (EWY, 그 아래 선물)
        snap["basis"]["kr_open"] = kr_open_basis(snap["us_session"]["date"], now,
                                                 [r for r in rows if r.get("section") == "kr_open"])
        kr_open_line_vs(rows)                                   # 제목에 시세 시각 → 선물 줄 괄호엔 한 번 더 쓰지 않음
        if kind == "morning":                                   # 12/17 [G]1: EWY 가격 검사 (전날 발송 가격 × 등락률)
            snap["ewy_price_check"], w = _try(errors, "EWY 가격 검사", lambda: ewy_price_check(rows, today, settings.tz)) or ("EWY 가격 검사: 검사 못 함 (수집 오류)", [])
            snap.setdefault("price_warnings", []).extend(w)
        # 아침에 본 '전일 종가'를 하루 기준으로 저장 (이후 브리핑이 같은 기준으로 등락 계산)
        prev = state.prev_close_from_indexes(snap["kr_previous_close"], today,
                                             preopen=(now.astimezone(ZoneInfo("Asia/Seoul")) if now.tzinfo else now).hour < 9)
        # 원/달러: 아침 시점 야후의 전일 종가를 하루 기준으로
        prev.update({r["symbol"]: r["prev_close"] for r in rows if r["symbol"] == yahoo.FX_SYMBOL[0] and r.get("prev_close")})
        if prev:
            state.update(today, prev_close=prev)
        # 월요일(또는 연휴 뒤 첫 개장일): 지난주 코스피 한 줄 + 이번 주 일정
        # (지난주 성적표 전체는 일요일 주간 브리핑에서)
        snap["week_start"] = today.weekday() == 0 or (today - kr_day).days >= 3
        if snap["week_start"]:
            snap["last_week_kr"] = _last_week_kr(errors, today, settings.extra_holidays)
        nxt = next_trading_day(today, settings.extra_holidays)       # 금요일 아침 → 월요일 일정
        snap.update(morning_events(settings, errors, today, snap["week_start"], next_day=nxt, now=now))   # 12/11: 이미 발표된 실적(코스트코) 제외
        split_released_today(snap, now)          # 12/23 [6]: 00:00~07:45 에 이미 발표된 지표 → 📢 발표 결과로
        snap["tonight_us"] = []                    # 아침은 '오늘 밤 미국장' 없음 (now 를 넘겨도 전과 같게)
        snap["tomorrow_title"] = (f"내일 일정 ({snap['tomorrow_label']})" if nxt == today + timedelta(days=1)
                                  else f"다음 거래일({snap['tomorrow_label']}) 일정") if snap.get("tomorrow_label") else ""
        snap["news"], errs = news.collect(nq, max_news, max_age_hours=16)
        errors += errs
        # 간밤 미국장 기사: 직전 미국 정규장 마감 이후 발행분만, 전날 아침에 쓴 기사는 제외 (12/9 요청)
        from . import sentlog, usnews
        prev_sent = sentlog.load(previous_trading_day(today, settings.extra_holidays))
        prev_links = set((prev_sent.get("links_by_kind") or {}).get("morning") or prev_sent.get("links") or [])
        snap["news"], snap["us_news_notes"] = usnews.filter_news(snap["news"], now, prev_links, settings.tz)
        snap["news"], snap["big_event_dropped"], w = usnews.confirm_big_events(snap["news"])     # 12/17 [G]2
        snap.setdefault("source_warnings", []).extend(w)
        # 기사에 나온 미국 종목의 실제 등락률 (본문 숫자 대조용)
        names = usnews.mentioned(snap["news"])
        if names:
            q, errs = yahoo.quotes([(usnews.us_names()[n], n) for n in names])
            errors += errs
            snap["us_stock_quotes"] = _us_stock_quotes(q, us_day, snap["us_session"], errors)
        snap["disclosures"] = _dart(settings, errors, (now - timedelta(days=1)).date(), now.date())
        snap["expert_views"] = _experts(settings, kind, errors, now, max_age_hours=16, snap=snap)
    elif kind in ("early", "midday"):
        snap["basis"] = {"live": _hm(now)}
        snap["kr_indexes"] = _kr_indexes(errors)
        snap["warnings"] = _same_prev_close(now.date(), snap["kr_indexes"])
        today = now.strftime("%Y%m%d")
        # 장중 수급은 오늘 날짜 데이터일 때만 (전일 수치가 섞이지 않게)
        snap["investor_flows_intraday"] = {code: f for code, f in _flows(errors).items()
                                           if str(f.get("date") or "").replace("-", "")[:8] == today}
        from .closingctx import flow_lead, flow_runs, flow_turns
        snap["flow_lead"] = flow_lead(snap["investor_flows_intraday"])     # 수급 해석: 순매수 1위 주체 중심
        snap["flow_records_prev"] = _prev_flow_records(now.date(), settings)
        run_notes: list[str] = []
        try:                                       # 연속 순매수·순매도 기록이 장중에 깨졌으면 첫 문장의 중심으로
            snap["flow_turns"] = flow_turns(now.date(), snap["investor_flows_intraday"], settings.extra_holidays, notes=run_notes)
        except Exception as e:  # noqa: BLE001
            errors.append(f"수급 연속 기록 전환: {type(e).__name__}: {e}")
        try:                                       # 연속 기록이 이어지는 주체: 'N거래일 연속 흐름' (12/11)
            snap["flow_runs"] = flow_runs(now.date(), snap["investor_flows_intraday"], settings.extra_holidays, notes=run_notes)
        except Exception as e:  # noqa: BLE001
            errors.append(f"수급 연속 흐름: {type(e).__name__}: {e}")
        from .closingctx import flow_blocks             # 12/21 [16]: 시장별 수급 블록 (장중 잠정)
        snap["flow_blocks"] = flow_blocks(snap["investor_flows_intraday"], live=True,
                                          turns=snap.get("flow_turns") or [], runs=snap.get("flow_runs") or [])
        fx, errs = yahoo.quotes([yahoo.FX_SYMBOL])
        errors += errs
        apply_seoul_fx(fx, now.date(), kind, now, settings, errors)
        snap["fx"] = fx
        snap["rankings"] = _rankings(errors, size=15)
        snap["market_halts"] = _try(errors, "사이드카·서킷브레이커 확인", halts.detect, now) or []
        _save_halts(now.date(), snap["market_halts"])                          # 주간 브리핑 '지난주 돌아보기'용
        snap["news"], errs = news.collect(nq, max_news, max_age_hours=3 if kind == "early" else 5)
        from . import usnews as _un
        snap["news"], snap["big_event_dropped"], _w = _un.confirm_big_events(snap["news"])     # 12/17 [G]2
        snap.setdefault("source_warnings", []).extend(_w)
        errors += errs
        snap["disclosures"] = _dart(settings, errors, now.date(), now.date())
        stock_flows(snap, now.date(), errors)
        # 10:00 속보는 전문가 시각을 쓰지 않음 (역할 분리) → 수집도 하지 않음
        views = _experts(settings, kind, errors, now, max_age_hours=6) if kind == "midday" else []
        kospi = next((r.get("change_pct") for r in snap["kr_indexes"] if r.get("code") == "KOSPI"), None)
        # 12/21 [9]: 지금 지수·업종 대표 종목 움직임과 반대 방향 코멘트, 장 시작 전 기사의 방향 코멘트는 뺌
        pcts = {r["name"]: r["change_pct"] for rows in (snap.get("rankings") or {}).values() for r in rows
                if r.get("name") and r.get("change_pct") is not None}
        if views:
            need = [n for ns in freshness.SECTOR_WORDS.values() for n in ns if n not in pcts and n in KR_STOCK_CODES]
            for n in dict.fromkeys(need):
                q = _try(errors, f"naver stock {n}", naver.stock_basic, KR_STOCK_CODES[n])
                if q and q.get("change_pct") is not None:
                    pcts[n] = q["change_pct"]
        views, dropped = freshness.intraday_filter(views, kospi, pcts, now.timestamp())
        snap["expert_views"] = views
        snap["review_notes"] = run_notes + dropped + freshness.direction_warnings(views, kospi)
        if kind == "early":
            snap["morning_followup"] = morning_followup(now.date(), settings, errors)
            snap.setdefault("review_notes", []).extend((snap["morning_followup"] or {}).pop("review_notes", []))
            snap["watch_stocks"] = (snap["morning_followup"] or {}).get("watch", [])
        if kind == "midday":
            snap["since_morning"] = since_morning(now.date(), snap, settings)
    elif kind == "closing":
        snap["basis"] = {"kr_close": f"{now.month}/{now.day} 종가 기준", "live": _hm(now)}
        snap["kr_indexes"] = _kr_indexes(errors)
        snap["warnings"] = _same_prev_close(now.date(), snap["kr_indexes"])
        snap["investor_flows"] = _flows(errors)
        notes = []
        for code, f in snap["investor_flows"].items():
            c = naver.check_flows(f)
            if c["warning"]:
                snap["warnings"].append(f"{code} 수급: {c['warning']}")
            if c["note"]:
                notes.append(f"{code} {c['note']}")
        snap["flow_notes"] = notes
        fx, errs = yahoo.quotes([yahoo.FX_SYMBOL])
        errors += errs
        apply_seoul_fx(fx, now.date(), kind, now, settings, errors)
        snap["fx"] = fx
        snap["rankings"] = _rankings(errors, size=15)
        snap["market_halts"] = _try(errors, "사이드카·서킷브레이커 확인", halts.detect, now) or []
        _save_halts(now.date(), snap["market_halts"])                          # 주간 브리핑 '지난주 돌아보기'용
        snap["news"], errs = news.collect(nq, max_news, max_age_hours=10)
        from . import usnews as _un
        snap["news"], snap["big_event_dropped"], _w = _un.confirm_big_events(snap["news"])     # 12/17 [G]2
        snap.setdefault("source_warnings", []).extend(_w)
        errors += errs
        snap["disclosures"] = _dart(settings, errors, now.date(), now.date())
        stock_flows(snap, now.date(), errors)
        # 미국 지수 선물: 전일 미국 정규장 마감(오늘 06:00, 서머타임 05:00) 대비
        fut, errs = yahoo.quotes(yahoo.FUTURES)
        errors += errs
        snap["us_futures"] = apply_futures_since_close(fut, now, settings.tz, errors, since_close=True)
        # P1-4: 수급 1위 주체, 기타법인 연속, 장중 흐름, 테마의 결말, 아침 신호 대비, 속보 결말
        from . import closingctx
        if snap["investor_flows"]:
            snap["flow_records_prev"] = _prev_flow_records(now.date(), settings)
            state.update(now.date(), closing_flows=snap["investor_flows"],     # 다음 날 'N일 연속' 판단용
                         flow_records=closingctx.streaks.closing_record(
                             now.date(), snap["investor_flows"], closingctx._load(None, None), settings.extra_holidays))
        snap.update(closingctx.build(now.date(), snap, settings, fetch_range=naver.index_range,
                                     fetch_stock=naver.stock_basic, errors=errors,
                                     close_of=lambda code, d: naver.krx_close(code, d)))
        snap.setdefault("review_notes", []).extend(krx_rank_check(snap, now.date()))
        snap["review_notes"] += snap.pop("review_notes_morning", None) or []      # 12/24 [3]
        snap["review_notes"] += snap.pop("review_notes_flow", None) or []         # 안정화 사례 4
        snap["bigcap"] = closingctx.bigcap_pool(snap)     # 대형주 흐름: 다른 섹션에 나온 종목 빼고 (already_sent 는 아래에서 다시)
        # 내일 체크포인트: 아침과 같은 일정 데이터 (다음 거래일 일정 + 다가오는 주요 일정 D-N)
        nxt = next_trading_day(now.date(), settings.extra_holidays)
        ev = morning_events(settings, errors, now.date(), week_start=False, next_day=nxt, now=now, closing=True)
        snap.update({k: ev.get(k) for k in ("tomorrow_events", "tomorrow_label", "upcoming_key",
                                            "calendar_rows", "calendar_warnings", "tonight_us", "calendar_failed")})
        snap["tomorrow_events"], snap["upcoming_key"] = drop_tonight_dups(
            snap.get("tomorrow_events") or [], snap.get("upcoming_key") or [], snap.get("tonight_us") or [])
        snap["basis"]["tonight"] = f"{now:%H:%M} 기준"
        snap["tomorrow_title"] = f"다음 거래일({ev.get('tomorrow_label', '')}) 일정"
        snap["checkpoint_title"] = checkpoint_title(now.date(), nxt)
        if snap["checkpoint_title"] == "내일 체크포인트" and not snap.get("tomorrow_events"):
            snap["checkpoint_title"] = "이번 주 남은 일정"     # 12/21 [11]: 내일 날짜 일정이 없으면
    elif kind == "weekly":
        from . import weekreview
        B = {**WEEKLY_BUDGET, **((getattr(settings, "raw", {}) or {}).get("weekly_budget") or {})}
        snap["us_last_session"] = stage(snap, errors, "금요일 미국장", _us_last_session, B["금요일 미국장"], {}) or {}
        day = snap["us_last_session"].get("session_date", "직전 거래일")
        snap["basis"] = {"us_close": f"{day} 미국 종가 기준"}

        def _week_rows(errs):
            closed = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)      # 장이 끝나기 전에는 어제까지
            return _weekly_rows(yahoo.WEEKLY_SYMBOLS, closed, settings.extra_holidays, errs,
                                us_holidays=(getattr(settings, "us", {}) or {}).get("extra_holidays") or ())
        _split_weekly(snap, stage(snap, errors, "주간 등락", _week_rows, B["주간 등락"], []) or [], now)
        start, end = events.next_week_range(now.date())
        snap["next_week_range"] = f"{start.isoformat()} ~ {end.isoformat()}"

        def _next_week(errs):
            warns: list[str] = []
            st: dict = {}
            ev = _calendar(settings, errs, start, end, warnings=warns, status=st)
            return ev, warns, bool(st.get("failed")), st.get("failed_days") or []
        res = stage(snap, errors, "다음 주 일정", _next_week, B["다음 주 일정"], None)
        snap["next_week_events"], snap["calendar_warnings"], failed, part = res if res else ([], [], True, [])
        snap["next_week_failed_days"] = [] if failed else part      # 일부 날짜만 실패: 그 날짜에 '일정을 불러오지 못했습니다'
        for span in snap["next_week_failed_days"]:
            snap["calendar_warnings"].append(f"다음 주 일정 {span} 경제지표 수집 실패(나스닥 빈 응답·보조 캘린더 없음) → 본문에 그 날짜 표시")
        snap["calendar_warnings"] = list(snap["calendar_warnings"])
        snap["next_week_events_failed"] = failed       # 예산 초과·실패: 본문 '일정을 불러오지 못했습니다' (0건과 구분)
        if failed:
            snap["calendar_warnings"].append("다음 주 일정 수집이 시간 예산을 넘거나 실패 → 본문 '일정을 불러오지 못했습니다'")

        def _news(errs):
            items, e = news.collect(nq, max_news, max_age_hours=72)
            errs += e
            return items
        from . import usnews as _un
        snap["news"], snap["big_event_dropped"], _w = _un.confirm_big_events(stage(snap, errors, "기사", _news, B["기사"], []) or [])      # 2027-01-01 [E]2
        snap.setdefault("source_warnings", []).extend(_w)
        wr = stage(snap, errors, "지난주 돌아보기", lambda errs: weekreview.build(settings, now, errs),
                   B["지난주 돌아보기"], None)                           # 🔁 지난주 돌아보기 (전체 60초)
        if wr is None:
            snap["week_review"] = {}
            snap["calendar_warnings"].append(f"지난주 돌아보기: 수집이 {B['지난주 돌아보기']:g}초 안에 안 끝나거나 실패 → 섹션 생략 (브리핑은 진행)")
        else:
            snap["week_review"] = wr.get("week_review") or {}
            snap["calendar_warnings"] += wr.get("week_review_warnings", [])
    else:
        raise ValueError(f"unknown briefing kind: {kind}")

    if kind != "weekly":           # 12/21 [12]: 한마디가 휴장·남은 거래일을 말할 때 쓸 실제 값
        snap.update(trading_context(now.date(), settings.extra_holidays, kind))
    else:                          # 안정화 사례 14: 일요일 글도 휴장 이름·날짜를 대조 (거래일 문장은 평일 글에만)
        snap["kr_market_closures"] = trading_context(now.date(), settings.extra_holidays)["kr_market_closures"]
    if kind in ("early", "midday", "closing"):      # 12/24 [10]: 그 주 마지막 거래일 한마디는 주간 정리
        try:
            snap["week_wrap"] = week_wrap(now.date(), snap, settings.extra_holidays, fetch_close=naver_close_on)
        except Exception as e:  # noqa: BLE001
            errors.append(f"주간 정리: {type(e).__name__}: {e}")
    if kind != "weekly":           # 12/21 [5]: 월요일·휴장 다음 날 → '간밤'·'전일' 대신 실제 날짜
        prev_td = previous_trading_day(now.date(), settings.extra_holidays)
        if (now.date() - prev_td).days > 1:
            word = basis.kr_session_label(prev_td, now.date())
            snap["after_break"] = {"prev_day": word, "text": f"오늘은 휴장 뒤 첫 거래일: '{word}'처럼 실제 날짜"}
    if kind != "weekly":           # 📢 발표 결과: 직전 브리핑 이후 발표된 주요 지표
        from . import releases
        try:
            extra = {x["name"]: x["name"] for x in snap.get("released_before_brief") or []}   # 12/23 [6]
            snap["releases"], snap["release_warnings"] = releases.collect(settings, now, errors,
                                                                          extra_targets=extra or None)
        except Exception as e:  # noqa: BLE001
            # 12/18 [H1]: 수집 전체가 실패해도 조용히 비우지 않음
            snap["releases"] = [releases.unconfirmed("발표 결과", "직전 브리핑 이후 주요 발표", "", "발표 결과 수집 오류")]
            snap["release_warnings"] = [f"발표 결과 수집 오류: {type(e).__name__}: {e}"]
            errors.append(f"발표 결과: {type(e).__name__}: {e}")
        snap["release_warnings"] += releases.mark_revised(snap["releases"])
        hide_unconfirmed_releases(snap)
        if any(r.get("fomc") for r in snap["releases"]):     # 점도표·성명·회견은 기사 근거가 있을 때만
            snap["releases_news"], errs = news.collect(["FOMC 점도표", "연준 의장 기자회견", "FOMC 성명"], 6, max_age_hours=8)
            errors += errs
    if kind != "weekly":           # 오늘 이미 채널로 보낸 전문가·기사는 빼고, 종목·이벤트 이력은 글쓴이·검증에 넘김
        from . import sentlog
        snap["already_sent"] = sentlog.load(now.date())
        snap["recent_experts"] = sentlog.recent_experts(now.date())     # 지난 3일 전문가 (같은 요지 반복 금지)
        snap["sent_filter_notes"] = sentlog.filter_snapshot(snap, snap["already_sent"]) + snap.pop("us_news_notes", [])
        if kind == "closing":
            from .closingctx import bigcap_pool
            snap["bigcap"] = bigcap_pool(snap)
    newsclean.clean(snap)          # 같은 언론사·주제 합치기, 데이터와 다른 기사 속 시세 숫자 삭제
    if snap.get("calendar_rows"):                       # 2027-01-01 [H]7: '이전' 칸이 앞 브리핑과 달라진 지표
        snap["calendar_warnings"] = list(snap.get("calendar_warnings") or []) + (
            _try(errors, "이전 값 대조", lambda: changed_previous(snap["calendar_rows"], _calendar_rows_before(kind, now.date(), settings))) or [])
    coverage.record(snap, _section_states(snap, now.date(), settings))         # 섹션마다 받음·실패·해당 없음 (안정화 L)
    basis.normalize(snap, settings.extra_holidays)       # 모든 시세 줄에 (값, 기준값, 기준 날짜, 시세 시각)
    snap["errors"] = errors
    return snap


def save_snapshot(snap: dict, test: bool = False) -> Path:
    """정규 실행분은 data/snapshots/, 테스트 실행분은 data/snapshots/test/ (재현·regen 원본과 섞이지 않게)."""
    if state.readonly():
        raise RuntimeError("읽기 전용 실행(KYUNGBUN_READONLY)에서는 스냅샷을 저장하지 않음")
    folder = DATA_DIR / "snapshots" / ("test" if test else "")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = snap["as_of"].replace(" ", "_").replace(":", "")[:15]
    path = folder / f"{stamp}_{snap['kind']}.json"
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
