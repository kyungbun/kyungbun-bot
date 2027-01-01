"""발송 전 불변 조건 검사 (2026-12-24 안정화 3단계). 모든 초안(국내·미국)과 audit 이 같은 함수를 쓴다.

두 종류로 나뉜다 (등급·명령 여부는 checks.CHECKS 한곳에서만, 사용자 지시 2026-12-25).
- 데이터 검사(wrongs·*_findings): 스냅샷에 저장된 값(값·기준값·기준 날짜·시세 시각·전날 기록)끼리 다시 계산해 대조. 글에서는 코드가 만든 조각이
  글자 그대로 있는지만 본다. 명령(= 옛 조각 → 새 조각, - 줄)은 여기서만, 다시 계산한 값으로만 만든다.
- 문장 검사(text_*): 글을 정규식·numuse 로 해석해 대조. 명령을 만들지 않는다.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

from . import basis, checks, numuse, phrases, quickedit, remarks, streaks
from .checks import CHECKS, FAIL
from .config import market_of
from .sources import yahoo

UNSURE = " (이 숫자가 당일 값인지 확실하지 않음 → 직접 확인)"
STALE_MIN = 30
PCT_AFTER = re.compile(r"^\s*(?:[🔺🔽➖]\s*)?([+-]?\d+\.\d+)%(?!p)")
DATE_ONLY = re.compile(r"^[•·\-\s]*\d{1,2}/\d{1,2}\([월화수목금토일]\)\s*:?$")       # 날짜만 있는 줄 (아래 줄들이 그 날짜를 이어받음)
MANY_DAYS = re.compile(r"이번\s?주|다음\s?주")                                          # 여러 날을 담는 일정 섹션
DATED = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})\(([월화수목금토일])\)")
DN = re.compile(r"\(D-(\d+)\)")
HHMM = re.compile(r"^(?:\d{1,2}/\d{1,2}\([월화수목금토일]\)\s*)?(\d{1,2}):(\d{2})(?!\d)")
FLOW_LINE = re.compile(r"^[•·-]\s*(외국인|기관|개인|기타법인)(?:\(추정\))?\s+([+-][\d,조억 ]*억|0억|[+-]\d+조)")
RUN = re.compile(r"(\d+)(?:거래)?일\s?(?:째\s?)?연속\s?(순매수|순매도)(?!\s?뒤)(?:[^)\n]*?누적\s?([+-][\d,조억 ]*억|[+-]\d+조))?")
TURN = re.compile(r"(\d+)(?:거래)?일\s?연속\s?(순매수|순매도)\s?뒤")
SENT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class Finding:
    """검사 결과 하나. 검사 함수는 id 만 고르고, 종류·등급은 등록부(checks.CHECKS)에서 읽는다."""
    id: str
    why: str
    line: str = ""                # 걸린 글 조각 (데이터 검사와 문장 검사가 같은 줄을 두 번 말하지 않게)
    command: str = ""
    proven: bool = False          # 저장된 값·달력으로 다시 계산해 틀렸다고 확인됨 (audit 의 오탐 의심에서 뺌)
    covers: str = ""              # 같은 줄을 말하려던 문장 검사 id (audit 이 앞 배포와 같은 것끼리 비교할 때)
    gate: bool | None = None      # 12/24 배포본도 셌을 오류인가 (audit 의 items 에만 씀, None 이면 등록부의 origin 대로)

    @property
    def in_main(self) -> bool:
        return self.gate if self.gate is not None else CHECKS[self.id].origin == "main"

    @property
    def cls(self) -> str:
        return CHECKS[self.id].cls

    @property
    def level(self) -> str:
        return CHECKS[self.id].level


@dataclass
class Wrong:
    """저장된 값 하나가 틀렸다는 판정. frags = (코드가 만든 조각, 고친 조각 | '' = 맞는 값을 모름)."""
    id: str
    why: str
    name: str = ""                                       # 이 이름만 글에 있으면 '고쳐 쓴 줄'로 봄
    frags: list[tuple[str, str]] = field(default_factory=list)
    part: tuple[str, str] | None = None                  # 조각 안에서 이 값만 바꿈 (한 줄에 틀린 값이 둘일 때 명령을 합치려고)
    fix: Callable[[dict], None] | None = None            # 스냅샷 사본에 맞는 값을 넣음
    delete: bool = False                                 # 고칠 것이 아니라 줄을 지움
    futures: str = ""                                    # 두 선물을 함께 쓰는 줄의 값이면 그 목록 이름 (_join_futures)
    gate: bool | None = None                             # Finding.gate


def eok(s: str) -> int | None:
    """'+1조 2,983억' → 12983, '-4,240억' → -4240."""
    m = re.match(r"\s*([+-]?)\s*(?:(\d+)조)?\s*(?:([\d,]+)\s*억)?\s*$", s or "")
    if not m or not (m[2] or m[3]):
        return None
    v = int(m[2] or 0) * 10000 + int((m[3] or "0").replace(",", ""))
    return -v if m[1] == "-" else v


class Swap(str):
    """'= 옛 글 → 새 글' 명령 + 바꾸는 조각 (같은 줄을 두 번 고칠 때 합치려고)."""
    old = new = body = ""


def _swap(line: str, old: str, new: str) -> str:
    """그 줄만 가리키는 '= 옛 줄 → 새 줄' 명령 (화살표가 든 줄은 명령 형식과 부딪혀 바뀌는 조각만)."""
    body = line.strip().lstrip("•·- ")
    if re.search(r"→|->", body):
        i = body.find(old)
        a, b = body.rfind("→", 0, i) + 1, body.find("→", i)
        body = body[a: b if b > 0 else None].strip()
    cmd = Swap(f"= {body} → {body.replace(old, new, 1)}")
    cmd.old, cmd.new, cmd.body = old, new, body
    return cmd


def _sections(text: str):
    """(제목, 줄) 들. 제목 줄 자체도 (제목, 제목)."""
    head, first = "", True
    for ln in (text or "").splitlines():
        st = ln.strip()
        if not st:
            continue
        if st[0] not in "•·-":
            head = st
        yield head, st, first
        first = False


# ---------- 기준일·달력 도우미 ----------
def us_day(r: dict) -> date | None:
    """이 값이 어느 미국 거래일 것인가 (고정한 날짜, 없으면 시세 시각의 뉴욕 날짜)."""
    if r.get("pinned_to"):
        return date.fromisoformat(str(r["pinned_to"])[:10])
    return datetime.fromtimestamp(r["market_time"], basis.ET).date() if r.get("market_time") else None


def _expected_base(key: str, r: dict) -> date | None:
    """이 줄의 기준 날짜가 달력상 어느 날이어야 하나 (모르면 None)."""
    if key.startswith(("last_week", "us_week")):
        return None
    if r.get("basis") == "실시간" and r.get("symbol") in basis.LIVE_DAILY and r.get("market_time"):
        return basis.live_base_day(r["symbol"], r["market_time"])
    day = us_day(r) if r.get("basis") == "미국 종가" else None
    return basis.previous_us_trading_day(day) if day else None


UNDATED_FROM = "2026-12-24"            # 이날 전 스냅샷에는 기준 날짜를 저장하지 않았음 → 경고만
US_KEYS = ("global_markets", "us_indexes", "us_sectors", "us_watch", "us_movers", "us_macro", "us_futures", "us_stock_quotes")
OWN_BASE = {"BTC-USD", "KRW=X"}        # 24시간 전·서울 종가 대비 (자기 기준 문구가 줄에 있음)


def _right_base(key: str, r: dict, q: dict, closes) -> tuple[float | None, str | None, date | None]:
    """(기준값, 기준 날짜, 맞는 기준 날짜). 기준 날짜가 안 적혔거나 틀린 줄은 따로 저장된 그날 종가로 (날짜가 맞는 줄은 분배금 반영값이라 그대로)."""
    want, base, src = _expected_base(key, r), q["base"], q["base_date"]
    if want and closes and src != want.isoformat() and r.get("symbol") not in basis.COMMODITY:      # 원자재는 스냅샷 값이 정산가가 아님
        known = closes(r.get("symbol"), want)
        if known:
            return known, want.isoformat(), want
    return base, src, want


def _main_right(key: str, r: dict, q: dict, closes) -> tuple[float | None, bool]:
    """12/24 배포본이 본 (맞는 등락률, 기준 날짜가 틀렸나). 그때는 '미국 종가' 줄만 기준 날짜를 봤음 (배포 비교 건수에만 씀)."""
    day = us_day(r) if r.get("basis") == "미국 종가" and not key.startswith(("last_week", "us_week")) else None
    want, base = basis.previous_us_trading_day(day) if day else None, q["base"]
    if want and closes and q["base_date"] != want.isoformat():
        base = closes(r.get("symbol"), want) or base
    return basis.pct(q["value"], base), bool(want and q["base_date"] and q["base_date"][:10] != want.isoformat())


def _main_row(key: str, r: dict, q: dict, closes) -> bool:
    """12/24 배포본도 이 줄을 A 오류로 셌을까."""
    if key == "us_stock_quotes":                         # 그때는 보지 않던 줄
        return False
    right, bad_day = _main_right(key, r, q, closes)
    return bad_day or (right is not None and r.get("change_pct") is not None and abs(right - r["change_pct"]) > basis.TOL + 0.005)


def _short(n: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", n or "").replace(" 환율", "").strip()


MORNING_NAMES = (("EWY", "EWY", r"EWY"), ("^SOX", "필라델피아 반도체", rf"필라델피아\s?반도체|필반|(?:아침|{basis.OVERNIGHT})\s?반도체"))
# 2027-01-01: 장중·마감 글이 '간밤·아침'이라고 밝히고 옮긴 다른 미국 지수도 대조 (늘린 이름은 ⚠️ 만)
MORNING_MORE = (("^GSPC", "S&P500", r"S&P\s?500"), ("^IXIC", "나스닥", r"나스닥(?!\s?100)(?:지수|\s?종합)?"), ("^DJI", "다우", r"다우(?:지수)?"),
                ("^VIX", "VIX", r"VIX"), ("^SOX", "필라델피아 반도체", r"SOX(?:지수)?"))
MORNING_SAID = re.compile(rf"{basis.OVERNIGHT}|아침|직전 미국|지난 미국|미국장")
MORNING_GAP = r"(?P<gap>[^\n%→;]{0,40}?)"            # 쉼표 든 가격·괄호를 건너뜀. 쓰임은 numuse.percent 가 정함
SIGNED = r"(?P<mark>[🔺🔽]?)\s?(?P<pct>[+-]\d+\.\d+)%(?!p)"
OTHER_NAME = re.compile(r"코스피|코스닥|나스닥|S&P|다우|러셀|원/달러|환율|선물|VIX|유가|(?<![가-힣])금(?![가-힣])|EWY|필라델피아")


def _names() -> list[str]:
    from . import usnews
    from .collect import KR_STOCK_CODES
    return [*KR_STOCK_CODES, *usnews.us_names(), "S&P500", "나스닥100", "나스닥", "코스피", "코스닥", "다우", "필라델피아 반도체", "EWY"]


def _other_name(gap: str) -> bool:
    """이름과 등락률 사이에 다른 이름이 있거나, 쉼표 뒤에 (숫자·기준 문구가 아닌) 다른 이야기가 시작됨."""
    return (bool(OTHER_NAME.search(gap)) or any(n in gap for n in _names())
            or bool(re.search(r"(?:,(?!\d{3})|·)\s?(?!(?:전일|전날|직전|종가|전\s?거래일)|[\d🔺🔽+\-]|$)\S", gap)))


def _own_days(key: str, r: dict, base: str | None, now: datetime) -> tuple[list[date], list[date]]:
    """(이 값의 거래일로 불러도 되는 날짜, 맞는 비교 기준 날짜). 미국 거래일 12/23 은 한국 12/24 새벽에 끝남."""
    day = us_day(r) if key.startswith("us") or r.get("basis") == "미국 종가" else None
    return [d for d in (day, now.date()) if d], [date.fromisoformat(base[:10])] if base else []


def _span_of(key: str) -> str:
    return "week" if key.startswith(("last_week", "us_week")) else "pre" if key == "us_premarket" else "day"


def _morning_right(sym: str, morning: dict | None, closes, now: datetime) -> tuple[float | None, str, float | None]:
    """(맞는 아침 등락률, 근거, 기준값): 기준 날짜가 맞는 아침 줄(분배금 반영) → 없으면 저장된 종가끼리 → 없으면 None."""
    for r in (morning or {}).get("global_markets") or []:
        if r.get("symbol") == sym and r.get("change_pct") is not None:
            q = r.get("quote") or basis.quote_of(r)
            want, have = _expected_base("global_markets", r), q["base_date"]
            if want and str(have or "")[:10] == want.isoformat():
                return r["change_pct"], f"{want:%m/%d} 종가 대비", q["base"]
    day = basis.previous_us_trading_day(now.date())
    prev = basis.previous_us_trading_day(day)
    a, b = (closes(sym, day), closes(sym, prev)) if closes else (None, None)
    return (basis.pct(a, b), f"{day:%m/%d} ÷ {prev:%m/%d} 종가", b) if a and b else (None, "", None)


def _us_break(now: datetime, mins: float) -> bool:
    """미국 선물·환율이 쉬는 시간: 뉴욕 17~18시 휴식(2시간까지), 금 17시~일 19시, 미국 휴장일, 조기 폐장일 13시 이후."""
    from .us_calendar import is_early_close
    et = now.astimezone(basis.ET)
    if et.hour in (17, 18) and mins <= 120:
        return True
    if et.weekday() == 5 or (et.weekday() == 4 and et.hour >= 17) or (et.weekday() == 6 and et.hour < 19):
        return True
    return et.weekday() < 5 and (not basis.is_us_trading_day(et.date()) or (is_early_close(et.date()) and et.hour >= 13))


SLOW_QUOTE = ("^TNX", "^TYX", "^VIX", "DX-Y.NYB")            # 정규장이 끝나면 멈추는 값
NO_BREAK = ("BTC-USD",)


# ==================== 데이터 검사: 저장된 값끼리 ====================
def _norm(s: str) -> str:
    """작성기가 마지막에 거치는 화살표·괄호 정리를 조각에도 똑같이."""
    from . import writer
    return writer.one_paren(writer.normalize_arrows(s))


def _forms(pairs) -> list[tuple[str, str]]:
    out = []
    for a, b in pairs:
        out += [p for p in ((a, b), (_norm(a), _norm(b) if b else "")) if p[0] and p not in out]
    return out


def _has(text: str, frag: str) -> bool:
    """조각이 글자 그대로 있는가 (다른 이름·숫자의 일부면 아님)."""
    return bool(frag) and re.search(rf"(?<![가-힣A-Za-z0-9.,]){re.escape(frag)}(?!\d)", text or "") is not None


def _named(text: str, name: str) -> bool:
    return bool(name) and re.search(rf"(?<![가-힣A-Za-z0-9]){re.escape(name)}(?!\d)", text or "") is not None


def undated_findings(snap: dict, closes=None) -> list[Finding]:
    """미국 값인데 등락은 있고 무엇과 비교했는지(기준 날짜)가 없음 → 하루 밀린 등락률일 수 있음 (안정화 사례 1)."""
    old, out = str((snap or {}).get("as_of", ""))[:10] < UNDATED_FROM, []
    for key, r in basis.rows_of(snap or {}):
        if not (key in US_KEYS or key.startswith("us_last_session")) or not r.get("symbol") or r["symbol"] in OWN_BASE:
            continue
        if (r.get("change_pct") is None and r.get("change_bp") is None) or _right_base(key, r, r.get("quote") or basis.quote_of(r), closes)[1]:
            continue                                    # 날짜가 적혔거나, 따로 저장된 그날 종가로 등락률을 대조할 수 있음
        shown = f"{r['change_bp']:+.1f}bp" if r.get("change_bp") is not None else f"{r['change_pct']:+.2f}%"
        out.append(Finding("data.undated.old" if old else "data.undated", f"기준 날짜 모름: {r.get('name') or r['symbol']} {shown} (무엇과 비교한 값인지 확인 못 함)"))
    return out


def week_close_findings(snap: dict) -> list[Finding]:
    """지난주 성적표의 코스피·코스닥이 달력상 마지막 거래일(want_date, 수집 때 적음) 종가가 아님: 일봉이 비었고 네이버로도 못 채움."""
    return [Finding("data.week_close", f"마지막 거래일 종가가 아님: {_short(r.get('name') or r['symbol'])} {r['date']} 값 (마지막 거래일 {r['want_date']} 종가를 못 받음)", proven=True)
            for key in ("last_week", "last_week_kr") for r in (snap or {}).get(key) or [] if r.get("want_date") and str(r.get("date")) < r["want_date"]]


def week_base_findings(snap: dict) -> list[Finding]:
    """주간 줄의 비교 기준일 = 마지막 종가가 속한 주 앞의 마지막 거래일(달력으로 다시 계산)인가, 그날 종가를 받았나. 날짜가 하나도 없는 옛 줄은 보지 않음."""
    out = []
    for key, r in basis.rows_of(snap or {}):
        week = key in ("last_week", "last_week_kr")
        if not (week or key.startswith("us_week_")) or not r.get("symbol") or r["symbol"] in yahoo.ALWAYS_OPEN:
            continue
        last, have = (r.get("date"), r.get("week_ago_date")) if week else (r.get("pinned_to"), r.get("base_date"))
        if not last or not (have or r.get("want_base_date") or r.get("change_pct") is not None or r.get("change_bp") is not None):
            continue
        name = _short(r.get("name") or r["symbol"])
        want = basis.week_base_day(r["symbol"], date.fromisoformat(str(last)[:10]), r.get("extra_holidays") or ())
        if not have or (week and r.get("week_ago") is None and r.get("want_base_date")):
            out.append(Finding("data.week_base", f"주간 등락의 기준 종가 없음: {name} {basis.day_label(want)} 종가를 못 받음 → 직접 확인", proven=True))
        elif str(have)[:10] != want.isoformat():
            out.append(Finding("data.week_base", f"주간 등락의 기준일이 지난주 마지막 거래일이 아님: {name} 기준 {str(have)[:10]} (맞는 날 {want.isoformat()})", proven=True))
    return out


def coverage_findings(snap: dict, text: str | None = None) -> list[Finding]:
    """있어야 할 섹션이 수집 실패나 작성 중에 조용히 빠졌는가 (안정화 L)."""
    from . import coverage
    return [Finding(i, w) for i, w in coverage.problems(snap, text)]


VS_BASE = re.compile(r"(?:지난 [월화수목금토일]요일\()?(\d{1,2})/(\d{1,2})(?:\([월화수목금토일]\)|\))?(?= (?:(?:서울|미국) )?(?:정규장 마감|종가) (?:대비|이후))")


def _vs_for(vs: str, want: date, now: datetime) -> str:
    """기준 문구의 날짜가 want 가 아니면 그 날짜로 바꾼 문구 (같으면 그대로)."""
    m = VS_BASE.search(vs or "")
    if not m or basis.label_date(m.group(0), now.date()) == want:
        return vs
    new = f"지난 {basis.WEEKDAYS[want.weekday()]}요일({want.month}/{want.day})" if m.group(0).startswith("지난") else basis.day_label(want)
    return vs[: m.start()] + new + vs[m.end():]


def row_wrongs(snap: dict, closes, now: datetime | None) -> list[Wrong]:
    """A: 시세 줄마다 기준 날짜 = 직전 거래일, 등락률 = 값 ÷ 기준값, 기준 문구 날짜 = 기준 날짜."""
    from . import writer
    out, rows = [], list(basis.rows_of(snap))
    for i, (key, r) in enumerate(rows):
        q, name = r.get("quote") or basis.quote_of(r), r.get("name") or ""
        base, src, want = _right_base(key, r, q, closes)
        have, rate = (q["base_date"] or "")[:10], yahoo.is_rate(r)
        bad_day = bool(want and have and have != want.isoformat())
        known = not bad_day or src == want.isoformat()                            # 맞는 날의 기준값을 아는가
        field_ = "change_bp" if rate else "change_pct"
        stored, right = r.get(field_), None
        if q["value"] is not None and base:
            right = (q["value"] - base) * 100 if rate else basis.pct(q["value"], base)
        bad_pct = right is not None and stored is not None and known and (bad_day and abs(right - stored) > 1.0 if rate else not basis.same_change(stored, right, base))
        day = want if bad_day else date.fromisoformat(have) if re.fullmatch(r"\d{4}-\d\d-\d\d", have) else None
        vs = _vs_for(r.get("vs"), day, now) if now and day and r.get("vs") else r.get("vs")
        if not (bad_day or bad_pct or vs != r.get("vs")):
            continue
        new = None
        if known:
            new = {**r, "vs": vs, field_: right if bad_pct else stored}
            if bad_day or bad_pct:
                new.update(prev_close=base, **({"base_date": src, "prev_close_date": src} if src else {}))
            if vs is None:
                new.pop("vs", None)
            new["quote"] = basis.quote_of(new)
        fmt = lambda v: "" if v is None else f"{v:+.1f}bp" if rate else f"{v:+.2f}%"                                  # noqa: E731
        moved = f"{name} {fmt(stored)} → {fmt(right)}" if bad_pct else f"{name} {fmt(stored)}".strip()
        why = (f"기준 날짜가 직전 거래일이 아님: {name} 기준 {q['base_date']} (맞는 날 {want.isoformat()})" + (f", {moved}" if bad_pct else "") if bad_day
               else f"저장된 등락률이 다시 계산한 값과 다름: {moved}" + (f" (기준 {src})" if src else "") if bad_pct
               else f"기준 문구 날짜가 실제 기준과 다름: {name} '{r['vs']}' → '{vs}'")
        frags = writer.row_texts(r, new)
        if r.get("symbol") in writer.FUTURES_ORDER:                               # 선물 두 개는 한 줄에 함께 씀
            same = [x for k, x in rows if k == key]
            a, b = writer.futures_line(same), writer.futures_line([new if x is r else x for x in same]) if new else ""
            frags = [(a, b)] + (frags[-1:] if a else frags)                       # 마지막 꼴 '이름 등락률'은 프리뷰 첫 인사가 씀
        keep = {k: v for k, v in (new or {}).items() if k not in ("name",)}
        out.append(Wrong("data.base_date" if bad_day else "data.pct" if bad_pct else "data.vs", why, _short(name), _forms(f for f in frags if f[0] != f[1]),
                         fix=(lambda s, i=i, keep=keep: list(basis.rows_of(s))[i][1].update(keep)) if new else
                             (lambda s, i=i, f=field_: list(basis.rows_of(s))[i][1].update({f: None})),
                         futures=key if r.get("symbol") in writer.FUTURES_ORDER else "",
                         gate=(bad_day or bad_pct) and _main_row(key, r, q, closes)))
    return out


def carried_wrongs(snap: dict, closes, morning: dict | None, now: datetime | None) -> list[Wrong]:
    """B: 장중·마감 스냅샷에 옮겨 온 아침 값(EWY·필라델피아 반도체)이 맞는 아침 값과 같은가. 맞는 값을 모르면 unknown."""
    from . import collect, writer
    from .closingctx import morning_vs_close
    if not (closes or morning) or not now or snap.get("kind") not in ("early", "midday", "closing"):
        return []
    out = []
    semis, sig, mvc = (snap.get("morning_followup") or {}).get("semis") or {}, (snap.get("since_morning") or {}).get("signal") or {}, snap.get("morning_vs_close") or {}

    def put(sym, name, stored, frag, rebuilt, setter, part=None):
        """rebuilt(맞는 값) → 고친 조각."""
        if stored is None or not frag:
            return
        right, src, base = _morning_right(sym, morning, closes, now)
        if right is None:
            old = str(snap.get("as_of", ""))[:10] < UNDATED_FROM
            out.append(Wrong("data.morning_unknown.old" if old else "data.morning_unknown", f"아침 값 기준 확인 못 함: {name} {stored:+.2f}% (기준 날짜·종가 기록 없음) → 직접 확인하거나 빼기",
                             "" if old else name, _forms([(frag, "")])))
        elif not basis.same_change(stored, right, base):
            right = round(right, 2)
            out.append(Wrong("data.morning", f"아침 값이 틀림(앞선 값 재사용): {name} {stored:+.2f}% → {right:+.2f}% ({src})", name, _forms([(frag, rebuilt(right))]),
                             part and (part.format(stored), part.format(right)), lambda s: setter(s, right)))
    put("^SOX", "필라델피아 반도체", semis.get("sox_change_pct"), writer.semis_note(semis) if semis else "", lambda v: writer.semis_note({**semis, "sox_change_pct": v}),
        lambda s, v: s["morning_followup"]["semis"].update(sox_change_pct=v))
    ewy_row = lambda v: {"global_markets": [{"symbol": "EWY", "change_pct": v}]}                                          # noqa: E731
    put("EWY", "EWY", sig.get("ewy"), sig.get("text"), lambda v: (collect.morning_signal(ewy_row(v), snap) or {}).get("text", ""),
        lambda s, v: s["since_morning"].update(signal={**sig, **(collect.morning_signal(ewy_row(v), snap) or {}), "futures": sig.get("futures")}))
    rights = {k: _morning_right(sym, morning, closes, now) for k, sym in (("ewy", "EWY"), ("sox", "^SOX"))} if mvc else {}

    def both(_):
        vals = {k: mvc.get(k) if mvc.get(k) is None or rights[k][0] is None or basis.same_change(mvc[k], rights[k][0], rights[k][2]) else round(rights[k][0], 2) for k in rights}
        got = morning_vs_close([{"symbol": "EWY", "change_pct": vals["ewy"]}, {"symbol": "^SOX", "change_pct": vals["sox"]}], snap.get("kr_indexes"), mvc.get("semis") or {})
        return (got or {}).get("text", "")
    for k, sym, name in (("ewy", "EWY", "EWY"), ("sox", "^SOX", "필라델피아 반도체")):
        put(sym, name, mvc.get(k), mvc.get("text"), both, lambda s, v, k=k: s["morning_vs_close"].update({k: v}, text=both(None)), part=name + " {:+.2f}%")
    return out


def run_wrongs(snap: dict, prev_records: dict | None) -> list[Wrong]:
    """C: 저장된 연속 일수·누적(flow_runs·flow_streaks·other_streak)과 전환 전 일수(flow_turns) = 전날 마감 기록 + 오늘 값."""
    from . import writer
    from .closingctx import INDEX_NAME, fmt_eok
    prev = prev_records if prev_records is not None else snap.get("flow_records_prev") or {}
    closing = bool(snap.get("investor_flows"))
    flows, out = snap.get("investor_flows") or snap.get("investor_flows_intraday") or {}, []
    runs = [("flow_runs", i, r) for i, r in enumerate(snap.get("flow_runs") or [])] + [("flow_streaks", i, r) for i, r in enumerate(snap.get("flow_streaks") or [])]
    runs += [("other_streak", c, {**r, "code": c, "actor": "기타법인"}) for c, r in (snap.get("other_streak") or {}).items() if isinstance(r, dict)]
    runs += [("flow_turns", i, r) for i, r in enumerate(snap.get("flow_turns") or [])]
    for key, i, r in runs:
        code, actor, days = r.get("code"), r.get("actor"), r.get("days")
        real, rec = streaks.value(flows.get(code), dict(streaks.ACTORS).get(actor)), (prev.get(code) or {}).get(actor)
        if not real or not days:
            continue
        name, turn, side = f"{INDEX_NAME.get(code, code)} {actor}", key == "flow_turns", streaks.side_of(real)
        old_tail = (streaks.turn_tail(days, r.get("prev_side") or "", r.get("side") or "") if turn
                    else streaks.run_tail(days, r.get("side") or "", key == "flow_runs", fmt_eok(r["total"]) if r.get("total") is not None else ""))
        total, new_tail, new = r.get("total"), "", None
        same = bool(rec) and rec["side"] == side
        if not rec or (rec.get("ended") == "missing" and rec.get("gap") and (turn or same)):
            if not rec and r.get("ended") in ("flip", "start", "cap"):            # 전날 기록 파일은 없어도 저장된 마감 수급으로 빠짐없이 셈
                continue
            gap = f"{rec['gap'][5:].replace('-', '/')} 마감 수급 기록 없음" if rec else "전날 마감 기록 없음"
            id_, why = "data.run_unknown", f"연속 일수 확인 못 함: {name} {days}일 - {gap} → 일수 빼기"
        elif turn:
            if rec["days"] == days and rec["side"] == r.get("prev_side"):
                continue
            id_, why = "data.run_days", f"전환 전 연속 일수가 전날 마감 기록과 다름: {name} {days}일 → {rec['days']}일 {rec['side']}"
            if not same and rec.get("ended") in ("flip", "start"):
                new, new_tail = {"days": rec["days"], "prev_side": rec["side"]}, streaks.turn_tail(rec["days"], rec["side"], side)
        else:
            want, sum_ = streaks.expected(rec, real)
            if want == days and (not closing or total is None or abs(total - sum_) <= 5):
                continue
            id_ = "data.run_days"
            why = (f"연속 일수가 전날 마감 기록과 이어지지 않음: {name} {days}일 → {want}일 (전날 {rec['days']}일 {rec['side']})" if want != days
                   else f"누적이 전날 누적 + 오늘과 다름: {name} {fmt_eok(total)} → {fmt_eok(sum_)}")
            if r.get("side") == side and (not same or rec.get("ended") in ("flip", "start")):
                new = {"days": want, **({"total": sum_} if total is not None else {})}
                new_tail = " " if want < 3 else streaks.run_tail(want, side, key == "flow_runs", fmt_eok(sum_) if total is not None else "")
        lines = [ln.lstrip("• ") for ln in ((snap.get("flow_blocks") or {}).get(code) or {}).get("lines") or [] if ln.lstrip("• ").startswith(actor) and old_tail in ln]
        frags = [(ln, ln.replace(old_tail, new_tail.strip()).strip() if new_tail else "") for ln in lines]
        if turn:
            when = "" if closing else "장중 "
            frags.append((writer.turn_sentence(r, when), writer.turn_sentence({**r, **new}, when) if new else ""))

        def fix(s, key=key, i=i, code=code, new=new or {"days": None}, frags=tuple(frags)):
            s[key][i].update(new)
            block = (s.get("flow_blocks") or {}).get(code)
            for a, b in frags if block else ():
                block["lines"] = [f"• {b}" if b and ln.lstrip("• ") == a else ln for ln in block["lines"]]
        out.append(Wrong(id_, why, "", frags, fix=fix))
    return out


def release_wrongs(snap: dict, scheduled, body: str) -> list[Wrong]:
    """D: 구조화 결과의 실제·예상·이전 크기(수준 지표), 일정에 있던 핵심 지표가 결과에 없음. body = 글의 발표 결과 줄."""
    from . import releases
    out, rels = [], snap.get("releases") or []
    for r in rels:
        for x in (r.get("results") or []) if not r.get("unconfirmed") else ():
            far = next(((k, x[f]) for k, f in (("예상", "consensus"), ("이전", "previous")) if x.get(f)
                        and releases.far_apart(releases._mag(x.get("actual")), releases._mag(x[f]))), None)
            if far and releases.is_level(x.get("indicator") or r.get("name") or "", x.get("actual")):
                out.append(Wrong("data.release_size", f"발표 결과 값 크기가 3배 넘게 차이: {r.get('title') or r.get('name')} 실제 {x['actual']} · {far[0]} {far[1]} → 직접 확인",
                                 r.get("title") or r.get("name") or "", [(ln, "") for ln in releases.body_lines(r)]))
                break
    rels = [*rels, *(snap.get("releases_hidden") or [])]             # 2027-01-01 [D]: '확인 못 함'은 본문에서 빠지고 검수 경고로 처리됨
    have = {r.get("name") for r in rels} | set().union(*(releases.indicators_in(ln) for r in rels for ln in [r.get("title") or "", *(r.get("lines") or [])]), set())
    said = set().union(*(releases.indicators_in(ln) for ln in body.splitlines()), set())
    for at, name in scheduled or []:
        for k in sorted(releases.indicators_in(name)):
            if releases.KEY_RESULTS.search(k) and k not in have:
                # 글에서 고칠 줄이 없음(빈 조각). 사람이 그 지표를 더해 썼으면 맞는지 코드가 모름 → 고쳐 쓴 줄
                out.append(Wrong("data.release_missing" + (checks.REWORDED if k in said else ""),
                                 f"핵심 지표 결과 없음: {at:%m/%d %H:%M} '{name[:40]}' 이 일정에 있었는데 저장된 발표 결과에 없음", k, [("", "")], gate=False))      # 배포 비교 건수는 audit.main_missing 이 따로 셈
                break
    return out


def event_wrongs(snap: dict, now: datetime | None) -> list[Wrong]:
    """E: 저장된 '앞으로 일정' 항목 가운데 이미 지난 것. 항목 앞의 시각·날짜는 일정 수집이 붙인 정해진 자리('12/24(목) 22:30 …')."""
    from .releases import EVENT_AT
    if not now:
        return []
    out = []

    def past(item: str, day: date, night: bool = False) -> bool:
        m = EVENT_AT.match(item)
        if not m or int(m["h"]) > 23 or int(m["m"]) > 59:
            return False
        if m["md"]:
            day = basis.label_date(item, now.date()) or day
        elif night and int(m["h"]) < 12:                                         # '오늘 밤 일정'의 새벽 시각은 다음 날
            day += timedelta(days=1)
        return datetime.combine(day, datetime.min.time(), basis.KST) + timedelta(hours=int(m["h"]), minutes=int(m["m"])) <= now
    lines = [(str(e), past(str(e), now.date(), key == "tonight_events")) for key in ("today_events", "tonight_events", "upcoming_key") for e in snap.get(key) or []]
    for d in snap.get("this_week_events") or []:
        day = date.fromisoformat(d["date"])
        lines += [(f"{day.month}/{day.day}({d.get('weekday')}) {e}", past(str(e), day)) for e in d.get("items") or []]
    for body, gone in lines:
        if gone:
            out.append(Wrong("data.past_event", f"이미 지난 일정: '{body[:45]}' (작성 {now:%m/%d %H:%M})", "", [(body, "")], delete=True))
    tonight, day, keep = [str(e) for e in snap.get("tonight_us") or []], now.date(), []
    for e in tonight:                                                            # 앞 항목과 날짜가 같으면 시각만 적힘 (collect.tonight_us)
        m = EVENT_AT.match(e)
        day = basis.label_date(e, now.date()) or day if m and m["md"] else day
        if past(e, day):
            out.append(Wrong("data.past_event", f"이미 지난 일정: '{e[:45]}' (작성 {now:%m/%d %H:%M})", ""))
        else:
            keep.append(e)
    for w in out[len(out) - (len(tonight) - len(keep)):] if len(keep) < len(tonight) else ():
        w.frags, w.delete = [(" · ".join(tonight), " · ".join(keep))], not keep
    return out


def _live_rows(snap: dict):
    """본문에 '지금 시세'로 실리는 줄."""
    shown = set(snap.get("us_premarket_top") or []) | {m.get("name") for m in snap.get("us_premarket_movers") or []}
    for key, r in basis.rows_of(snap):
        sym = r.get("symbol")
        live = key in ("us_futures", "fx", "kr_indexes", "us_macro") or r.get("basis") == "실시간" or (key == "us_premarket" and r.get("name") in shown)
        if live and sym not in SLOW_QUOTE and not (key == "kr_indexes" and snap.get("kind") == "closing") \
                and "휴장 전" not in str(r.get("vs") or "") + str(r.get("quote_note") or ""):
            yield key, r, r.get("quote") or basis.quote_of(r)


def _main_break(now: datetime, mins: float) -> bool:
    """12/24 배포본이 오래된 시세를 세지 않던 시간 (종목을 가리지 않았음, 배포 비교 건수에만 씀)."""
    et = now.astimezone(basis.ET)
    return (et.hour in (17, 18) and mins <= 120) or et.weekday() == 5 or (et.weekday() == 6 and et.hour < 19)


def stale_wrongs(snap: dict, now: datetime | None) -> list[Wrong]:
    """K: 실시간 시세가 작성 시각보다 30분 넘게 오래됨. 그 시장이 쉬는 시간의 마지막 값과 '휴장 전' 표기는 제외."""
    from . import writer
    if not now or snap.get("kind") in ("weekly", "us_weekly"):
        return []
    out = []
    for key, r, q in _live_rows(snap):
        mins = (now.timestamp() - q["ts"]) / 60 if q["ts"] else 0
        if mins <= STALE_MIN or (key != "kr_indexes" and r.get("symbol") not in NO_BREAK and _us_break(now, mins)):
            continue
        name = r.get("name") or r.get("symbol") or ""
        out.append(Wrong("data.stale.premarket" if key == "us_premarket" else "data.stale",
                         f"오래된 시세: {name} {datetime.fromtimestamp(q['ts'], basis.KST):%m/%d %H:%M} 값 ({mins:.0f}분 전)", _short(name),
                         _forms((x, "") for x in [f"{name} {writer.price_text(r)}", f"{name} {writer._fmt_level(r.get('price'))}", *(a for a, _ in writer.row_texts(r, None))]),
                         gate=key not in ("us_premarket", "us_stock_quotes") and not _main_break(now, mins)))
    return out


def no_ts_findings(snap: dict) -> list[Finding]:
    if not basis.as_of_dt(snap) or snap.get("kind") in ("weekly", "us_weekly"):
        return []
    return [Finding("data.no_ts", f"시세 시각 모름: {r.get('name')} (언제 값인지 확인 못 함)") for _, r, q in _live_rows(snap) if not q["ts"] and q["value"] is not None]


def time_wrongs(snap: dict, now: datetime | None) -> list[Wrong]:
    """K: 코드가 적은 선물 시각(국장 출발 신호 제목, '… · HH:MM 시세', 프리뷰의 '지금' 시각) = 그 줄의 시세 시각(price_ts)."""
    from . import collect, writer
    if not now:
        return []
    out = []
    hm = lambda ts: f"{datetime.fromtimestamp(ts, basis.KST):%H:%M}"                                                      # noqa: E731
    title, fut = (snap.get("basis") or {}).get("kr_open") or "", [r for r in snap.get("global_markets") or [] if r.get("symbol") in collect.FUTURES_SYMBOLS and r.get("price_ts")]
    sep = " · 선물 "
    if sep in title and fut:
        t = datetime.fromtimestamp(max(r["price_ts"] for r in fut), basis.KST)
        head, stamp = title.split(sep, 1)
        if not (f"{t:%H:%M}" in stamp and re.search(rf"(?<!\d){t.month}/{t.day}(?!\d)", stamp)):
            new = head + sep + collect.kr_open_basis("", now, fut).split(sep, 1)[1]
            out.append(Wrong("data.quote_time", f"선물 시각이 시세 시각과 다름: '선물 {stamp}' → 시세 {t.month}/{t.day} {t:%H:%M}", "선물", [(title, new)],
                             fix=lambda s, new=new: s["basis"].update(kr_open=new)))
    for key in ("global_markets", "us_futures"):
        rows = [r for r in snap.get(key) or [] if r.get("symbol") in collect.FUTURES_SYMBOLS]
        for r in rows:
            m = collect.FUT_TIME_SUFFIX.search(r.get("vs") or "")
            if m and r.get("price_ts") and hm(r["price_ts"]) not in m.group(0):
                stamp = lambda x, t=hm(r["price_ts"]): x["vs"][: collect.FUT_TIME_SUFFIX.search(x["vs"]).start()] + f" · {t} 시세"      # noqa: E731
                new = {**r, "vs": stamp(r)}
                out.append(Wrong("data.quote_time", f"선물 시각이 시세 시각과 다름: {r.get('name')} '{m.group(0)[3:]}' → {hm(r['price_ts'])}", _short(r.get("name")),
                                 [f for f in [(writer.futures_line(rows), writer.futures_line([new if x is r else x for x in rows]))] if f[0] != f[1]],
                                 fix=lambda s, key=key, sym=r["symbol"], stamp=stamp: [x.update(vs=stamp(x)) for x in s[key] if x.get("symbol") == sym], futures=key))
    ts = {r.get("name"): r.get("price_ts") or r.get("market_time") for r in snap.get("us_futures") or []}
    for i, x in enumerate(snap.get("futures_since_closing") or []):
        if ts.get(x.get("name")) and x.get("now_hm") and x["now_hm"] != hm(ts[x["name"]]):
            new = str(x.get("text") or "").replace(f"→ {x['now_hm']} ", f"→ {hm(ts[x['name']])} ")
            out.append(Wrong("data.quote_time", f"선물 시각이 시세 시각과 다름: {x['name']} '{x['now_hm']}' → {hm(ts[x['name']])}", _short(x["name"]), _forms([(x.get("text") or "", new)]),
                             fix=lambda s, i=i, new=new, t=hm(ts[x["name"]]): s["futures_since_closing"][i].update(text=new, now_hm=t)))
    return out


def flow_sum_findings(snap: dict) -> list[Finding]:
    from .closingctx import INDEX_NAME
    out = []
    for code, f in (snap.get("investor_flows") or snap.get("investor_flows_intraday") or {}).items():
        vals = [streaks.value(f, k) for _, k in streaks.ACTORS]
        if all(v is not None for v in vals) and abs(sum(vals)) > 5:
            out.append(Finding("data.flow_sum", f"{INDEX_NAME.get(code, code)} 수급 합계가 0이 아님: {sum(vals):+,.0f}억"))
    return out


def _join_futures(snap: dict, bad: list[Wrong]) -> None:
    """두 선물은 한 줄에 함께 씀 → 그 줄에 틀린 값이 둘 이상이면 모두 고친 줄 하나로 (하나만 고친 명령이 나머지를 ⚠️ 로 내리지 않게).
    맞는 값을 모르는 것이 섞였으면, 아는 것만 고친 줄에서도 그 오류는 '틀린 조각 그대로'로 남김."""
    from . import writer
    for key in dict.fromkeys(w.futures for w in bad if w.futures):
        mine = [w for w in bad if w.futures == key]
        line = lambda s: writer.futures_line([r for k, r in basis.rows_of(s) if k == key and r.get("symbol") in writer.FUTURES_ORDER])       # noqa: E731
        known = [w for w in mine if all(b for _, b in w.frags)]                      # 빈 목록 = 줄에 안 보이는 값(둘째 선물의 기준 문구)
        if len(mine) < 2 or not known or not line(snap):
            continue
        fixed = copy.deepcopy(snap)
        for w in known:
            w.fix(fixed)
        for w in mine:
            whole = _forms([(line(snap), line(fixed))])
            w.frags = whole + [f for f in w.frags if f[0] not in [a for a, _ in whole]] if w in known else w.frags + _forms([(line(fixed), "")])


def wrongs(snap: dict, closes=None, prev_records: dict | None = None, scheduled=None, morning: dict | None = None, body: str = "") -> list[Wrong]:
    """저장된 값의 오류 전부 (글을 보지 않음. body 는 사람이 더해 쓴 지표 이름을 가리는 데만)."""
    now = basis.as_of_dt(snap)
    out = row_wrongs(snap, closes, now) + carried_wrongs(snap, closes, morning, now)
    if market_of(snap.get("kind", "")) == "kr":
        out += run_wrongs(snap, prev_records)
    out += release_wrongs(snap, scheduled, body) + event_wrongs(snap, now) + stale_wrongs(snap, now) + time_wrongs(snap, now)
    _join_futures(snap, out)
    return out


def snapshot_findings(snap: dict, closes=None, prev_records: dict | None = None, scheduled=None, morning: dict | None = None) -> list[Finding]:
    """글이 아니라 저장된 값 자체의 오류 (audit 의 '저장된 값' 열)."""
    snap = snap or {}
    out = [Finding(w.id, w.why, gate=w.gate) for w in wrongs(snap, closes, prev_records, scheduled, morning)]
    out += undated_findings(snap, closes) + week_close_findings(snap) + week_base_findings(snap) + flow_sum_findings(snap) + no_ts_findings(snap) + coverage_findings(snap)
    return out + [Finding("releases.result_warnings", w) for w in snap.get("release_warnings") or []]


def _segments(old: str, new: str) -> list[Swap]:
    """조각 전체를 바꾸는 명령. 화살표가 든 조각은 명령 형식과 부딪혀 화살표 사이에서 달라지는 부분마다 하나씩."""
    a, b = (re.split(r"→|->", x) for x in (old, new))
    if len(a) != len(b):
        return []
    return [_swap(x.strip(), x.strip(), y.strip()) for x, y in zip(a, b) if x.strip() != y.strip()]


def place(text: str, w: Wrong) -> list[Finding]:
    """틀린 저장값이 글에 어떻게 실렸나: 틀린 조각 그대로 → ❌(+명령), 고친 조각 → 없음, 이름만 → ⚠️ 고쳐 쓴 줄, 이름도 없음 → 없음."""
    hits = [(a, b) for a, b in w.frags if _has(text, a)]
    hits = [(a, b) for a, b in hits if not any(a != x and a in x for x, _ in hits)]
    if ("", "") in w.frags:                                                       # 글에 있어야 할 것이 없음
        return [Finding(w.id, w.why, line=w.name, proven=True, gate=w.gate)]
    out = []
    for a, b in hits:
        cmds: list[str] = [f"- {a}"] if w.delete else []
        if b and not w.delete:
            part = tuple(next((p for p in (f, _norm(" " + f).strip()) if p in x), "") for f, x in zip(w.part, (a, b))) if w.part else ("", "")
            cmds = [_swap(a, *part)] if all(part) else _segments(a, b)
        f = Finding(w.id, w.why + (f" ← '{a[:50]}'" if len(hits) > 1 else ""), line=a, proven=True, gate=w.gate)
        f.command = cmds[0] if len(cmds) == 1 else "\n".join(cmds)
        out.append(f)
    if out or any(_has(text, b) for _, b in w.frags if b) or not _named(text, w.name) or w.id + checks.REWORDED not in CHECKS:
        return out
    return [Finding(w.id + checks.REWORDED, f"저장된 값이 틀림, 고쳐 쓴 줄은 직접 확인: {w.why}")]


def _fixed(text: str, snap: dict, bad: list[Wrong], every: bool = False) -> dict:
    """고친 조각이 글에 있는 값만 (every 면 전부) 고친 스냅샷 사본. 저장된 파일은 그대로."""
    use = [w for w in bad if w.fix and (every or any(_has(text, b) for _, b in w.frags if b))]
    if not use:
        return snap
    out = copy.deepcopy(snap)
    for w in use:
        w.fix(out)
    return out


def corrected(text: str, snap: dict, closes=None, prev_records: dict | None = None, scheduled=None, morning: dict | None = None) -> dict:
    """저장된 옛 값과 대조하는 검사에 넘길 스냅샷: 명령대로 고친 글이 다시 막히지 않게."""
    return _fixed(text, snap, wrongs(snap, closes, prev_records, None, morning)) if snap else snap


def remark_findings(text: str, snap: dict, bad: list[Wrong]) -> list[Finding]:
    """한마디가 근거로 삼은 사실 후보(snap['remark_fact'])를 고친 값으로 다시 계산. 달라졌으면 새 문장으로 바꾸는 명령."""
    from . import facts, remarks
    f = snap.get("remark_fact") or {}
    old = f.get("remark")
    if not old or old not in text or not any(w.fix for w in bad):
        return []
    fixed = facts.candidates(_fixed(text, snap, bad, every=True))
    same = next((c for c in fixed if c.type == f["type"] and set(c.who) == set(f["who"])), None)
    if same and set(same.nums) == set(f["nums"]) and same.relation == f.get("relation"):
        return []
    from .writer import normalize_arrows, one_paren
    new = same or next(iter(facts.select(_fixed(text, snap, bad, every=True), text)[0]), None)
    new_text = one_paren(normalize_arrows(new.text)) if new else remarks.pick("flat", market="us" if str(snap.get("kind", "")).startswith("us_") else "kr")
    line = next(ln for ln in text.splitlines() if old in ln)
    runs = f["type"] in ("streak", "streak_same", "turn")
    out = Finding("data.remark", f"한마디가 틀린 값으로 계산됨: '{old[:40]}'", line=line, proven=True, gate=False)
    if same or not runs:                                 # 맞는 일수를 모르면 명령 없음 (사례 4 와 같음)
        out.command = _swap(old, old, new_text)
    return [out]


def slot_findings(text: str, snap: dict, bad: list[Wrong]) -> list[Finding]:
    """AI 칸이 자리표시자로 넣은 값(snap['slot_uses'])이 틀린 저장값이었나. 채운 문장이 글자 그대로 남아 있을 때만."""
    from . import slots
    uses = [u for u in snap.get("slot_uses") or [] if u.get("text") and u["text"] in text]
    if not uses or not any(w.fix for w in bad):
        return []
    old, desc = slots.facts(snap)
    new, out = slots.facts(_fixed(text, snap, bad, every=True))[0], []
    for u in uses:
        for k in u.get("keys") or []:
            if k not in old or old[k] == new.get(k):
                continue
            runs = k.endswith(".days")
            id_ = ("data.run_days" if k in new else "data.run_unknown") if runs else "data.pct"
            f = Finding(id_, f"AI 문장에 넣은 값이 틀림: {desc.get(k, k)} {old[k]} → {new.get(k) or '확인 못 함'} ← '{u['text'][:40]}'", line=u["text"], proven=True, gate=False)
            if k in new and u["text"].count(old[k]) == 1:
                f.command = _swap(u["text"], old[k], new[k])
            out.append(f)
    return out


# ==================== 문장 검사: 글을 해석 (명령 없음) ====================
# ---------- A·B 기준일·등락률 ----------
def _main_off(shown: float, cands) -> bool:
    """12/24 배포본이 보던 줄·기준값으로도 등락률이 다른가."""
    seen = [c[6] if c[6] is not None else c[1].get("change_pct") for c in cands if c[4] != "us_stock_quotes"]
    seen = [v for v in seen if v is not None]
    return bool(seen) and all(abs(shown - v) > basis.TOL + 0.005 for v in seen)


def text_base(text: str, snap: dict, closes=None) -> list[Finding]:
    """글의 '이름 가격 등락률'을 값·기준값으로 다시 계산. closes(symbol, 날짜) → 따로 저장된 그날 종가 (있으면 줄의 기준값보다 이것을 믿음)."""
    from .writer import _fmt_num
    out, by, now = [], {}, basis.as_of_dt(snap)
    for key, r in basis.rows_of(snap):
        q = r.get("quote") or basis.quote_of(r)
        if q["value"] is None or yahoo.is_rate(r):
            continue
        base, src, want = _right_base(key, r, q, closes)
        right, stored = basis.pct(q["value"], base), r.get("change_pct")
        if right is None and stored is None:
            continue
        by.setdefault((_short(r["name"]), _fmt_num(q["value"])), []).append((right if right is not None else stored, r, src, right is not None, key, base, _main_right(key, r, q, closes)[0]))
    for head, ln, _ in _sections(text):
        for (name, price), all_cands in by.items():
            for m in re.finditer(re.escape(name) + r"(?:\([^)]*\))?\s+" + re.escape(price) + r"(?:원|달러)?", ln):
                p, cands = PCT_AFTER.match(ln[m.end():]), all_cands
                if not p:
                    continue
                shown, i = float(p.group(1)), m.end()
                days, bases = zip(*(_own_days(c[4], c[1], c[2], now) for c in cands)) if now else ((), ())
                use, span = numuse.percent(ln, (m.start(), m.start() + len(name)), (i + p.start(1), i + p.end()), "" if head == ln else head,
                                           sum(days, []), sum(bases, []), _names())
                if use == numuse.PERIOD:                         # 기간·프리마켓 등락률은 같은 기간의 저장값하고만 대조
                    cands = [c for c in all_cands if _span_of(c[4]) == span]
                    if not cands:
                        continue
                off = lambda cs: not any(basis.same_change(shown, c[0], c[5]) for c in cs)                                  # noqa: E731
                if not off(cands):
                    continue
                sure = use != numuse.UNKNOWN and off(all_cands)
                right, _, src, *_ = cands[0]
                out.append(Finding("text.base" if sure else "text.base.wide",
                                   f"등락률이 다시 계산한 값과 다름: {name} {price} {shown:+.2f}% → {right:+.2f}%" + (f" (기준 {src})" if src else "") + ("" if sure else UNSURE),
                                   line=ln[m.start(): m.end() + p.end()], proven=sure and len({round(c[0], 2) for c in cands if c[3]}) == 1,
                                   gate=sure and _main_off(shown, all_cands)))
    return out


WEEKLY = re.compile(r"지난\s?주|주간")


def text_label(text: str, snap: dict) -> list[Finding]:
    """'(12/23(수) 서울 종가 대비)' 표기 날짜가 그 줄의 실제 기준 날짜와 다름. 줄이나 제목이 지난주·주간이면 주간 줄의 기준과 비교."""
    out, now = [], basis.as_of_dt(snap)
    if not now:
        return out
    rows = {w: [(r, r.get("quote") or basis.quote_of(r), k) for k, r in basis.rows_of(snap) if (_span_of(k) == "week") == w] for w in (False, True)}
    for head, ln, _ in _sections(text):
        m = re.search(r"\(([^()]*(?:\([^()]*\)[^()]*)*(?:종가|정규장 마감) 대비)\)", ln)
        week = bool(WEEKLY.search(ln) or WEEKLY.search(head))
        said = list(basis.VS_DATE.finditer(m.group(1))) if m else []                 # 주간은 '12/24(목) 종가, 12/18(금) 종가 대비'처럼 끝 날짜가 기준
        shown = basis.label_date(said[-1 if week else 0].group(0), now.date()) if said else None
        if not shown:
            continue
        for r, q, key in rows[week]:
            if q["base_date"] and re.search(rf"(?<![가-힣A-Za-z]){re.escape(_short(r['name']))}\s+[\d,]+\.\d", ln):
                real = date.fromisoformat(q["base_date"][:10])
                if real != shown:
                    out.append(Finding("text.label", f"기준 표기와 실제 기준이 다름: {_short(r['name'])} '{m.group(1)}' ↔ 실제 {basis.day_label(real)}",
                                       line=ln.lstrip("•·- "), proven=True, gate=not week and key != "us_stock_quotes"))
                break
    return out


# 12/24 배포본이 보던 문장 꼴 (text.morning ❌). 그 밖의 꼴은 넓힌 부분 (….wide ⚠️)
MORNING_REF = {"EWY": re.compile(r"아침\s?(?:한국 ETF\(?)?EWY\)?[^\n%→]{0,8}?([+-]\d+\.\d+)%"),
               "^SOX": re.compile(rf"(?:아침|{basis.OVERNIGHT})\s?(?:필라델피아\s?)?반도체(?:지수)?[^\n%→]{{0,8}}?([+-]\d+\.\d+)%|필라델피아 반도체 [🔺🔽]?\s?([+-]\d+\.\d+)%\)")}


def text_morning(text: str, snap: dict, closes=None, morning: dict | None = None) -> list[Finding]:
    """장중·마감 글이 말한 아침 값(EWY·필라델피아 반도체): 이름 뒤 첫 등락률이 당일 값으로 쓰였으면(numuse.percent) 맞는 값과 대조.
    기간·프리마켓 등락률은 보지 않음."""
    now, out = basis.as_of_dt(snap), []
    if not (closes or morning) or not now or snap.get("kind") not in ("early", "midday", "closing"):
        return out
    session = basis.previous_us_trading_day(now.date())
    for sym, name, alias in MORNING_NAMES + MORNING_MORE:
        rx, known, more = re.compile(rf"(?:{alias})" + MORNING_GAP + SIGNED), None, (sym, name, alias) in MORNING_MORE
        for head, ln, _ in _sections(text):
            for m in rx.finditer(ln):
                if _other_name(m["gap"]) or (more and not MORNING_SAID.search(ln[:m.start()] + head)):
                    continue
                right, src, base = known = known or _morning_right(sym, morning, closes, now)
                reused = any(r.get("symbol") == sym and v is not None and abs(float(m["pct"]) - v) < 0.005
                             for r in (morning or {}).get("global_markets") or [] for v in (r.get("change_pct"), r.get("rechecked_from")))
                use, _ = numuse.percent(ln, (m.start(), m.start("gap")), (m.start("pct"), m.end()), "" if head == ln else head,
                                        (session, now.date()), (basis.previous_us_trading_day(session),), _names(), reused=reused)
                if use == numuse.PERIOD or (right is not None and basis.same_change(float(m["pct"]), right, base)):
                    continue
                line, both = m.group(0), closes and closes(sym, session) and closes(sym, basis.previous_us_trading_day(session))
                if right is None and more:
                    continue
                if right is None:
                    out.append(Finding("text.morning.wide", f"아침 값 기준 확인 못 함: {name} {m['pct']}% (기준 날짜·종가 기록 없음) → 직접 확인하거나 빼기", line))
                    continue
                first = not more and any(m.start("pct") in (g.start(1), g.start(2) if g.re.groups > 1 else -1) for g in MORNING_REF[sym].finditer(ln))
                sure = bool(use == numuse.DAILY and first and both)
                out.append(Finding("text.morning" if sure else "text.morning.wide",
                                   f"아침 값이 틀림(앞선 값 재사용): {name} {m['pct']}% → {right:+.2f}% ({src})" if use == numuse.DAILY else
                                   f"아침 값과 다름: {name} {m['pct']}% (아침 값 {right:+.2f}%, {src})" + UNSURE, line, proven=use == numuse.DAILY))
    return out


# ---------- C 수급 ----------
def text_flow(text: str, snap: dict, prev_records: dict | None = None) -> list[Finding]:
    """수급 줄의 금액 = 데이터, 연속 일수·누적 = 전날 마감 기록 + 오늘."""
    from .closingctx import INDEX_NAME, fmt_eok
    out, closing = [], bool(snap.get("investor_flows"))
    flows = snap.get("investor_flows") or snap.get("investor_flows_intraday") or {}
    prev_records = prev_records if prev_records is not None else snap.get("flow_records_prev") or {}
    for head, ln, _ in _sections(text):
        code = next((c for c, n in INDEX_NAME.items() if head.startswith("💰") and n in head), None)
        m = FLOW_LINE.match(ln)
        if not code or not m or code not in flows or not numuse.amount_is_daily(head, ln[m.end():]):       # '이번 주 합계' 같은 기간 금액은 보지 않음
            continue
        actor, shown, line = m.group(1), eok(m.group(2)), ln.lstrip("•·- ")
        real = streaks.value(flows[code], dict(streaks.ACTORS)[actor])
        name = f"{INDEX_NAME[code]} {actor}"
        if real is not None and shown is not None and abs(shown - real) >= 1:
            out.append(Finding("text.flow", f"수급 금액이 데이터와 다름: {name} {m.group(2).strip()} → {fmt_eok(real)}", line, proven=True))
        rec = (prev_records.get(code) or {}).get(actor)
        if not rec or real is None:
            continue
        sure, run, turn = rec.get("ended") == "flip", RUN.search(ln), TURN.search(ln)
        id_, ok = ("text.flow", True) if sure else ("text.flow.wide", rec.get("ended") == "start")
        if rec.get("ended") == "missing" and rec.get("gap") and (turn or (run and rec["side"] == streaks.side_of(real))):
            days = streaks.expected(rec, real)[0]                                 # 배포 비교 건수에는 12/24 배포본처럼 일수가 다를 때만
            main = bool(turn and (int(turn.group(1)) != rec["days"] or turn.group(2) != rec["side"])) or bool(run and int(run.group(1)) != days)
            out.append(Finding("text.flow.wide", f"연속 일수 확인 못 함: {name} '{(turn or run).group(0)}' - {rec['gap'][5:].replace('-', '/')} 마감 수급 기록 없음 → 일수 빼기", line, proven=True, gate=main))
            continue
        days, total = streaks.expected(rec, real)
        if turn and (int(turn.group(1)) != rec["days"] or turn.group(2) != rec["side"]):
            out.append(Finding(id_, f"전환 전 연속 일수가 전날 마감 기록과 다름: {name} {turn.group(1)}일 → {rec['days']}일", line, proven=ok, gate=True))
        if run and int(run.group(1)) != days:
            out.append(Finding(id_, f"연속 일수가 전날 마감 기록과 이어지지 않음: {name} {run.group(1)}일 → {days}일 (전날 {rec['days']}일 {rec['side']})", line, proven=ok, gate=True))
        elif run and run.group(3) and closing and abs(eok(run.group(3)) - total) > 5:
            out.append(Finding(id_, f"누적이 전날 누적 + 오늘과 다름: {name} {run.group(3).strip()} → {fmt_eok(total)}", line, proven=ok, gate=True))
    return out


# ---------- D 발표 결과 ----------
RESULT_VAL = re.compile(r"(?:^|[\s(·])(예상|이전)\s?([+-]?\$?[\d,]+(?:\.\d+)?\s?[KMB%]?)")
RESULT_VAL_MAIN = re.compile(r"(?:^|\s)(예상|이전)\s?([+-]?\$?[\d,]+(?:\.\d+)?\s?[KMB%]?)")          # 12/24 배포본이 보던 꼴
# 지표 이름(한글) 바로 뒤의 값 = 또 다른 지표의 실제치 ('계속 1,671K'). 예상·이전·수정치는 아님
ACTUAL_VAL = re.compile(r"[가-힣)](?<!예상)(?<!이전)(?<!수정)(?<!수정치)(?<!이전치)(?<!예상치)\s([\d,]+(?:\.\d+)?\s?[KM])(?![A-Za-z])")


def result_lines(text: str) -> list[str]:
    return [ln for head, ln, _ in _sections(text) if re.search(r"발표 결과|오늘 발표", head) and ln != head]


def text_release(text: str, snap: dict, scheduled: list[tuple[datetime, str]] | None = None) -> list[Finding]:
    """'📢 발표 결과' 줄의 실제·예상·이전 크기가 3배 넘게 차이, 구조화 결과의 실제치가 글에 없음, 일정에 있던 핵심 지표 이름이 글에 없음(scheduled)."""
    from . import releases
    out, body = [], result_lines(text)
    acts = {x["indicator"]: [y for y in r.get("results") or []] for r in snap.get("releases") or [] for x in (r.get("results") or [])[:1]}
    for ln in body:
        m = re.match(r"^[•·-]\s*(.+?)[:\s]\s*([+-]?[\d,]+(?:\.\d+)?\s?[KMB%])(?=\s|\(|$)", ln)
        for r in RESULT_VAL.finditer(ln) if m else ():
            # 한 줄에 지표가 둘이면(신규·계속 청구) 바로 앞에 나온 실제치와 비교
            k, near = r[1], [x[1] for x in ACTUAL_VAL.finditer(ln, m.end(2), r.start())]
            if "FOMC" not in ln and releases.far_apart(releases._mag(near[-1] if near else m.group(2)), releases._mag(r[2])):
                first = any(releases.far_apart(releases._mag(m.group(2)), releases._mag(v)) for _, v in RESULT_VAL_MAIN.findall(ln))
                out.append(Finding("text.release_size" if first else "text.release_size.wide", f"발표 결과 값 크기가 3배 넘게 차이: '{ln[:60]}' ({k}) → 직접 확인", ln.lstrip("•·- ")))
                break
    joined = "\n".join(body)
    for rs in acts.values():
        for x in rs:
            if x["actual"] and x["actual"] not in joined and "FOMC" not in x["indicator"]:
                out.append(Finding("text.release_actual", f"발표 결과 줄에 실제치 {x['actual']} 가 없음: {x['indicator']} {x['label']}"))
    have = set().union(*(releases.indicators_in(ln) for ln in body)) if body else set()
    have |= set().union(*(releases._covers(r) for r in snap.get("releases_hidden") or []), set())      # 2027-01-01 [D]: 검수 경고로 처리된 '확인 못 함'
    for at, name in scheduled or []:
        gone = [k for k in sorted(releases.indicators_in(name)) if releases.KEY_RESULTS.search(k) and k not in have]
        if gone:
            key = releases.KEY_RESULTS.search(name)
            first = key and key.group(0) not in joined.replace("미국 3분기 GDP", "미국 GDP")
            out.append(Finding("text.release_missing" if first else "text.release_missing.wide",
                               f"핵심 지표 결과 없음: {at:%m/%d %H:%M} '{name[:40]}' 이 일정에 있었는데 발표 결과에 없음", gone[0], gate=False))
    return out


# ---------- E 날짜·일정 ----------
def text_dates(text: str, snap: dict) -> list[Finding]:
    now, out = basis.as_of_dt(snap), []
    if not now:
        return out
    under = None                                                     # 바로 위 날짜 줄의 날짜
    for head, ln, first in _sections(text):
        line = ln.lstrip("•·- ")
        if ln == head:
            under = None
        elif DATE_ONLY.match(ln):
            under = basis.label_date(line, now.date())
        elif DATED.match(line):
            under = None
        for m in DATED.finditer(ln):
            d = basis.label_date(m.group(0), now.date())
            if re.search(r"작년|지난해|재작년|20\d\d년", ln[: m.start()]):      # 다른 해의 날짜: 요일을 올해 달력으로 볼 수 없음
                continue
            if d and basis.WEEKDAYS[d.weekday()] != m.group(3):
                out.append(Finding("text.weekday", f"요일이 틀림: '{m.group(0)}' → {basis.day_label(d)}", line, proven=True))
        m = DN.search(ln)
        d = basis.label_date(ln[: m.start()], now.date()) if m else None
        if d and (d - now.date()).days != int(m.group(1)):
            out.append(Finding("text.dday", f"남은 날짜가 틀림: '{ln[:40]}' {m.group(0)} → (D-{(d - now.date()).days})", line, proven=True))
        # 앞으로 일정인데 이미 지난 시각
        if "일정" not in head or ln == head or re.search(r"돌아보기|발표 결과", head):
            continue
        t = HHMM.match(line)
        if not t or int(t.group(1)) > 23:
            continue
        day = basis.label_date(line, now.date()) if DATED.match(line) else under
        unsure = not day and bool(MANY_DAYS.search(head))            # 며칠 자 일정인지 글에 없음 → 지났다고 확정하지 않음 (⚠️)
        if not day:
            day = basis.label_date(head, now.date()) if DATED.search(head) else now.date()
            if re.search(r"내일|다음 거래일", head) and not DATED.search(head):
                continue
            if "밤" in head and int(t.group(1)) < 12:                 # '오늘 밤 일정'의 새벽 시각은 다음 날
                day += timedelta(days=1)
        at = datetime.combine(day, datetime.min.time(), basis.KST) + timedelta(hours=int(t.group(1)), minutes=int(t.group(2)))
        if at <= now:
            out.append(Finding("text.past.wide" if unsure else "text.past", f"이미 지난 일정이 '{head[:14]}'에 있음: '{line[:45]}' (작성 {now:%m/%d %H:%M})"
                               + (" (날짜가 안 적혀 확실하지 않음 → 직접 확인)" if unsure else ""), line, proven=not unsure,
                               gate=not unsure and (day != under or bool(DATED.match(line)) or (t.group(0) <= f"{now:%H:%M}" and not re.search(r"내일|다음 거래일|밤", head)))))
    return out


def text_session_day(text: str, snap: dict) -> list[Finding]:
    """'🇺🇸 금요일 미국장' 제목의 요일이 저장된 미국 세션 날짜의 요일과 다름 (주간 / 월요일·휴장 뒤 아침)."""
    now = basis.as_of_dt(snap)
    said = (snap.get("us_last_session") or {}).get("session_date") or (snap.get("us_session") or {}).get("date")
    day, out = basis.label_date(str(said or ""), now.date()) if now else None, []
    for head, ln, _ in _sections(text) if day else ():
        m = re.match(r"🇺🇸[^\n]*?([월화수목금토일])요일[^\n]*미국장", ln) if ln == head else None
        if m and m[1] != basis.WEEKDAYS[day.weekday()]:
            out.append(Finding("text.session_day", f"미국장 제목의 요일이 실제 세션과 다름: '{m[1]}요일' → {basis.day_label(day)}", ln, proven=True))
    return out


CLOSURE_DAY = re.compile(r"([월화수목금토일])요일[^.\n\d]{0,12}?(연말|연초|성탄절|크리스마스|신정|설|추석)\s?(?:연휴\s?)?(?:휴장|폐장)")


def text_closure_day(text: str, snap: dict) -> list[Finding]:
    """요일로 말한 휴장 이름이 저장된 휴장 일정과 다름 ('금요일 연말 휴장' - 금요일은 성탄절, 연말 휴장은 목요일). 미국 휴장 이야기는 보지 않음."""
    out, closed = [], snap.get("kr_market_closures") or []
    for _, ln, _ in _sections(text) if closed else ():
        for m in CLOSURE_DAY.finditer(ln):
            named = [c["name"] for c in closed if basis.WEEKDAYS[datetime.fromisoformat(c["date"]).weekday()] == m[1]]
            if "미국" not in ln[:m.start()] and not any(m[2].replace("크리스마스", "성탄절") in n for n in named):
                out.append(Finding("text.closure_day", f"요일과 휴장 이름이 다름: '{m[0]}' → {', '.join(c.get('text') or c['name'] for c in closed)}", ln.lstrip("•·- "), proven=True))
    return out


KOR_RUN = re.compile(r"(?<![가-힣])(?:하루|이틀|사흘|나흘|닷새|엿새|이레|여드레|아흐레|열흘|열하루|열이틀|열사흘|보름)\s?(?:연속|째|연달아|내리|만에)"
                     r"|(?<![가-힣])(?:두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(?:거래일|배(?=\s|가|로|를|나|에|입|$))")
RUN_OWNER = re.compile(r"순매수|순매도|매수|매도|수급|외국인|기관|개인|기타법인|코스피|코스닥|지수|S&P|나스닥|다우|환율|상승|하락|오름|내림")


def text_kor_run(text: str) -> list[Finding]:
    """연속 일수·배수를 우리말로 쓴 문장(첫 문장·한마디·체크포인트): 코드가 계산한 값이 아니라 대조할 수 없음. 기사·전문가 줄은 원문 표현일 수 있어 보지 않음."""
    out = []
    for i, ln in enumerate(text.splitlines()):
        head = next((h for h, x, _ in _sections(text) if x == ln.strip()), "")
        mine = i == 1 or remarks.MARK in ln or re.search(r"체크포인트|포인트$", head)
        if mine and (m := KOR_RUN.search(ln)) and RUN_OWNER.search(ln):
            out.append(Finding("text.kor_run", f"연속 일수·배수를 우리말로 씀(코드 계산 값 아님): '{m[0]}' ← '{ln.strip()[:45]}'", ln.strip().lstrip("•·- ")))
    return out


# ---------- J 내용 (자동으로 볼 수 있는 것만) ----------
VALUATION_MAIN = re.compile(r"(PER|PBR|주가수익비율|주가순자산비율)[^\d\n]{0,12}(\d+(?:\.\d+)?)\s?배")                  # 12/24 배포본이 보던 꼴 (범위는 '종목' 줄과 같음)


def text_quality(text: str, snap: dict) -> list[Finding]:
    """비정상 밸류에이션 숫자, 지금 코스피와 반대 방향으로 말하는 전문가 줄(장중)."""
    from . import freshness
    from .sources import experts
    out = []
    kospi = next((r.get("change_pct") for r in snap.get("kr_indexes") or [] if r.get("code") == "KOSPI"), None)
    for head, ln, _ in _sections(text):
        wide = experts.VALUATION_RANGE["종목"]
        first = any(not lo <= float(v) <= hi for k, v in VALUATION_MAIN.findall(ln) for lo, hi in [wide["PBR" if k in ("PBR", "주가순자산비율") else "PER"]])
        for scope, why in experts.valuation_checks(ln):
            out.append(Finding("text.valuation" if first else "text.valuation.wide", f"밸류에이션 숫자가 보통 범위 밖: {scope} {why} ← '{ln[:40]}' → 빼거나 원문 확인"))
        if head.startswith("🎙") and ln != head and snap.get("kind") in ("early", "midday") and kospi is not None and abs(kospi) >= 0.5:
            said = freshness.direction(ln)
            if said and said * kospi < 0:
                out.append(Finding("text.expert_direction", f"전문가 줄 방향이 지금 코스피({kospi:+.2f}%)와 반대: '{ln[:50]}'"))
    return out


# ---------- I·G·H 형식·문구 ----------
def text_phrases(text: str) -> list[Finding]:
    return [Finding(f"phrase.{h.rule}", h.text) for h in phrases.check(text)]


SECTOR_TITLE = re.compile(r"(?:덜\s?)?(오른|내린)\s?업종(?:\s?\([^)\n]*\))?\s*(?=:|$)")
SIGNED_PCT = re.compile(r"([+-]\d+(?:\.\d+)?)%(?!p)")


def text_sector_sign(text: str) -> list[Finding]:
    """'오른·덜 오른 업종' 아래 음수, '내린·덜 내린 업종' 아래 양수. 제목 아래 줄과 '• 내린 업종: …' 한 줄 꼴 모두."""
    out = []
    for head, ln, _ in _sections(text):
        own = list(SECTOR_TITLE.finditer(ln))
        top = None if ln == head else next(iter(SECTOR_TITLE.finditer(head)), None)
        parts = [(m, ln[m.end(): n.start() if n else None]) for m, n in zip(own, [*own[1:], None])] or ([(top, ln)] if top else [])
        for m, body in parts:
            bad = next((p[1] for p in SIGNED_PCT.finditer(body) if float(p[1]) and (float(p[1]) > 0) != (m[1] == "오른")), None)
            if bad:
                out.append(Finding("text.sector_sign", f"업종 제목과 부호가 반대: '{m[0].strip()}' 아래 '{ln.lstrip('•·- ')[:40]}' ({bad}%)", ln.lstrip("•·- "), proven=True))
    return out


UNDATED = re.compile(r"^[•·\-\s]*(\d{1,2}):(\d{2})\s")


def text_undated_time(text: str, snap: dict) -> list[Finding]:
    """2027-01-01 [H]2: 마감 체크포인트·'다가오는' 일정 줄이 날짜 없이 시각만으로 시작 [실제: 12/30 '04:00 FOMC 의사록']. 제목에 날짜가 있으면 괜찮음."""
    if (snap or {}).get("kind") not in ("morning", "closing", "weekly"):
        return []
    return [Finding("text.undated_time", f"오늘이 아닌 일정에 날짜가 없음: '{ln.strip()[:50]}'", ln.strip()) for head, ln, _ in _sections(text)
            if ln != head and UNDATED.match(ln) and re.search(r"체크포인트|남은 일정|다가오는|다음 주", head) and "오늘" not in head and not re.search(r"\d{1,2}/\d{1,2}", head)]


STRONG_TITLE = re.compile(r"(강한|약한)\s?업종(?:\s?\([^)\n]*\))?\s*:([^\n]*?)(?=(?:강한|약한)\s?업종|$)", re.M)


def text_sector_strong(text: str) -> list[Finding]:
    """2027-01-01 [G]5: '강한 업종'에는 오른 업종만, '약한 업종'에는 내린 업종만."""
    out = []
    for m in STRONG_TITLE.finditer(text):
        bad = next((p[1] for p in SIGNED_PCT.finditer(m[2]) if float(p[1]) and (float(p[1]) > 0) != (m[1] == "강한")), None)
        if bad:
            out.append(Finding("text.sector_strong", f"'{m[1]} 업종'에 {'내린' if m[1] == '강한' else '오른'} 업종({bad}%) → '오른 업종 N개'처럼 부호에 맞게", m[0].strip()))
    return out


RATE_ROW = re.compile(r"^[•·\-\s]*미국 \d+년물(?: 금리)?[^\n]*?[+-]\d+(?:\.\d+)?bp")


def text_rate_base(text: str) -> list[Finding]:
    """2027-01-01 [G]3: 금리 변동폭(bp) 줄에는 그 줄이나 섹션 제목에 기준('… 종가 대비')이 있어야 함."""
    return [Finding("text.rate_base", f"금리 변동폭의 기준이 없음: '{ln.strip()[:50]}' → '(… · 12/24(목) 미국 종가 대비)'", ln.strip())
            for head, ln, _ in _sections(text) if RATE_ROW.match(ln) and "대비" not in ln and "대비" not in head]


def text_headline(text: str) -> list[Finding]:
    from . import repeat
    n = len([s for s in SENT.split(repeat.opening(text)) if s.strip()])
    return [Finding("text.headline", f"헤드라인이 {n}문장 → 두 문장 이내")] if n > 2 else []


# ==================== 모으기 ====================
def _cover(data: list[Finding], found: list[Finding]) -> list[Finding]:
    """데이터 검사가 이미 말한 줄을 문장 검사가 다시 말하지 않게 뺌 (어느 문장 검사였는지는 covers 에)."""
    left = []
    for t in found:
        d = next((d for d in data if t.line and d.line and d.cls == t.cls and CHECKS[t.id].group == "text" and (t.line in d.line or d.line in t.line)), None)
        if d:
            if not d.covers or t.id == CHECKS[d.id].replaces:                     # 여러 문장 검사가 겹치면 그 데이터 검사가 대신하기로 한 것(replaces)
                d.covers = t.id
            d.gate = d.in_main or t.in_main
        else:
            left.append(t)
    return left


def check(text: str, snap: dict | None, closes=None, prev_records: dict | None = None, scheduled=None, ledger_before=None,
          holidays=(), morning: dict | None = None) -> list[Finding]:
    """모든 불변 조건. 명령은 데이터 검사에서, 이 글에 실제로 적용되는 것만 남긴다."""
    snap = snap or {}
    kr = market_of(snap.get("kind", "")) == "kr"
    bad = wrongs(snap, closes, prev_records, scheduled, morning, "\n".join(result_lines(text)))
    data = [f for w in bad for f in place(text, w)] + slot_findings(text, snap, bad) + remark_findings(text, snap, bad)
    now_snap = _fixed(text, snap, bad)
    found = text_base(text, now_snap, closes) + text_label(text, now_snap) + text_morning(text, now_snap, closes, morning)
    if kr:
        data += flow_sum_findings(snap)
        found += text_flow(text, now_snap, prev_records)
    found += text_release(text, snap, scheduled) + text_dates(text, snap) + text_quality(text, snap) + text_phrases(text) + text_headline(text)
    found += text_session_day(text, snap) + text_sector_sign(text) + text_sector_strong(text) + text_rate_base(text) + text_undated_time(text, snap)
    found += text_closure_day(text, snap) + text_kor_run(text)
    if ledger_before is not None:
        from . import ledger
        found += [Finding("ledger.repeat", w) for w in ledger.check(text, ledger_before)]
    out = data + undated_findings(snap, closes) + week_close_findings(snap) + week_base_findings(snap) + no_ts_findings(snap) + coverage_findings(snap, text) + _cover(data, found)
    seen, uniq = set(), []
    for f in out:
        if (f.cls, f.why) in seen:
            continue
        seen.add((f.cls, f.why))
        if CHECKS[f.id].group != "data" or (f.command and not usable(text, f.command)):        # 문장 검사는 어떤 경우에도 명령을 내지 않음
            f.command = ""
        uniq.append(f)
    return sorted(uniq, key=lambda f: f.level != FAIL)


def usable(text: str, command: str) -> bool:
    """명령이 이 글에 그대로 적용되고, 줄마다 한 곳만 바꾸는가."""
    if not quickedit.is_command(command):
        return False
    cur = text
    for c in command.splitlines():
        new, done, _ = quickedit.apply(cur, c)
        if new is None or new == cur or any(re.match(r"바꿈 (?!1곳)", d) for d in done):
            return False
        cur = new
    return True


def commands(text: str, found: list[Finding]) -> str:
    """한 번에 붙여넣을 수 있는 명령 묶음. 같은 줄의 두 군데를 고치면 명령 하나로 합치고, 차례로 적용해 보고 되는 것만."""
    merged: dict[str, str] = {}                       # 옛 글 → 새 글
    keep: list[str] = []
    for f in found:
        c = f.command
        if isinstance(c, Swap):
            merged[c.body] = merged.get(c.body, c.body).replace(c.old, c.new, 1)
        else:
            keep += [x for x in c.splitlines() if x not in keep]
    out, cur = [], text
    for c in [f"= {a} → {b}" for a, b in merged.items()] + keep:
        if usable(cur, c):
            cur = quickedit.apply(cur, c)[0]
            out.append(c)
    return "\n".join(out)
