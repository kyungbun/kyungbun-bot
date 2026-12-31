"""미국주식 채널 브리핑(us_close·us_pre) 데이터 수집 (2026-12-19).

국내 수집(collect.py)과 같은 출처(야후·구글 뉴스 RSS·나스닥 캘린더·releases)를 쓰고, 값마다 기준(basis)을 붙입니다.
- us_close: 직전 마감 세션(us_calendar.last_closed_session)의 일봉 종가로 고정 (장 시간 밖 실행에도 같은 값)
- us_pre  : 오늘(뉴욕 날짜) 프리마켓 가격(includePrePost) - 없으면 그 종목 줄을 만들지 않음 (추측 금지)
시각 문구는 모두 한국 시간. 미국 날짜가 한국 날짜와 다르면 '미국 12/18(목) 장'처럼 미국 날짜를 붙입니다.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import basis, coverage, newsclean, us_calendar as uc
from .config import Settings
from .sources import news, yahoo

KST = ZoneInfo("Asia/Seoul")
ET = uc.ET
WEEKDAYS = "월화수목금토일"

US_INDEXES = [("^GSPC", "S&P500"), ("^IXIC", "나스닥"), ("^DJI", "다우"), ("^RUT", "러셀2000"),
              ("^SOX", "필라델피아 반도체"), ("^VIX", "VIX(변동성 지수)")]
US_MACRO = [("^TNX", "미국 10년물 금리"), ("^TYX", "미국 30년물 금리"), ("DX-Y.NYB", "달러인덱스"),
            ("KRW=X", "원/달러 환율"), ("CL=F", "WTI 유가"), ("GC=F", "금"), ("BTC-USD", "비트코인(달러)")]
SECTOR_NAMES = dict(yahoo.SECTOR_SYMBOLS)
DEFAULT_WATCH = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "TSM", "PLTR"]
DEFAULT_SECTORS = ["XLK", "XLC", "XLY", "XLF", "XLV", "XLI", "XLE", "XLP", "XLU", "XLB", "XLRE"]
MOVERS_MAX = 6                  # 기사에 나온 관심 종목 밖 미국 종목 (특징주 등락률 대조용)
TONIGHT_UNTIL_HOUR = 8          # '오늘 밤 일정': 지금부터 다음 날 한국 08:00 전까지


day_label = basis.day_label                    # 표기는 basis.py 한곳에서만 (안정화 A)
session_label = basis.us_channel_label


def _names(settings: Settings, key: str, default: list[str]) -> list[str]:
    return [str(x) for x in ((getattr(settings, "us", {}) or {}).get(key) or default)]


def watch_symbols(settings: Settings) -> list[tuple[str, str]]:
    from .sources import econcal
    names = {**econcal.EARN_NAMES, **yahoo.US_NAMES}
    return [(s, names.get(s, s)) for s in _names(settings, "watch", DEFAULT_WATCH)]


def sector_symbols(settings: Settings) -> list[tuple[str, str]]:
    return [(s, f"{SECTOR_NAMES.get(s, s)}({s})") for s in _names(settings, "sectors", DEFAULT_SECTORS)]


def close_rows(symbols: list[tuple[str, str]], session: date, errors: list[str], bars_of=None) -> list[dict]:
    """세션(뉴욕 날짜) 일봉 종가와 그 전 거래일 종가(수정 종가 비율로 맞춤)로 등락 계산 → basis '미국 종가'.
    일봉에 그 날짜가 없으면 그 종목은 빼고 오류로 남김 (다른 날 값으로 채우지 않음)."""
    bars_of = bars_of or yahoo.daily_bars
    out = []
    for sym, name in symbols:
        try:
            bars = bars_of(sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"야후 일봉 {sym}: {type(e).__name__}: {e}")
            continue
        try:                                          # 기준 날짜는 언제나 달력상 직전 거래일 (안정화 A: 일봉에 빠진 날)
            from .collect import _prev_close_from_snapshots
            c, base, base_day, _src = basis.dated_base(sym, bars, session, _prev_close_from_snapshots)
        except basis.BaseMissing as e:
            errors.append(f"야후 일봉 {sym}: {e.want.isoformat()} 종가 없음 → 뺌")
            continue
        row = {"symbol": sym, "name": name, "basis": "미국 종가", "pinned_to": session.isoformat(),
               "as_of": f"{session.month}/{session.day} 종가"}
        out.append(basis.set_change(row, c, base, base_day, rate=sym in yahoo.RATE_SYMBOLS))
    return out


def week_rows(symbols: list[tuple[str, str]], last: date, errors: list[str], bars_of=None) -> tuple[list[dict], date | None]:
    """주간 등락: 그 주(월~금) 마지막 세션 last 의 종가 vs 그 주 첫 세션 전 마지막 종가(지난주 마지막 세션).
    수정 종가 비율로 맞춤(분배금·분할). 그 주 일봉이 없으면 그 종목은 빼고 오류. (행, 기준 세션 날짜)."""
    bars_of = bars_of or yahoo.daily_bars
    out, base_day = [], None
    for sym, name in symbols:
        try:
            bars = bars_of(sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"야후 일봉 {sym}: {type(e).__name__}: {e}")
            continue
        b = basis.week_base_day(sym, last)              # 안정화 A: 달력상 지난주 마지막 거래일 (일봉에 없으면 뺌)
        if last not in bars or b not in bars:
            errors.append(f"야후 일봉 {sym}: {last.isoformat()} 종가 또는 지난주({b.isoformat()}) 종가 없음 → 뺌")
            continue
        base_day = base_day or b
        (c, a), (_, pa) = bars[last], bars[b]
        base = c / a * pa if a else pa
        row = {"symbol": sym, "name": name, "basis": "주간", "pinned_to": last.isoformat(), "base_date": b.isoformat(),
               "as_of": f"{last.month}/{last.day} 종가, {b.month}/{b.day} 대비"}
        out.append(basis.set_change(row, c, base, b, rate=sym in yahoo.RATE_SYMBOLS))
    return out, base_day


WEEK_MACRO = [("^TNX", "미국 10년물 금리"), ("^TYX", "미국 30년물 금리"), ("DX-Y.NYB", "달러인덱스"),
              ("CL=F", "WTI 유가"), ("GC=F", "금")]


def _next_week(settings: Settings, now: datetime, errors: list[str]) -> tuple[list[dict], bool, list[str]]:
    """다음 주 미국 일정 (한국 시간 월 00:00 ~ 토 08:00 = 뉴욕 월~금 세션): 지표·연준·대형주 실적."""
    from . import collect, events
    from .sources import econcal
    start, _end = events.next_week_range(now.astimezone(KST).date())
    end = start + timedelta(days=5)                  # 토요일 새벽(금요일 장 마감 뒤 실적)까지
    st: dict = {}
    try:
        items, _manual = collect._calendar_items(settings, errors, start, end, st)
    except Exception as e:  # noqa: BLE001
        errors.append(f"다음 주 미국 일정: {type(e).__name__}: {e}")
        return [], True, []
    until = datetime.combine(end, time(TONIGHT_UNTIL_HOUR), KST)
    us = [i for i in items if _is_us_item(i) and not (i.get("kst") and i["kst"].astimezone(KST) >= until)]
    picked = econcal.top(us, int(((getattr(settings, "us", {}) or {}).get("weekly") or {}).get("max_events", 12)))
    return econcal.group(picked), bool(st.get("failed")), collect.calendar_warnings(picked)


def live_rows(symbols: list[tuple[str, str]], now: datetime, errors: list[str], quotes=None) -> list[dict]:
    rows, errs = (quotes or yahoo.quotes)(symbols)
    errors += errs
    for r in rows:
        r["basis"] = "실시간"
        r["as_of"] = datetime.fromtimestamp(r["market_time"], KST).strftime("%m/%d %H:%M") if r.get("market_time") else ""
    if quotes is None:                                    # 안정화 A: 기준가를 날짜 붙은 일봉으로
        from .collect import _prev_close_from_snapshots, mark_halted
        errors += basis.rebase_live(rows, basis.LIVE_DAILY, yahoo.daily_bars, yahoo.RATE_SYMBOLS,
                                    prev_close_of=_prev_close_from_snapshots)
        mark_halted(rows, now, KST)
    return rows


def open_info(et_day: date, settings: Settings) -> dict:
    """그 뉴욕 날짜 정규장: 개장·마감 한국 시각 또는 휴장 사유."""
    us = getattr(settings, "us", {}) or {}
    extra, early = us.get("extra_holidays") or [], us.get("early_close") or []
    reason = uc.closed_reason(et_day, extra)
    if reason:
        return {"et_date": et_day.isoformat(), "closed": True, "reason": reason,
                "text": f"미국 휴장({reason})"}
    is_early = uc.is_early_close(et_day, early)
    close_t = uc.EARLY_CLOSE if is_early else uc.CLOSE
    o, c = uc.kst_hm(et_day, uc.OPEN), uc.kst_hm(et_day, close_t)
    text = f"{o} 미국 정규장 개장" + (f" · 조기 폐장 {c} (뉴욕 13:00)" if is_early else "")     # 12/29 [J]1: '23:30 개장'만 남지 않게 이름
    return {"et_date": et_day.isoformat(), "closed": False, "open_kst": o, "close_kst": c, "early_close": is_early,
            "dst": uc.is_dst(et_day), "text": text}


def _is_us_item(i: dict) -> bool:
    return i.get("flag") == "🇺🇸" or "🇺🇸" in str(i.get("text", "")) or bool(i.get("earnings"))


def tonight_items(items: list[dict], now: datetime) -> list[str]:
    """지금 이후 ~ 다음 날 한국 08:00 전 미국 일정 (지표·연준·실적). 이미 발표된 것은 뺌. 시각은 한국 시간."""
    now = now.astimezone(KST)
    until = datetime.combine(now.date() + timedelta(days=1), time(TONIGHT_UNTIL_HOUR), KST)
    picked = []
    for i in items:
        if not _is_us_item(i) or i.get("market_holiday"):     # 휴장·조기 폐장은 첫 줄(us_open.text)이 알려 줌
            continue
        if i.get("kst"):
            k = i["kst"].astimezone(KST)
            if not (now < k < until):
                continue
            text = str(i["text"])
            hm = k.strftime("%H:%M")
            if k.date() != now.date():
                # 다음 날 일정: 날짜를 붙이고 시각은 남김 (예전엔 '12/23(수) 🇺🇸 …'처럼 시각이 빠졌음
                # [실제: 작업 환경 preview us_pre 12/22 00:27, 12/23 00:00 소비자신뢰지수])
                text = f"{k.month}/{k.day}({WEEKDAYS[k.weekday()]}) " + (text if text.startswith(hm + " ") else f"{hm} {text}")
            picked.append((k, text))
        elif i.get("earnings"):
            rel = (i["earnings"] or {}).get("release_kst")
            if rel and now < rel.astimezone(KST) < until:
                picked.append((rel.astimezone(KST), str(i["text"])))
    out = []
    for _, t in sorted(picked, key=lambda x: x[0]):
        if t not in out:
            out.append(t)
    return out


def next_night_items(items: list[dict], now: datetime) -> list[str]:
    """12/23 [5]: 다음 날 밤(다음 날 한국 08:00 ~ 그다음 날 08:00) 미국 지표와 실적 발표(꼭 챙길 종목, 2순위 이내).
    [실제: 사용자 전달 12/22 23:30 프리뷰 일정 1줄뿐]. 시각은 한국 시간, 날짜를 붙임."""
    now = now.astimezone(KST)
    start = datetime.combine(now.date() + timedelta(days=1), time(TONIGHT_UNTIL_HOUR), KST)
    end = datetime.combine(now.date() + timedelta(days=2), time(TONIGHT_UNTIL_HOUR), KST)
    picked = []
    for i in items:
        if not _is_us_item(i):
            continue
        if i.get("market_holiday"):
            # 12/23 [3]: 다음 세션의 조기 폐장·휴장은 표시 [실제: 12/23 프리뷰에 12/24 조기 폐장(한국 12/25 03:00)·12/25 휴장 없음]
            hd = i.get("kst") or i.get("kst_date")
            hd = hd.astimezone(KST) if isinstance(hd, datetime) else hd
            day = hd
            if isinstance(hd, datetime) and start <= hd < end:
                text, hm = str(i["text"]), hd.strftime("%H:%M")
                picked.append((hd, f"{hd.month}/{hd.day}({WEEKDAYS[hd.weekday()]}) "
                                   + (text if text.startswith(hm + " ") else f"{hm} {text}")))
            elif isinstance(day, date) and not isinstance(hd, datetime) and start.date() < day <= end.date():
                picked.append((datetime.combine(day, time(0), KST),
                               f"{day.month}/{day.day}({WEEKDAYS[day.weekday()]}) {i['text']}"))
            continue
        if i.get("kst") and not i.get("earnings"):
            k = i["kst"].astimezone(KST)
            if start <= k < end:                       # 지표는 모두 (12/24 실업수당은 2순위라 빠졌음 [실제: 작업 환경 preview us_pre 12/23 16:33])
                text, hm = str(i["text"]), k.strftime("%H:%M")
                picked.append((k, f"{k.month}/{k.day}({WEEKDAYS[k.weekday()]}) "
                                  + (text if text.startswith(hm + " ") else f"{hm} {text}")))
        elif i.get("earnings") and i.get("priority", 3) <= 2:
            rel = (i["earnings"] or {}).get("release_kst")
            if rel and start <= rel.astimezone(KST) < end:
                d = i.get("kst_date") or rel.astimezone(KST).date()
                picked.append((rel.astimezone(KST), f"{d.month}/{d.day}({WEEKDAYS[d.weekday()]}) {i['text']}"))
    out = []
    for _, t in sorted(picked, key=lambda x: x[0]):
        if t not in out:
            out.append(t)
    return out


def ff_retry(et_day: date, fetch=None) -> list[dict] | None:
    """12/21 [U2]: 나스닥 지표 일정이 실패한 날 ForexFactory 로 한 번 더 (econcal 안의 대체가 그때 실패했을 수 있음).
    그날을 다루는 자료가 없으면 None (= 여전히 실패)."""
    from .sources import econcal, ffcal
    try:
        rows = (fetch or ffcal.fetch)()
    except Exception:  # noqa: BLE001
        return None
    if not ffcal.covers(rows, et_day):
        return None
    got = econcal.parse_econ(ffcal.to_nasdaq_rows(rows, et_day), econcal.econ_query_day(et_day))
    return got or None              # 12/29 [J]1: 보조 캘린더에 그날 지표가 0건이면 '없음'으로 보지 않고 여전히 실패(확인 못 함)


def _tonight(settings: Settings, now: datetime, errors: list[str], calendar_items=None,
             retry=None, extra: dict | None = None) -> tuple[list[str], bool, list[str]]:
    """오늘 밤 미국 일정. 12/21 [U2]: 지표 일정이 실패하면 ForexFactory 로 다시 시도, 그래도 실패하거나
    (지표·실적 중 하나라도 실패해서) 남은 일정이 0건이면 실패(본문 '일정을 불러오지 못했습니다')
    [실제: 12/21 22:45 us_pre 초안 '📅 오늘 밤 일정'에 '23:30 개장' 한 줄만, 같은 초안 실적 '나스닥 실적 일정 응답 없음']."""
    from . import collect
    st: dict = {}
    today = now.astimezone(KST).date()
    try:
        # 12/23 [5]: 다음 날 밤 일정까지 (extra 를 넘기면 extra['next_night'])
        end = today + timedelta(days=2 if extra is not None else 1)
        items, _manual = (calendar_items or collect._calendar_items)(settings, errors, today, end, st)
    except Exception as e:  # noqa: BLE001
        errors.append(f"미국 일정: {type(e).__name__}: {e}")
        items, st = [], {"failed": True}
    warns: list[str] = []
    econ_failed = bool(st.get("failed")) or today.isoformat() in (st.get("failed_dates") or [])
    if econ_failed:
        more = (retry or ff_retry)(today)
        if more is not None:
            items = list(items) + [i for i in more if i.get("name") not in {x.get("name") for x in items}]
            econ_failed = False
            warns.append(f"미국 지표 일정: 나스닥 실패 → ForexFactory 로 다시 받음 ({len(more)}건)")
        else:
            warns.append("미국 지표 일정: 나스닥·ForexFactory 모두 실패")
    earn_failed = today.isoformat() in (st.get("earnings_failed_dates") or [])
    if earn_failed:
        warns.append(f"미국 실적 일정 {today.month}/{today.day}(현지): 나스닥 응답 없음 (예비 출처 없음)")
    tonight = tonight_items(items, now)
    if extra is not None:
        extra["next_night"] = next_night_items(items, now)
        extra["next_failed"] = bool(st.get("failed")) or (today + timedelta(days=1)).isoformat() in (st.get("failed_dates") or [])
    # 12/23 [3]: 지표 일정은 받았는데 실적 일정만 실패하고 남은 지표가 0건이면 전체 실패로 표시됐음
    # [실제: 12/23 22:45 us_pre 초안 '일정을 불러오지 못했습니다'] → 지표 실패일 때만 실패, 실적 실패는 DM 경고로만
    failed = econ_failed
    if failed:
        warns.append("오늘 밤 미국 지표 일정을 못 받아 본문엔 '일정을 불러오지 못했습니다'")
    elif earn_failed and not tonight:
        warns.append("실적 일정만 실패하고 남은 지표 일정 0건 → 본문 일정 섹션 생략 (실적 일정은 직접 확인)")
    return tonight, failed, warns + collect.calendar_warnings([i for i in items if _is_us_item(i)])


GENERIC_RELEASE_NAMES = {"실적", "일정", "발표 결과"}


def _releases(settings: Settings, now: datetime, start: datetime, errors: list[str]) -> tuple[list[dict], list[str]]:
    from . import releases
    try:
        rels, warns = releases.collect(settings, now, errors, start=start)
        rels = [r for r in rels if is_us_release(r)]
    except Exception as e:  # noqa: BLE001
        errors.append(f"발표 결과: {type(e).__name__}: {e}")
        rels = [releases.unconfirmed("발표 결과", "미국 주요 발표", "", "발표 결과 수집 오류")]
        warns = [f"발표 결과 수집 오류: {type(e).__name__}: {e}"]
    return drop_unnamed_unconfirmed(rels, warns)


def _settle(snap: dict) -> None:
    """이전 값 '(수정)' 표시와 예정 발표 장부 (국내와 같은 함수)."""
    from . import collect, releases
    snap["release_warnings"] = list(snap.get("release_warnings") or []) + releases.mark_revised(snap.get("releases") or [])
    collect.hide_unconfirmed_releases(snap)


def drop_unnamed_unconfirmed(rels: list[dict], warns: list[str]) -> tuple[list[dict], list[str]]:
    """12/21 [U1]: 발표가 예정된 회사·지표를 모르는 '결과 확인 못 함'(일정 자체를 못 받음)은 채널 본문에 쓰지 않고 검수 DM 경고로만
    [실제: 12/21 22:45 us_pre 초안 '미국 12/21(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음)']."""
    keep, warns = [], list(warns or [])
    dropped = False
    for r in rels or []:
        if r.get("unconfirmed") and r.get("name") in GENERIC_RELEASE_NAMES:
            warns.append(f"수집 실패(본문엔 안 씀): {(r.get('lines') or [''])[0]}")
            dropped = True
            continue
        keep.append(r)
    if dropped:                      # 국내용 경고 문구('본문엔 결과 확인 못 함')를 미국 채널 사실대로
        warns = [w.replace("→ 본문엔 '결과 확인 못 함'", "→ 미국 채널 본문엔 안 씀") if "응답 없음" in w else w for w in warns]
    return keep, warns


def is_us_release(r: dict) -> bool:
    """미국 채널엔 미국 지표·미국 대형주 실적만 (한국·중국 지표는 국내 채널 몫)."""
    name = str(r.get("name") or r.get("title") or "")
    return bool(r.get("earnings")) or name.startswith("미국") or "FOMC" in name or "연준" in name


def _news(settings: Settings, kind: str, max_age_hours: float, errors: list[str], snap: dict | None = None) -> list[dict]:
    from . import usnews
    queries = ((getattr(settings, "us", {}) or {}).get("news") or {}).get(kind) or []
    rows, errs = news.collect(queries, int(settings.news.get("max_items", 15)), max_age_hours=max_age_hours)
    errors += errs
    rows, dropped, w = usnews.confirm_big_events(rows)
    if snap is not None:                               # 2027-01-01 [E]2: 뺀 사건·경고를 버리지 않고 본문 검사·검수 경고에
        snap["big_event_dropped"] = dropped
        snap.setdefault("source_warnings", []).extend(w)
    return rows


def _movers(rows: list[dict], watch: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """기사에 나온 미국 종목 중 관심 종목 밖 (특징주 등락률 대조용)."""
    from . import usnews
    have = {n for _, n in watch} | {s for s, _ in watch}
    names = usnews.us_names()
    return [(names[n], n) for n in usnews.mentioned(rows) if n not in have and names[n] not in have][:MOVERS_MAX]


def premarket_basis(rows: list[dict], hm: str, notes: list[str] | None = None) -> str:
    """12/21 [U4]: '(프리마켓 12/21 22:45 기준)' → '(12/21 22:45 기준, 12/18(금) 종가 대비)'.
    비교 기준 날짜는 실제로 기준가로 쓴 일봉 종가 날짜(base_date). 종목마다 다르거나 모르면 날짜를 지어내지 않음."""
    dates = {r.get("base_date") for r in rows or []}
    if len(dates) == 1 and None not in dates:
        return f"{hm}, {day_label(date.fromisoformat(dates.pop()))} 종가 대비"
    if rows and notes is not None:
        miss = [r.get("name") or r.get("symbol") for r in rows if not r.get("base_date")]
        notes.append("프리마켓 기준 종가 날짜를 확인 못 한 종목 " + ", ".join(map(str, miss[:5]))
                     + " (일봉·차트 모두) → 제목엔 '직전 종가 대비'. 원인은 errors 의 '야후 일봉' 줄 확인")
    return f"{hm}, 직전 종가 대비"


PRE_MACRO = [("^TNX", "미국 10년물 금리"), ("DX-Y.NYB", "달러인덱스")]


def _pre_extra(snap: dict, settings: Settings, now: datetime, errors: list[str], deps: dict, known: dict) -> None:
    """known 에 섹션 상태(해당 없음·실패와 이유)를 남김 (안정화 L). 12/23 [1]~[4] 프리뷰 보강: 프리마켓 재료, 금리·달러(실시간), 16:00 대비 선물 변화, 오늘 국내 장과 연결."""
    from . import uspre_extra as ux
    search = deps.get("mover_search")
    if search is None and not deps:
        def search(name):
            rows, errs = news.collect([f"{name} 주가", f"{name} 프리마켓"], 6, max_age_hours=ux.NEWS_MAX_AGE_HOURS)
            errors.extend(errs)
            if errs and not rows:
                raise RuntimeError(errs[0])            # 기사가 없는 것과 검색 실패를 구분 (안정화 L)
            from .usnews import confirm_big_events
            rows, _dropped, w = confirm_big_events(rows)          # 2027-01-01 [E]3: 관심주 사유도 같은 기준
            snap.setdefault("source_warnings", []).extend(w)
            return rows
    failed: list[str] = []
    snap["us_premarket_movers"] = ux.premarket_movers(snap.get("us_premarket") or [], snap.get("news") or [], now, search, failed)
    if failed:
        known["movers"] = (coverage.FAILED, "; ".join(failed)[:200])
    quiet = [f"{m['name']} {m['change_pct']:+.2f}%" for m in snap["us_premarket_movers"]
             if not m["reason"] and not any(f.startswith(f"{m['name']} ") for f in failed)]
    if quiet:
        snap.setdefault("review_notes", []).append(f"이유 기사 못 찾음: {', '.join(quiet)} → 본문은 숫자만")
    test = bool(deps)                     # 테스트(deps)에서는 넘긴 대체 함수만 씀 (실제 출처 호출 없음)
    snap["us_macro"] = ([] if test and "quotes_macro" not in deps
                        else live_rows(PRE_MACRO, now, errors, deps.get("quotes_macro")))
    today = now.date()
    closing = deps.get("closing_snapshot") if test else ux.closing_snapshot(today, settings)
    snap["futures_since_closing"] = ux.since_closing(snap.get("us_futures") or [], closing, now)
    from .basis import is_trading_day
    kr_open = is_trading_day(today, getattr(settings, "extra_holidays", []))
    try:
        snap["kr_link"] = (None if test and "stock_of" not in deps
                           else ux.kr_link(snap.get("us_premarket") or [], today, deps.get("stock_of"), kr_open,
                                           deps.get("kr_bars_of"), snap.setdefault("review_notes", [])))
    except Exception as e:  # noqa: BLE001
        errors.append(f"국내 장 연결: {type(e).__name__}: {e}")
        snap["kr_link"] = None
        known["kr_link"] = (coverage.FAILED, f"{type(e).__name__}: {e}")
    known.update({**_pre_states(snap, closing, kr_open), **known})


def _pre_states(snap: dict, closing: dict | None, kr_open: bool) -> dict[str, tuple[str, str]]:
    """프리뷰에서 비어 있는 섹션이 '해당 없음'인지 '실패'인지와 이유."""
    from . import uspre_extra as ux
    out: dict[str, tuple[str, str]] = {}
    pre, fut = snap.get("us_premarket") or [], [r for r in snap.get("us_futures") or [] if r.get("change_pct") is not None]
    if (snap.get("us_open") or {}).get("closed"):
        why = (coverage.NONE, "미국 휴장")
        return {k: why for k in ("futures", "since_closing", "premarket", "movers", "kr_link")}
    if not snap.get("us_premarket_movers"):
        out["movers"] = ((coverage.NONE, f"±{ux.MOVER_MIN_PCT:g}% 이상 종목 없음") if any(r.get("change_pct") is not None for r in pre)
                         else (coverage.FAILED, "프리마켓 값을 못 받음"))
    if not snap.get("futures_since_closing"):
        then = {r.get("symbol"): r for r in (closing or {}).get("us_futures") or [] if r.get("change_pct") is not None}
        if not kr_open:
            out["since_closing"] = (coverage.NONE, "국내 휴장 (마감시황 없음)")
        elif not fut:
            out["since_closing"] = (coverage.FAILED, "선물 시세를 못 받음")
        elif not any(r.get("symbol") in then for r in fut):
            out["since_closing"] = (coverage.FAILED, "오늘 마감시황 스냅샷의 선물 값 없음")
        else:
            out["since_closing"] = (coverage.NONE, "두 시각 선물의 기준 종가가 다름")
    if not snap.get("kr_link"):
        if not kr_open:
            out["kr_link"] = (coverage.NONE, "국내 휴장")
        elif not pre:
            out["kr_link"] = (coverage.FAILED, "프리마켓 값을 못 받음")
        elif not ux.leading_sector(pre):
            out["kr_link"] = (coverage.NONE, "같은 업종 종목 없음")
        else:
            out["kr_link"] = (coverage.FAILED, "국내 대형주 종가를 확인 못 함")
    return out


def build(kind: str, settings: Settings, now: datetime | None = None, deps: dict | None = None) -> dict:
    """deps: 테스트용 대체 함수 {bars_of, quotes, premarket, tonight, releases, news} (없으면 실제 출처)."""
    deps = deps or {}
    now = (now or datetime.now(KST)).astimezone(KST)
    errors: list[str] = []
    us = getattr(settings, "us", {}) or {}
    extra, early = us.get("extra_holidays") or [], us.get("early_close") or []
    snap: dict = {"kind": kind, "market": "us", "as_of": now.strftime("%Y-%m-%d %H:%M KST"), "as_of_ts": now.timestamp(),
                  "weekday": WEEKDAYS[now.weekday()],
                  "people": dict((getattr(settings, "raw", {}) or {}).get("people") or {})}
    hm = f"{now.month}/{now.day} {now:%H:%M} 기준"
    watch = watch_symbols(settings)
    known: dict[str, tuple[str, str]] = {}          # 섹션 상태 (안정화 L)
    skip: set[str] = set()                          # 테스트(deps)에서 넘기지 않아 수집하지 않은 섹션
    extra_cal: dict = {}
    tonight = deps.get("tonight") or (lambda: _tonight(settings, now, errors,
                                                       extra=extra_cal if kind == "us_pre" else None))
    if kind == "us_close":
        session = uc.last_closed_session(now, extra, early)
        snap["us_session"] = {"date": day_label(session), "et_date": session.isoformat(),
                              "label": session_label(session, now), "early_close": uc.is_early_close(session, early),
                              "close_kst": uc.kst_hm(session, uc.EARLY_CLOSE if uc.is_early_close(session, early) else uc.CLOSE)}
        snap["basis"] = {"us_close": "종가 기준", "live": hm}
        bars_of = deps.get("bars_of")
        snap["us_indexes"] = close_rows(US_INDEXES, session, errors, bars_of)
        sectors = close_rows(sector_symbols(settings), session, errors, bars_of)
        snap["us_sectors"] = sorted([r for r in sectors if r.get("change_pct") is not None],
                                    key=lambda r: r["change_pct"], reverse=True)
        snap["us_watch"] = close_rows(watch, session, errors, bars_of)
        snap["us_watch_top"] = [r["name"] for r in sorted([r for r in snap["us_watch"] if r.get("change_pct") is not None],
                                                          key=lambda r: -abs(r["change_pct"]))[:6]]
        snap["us_macro"] = live_rows(US_MACRO, now, errors, deps.get("quotes"))
        if not deps.get("quotes"):
            from .collect import apply_seoul_fx
            apply_seoul_fx(snap["us_macro"], now.date(), kind, now, settings, errors)
        open_kst = datetime.combine(session, uc.OPEN, ET).astimezone(KST)
        age = max(8.0, (now - open_kst).total_seconds() / 3600 + 2)     # 그 세션 개장 2시간 전 이후 기사만
        snap["news"] = (deps.get("news") or (lambda: _news(settings, kind, age, errors, snap)))()
        snap["us_movers"] = close_rows(_movers(snap["news"], watch), session, errors, bars_of) if snap["news"] else []
        start = datetime.combine(session, time(0), ET).astimezone(KST)    # 세션 날짜(뉴욕) 0시 이후 발표·실적
        snap["releases"], snap["release_warnings"] = (deps.get("releases") or (lambda: _releases(settings, now, start, errors)))()
        _settle(snap)
        snap["us_open"] = open_info(now.date(), settings)                # 오늘 밤 세션 (한국 날짜 = 뉴욕 날짜)
    elif kind == "us_pre":
        et_day = now.astimezone(ET).date()
        info = open_info(et_day, settings)
        snap["us_open"] = info
        snap["us_session"] = {"date": day_label(et_day), "et_date": et_day.isoformat(),
                              "label": f"미국 {day_label(et_day)} 장"}
        snap["basis"] = {"live": hm, "premarket": f"프리마켓 {hm}"}
        fut, errs = (deps.get("quotes") or yahoo.quotes)(yahoo.FUTURES)
        errors += errs
        if not deps.get("quotes"):
            from .collect import apply_futures_since_close
            fut = apply_futures_since_close(fut, now, KST, errors, since_close=True)
        for r in fut:
            r.setdefault("basis", "실시간")
        snap["us_futures"] = fut
        pre_of = deps.get("premarket") or yahoo.premarket
        prev_day = uc.previous_us_trading_day(et_day, extra)
        bars_of = deps.get("bars_of") or yahoo.daily_bars
        rows = []
        for sym, name in watch:
            try:
                p = pre_of(sym, et_day)
            except Exception as e:  # noqa: BLE001
                errors.append(f"야후 프리마켓 {sym}: {type(e).__name__}: {e}")
                continue
            if not p:
                continue                       # 프리마켓 값 없음 → 줄 생략 (추측 금지)
            try:                               # 기준가는 직전 정규장 일봉 종가로 맞춤 (12/21: 목요일 종가를 기준으로 계산했음)
                bars = bars_of(sym)
                close = bars[prev_day][0] if prev_day in bars else None
            except Exception as e:  # noqa: BLE001
                close = None
                errors.append(f"야후 일봉 {sym}: {type(e).__name__}: {e} → 프리마켓 기준가 대조 못 함")
            if close and abs(close - p["prev_close"]) / close > 0.0005:
                errors.append(f"프리마켓 기준가 보정 {sym}: {p['prev_close']:.2f} → {day_label(prev_day)} 종가 {close:.2f}")
            if close:
                p = basis.set_change(dict(p), p["price"], close, prev_day)
            elif p.get("prev_close") is None:
                continue
            elif p.get("base_date") != prev_day.isoformat():
                # 12/23 [5]: 일봉을 못 받은 종목은 기준가 날짜를 몰라 제목이 '직전 종가 대비'가 됐음 → 야후 차트의
                # 정규장 시각(regularMarketTime)이 직전 거래일이면 그 날짜, 아니면 날짜 없음 (경고)
                errors.append(f"프리마켓 기준가 날짜 {sym}: 일봉 대조 못 함, 차트 기준 날짜 {p.get('base_date') or '없음'}"
                              f" ≠ {prev_day} → 제목 '직전 종가 대비'")
                p = {k: v for k, v in p.items() if k != "base_date"}
            rows.append({"symbol": sym, "name": name, **p, "basis": "프리마켓",
                         "as_of": datetime.fromtimestamp(p["price_ts"], KST).strftime("%H:%M") if p.get("price_ts") else ""})
        snap["us_premarket"] = sorted(rows, key=lambda r: -abs(r.get("change_pct") or 0))
        snap["basis"]["premarket"] = premarket_basis(rows, hm, snap.setdefault("review_notes", []))
        snap["us_premarket_top"] = [r["name"] for r in snap["us_premarket"][:3]]
        snap["news"] = (deps.get("news") or (lambda: _news(settings, kind, 12, errors, snap)))()
        _pre_extra(snap, settings, now, errors, deps, known)
        if deps:
            skip = {k for k, need in (("macro", "quotes_macro"), ("since_closing", "closing_snapshot"), ("kr_link", "stock_of"),
                                      ("next_night", "next_night")) if need not in deps}
        start = datetime.combine(et_day, time(0), ET).astimezone(KST)       # 오늘(뉴욕) 0시 이후: 08:30 지표 결과 포함
        snap["releases"], snap["release_warnings"] = (deps.get("releases") or (lambda: _releases(settings, now, start, errors)))()
        _settle(snap)
    elif kind == "us_weekly":
        last = uc.last_closed_session(now, extra, early)          # 토 10:00 → 금요일 세션 (금요일 휴장이면 목요일)
        bars_of = deps.get("bars_of")
        monday = last - timedelta(days=last.weekday())
        snap["us_week"] = {"start": day_label(monday), "end": day_label(last), "end_date": last.isoformat(),
                           "period": f"{monday.month}/{monday.day}~{last.month}/{last.day}",
                           "label": f"미국 {monday.month}/{monday.day}~{last.month}/{last.day} 주간"}
        snap["us_week_indexes"], base_day = week_rows(US_INDEXES, last, errors, bars_of)
        sectors, _ = week_rows(sector_symbols(settings), last, errors, bars_of)
        snap["us_week_sectors"] = sorted([r for r in sectors if r.get("change_pct") is not None],
                                         key=lambda r: r["change_pct"], reverse=True)
        snap["us_week_watch"], _ = week_rows(watch, last, errors, bars_of)
        snap["us_week_watch"].sort(key=lambda r: -(r.get("change_pct") or 0))
        snap["us_week_macro"], _ = week_rows(WEEK_MACRO, last, errors, bars_of)
        base_txt = f"{base_day.month}/{base_day.day} 대비" if base_day else "지난주 마지막 종가 대비"
        snap["basis"] = {"us_week": f"{day_label(last)} 종가, {base_txt}"}
        snap["news"] = (deps.get("news") or (lambda: _news(settings, kind, 120, errors, snap)))()
        nw = deps.get("next_week") or (lambda: _next_week(settings, now, errors))
        snap["next_week_events"], snap["next_week_events_failed"], snap["calendar_warnings"] = nw()
        snap["tonight_events"], snap["calendar_failed"] = [], bool(snap["next_week_events_failed"])   # 검증(check_calendar_failed)은 calendar_failed 를 봄
        newsclean.clean(snap)
        if not snap["next_week_events"]:
            known["next_week"] = ((coverage.FAILED, "일정을 못 받음") if snap["next_week_events_failed"] else (coverage.NONE, "일정 0건"))
        coverage.record(snap, known)
        snap["errors"] = errors
        return basis.normalize(snap)
    else:
        raise ValueError(f"unknown US briefing kind: {kind}")
    snap["tonight_events"], snap["calendar_failed"], snap["calendar_warnings"] = tonight()
    if kind == "us_pre":
        snap["next_night_events"] = list(extra_cal.get("next_night") or deps.get("next_night") or [])
        if snap["calendar_failed"]:
            known["tonight"] = (coverage.FAILED, "일정을 못 받음")
        elif not snap["tonight_events"]:
            known["tonight"] = (coverage.NONE, "남은 일정 0건")
        if extra_cal.get("next_failed"):
            known["next_night"] = (coverage.FAILED, "일정을 못 받음")
        elif not snap["next_night_events"]:
            known["next_night"] = (coverage.NONE, "일정 0건")
    newsclean.clean(snap)
    coverage.record(snap, known, skip)
    snap["errors"] = errors
    return basis.normalize(snap)
