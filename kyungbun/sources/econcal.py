"""주요 일정 자동 수집: 경제지표 발표(나스닥 경제 캘린더) + 미국 대형주 실적 발표(나스닥 실적 캘린더) + 국내 옵션만기일.

- 나스닥 캘린더의 시각은 미국 동부 시간이라 한국 시간으로 바꿔서 날짜별로 묶습니다.
- 주의(날짜가 하루 밀리던 원인): 경제지표 API는 요청한 date 를 'UTC 그날 00:00'으로 받아서
  그 순간이 속한 '미국 동부 날짜'의 일정을 돌려줍니다. UTC 00:00 은 동부 시간으로 전날 저녁이라
  date=12/10 으로 물으면 미국 12/9(수) 일정이 옵니다. 그래서 응답 날짜는 econ_et_day()로 계산합니다.
  (실적 API는 요청한 날짜 그대로라 해당 없음. MBA·원유재고=수요일, 실업수당=목요일로 검증)
- FOMC 날짜는 연준 공식 달력(fed.py)과 맞춰 보고, 다르면 공식 일정을 씁니다.
- 지표는 시장에 영향이 큰 것만 골라 한국어 이름으로 바꿉니다 (아래 KEY_EVENTS).
- 공식 API가 아니어서 형식이 바뀌면 이 부분만 빠지고, 직접 등록한 일정(/event)은 그대로 나옵니다.
"""
from __future__ import annotations

import html
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from . import req_timeout, sleep as budget_sleep, ffcal

ECON_URL = "https://api.nasdaq.com/api/calendar/economicevents"
EARN_URL = "https://api.nasdaq.com/api/calendar/earnings"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "application/json, text/plain, */*"}
ET, KST = ZoneInfo("America/New_York"), ZoneInfo("Asia/Seoul")
WEEKDAYS = "월화수목금토일"

# 지표가 실제 발표되는 현지 시간대. 나스닥의 'Time' 칸은 나라와 상관없이 미국 동부 시간이라,
# 한국 시간으로 바꾼 뒤 현지 시각이 상식적인 발표 시간(05~22시)인지 한 번 더 확인합니다.
LOCAL_TZ = {"United States": ZoneInfo("America/New_York"), "China": ZoneInfo("Asia/Shanghai"),
            "South Korea": ZoneInfo("Asia/Seoul"), "Japan": ZoneInfo("Asia/Tokyo"),
            "Euro Zone": ZoneInfo("Europe/Berlin")}
LOCAL_ABBR = {"United States": "ET", "China": "CST", "South Korea": "KST", "Japan": "JST", "Euro Zone": "CET"}
# 중요도(작을수록 중요): 일정이 많으면 이 순서로 남깁니다
TOP_EVENTS = ("FOMC", "연준 의장", "소비자물가", "비농업", "PCE", "한국은행", "ECB", "일본은행")

FLAG = {"United States": "🇺🇸", "China": "🇨🇳", "Japan": "🇯🇵", "Euro Zone": "🇪🇺", "South Korea": "🇰🇷"}
# (나라, 지표 이름 정규식) -> 한국어 이름.  위에서부터 처음 맞는 것을 씁니다.
KEY_EVENTS = [
    ("United States", r"^Fed Interest Rate Decision$", "미국 FOMC 금리 결정"),
    ("United States", r"^FOMC Press Conference$", "연준 의장 기자회견"),
    ("United States", r"^FOMC (Meeting )?Minutes$", "FOMC 의사록 공개"),
    ("United States", r"(?:Fed Chair|Powell|Warsh)\b.*(?:Speaks|Testifies|Testimony)", "연준 의장 발언"),   # 사람 이름 대신 직함 (12/10: 의장 교체 뒤에도 '파월'이 나감)
    ("United States", r"^Core CPI$", "미국 근원 소비자물가지수(CPI)"),
    ("United States", r"^CPI$", "미국 소비자물가지수(CPI)"),
    ("United States", r"^Core PPI$", "미국 근원 생산자물가지수(PPI)"),
    ("United States", r"^PPI$", "미국 생산자물가지수(PPI)"),
    ("United States", r"(?i)^Core PCE Price Index$", "미국 근원 PCE 물가"),
    ("United States", r"(?i)^PCE Price Index$", "미국 PCE 물가"),   # 12/17: 나스닥 행 이름 대소문자 섞임 [실제: 'PCE Price index'·'PCE price index']
    ("United States", r"^Nonfarm Payrolls$", "미국 비농업 고용"),
    ("United States", r"^Unemployment Rate$", "미국 실업률"),
    ("United States", r"^Initial Jobless Claims$", "미국 신규 실업수당 청구건수"),
    ("United States", r"^JOLT[sS] Job Openings$", "미국 JOLTS 구인건수"),
    ("United States", r"^Core Retail Sales$", "미국 근원 소매판매"),
    ("United States", r"^Retail Sales$", "미국 소매판매"),
    ("United States", r"^GDP$", "미국 GDP"),
    ("United States", r"^ISM Manufacturing PMI$", "미국 ISM 제조업 PMI"),
    ("United States", r"^ISM (Non-Manufacturing|Services) PMI$", "미국 ISM 서비스업 PMI"),
    ("United States", r"^CB Consumer Confidence$", "미국 소비자신뢰지수"),
    # 12/23 [3]: 12/24 00:00(한국) 신규주택판매가 프리뷰 일정에 없었음 [실제: ForexFactory 12/23 10:00 ET 'New Home Sales']
    ("United States", r"^New Home Sales$", "미국 신규주택판매"),
    ("United States", r"^Michigan Consumer Sentiment$", "미국 미시간대 소비자심리"),
    ("South Korea", r"Interest Rate Decision", "한국은행 기준금리 결정"),
    ("South Korea", r"^GDP$", "한국 GDP"),
    ("South Korea", r"^CPI$", "한국 소비자물가지수"),
    ("South Korea", r"^Exports$", "한국 수출"),
    ("China", r"^CPI$", "중국 소비자물가지수"),
    ("China", r"^GDP$", "중국 GDP"),
    ("China", r"^Trade Balance \(USD\)$", "중국 무역수지"),
    ("Japan", r"BoJ Interest Rate Decision|^Interest Rate Decision$", "일본은행 금리 결정"),
    ("Euro Zone", r"Deposit Facility Rate|ECB Interest Rate Decision|^Interest Rate Decision$", "유럽중앙은행(ECB) 금리 결정"),
]

# 같은 지표의 행이 이름으로 구분되는 경우 (12/13 주간 브리핑 'ECB (예상 2.75%·2.90%, 이전 2.50%·2.65%)'):
# 나스닥 행 이름 → 라벨. ForexFactory 'Main Refinancing Rate' 는 to_nasdaq_rows 에서 'ECB Interest Rate Decision' 으로 바뀜
ROW_LABELS = {"Deposit Facility Rate": "예금금리", "ECB Interest Rate Decision": "기준금리(재융자)"}

# 실적 발표를 꼭 챙길 미국 종목 (시가총액 기준과 별개로 항상 포함)
EARN_NAMES = {
    "NVDA": "엔비디아", "AAPL": "애플", "MSFT": "마이크로소프트", "GOOGL": "알파벳", "GOOG": "알파벳",
    "AMZN": "아마존", "META": "메타", "AVGO": "브로드컴", "TSLA": "테슬라", "MU": "마이크론", "ORCL": "오라클",
    "ADBE": "어도비", "COST": "코스트코", "NFLX": "넷플릭스", "AMD": "AMD", "TSM": "TSMC", "INTC": "인텔",
    "QCOM": "퀄컴", "JPM": "JP모건", "NKE": "나이키", "FDX": "페덱스", "CRM": "세일즈포스", "PLTR": "팔란티어",
    "ASML": "ASML", "LLY": "일라이릴리", "WMT": "월마트", "V": "비자", "MA": "마스터카드", "BRK.B": "버크셔해서웨이",
}


def _clean(s) -> str:
    """나스닥 칸 정리. 부등호는 어느 출처에서 와도 뺌 (2027-01-01 [H]6: '<1.50%' → '1.50%', ffcal._plain 과 같음)."""
    return re.sub(r"\s+", " ", html.unescape(str(s or "")).replace("\xa0", " ")).strip().lstrip("<>≤≥ ")


class NasdaqSkipped(TimeoutError):
    """같은 날짜 조회가 거듭 시간 초과 → 이번엔 나스닥을 건너뛰고 다음 출처로 (2027-01-01 [D]2)."""


SKIP_SAME, SKIP_ANY, SKIP_FOR = 2, 6, 1800       # 같은 (주소, 날짜) 2번, 또는 연달아 6번 시간 초과 → 30분 동안 다시 묻지 않음
_timeouts: dict = {"same": {}, "row": 0, "at": 0.0}


def _skip_check(key: tuple) -> None:
    now = time.monotonic()
    n, at = _timeouts["same"].get(key, (0, 0.0))
    if (n >= SKIP_SAME and now - at < SKIP_FOR) or (_timeouts["row"] >= SKIP_ANY and now - _timeouts["at"] < SKIP_FOR):
        raise NasdaqSkipped("나스닥 시간 초과 반복 → 건너뜀 (없음이 아니라 확인 못 함)")
    if _timeouts["row"] >= SKIP_ANY:                 # 30분 지남: 다시 물어봄
        _timeouts["row"] = 0


def _note_result(key: tuple, ok: bool) -> None:
    now = time.monotonic()
    if ok:
        _timeouts["row"] = 0
        _timeouts["same"].pop(key, None)
    else:
        n, at = _timeouts["same"].get(key, (0, 0.0))
        _timeouts["same"][key] = (n + 1 if now - at < SKIP_FOR else 1, now)
        _timeouts["row"], _timeouts["at"] = _timeouts["row"] + 1, now


def _get_once(url: str, day: date) -> list[dict]:
    key = (url, day)
    _skip_check(key)
    try:
        rows = _ask_once(url, day)
    except (requests.Timeout, requests.ConnectionError):
        _note_result(key, False)
        raise
    _note_result(key, True)
    return rows


def _ask_once(url: str, day: date) -> list[dict]:
    # '_' 캐시 회피 값 + 연결 재사용 안 함: 같은 주소로 다시 물으면 앞선 빈 응답(No record found)을
    # 그대로 돌려받는 경우가 많아서, 매번 다른 주소·새 연결로 묻습니다.
    r = requests.get(url, params={"date": day.isoformat(), "_": uuid.uuid4().hex[:8]},
                     headers={**HEADERS, "Connection": "close"}, timeout=req_timeout(read=NASDAQ_READ))
    r.raise_for_status()
    return ((r.json() or {}).get("data") or {}).get("rows") or []


CALENDAR_FAILED = "경제지표 일정: 모든 날짜 수집 실패 (나스닥·보조 캘린더 모두)"   # 본문 '일정을 불러오지 못했습니다' 표시용
# 12/16 [F]10: 하루만 실패한 날(나스닥 빈 응답 6회 + 보조 캘린더에도 없음)은 그 날짜를 알려 본문에 표시 (0건으로 쓰지 않게)
# [실제: 12/15 17:07 배포 뒤 점검 DM - 12/21 나스닥 빈 응답 6회 연속]
DAY_FAILED = "경제지표 일정 날짜 수집 실패"
NASDAQ_READ = 15            # [실제: 12/13 23:2x curl] 나스닥 캘린더 응답 8~10초 → 읽기 10초로는 끊김
FETCH_WORKERS = 6           # 날짜별 요청을 동시에 (순서대로면 16건 x 9초 = 2분 넘음)


def fetch_many(pairs: list[tuple[str, date]], get=None, workers: int = FETCH_WORKERS) -> dict:
    """[(주소, 날짜)] 를 동시에 받아 {(주소, 날짜): rows | 예외}. 시간 예산(contextvars)은 각 작업에 그대로 넘어감."""
    import contextvars
    from concurrent.futures import ThreadPoolExecutor
    get = get or (lambda u, d: _get(u, d))
    pairs = list(dict.fromkeys(pairs))
    if not pairs:
        return {}

    def one(p):
        try:
            return get(*p)
        except Exception as e:  # noqa: BLE001
            return e
    with ThreadPoolExecutor(max_workers=min(workers, len(pairs))) as ex:
        futs = {p: ex.submit(contextvars.copy_context().run, one, p) for p in pairs}
        return {p: f.result() for p, f in futs.items()}


def _get(url: str, day: date, tries: int = 6, wait: float = 1.0) -> list[dict]:
    """나스닥 API는 같은 날짜를 물어도 무작위로 빈 응답('No record found', 0건)을 줍니다 (12/7 측정: 같은 주소
    반복 시 연속으로 비기도 하고, 매번 다른 주소로 물으면 약 13%가 빈 응답). 빈 응답은 '일정 없음'이 아니라
    실패로 보고 최대 6번 다시 묻고, 끝까지 비면 예외 → 보조 캘린더(ForexFactory)로 대체합니다."""
    for i in range(tries):
        rows = _get_once(url, day)
        if rows:
            return rows
        if i < tries - 1:
            budget_sleep(wait * (i + 1))
    raise ValueError(f"나스닥 빈 응답 {tries}회 연속 (No record found)")


def us_holiday(d: date) -> str:
    """미국 연방 공휴일 이름 (경제지표 발표 없음 → 나스닥 빈 응답이어도 '수집 실패'로 보지 않음). 아니면 ''.
    증시 휴장일(성금요일 등)이 아니라 연방 공휴일 기준: 성금요일에도 고용지표는 나옴."""
    import holidays
    return str(holidays.US(years=d.year).get(d) or "")


def failed_span(et_day: date) -> str:
    """미국 동부 날짜 하루치 응답이 덮는 한국 날짜: 그날 밤 ~ 다음 날 낮 → '12/21(월)~12/22(화)'."""
    nxt = et_day + timedelta(days=1)
    return f"{et_day.month}/{et_day.day}({WEEKDAYS[et_day.weekday()]})~{nxt.month}/{nxt.day}({WEEKDAYS[nxt.weekday()]})"


def korean_name(country: str, event: str) -> str | None:
    for c, pattern, name in KEY_EVENTS:
        if c == country and re.search(pattern, event):
            return name
    return None


def econ_et_day(query_day: date) -> date:
    """경제지표 API에 date=query_day 로 물었을 때 돌아오는 일정의 미국 동부 날짜 (UTC 자정 → 동부 시간)."""
    return datetime(query_day.year, query_day.month, query_day.day, tzinfo=timezone.utc).astimezone(ET).date()


def econ_query_day(et_day: date) -> date:
    """미국 동부 날짜 et_day 의 일정을 받으려면 API에 넣을 date."""
    for q in (et_day, et_day + timedelta(days=1)):
        if econ_et_day(q) == et_day:
            return q
    raise ValueError(et_day)


def event_times(rows: list[dict], query_day: date) -> list[tuple[str, str, date, datetime | None]]:
    """(나라, 지표, 미국 동부 날짜, 동부 시각|None). 'Time' 칸(키 이름은 gmt)은 동부 시간입니다."""
    et_day = econ_et_day(query_day)
    out = []
    for r in rows:
        t = _clean(r.get("gmt"))
        et = None
        if re.fullmatch(r"\d{1,2}:\d{2}", t):
            h, m = map(int, t.split(":"))
            et = datetime(et_day.year, et_day.month, et_day.day, h, m, tzinfo=ET)
        out.append((_clean(r.get("country")), _clean(r.get("eventName")), et_day, et))
    return out


# 12/16 [F]9: 나스닥 '한국 수출' 행 중 관세청 월간 발표(매월 1일, 휴일이면 하루이틀 뒤)가 아닌 날짜는 싣지 않음.
# [실제: 나스닥 조회 12/16] 12/16 09:00 행 발표 100.3%·예상 100.2%·이전 93.9% 는 12/01 09:00 행(발표 100.2%·이전 93.9%)을
# 되풀이한 값이고, 12/16 은 관세청 발표일이 아님 (12/11 관세청 12월 1~10일 +83.4% [실제: 연합뉴스 등 12/11 기사], 나스닥엔 그 행 없음).
KOREA_EXPORTS_MAX_DAY = 3


def korea_exports_ok(name: str, kst_date: date) -> bool:
    return name != "한국 수출" or kst_date.day <= KOREA_EXPORTS_MAX_DAY


def parse_econ(rows: list[dict], query_day: date) -> list[dict]:
    """API(date=query_day) 응답 중 주요 지표만: [{"kst", "kst_date", "et_date", "name", "text"}]"""
    picked: dict[tuple, dict] = {}
    for r, (country, event, et_day, et) in zip(rows, event_times(rows, query_day)):
        name = korean_name(country, event)
        if not name:
            continue
        kst = et.astimezone(KST) if et else None
        kst_date = kst.date() if kst else et_day
        local = et.astimezone(LOCAL_TZ[country]) if et and country in LOCAL_TZ else None
        if local and not 5 <= local.hour <= 22:
            continue        # 현지 시각이 한밤중이면 날짜·시간대 해석이 틀린 것 → 싣지 않음 (테스트로 감시)
        if not korea_exports_ok(name, kst_date):
            continue
        key = (kst_date, kst, name)
        item = picked.setdefault(key, {"kst": kst, "kst_date": kst_date, "et_date": et_day, "name": name,
                                       "flag": FLAG.get(country, ""), "consensus": [], "previous": [],
                                       "local": f"현지 {local:%m/%d %H:%M} {LOCAL_ABBR[country]}" if local else ""})
        for field in ("consensus", "previous"):
            v = _clean(r.get(field))
            if v and v not in item[field]:
                item[field].append(v)
        row = {"event": event, "consensus": _clean(r.get("consensus")),
               "previous": _clean(r.get("previous")), "actual": _clean(r.get("actual"))}
        if event in ROW_LABELS:
            row["label"] = ROW_LABELS[event]
        if r.get("ff_title"):                       # ForexFactory 대체 행: 원래 제목('Core PCE Price Index m/m')으로 라벨
            row["ff_title"] = r["ff_title"]
        item.setdefault("rows", []).append(row)     # 수집 원본 (나중에 대조용)
    return [_econ_item(it) for it in picked.values()]


def _econ_item(it: dict) -> dict:
    extra = []
    same = bool(it.get("consensus")) and sorted(it["consensus"]) == sorted(it.get("previous") or [])
    # 12/14 [D]: 예상=이전이면 예상치가 아니라 이전치를 복사한 것일 수 있음 → 본문엔 '이전 X'만 (관리자 경고는 유지)
    # [실제: 나스닥 12/15 09:00 한국 수출 예상 100.2%·이전 100.2%, 수입 42.4%·42.4%, 무역수지 48.61B·48.61B]
    if it.get("consensus") and not same:
        extra.append("예상 " + "·".join(it["consensus"]))
    if it.get("previous"):
        extra.append("이전 " + "·".join(it["previous"]))
    when = it["kst"].strftime("%H:%M ") if it["kst"] else ""
    text = f"{when}{it['flag']} {it['name']}" + (f" ({', '.join(extra)})" if extra else "")
    pri = 1 if any(k in it["name"] for k in TOP_EVENTS) else 2
    return {"kst": it["kst"], "kst_date": it["kst_date"], "et_date": it["et_date"], "name": it["name"],
            "text": text.strip(), "local": it.get("local", ""), "priority": pri, "rows": it.get("rows", []),
            "flag": it.get("flag", ""),
            "same_forecast_previous": same,
            **({"same_value": "·".join(it["consensus"])} if same else {})}


TIME_VARIES = " (시각 변동 가능)"


def mark_time_varies(it: dict, kst: datetime) -> None:
    """발표 시각을 kst 로 바꾸고 '(시각 변동 가능)' 표시 (text 앞 'HH:MM ' 도 고침)."""
    old = it["kst"]
    it["kst"], it["kst_date"], it["time_varies"] = kst, kst.date(), True
    text = it.get("text", "")
    if old and text.startswith(old.strftime("%H:%M ")):
        text = kst.strftime("%H:%M ") + text[6:]
    if TIME_VARIES not in text:
        text += TIME_VARIES
    it["text"] = text


def cross_check_times(items: list[dict], other: list[dict]) -> list[str]:
    """나스닥과 보조 캘린더(ForexFactory)의 같은 지표 시각이 다르면 앞선 시각 + '(시각 변동 가능)' (12/15 [E]:
    일본은행 금리 결정 나스닥 12:00 / ForexFactory 12:30 KST [실제: 12/15 16:5x 두 출처 조회] → 아침 12:30·마감 12:00 으로 달랐음).
    출처 순서는 브리핑 종류와 상관없이 나스닥 → 보조 캘린더."""
    by = {}
    for o in other:
        if o.get("kst"):
            by.setdefault(o["name"], o)
    msgs = []
    for it in items:
        o = by.get(it["name"])
        if not o or not it.get("kst") or o["kst"] == it["kst"]:
            continue
        msgs.append(f"{it['name']} 발표 시각 다름: 나스닥 {it['kst']:%H:%M} / ForexFactory {o['kst']:%H:%M} KST → 앞선 시각 + (시각 변동 가능)")
        mark_time_varies(it, min(it["kst"], o["kst"]))
    return msgs


FOMC_NAMES = {"미국 FOMC 금리 결정": (14, 0), "연준 의장 기자회견": (14, 30)}


def check_fomc(items: list[dict], decision_days: set[date], et_start: date, et_end: date) -> list[dict]:
    """FOMC 관련 일정을 연준 공식 결정일과 맞춥니다. 공식 일정에 없는 날짜는 빼고, 빠진 결정일은 채웁니다."""
    out = [i for i in items if i.get("name") not in FOMC_NAMES or i.get("et_date") in decision_days]
    for d in sorted(decision_days):
        if not et_start <= d <= et_end:
            continue
        for name, (h, m) in FOMC_NAMES.items():
            if not any(i.get("name") == name and i.get("et_date") == d for i in out):
                kst = datetime(d.year, d.month, d.day, h, m, tzinfo=ET).astimezone(KST)
                out.append(_econ_item({"kst": kst, "kst_date": kst.date(), "et_date": d, "name": name, "flag": "🇺🇸"}))
    return out


def _cap(r: dict) -> float:
    try:
        return float(_clean(r.get("marketCap")).replace("$", "").replace(",", ""))
    except ValueError:
        return 0.0


def is_estimated(r: dict) -> bool:
    """발표 시각 미정 + 작년 발표일 정보 없음 = 회사가 확정하지 않은 추정 일정(예: BHP 반기 실적)."""
    return _clean(r.get("time")) in ("time-not-supplied", "") and _clean(r.get("lastYearRptDt")) in ("", "N/A")


def parse_earnings(rows: list[dict], et_day: date, min_cap_billion: float = 100, max_items: int = 6) -> list[dict]:
    """미국 대형주 실적 발표. 장 마감 후 발표는 한국 시간으로 다음 날 새벽이라 그 날짜에 넣습니다."""
    # 12/18 [H1]: 꼭 챙길 종목(EARN_NAMES)은 발표 시각 미정·작년 발표일 없음(추정 일정)이어도 빼지 않음
    big = [r for r in rows if _clean(r.get("symbol")) in EARN_NAMES
           or (_cap(r) >= min_cap_billion * 1e9 and not is_estimated(r))]
    big.sort(key=_cap, reverse=True)
    out = []
    for r in big[:max_items]:
        sym = _clean(r.get("symbol"))
        name = EARN_NAMES.get(sym) or re.sub(r",? (Inc|Corp|Corporation|Ltd|Limited|plc|N\.V\.|Co)\.?$", "",
                                             _clean(r.get("name")))
        timing = _clean(r.get("time"))
        release = None             # 발표 시각(대략): 지나면 일정에서 빼고 '발표 결과'로 (12/10 요청)
        if timing == "time-after-hours":
            kst_date, when = et_day + timedelta(days=1), "새벽, 미국 장 마감 후"
            release = datetime(et_day.year, et_day.month, et_day.day, 16, 5, tzinfo=ET).astimezone(KST)
        elif timing == "time-pre-market":
            kst_date, when = et_day, "저녁, 미국 장 시작 전"
            release = datetime(et_day.year, et_day.month, et_day.day, 7, 0, tzinfo=ET).astimezone(KST)
        else:
            kst_date, when = et_day, "미국 시간 미정"
        eps = _clean(r.get("epsForecast"))
        text = f"🇺🇸 {name}({sym}) 실적 발표 ({when}" + (f", 예상 EPS {eps}" if eps else "") + ")"
        out.append({"kst": None, "kst_date": kst_date, "text": text, "last_year_eps": _clean(r.get("lastYearEPS")),
                    "priority": 2 if sym in EARN_NAMES else 3,   # 꼭 챙길 종목은 2순위
                    "earnings": {"symbol": sym, "name": name, "et_day": et_day.isoformat(), "release_kst": release,
                                 "eps_forecast": eps, "eps": _clean(r.get("eps")), "surprise": _clean(r.get("surprise"))}})
    return out


SURPRISE_URL = "https://api.nasdaq.com/api/company/{sym}/earnings-surprise"
EPS_RATIO = 3.0          # 예상 EPS 가 비교값의 3배 넘게 크거나 1/3 아래면(또는 부호가 다르면) 이상치 후보
EPS_SMALL = 1.0          # 예상·비교값이 둘 다 $1 미만이면 배수 대신 차이로 (작은 EPS 오탐 방지, 12/13 요청)
EPS_SMALL_GAP = 0.50     # 그때 차이가 $0.50 이상이면 이상치


def _eps(v) -> float | None:
    m = re.search(r"-?\(?\$?-?\d+(?:\.\d+)?", str(v or "").replace(",", ""))
    if not m:
        return None
    t = m.group()
    neg = t.startswith("-") or "(" in t or "$-" in t
    x = float(re.sub(r"[^\d.]", "", t))
    return -x if neg else x


def _odd(a: float, b: float) -> bool:
    if abs(a) < EPS_SMALL and abs(b) < EPS_SMALL:
        return round(abs(a - b), 2) >= EPS_SMALL_GAP          # 센트 단위로 (부동소수 경계 오차 방지)
    if b == 0 or (a < 0) != (b < 0):
        return a != b
    r = abs(a / b)
    return r > EPS_RATIO or r < 1 / EPS_RATIO


def latest_eps(sym: str) -> float | None:
    """나스닥 회사별 실적 서프라이즈 표의 가장 최근 분기 실제 EPS."""
    r = requests.get(SURPRISE_URL.format(sym=sym), headers=HEADERS, timeout=req_timeout())
    r.raise_for_status()
    rows = ((((r.json() or {}).get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []
    return _eps(rows[0].get("eps")) if rows else None


def check_eps(items: list[dict], latest_of=None) -> None:
    """실적 일정의 예상 EPS 이상치 (12/13 '마이크론 예상 EPS $38.01' 요청).
    1) 작년 같은 분기 EPS(같은 응답) 대비 3배 안이면 정상. 2) 벗어나면 직전 분기 실제 EPS(나스닥 서프라이즈 표)와
    비교: 3배 안이면 정상(급성장), 벗어나면 본문에서 EPS 를 빼고 it['eps_warning']. 3) 직전 분기를 못 받으면 EPS 는 두고 경고만.
    [실제: 나스닥 12/13 22:2x 조회] MU 예상 38.01, 작년 같은 분기 4.61, 직전 분기(2026년 8월 분기) 실제 33.19 → 정상."""
    latest_of = latest_of or latest_eps
    for it in items:
        e = it.get("earnings") or {}
        f = _eps(e.get("eps_forecast"))
        if f is None:
            continue
        ly = _eps(it.get("last_year_eps"))
        if ly is not None and not _odd(f, ly):
            continue
        try:
            last = latest_of(e["symbol"])
        except Exception as ex:  # noqa: BLE001
            it["eps_warning"] = (f"실적 예상 EPS 확인 못 함: {e['name']}({e['symbol']}) 예상 {e['eps_forecast']}, "
                                 f"작년 같은 분기 {it.get('last_year_eps') or '-'} (직전 분기 조회 실패 {type(ex).__name__})")
            continue
        if last is None:
            it["eps_warning"] = (f"실적 예상 EPS 확인 못 함: {e['name']}({e['symbol']}) 예상 {e['eps_forecast']}, "
                                 f"작년 같은 분기 {it.get('last_year_eps') or '-'} (직전 분기 실제치 없음)")
            continue
        if not _odd(f, last):
            continue
        it["text"] = re.sub(r", 예상 EPS [^)]+", "", it["text"])
        it["eps_warning"] = (f"실적 예상 EPS 이상치 → 본문에서 뺌: {e['name']}({e['symbol']}) 예상 {e['eps_forecast']}, "
                             f"직전 분기 실제 {last}, 작년 같은 분기 {it.get('last_year_eps') or '-'}")


def kr_option_expiry(start: date, end: date, is_trading_day) -> list[dict]:
    """국내 옵션만기일: 매월 둘째 목요일 (휴장이면 앞 거래일). 3·6·9·12월은 선물·옵션 동시만기."""
    out, seen = [], set()
    d = start.replace(day=1)
    while d <= end:
        first_thu = d + timedelta(days=(3 - d.weekday()) % 7)
        exp = first_thu + timedelta(days=7)
        while not is_trading_day(exp):
            exp -= timedelta(days=1)
        if start <= exp <= end and exp not in seen:
            seen.add(exp)
            label = "선물·옵션 동시만기일" if exp.month in (3, 6, 9, 12) else "옵션만기일"
            out.append({"kst": None, "kst_date": exp, "text": f"🇰🇷 국내 {label}", "priority": 2})
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


US_QUAD = "미국 분기 동시 만기일(네 마녀의 날)"


def us_quad_witching(start: date, end: date) -> list[dict]:
    """12/18 [H3]1: 미국 분기 동시 만기일 = 3·6·9·12월 셋째 금요일 (주가지수·개별주식 선물·옵션 동시 만기).
    한국 시간 그날 23:30(미국 정규장 시작) 기준으로 넣음 → 그날 마감시황 '오늘 밤 미국장'에 한 줄 (12/18 해당일인데 없었음 [실제])."""
    out = []
    for y in range(start.year, end.year + 1):
        for m in (3, 6, 9, 12):
            first = date(y, m, 1)
            fri = first + timedelta(days=(4 - first.weekday()) % 7 + 14)
            if start <= fri <= end:
                kst = datetime(fri.year, fri.month, fri.day, 9, 30, tzinfo=ET).astimezone(KST)
                out.append({"kst": kst, "kst_date": kst.date(), "et_date": fri, "name": US_QUAD, "flag": "🇺🇸",
                            "text": f"{kst:%H:%M} 🇺🇸 {US_QUAD}", "priority": 1, "rows": []})
    return out


YEAR_LAST, YEAR_FIRST = "올해 마지막 거래일(폐장일)", "새해 첫 거래일"


def year_edge(d: date, is_trading_day) -> str:
    """2027-01-01 [H]3: 그 날이 국내 증시 올해 마지막 거래일·새해 첫 거래일이면 그 이름, 아니면 ''
    [실제: 12/30 글이 폐장일을 '이번 주 마지막 거래일'이라고만 씀]."""
    if not is_trading_day(d):
        return ""
    if d.month == 12 and not any(is_trading_day(date(d.year, 12, x)) for x in range(d.day + 1, 32)):
        return YEAR_LAST
    if d.month == 1 and not any(is_trading_day(date(d.year, 1, x)) for x in range(1, d.day)):
        return YEAR_FIRST
    return ""


def year_edges(start: date, end: date, is_trading_day) -> list[dict]:
    out, d = [], start
    while d <= end:
        if (d.month, d.day) >= (12, 24) or (d.month, d.day) <= (1, 10):
            if name := year_edge(d, is_trading_day):
                out.append({"kst": None, "kst_date": d, "flag": "🇰🇷", "text": f"🇰🇷 국내 증시 {name}", "name": f"국내 증시 {name}", "priority": 1, "rows": []})
        d += timedelta(days=1)
    return out


KR_HOLIDAY_SHORT = {"기독탄신일": "성탄절", "신정연휴": "신정"}


def kr_closed_reason(d: date) -> str:
    """국내 증시 평일 휴장 사유 (market_calendar.is_trading_day 와 같은 기준). 휴장 아니면 ''."""
    import holidays
    if (d.month, d.day) == (12, 31):
        return "연말 휴장"
    if (d.month, d.day) == (5, 1):
        return "근로자의 날"
    name = holidays.KR(years=d.year, language="ko").get(d)
    return KR_HOLIDAY_SHORT.get(str(name), str(name)) if name else "휴장일 지정"


def market_holidays(start: date, end: date, is_trading_day) -> list[dict]:
    """12/20 요청: 한국 날짜 start~end 의 증시 휴장·미국 조기 폐장을 일정으로 (1순위).
    - 국내: 평일인데 is_trading_day 가 False → '🇰🇷 국내 증시 휴장 (성탄절)'
    - 미국: 그 한국 날짜 밤에 열릴 뉴욕 세션(같은 날짜)이 휴장 → '🇺🇸 미국 증시 휴장 (크리스마스)'
    - 미국 조기 폐장(뉴욕 13:00): 마감 한국 시각에 '03:00 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, 12/24 장)'
    market_holiday=True: 미국 채널 '오늘 밤 일정'은 us_open 줄이 이미 알려 주므로 거기선 뺌."""
    from .. import us_calendar as uc
    out = []
    d = start
    while d <= end:
        if d.weekday() < 5 and not is_trading_day(d):
            out.append({"kst": None, "kst_date": d, "flag": "🇰🇷", "text": f"🇰🇷 국내 증시 휴장 ({kr_closed_reason(d)})",
                        "name": "국내 증시 휴장", "priority": 1, "market_holiday": True, "rows": []})
        if d.weekday() < 5 and not uc.is_us_trading_day(d):
            out.append({"kst": None, "kst_date": d, "flag": "🇺🇸", "text": f"🇺🇸 미국 증시 휴장 ({uc.closed_reason(d)})",
                        "name": "뉴욕증시 휴장", "priority": 1, "market_holiday": True, "rows": []})
        et = d - timedelta(days=1)                 # 이 한국 날짜 새벽에 끝나는 뉴욕 세션
        if uc.is_early_close(et):
            close = uc.session_kst(et)[1]
            out.append({"kst": close, "kst_date": close.date(), "flag": "🇺🇸",
                        "text": f"{close:%H:%M} 🇺🇸 미국 증시 조기 폐장 (뉴욕 13:00, {et.month}/{et.day} 장)",
                        "name": "뉴욕증시 조기 폐장(뉴욕 13:00)", "et_date": et, "priority": 1, "market_holiday": True, "rows": []})
        d += timedelta(days=1)
    return out


def collect(start: date, end: date, is_trading_day, min_cap_billion: float = 100,
            earnings_per_day: int = 6, fomc_days: set[date] | None = None) -> tuple[list[dict], list[str]]:
    """한국 날짜 start~end 사이 일정. 미국 동부 날짜는 하루 앞부터 조회해 경계 일정을 놓치지 않습니다.

    fomc_days: 연준 공식 금리 결정일(동부 기준). None 이면 대조하지 않습니다.
    """
    items, econ, errors = [], [], []
    ff_rows: list[dict] | None = None
    et_start, d = start - timedelta(days=1), start - timedelta(days=1)
    days = [et_start + timedelta(days=i) for i in range((end - et_start).days + 1)]
    days = [x for x in days if x.weekday() < 5]
    got = fetch_many([(ECON_URL, econ_query_day(x)) for x in days] + [(EARN_URL, x) for x in days])

    failed_days = 0

    def _rows(url, day):
        v = got.get((url, day))
        if isinstance(v, Exception):
            raise v
        return v if v is not None else _get(url, day)
    while d <= end:
        if d.weekday() < 5:
            try:
                day_items = parse_econ(_rows(ECON_URL, econ_query_day(d)), econ_query_day(d))
                # 나스닥은 가끔 일부 지표가 빠진 응답을 줌 → 보조 캘린더에만 있는 주요 지표는 보충
                if ff_rows is None:
                    try:
                        ff_rows = ffcal.fetch()
                    except Exception:  # noqa: BLE001
                        ff_rows = []
                have = {i["name"] for i in day_items}
                ff_items = parse_econ(ffcal.to_nasdaq_rows(ff_rows, d), econ_query_day(d))
                for msg in cross_check_times(day_items, ff_items):
                    errors.append(f"econ calendar {d}: {msg}")
                extra = [i for i in ff_items if i["name"] not in have]
                if extra:
                    errors.append(f"econ calendar {d}: 나스닥 응답에 없던 {len(extra)}건을 보조 캘린더(ForexFactory)로 보충 "
                                  f"({', '.join(i['name'] for i in extra[:3])})")
                econ += day_items + extra
            except Exception as e:  # noqa: BLE001
                # 나스닥이 실패한 날은 보조 캘린더(ForexFactory)로 채움
                if ff_rows is None:
                    try:
                        ff_rows = ffcal.fetch()
                    except Exception:  # noqa: BLE001
                        ff_rows = []
                backup = ffcal.to_nasdaq_rows(ff_rows, d)
                if backup:
                    econ += parse_econ(backup, econ_query_day(d))
                    errors.append(f"econ calendar {d}: 나스닥 {type(e).__name__} → 보조 캘린더(ForexFactory)로 대체")
                elif us_holiday(d):          # 12/20: 크리스마스(12/25)를 '일정을 불러오지 못했습니다'로 표시했음
                    errors.append(f"econ calendar {d}: 나스닥 {type(e).__name__}, 미국 공휴일({us_holiday(d)})이라 지표 없음으로 봄")
                else:
                    # 12/29 [J]1: 응답 실패는 '없음'이 아니라 '확인 못 함' (ForexFactory 에 그날 미국 지표가 없어도 나스닥을 못 받았으면 실패)
                    # [실제: 12/29 07:18 미국장 마감 - 나스닥 ReadTimeout 인데 'ForexFactory 에 미국 지표 없음 → 지표 없음으로 봄']
                    failed_days += 1
                    errors.append(f"econ calendar {d}: {type(e).__name__}: {e} (보조 캘린더에도 없음 → 일정 확인 못 함)")
                    errors.append(f"{DAY_FAILED}: {d.isoformat()}")
            try:
                earn = parse_earnings(_rows(EARN_URL, d), d, min_cap_billion, earnings_per_day)
                check_eps(earn)
                items += earn
            except Exception as e:  # noqa: BLE001
                errors.append(f"earnings calendar {d}: {type(e).__name__}: {e}")
        d += timedelta(days=1)
    if days and failed_days == len(days):
        errors.insert(0, CALENDAR_FAILED)
        errors[:] = [e for e in errors if not e.startswith(DAY_FAILED)]     # 전체 실패면 날짜별 표시는 필요 없음
    if fomc_days is not None:
        econ = check_fomc(econ, fomc_days, et_start, end)
    items += econ
    items += kr_option_expiry(start, end, is_trading_day)
    items += us_quad_witching(start, end)
    items += year_edges(start, end, is_trading_day)
    items += market_holidays(start, end, is_trading_day)
    return [i for i in items if start <= i["kst_date"] <= end], errors


def top(items: list[dict], limit: int = 14) -> list[dict]:
    """일정이 많으면 중요도 순으로 limit 개만 (같은 중요도는 날짜·시각 순). 글쓴이(AI)가 따로 고르지 않게 여기서 정합니다."""
    ranked = sorted(items, key=lambda i: (i.get("priority", 2), i["kst_date"], i["kst"] is None,
                                          i["kst"] or datetime.min.replace(tzinfo=KST)))
    return ranked[:limit]


def group(items: list[dict], manual: list[dict] | None = None) -> list[dict]:
    """자동 일정 + 직접 등록한 일정(events.between 형식)을 날짜별로 합칩니다. 직접 등록한 일정이 먼저."""
    days: dict[str, list[str]] = {}
    for m in manual or []:
        days.setdefault(m["date"], []).extend(m["items"])
    for it in sorted(items, key=lambda i: (i["kst_date"], i["kst"] is None, i["kst"] or datetime.min.replace(tzinfo=KST))):
        bucket = days.setdefault(it["kst_date"].isoformat(), [])
        if it["text"] not in bucket:
            bucket.append(it["text"])
    return [{"date": k, "weekday": WEEKDAYS[date.fromisoformat(k).weekday()], "items": v} for k, v in sorted(days.items())]
