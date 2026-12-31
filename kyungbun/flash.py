"""🚨 주요 지표 자동 속보 (2026-12-09 요청).

① 숫자 속보: 발표 1~3분 뒤 발표치·예상치·이전치·서프라이즈 방향 (템플릿만, AI 문장 없음). 1·2등급.
② 시장 반응: 발표 15분 뒤 발표 직전 대비 나스닥100 선물(%), 미국 10년물(bp), 달러인덱스(%) 또는 원/달러(원). 1등급만.
③ 과거 사례: 데이터 조사 뒤 결정 (이 모듈에는 없음).

검증 게이트 (하나라도 실패하면 자동 발송 대신 검수 요청으로):
 G1 출처 2곳 일치: 나스닥 발표치 + 발표 뒤 나온 기사(같은 기준 기간·같은 값) 1곳 이상, 또는 기사끼리 2곳
 G2 범위 점검: 예상치와의 차이가 지표별 기준(range_limit)을 넘으면 보류
 G3 기간 일치: 기사에 같은 기준 기간('11월')이 있어야 인정, 두 줄 지표(전년비·전월비)는 구분을 알아야 함
 G4 금지 표현: 예측·권유 표현, '수집 전/실패'
 G5 숫자 대조: 본문 숫자가 수집 값과 1:1
안전장치: /autopause·/autoresume, 하루 최대 발송 수, ② 시점에 발표치를 다시 받아 다르면 정정 초안(검수 요청).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import releases
from .config import DATA_DIR
from .sources import econcal

STATE_FILE = DATA_DIR / "flash_state.json"

# econcal 한국어 이름 → (표시 이름, 기사 검색어, 기사 관련성 단어)
INDICATORS = {
    "미국 FOMC 금리 결정": ("FOMC 기준금리", ["FOMC 기준금리", "연준 기준금리 결정"], r"FOMC|연준|기준금리"),
    "미국 소비자물가지수(CPI)": ("미국 CPI", ["미국 소비자물가", "미국 CPI"], r"소비자물가|CPI"),
    "미국 근원 소비자물가지수(CPI)": ("미국 근원 CPI", ["미국 근원 소비자물가", "근원 CPI"], r"근원"),
    "미국 비농업 고용": ("미국 비농업 고용", ["미국 비농업 고용", "미국 고용보고서"], r"비농업|고용"),
    "미국 실업률": ("미국 실업률", ["미국 실업률"], r"실업률"),
    "한국은행 기준금리 결정": ("한국은행 기준금리", ["한국은행 기준금리 결정", "금통위 기준금리"], r"한국은행|한은|금통위|기준금리"),
    "미국 신규 실업수당 청구건수": ("미국 신규 실업수당 청구건수", ["미국 신규 실업수당 청구", "미국 실업수당 청구 계속"], r"실업수당"),
    "미국 PCE 물가": ("미국 PCE 물가", ["미국 PCE 물가"], r"PCE|개인소비지출"),
    "미국 근원 PCE 물가": ("미국 근원 PCE 물가", ["미국 근원 PCE"], r"근원\s?PCE|근원 개인소비지출"),
    "미국 GDP": ("미국 GDP", ["미국 GDP 성장률"], r"GDP|성장률"),
    "한국 소비자물가지수": ("한국 CPI", ["소비자물가 통계청", "한국 소비자물가"], r"소비자물가"),
}
RATE_DECISIONS = {"미국 FOMC 금리 결정", "한국은행 기준금리 결정"}

DEFAULTS = {
    "enabled": True,
    "start_at": "2026-12-10T12:00:00+09:00",          # 2등급 시작
    "start_at_tier1": "release",                     # 1등급: 발표 시각 기준 (12/10 요청, 이전엔 날짜 03:50)
    "quiet_hours": [0, 7],                            # 00:00~07:00 자동 속보는 무음 발송
    "tier1": ["미국 FOMC 금리 결정", "미국 소비자물가지수(CPI)", "미국 근원 소비자물가지수(CPI)", "미국 비농업 고용",
              "미국 실업률", "한국은행 기준금리 결정"],
    "tier2": ["미국 신규 실업수당 청구건수", "미국 PCE 물가", "미국 근원 PCE 물가", "미국 GDP", "한국 소비자물가지수"],
    "max_per_day": 10,
    # 두 줄 물가 지표: 기사에 전년비·전월비 표현이 없어도, 그 숫자가 공식 출처(BLS) 값 중 한 줄과만 같으면 '대조'로는 인정
    # (기사 값으로 채우는 데는 안 씀). 12/10 근원 CPI 기사는 대부분 '근원 CPI 2.9%' 꼴이라 이게 없으면 G1 통과 불가
    "corroborate_unlabeled": True,
    "first_check_minutes": 0,        # 발표 정각부터 확인 (12/10 요청)
    "wait_minutes": 6,               # 이때까지 G1(출처 2곳)이 안 맞으면 검수 요청으로 (한 줄 지표)
    # 여러 줄 지표(CPI 전년비·전월비 등 같은 지표 행 2개 이상): 근원 전월비 같은 줄의 두 번째 기사가 늦음
    # (12/10 22:30 재현: 6분 검수 요청, 19분 전부 통과). 모든 줄이 G1 통과하면 기다리지 않고 바로 발송 (12/13 요청)
    "wait_minutes_multi": 20,
    "reaction_minutes": 15,
    "history_auto": False,           # (예전 키, 안 씀) → history_mode
    "history_mode": "off",           # ③ 과거 사례: off / review(검수 요청) / auto(채널 자동). 미국 CPI 전년비만
    # G2: 예상치와 차이가 이보다 크면 보류 (% 지표는 %p, 고용·청구건수는 천 명)
    "range_limit": {"FOMC 기준금리": 0.5, "한국은행 기준금리": 0.5, "미국 CPI": 0.5, "미국 근원 CPI": 0.5,
                    "미국 실업률": 0.4, "미국 비농업 고용": 250, "미국 신규 실업수당 청구건수": 60,
                    "미국 PCE 물가": 0.5, "미국 근원 PCE 물가": 0.5, "미국 GDP": 2.0, "한국 CPI": 1.0},
}

# 두 줄 지표 구분용 (releases._labels 가 ForexFactory 제목으로 전년비·전월비를 맞춤)
releases.FF_BASE.update({"미국 PCE 물가": r"^PCE Price Index ", "미국 근원 PCE 물가": r"^Core PCE Price Index ",
                         "한국 CPI": r"^CPI ", "미국 GDP": r"^(?:Advance |Prelim |Final )?GDP "})
releases.PAIR.update({"미국 PCE 물가": ("전년비", "전월비"), "미국 근원 PCE 물가": ("전년비", "전월비"),
                      "한국 CPI": ("전년비", "전월비")})
MONTHLY = {"미국 CPI", "미국 근원 CPI", "미국 비농업 고용", "미국 실업률", "미국 PCE 물가", "미국 근원 PCE 물가", "한국 CPI"}


def cfg(settings) -> dict:
    raw = (getattr(settings, "raw", {}) or {}).get("release_flash") or {}
    out = {**DEFAULTS, **raw}
    out["range_limit"] = {**DEFAULTS["range_limit"], **(raw.get("range_limit") or {})}
    tol = raw.get("surprise_tolerance") or {}
    releases.TOLERANCE.update({k: float(v) for k, v in tol.items()})
    return out


def tier(name: str, c: dict) -> int:
    return 1 if name in c["tier1"] else 2 if name in c["tier2"] else 0


# ---------- 상태 ----------
def load_state(path: Path | None = None) -> dict:
    p = path or STATE_FILE
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st.setdefault("paused", False)
    st.setdefault("days", {})
    return st


def save_state(st: dict, path: Path | None = None) -> None:
    from .state import readonly
    if readonly():
        return
    p = path or STATE_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    days = dict(sorted(st.get("days", {}).items())[-14:])          # 최근 2주만
    p.write_text(json.dumps({**st, "days": days}, ensure_ascii=False, indent=1), encoding="utf-8")


def day_state(st: dict, day: date) -> dict:
    d = st["days"].setdefault(day.isoformat(), {})
    d.setdefault("count", 0)
    d.setdefault("events", {})
    return d


# ---------- 기간·이름 ----------
def period(disp: str, kst: datetime) -> str:
    """기준 기간: 월간 지표는 전달('11월'). 금리 결정·주간·분기 지표는 ''."""
    if disp in MONTHLY:
        return f"{(kst.month - 2) % 12 + 1}월"
    return ""


def name_with_period(disp: str, kst: datetime) -> str:
    per = period(disp, kst)
    if not per:
        return disp
    country, rest = disp.split(" ", 1)
    return f"{country} {per} {rest}"


# ---------- 숫자 ----------
def _fnum(s) -> float | None:
    return releases.num(str(s)) if s not in (None, "") else None


def _is_count(v: str) -> bool:
    return bool(re.search(r"\d\s*[KkMm]\b", v or ""))


def _count_value(v: str) -> int | None:
    """'64K' → 64000, '1.2M' → 1200000."""
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*([KkMm])", v or "")
    if not m:
        return None
    return int(round(float(m.group(1)) * (1000 if m.group(2).lower() == "k" else 1_000_000)))


def count_forms(n: int) -> list[str]:
    """기사 표기 후보: 64000 → ['64,000', '6만4000', '6만4천', '6만 4000', '6만 4천', '6.4만']."""
    a = abs(n)
    man, rest = divmod(a, 10000)
    out = [f"{a:,}"]
    if man:
        if rest:
            chun, r2 = divmod(rest, 1000)
            out += [f"{man}만{rest}", f"{man}만 {rest}"]
            if not r2:
                out += [f"{man}만{chun}천", f"{man}만 {chun}천"]
            if rest % 1000 == 0:
                out.append(f"{a / 10000:g}만")
        else:
            out.append(f"{man}만")
    elif a >= 1000 and a % 1000 == 0:
        out.append(f"{a // 1000}천")
    return out


def value_in(text: str, value: str, rate_decision: bool = False) -> bool:
    """기사 문장에 같은 값이 있나. % 값은 숫자 크기로(3.70%=3.7%), 금리 결정은 '3.50~3.75%'의 위끝도 인정.
    고용·청구건수(64K)는 한국어 표기(6만4천 명 등)로."""
    if _is_count(value):
        n = _count_value(value)
        return n is not None and any(re.search(rf"(?<![\d.,]){re.escape(f)}(?![\d,])", text) for f in count_forms(n))
    v = _fnum(value)
    if v is None:
        return False
    for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s?%", text):
        if abs(float(m.group(1)) - v) < 1e-9:
            return True
    if rate_decision:
        for m in releases.FOMC_RX.finditer(text):
            if abs(float(m.group(2)) - v) < 1e-9:
                return True
    return False


def same_value(a: str, b: str) -> bool:
    """'4.25%' = '4.250%', '-6K' = '-6.0K' (부호까지)."""
    if _is_count(a) or _is_count(b):
        x, y = _count_value(a), _count_value(b)
        return x is not None and x == y
    x, y = _fnum(a), _fnum(b)
    return x is not None and y is not None and abs(x - y) < 1e-9


def gap(a: str, c: str) -> float | None:
    """예상치와의 차이 (% 지표는 %p, 고용 등은 천 명)."""
    if _is_count(a) or _is_count(c):
        x, y = _count_value(a), _count_value(c)
        return abs(x - y) / 1000 if x is not None and y is not None else None
    x, y = _fnum(a), _fnum(c)
    return abs(x - y) if x is not None and y is not None else None


# ---------- 평가 ----------
FORBIDDEN = re.compile(r"오를\s*것|내릴\s*것|상승할\s*것|하락할\s*것|오를\s*전망|내릴\s*전망|매수|매도|사야|팔아야|"
                       r"전망됩니다|예상됩니다|점쳐|기대됩니다|발표치\s?수집\s?(?:전|실패)|수집\s?전")


CLAIMS = "미국 신규 실업수당 청구건수"
CONT_EVENT = "Continuing Jobless Claims"
CONT = "계속"                      # 계속 청구 행 라벨 (신규 청구 행은 '')
CLAIMS_NAME = {"": "미국 신규 실업수당 청구건수", CONT: "미국 계속 실업수당 청구건수"}


def claims_week(kst: datetime, label: str = "") -> date:
    """기준 주간(토요일 끝): 신규 = 발표 직전 토요일, 계속 = 그 한 주 전 (12/10 발표 → 12/5, 11/28)."""
    et = kst.astimezone(econcal.ET).date()
    sat = et - timedelta(days=(et.weekday() - 5) % 7 or 7)
    return sat - timedelta(days=7) if label == CONT else sat


def kr_count(v: str) -> str:
    """'193K' → '19만 3천 건', '1,661K' → '166만 1천 건', '1,720K' → '172만 건' (12/11 요청: 한국식 단위)."""
    n = _count_value((v or "").replace(",", ""))
    if n is None:
        return v
    sign, n = ("-" if n < 0 else ""), abs(n)
    man, rest = divmod(n, 10000)
    chun = round(rest / 1000)
    if chun == 10:
        man, chun = man + 1, 0
    if not man:
        return f"{sign}{chun}천 건"
    return f"{sign}{man}만" + (f" {chun}천" if chun else "") + " 건"


def bls_prev_labels(item: dict, raw: list[dict], official: list[dict]) -> list[str] | None:
    """BLS 로 계산한 전달 전년비·전월비가 나스닥 '이전' 값과 같은 행으로 라벨 (ForexFactory 가 빌 때)."""
    prev = next((a.get("prev_values") for a in official or [] if a.get("official")
                 and a.get("indicator") == item["name"] and a.get("prev_values")), None)
    if not prev or len(raw) != 2:
        return None
    out = []
    for r in raw:
        hit = [lab for lab, v in prev.items() if v and same_value(v, r.get("previous") or "")]
        out.append(hit[0] if len(hit) == 1 else "")
    pair = ("전년비", "전월비")
    if sum(bool(x) for x in out) == 1 and (out[0] or out[1]) in pair:
        k = out[0] or out[1]
        out = [x or (pair[1] if k == pair[0] else pair[0]) for x in out]
    return out if all(out) and len(set(out)) == 2 else None


def rows_of(item: dict, ff_rows: list[dict], official: list[dict] | None = None) -> tuple[list[dict], bool]:
    """[{label, actual, consensus, previous, surprise, label_src}], 두 줄인데 구분을 아는가.
    라벨: ForexFactory(30분 캐시, 실패 시 8일 안 저장값) → BLS 전달 값 → 크기 추정(전월비 < 전년비).
    실업수당은 신규('')·계속('계속') 행."""
    disp = INDICATORS[item["name"]][0]
    raw = item.get("rows") or []
    src = ""
    if item["name"] == CLAIMS:
        labels = [CONT if r.get("event") == CONT_EVENT else "" for r in raw]
    elif len(raw) >= 2:
        labels = releases._labels(dict(item, rows=raw), disp, ff_rows) if ff_rows else [""] * len(raw)
        src = "ForexFactory" if all(labels) else ""
        if not all(labels):
            got = bls_prev_labels(item, raw, official or [])
            if got:
                labels, src = got, "BLS 전달 값"
        if not all(labels) and releases.PAIR.get(disp) and set(releases.PAIR[disp]) == {"전년비", "전월비"}:
            got = releases.size_labels(raw)
            if got:
                labels, src = got, "크기 추정(전월비<전년비)"
    elif len(raw) == 1 and raw[0].get("ff_title"):        # 12/23 [2]: ForexFactory 대체 행 ('Core PCE Price Index m/m' → 전월비)
        labels = [releases._ff_label(raw[0], disp)]
        src = "ForexFactory 제목" if labels[0] else ""
    else:
        labels = [""] * len(raw)
    out = []
    for r, lab in zip(raw, labels):
        a = (r.get("actual") or "").strip()
        sd = CLAIMS_NAME[lab] if item["name"] == CLAIMS else disp
        out.append({"label": lab, "actual": a, "consensus": (r.get("consensus") or "").strip(),
                    "previous": (r.get("previous") or "").strip(), "label_src": src,
                    "surprise": releases.surprise(a, r.get("consensus") or "", sd) if a else ""})
    order = releases.PAIR.get(disp)
    if order and all(x["label"] for x in out):
        out.sort(key=lambda x: order.index(x["label"]) if x["label"] in order else 9)
    if item["name"] == CLAIMS:
        out.sort(key=lambda x: x["label"] == CONT)
        return out, True
    return out, len(raw) < 2 or all(labels)


def _sdisp(item: dict, r: dict) -> str:
    """서프라이즈·허용 범위용 이름 (실업수당은 신규·계속 따로)."""
    return CLAIMS_NAME[r["label"]] if item["name"] == CLAIMS else INDICATORS[item["name"]][0]


def row_name(item: dict, r: dict, rows: list[dict]) -> str:
    """게이트 보고용 행 이름. 라벨이 없는 두 줄 지표는 예상치로 구분 (12/10: 같은 이름 두 줄 중복 표시)."""
    if item["name"] == CLAIMS:
        return CLAIMS_NAME[r["label"]]
    disp = INDICATORS[item["name"]][0]
    if r["label"]:
        return f"{disp} {r['label']}"
    if len(rows) > 1:
        return f"{disp}(구분 모름, 예상 {r['consensus'] or '없음'})"
    return disp


def mark_revised(item: dict, rows: list[dict], last_of=None) -> None:
    """이전 값이 지난 발표 때 쓴 실제치와 다르면 '(수정)' (브리핑의 releases.mark_revised 와 같은 판정, 2027-01-01 [D]4)."""
    want = {(item["name"], r.get("label") or "") for r in rows if r.get("previous") and not r.get("previous_revised")}
    last = (last_of or releases.last_actuals)(item["kst"], want) if want else {}
    for r in rows:
        was = last.get((item["name"], r.get("label") or ""))
        if was and not r.get("previous_revised") and releases.is_revised(r["previous"], was):
            r["previous_revised"] = f"지난 발표 {was}"


def fill_from_official(item: dict, rows: list[dict], articles: list[dict]) -> None:
    """나스닥 발표치가 아직 비었으면 공식 출처 값으로 채움 (그 행은 공식 출처 + 기사 1곳 이상이어야 G1 통과)."""
    for a in articles:
        if not a.get("official") or a.get("indicator") != item["name"]:
            continue
        for r in rows:
            v = (a.get("values") or {}).get(r["label"])
            if not r["actual"] and v:
                r["actual"], r["filled_from"] = v, a["source"]
                r["surprise"] = releases.surprise(v, r["consensus"], _sdisp(item, r))
            pv = (a.get("revised_previous") or {}).get(r["label"])
            if pv and not same_value(pv, r.get("previous") or ""):       # 전주 수정치가 나스닥 '이전'과 다르면 수정치로
                r["previous"], r["previous_revised"] = pv, a["source"]


# 나스닥·공식 출처가 비었을 때 기사 2곳(서로 다른 언론사)이 같은 값이면 그 값으로 (12/10 요청: G1 = 서로 다른 2곳 일치)
_YOY = r"(?:전년\s?(?:동월|동기|같은\s?달)?\s?(?:대비|比)|전년비|1년\s?전(?:보다|대비)|연율|연간\s?(?:기준)?)[^\d\n%]{0,10}?(-?\d+\.\d)\s?%"
_MOM = r"(?:전월\s?(?:대비|比)|전월비|한\s?달\s?전(?:보다|대비)|월간\s?(?:물가|기준)?)[^\d\n%]{0,10}?(-?\d+\.\d)\s?%"
ART_VALUE = {   # 표시 이름 → {라벨: (정규식, 값 그룹)}
    "FOMC 기준금리": {"": (re.compile(r"(\d\.\d{2})\s?[~∼\-]\s?(\d\.\d{2})\s?%"), 2)},     # 범위의 상단
    "미국 CPI": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 근원 CPI": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 실업률": {"": (re.compile(r"실업률[^\d\n%]{0,8}?(\d\.\d)\s?%"), 1)},
    # 12/23 [2]: PCE·GDP 도 기사 값으로 대조 (나스닥이 안 될 때 BEA + 기사 1곳 = 2곳)
    "미국 PCE 물가": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 근원 PCE 물가": {"전년비": (re.compile(_YOY), 1), "전월비": (re.compile(_MOM), 1)},
    "미국 GDP": {"연율": (re.compile(r"(?:연율|연간\s?환산|연\s?환산)[^\d\n%]{0,12}?(-?\d+\.\d)\s?%"), 1)},
}
CORE_PAIR = {"미국 근원 CPI": "미국 CPI", "미국 근원 PCE 물가": "미국 PCE 물가"}     # 근원 ↔ 헤드라인 구분
DOWN = re.compile(r"^\s?(?:포인트\s?)?(?:↓|▼|하락|감소|내렸|떨어|줄었|낮아)")
NOT_ACTUAL = re.compile(r"(?:예상|전망|예측|컨센서스|이전|전주|지난주|직전|시장\s?추정)[^\d\n]{0,6}$")
COUNT_RX = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d)?만(?:\s?\d{1,4}\s?천?)?|\d+천)\s?(?:건|명)")


def _count_of(s: str) -> int | None:
    """'19만3000' → 193000, '19만 3천' → 193000, '166만1000' → 1661000, '193,000' → 193000, '19.3만' → 193000."""
    s = s.replace(" ", "")
    if "," in s:
        return int(s.replace(",", ""))
    m = re.fullmatch(r"(\d+(?:\.\d)?)만(?:(\d{1,4})(천)?)?", s)
    if m:
        rest = int(m.group(2)) * (1000 if m.group(3) else 1) if m.group(2) else 0
        return int(round(float(m.group(1)) * 10000)) + rest
    m = re.fullmatch(r"(\d+)천", s)
    return int(m.group(1)) * 1000 if m else None


def unlabeled_values(item: dict, t: str) -> list[str]:
    """라벨 표현 없이 지표 단어 바로 뒤에 나온 % 값 ('근원 CPI 2.9% 상승') - 대조 전용."""
    disp = INDICATORS[item["name"]][0]
    if disp not in ("미국 CPI", "미국 근원 CPI"):
        return []
    out = []
    for m in re.finditer(r"(?:CPI|소비자물가(?:지수)?|물가|근원)[^\d\n%]{0,8}?(-?\d+\.\d)\s?%", t):
        near = t[max(0, m.start() - 20): m.end()]
        if (disp == "미국 근원 CPI") != ("근원" in near):
            continue
        v = m.group(1)
        if not v.startswith("-") and DOWN.search(t[m.end(): m.end() + 6]):
            v = "-" + v
        out.append(f"{v}%")
    return out


def article_values(item: dict, label: str, t: str) -> list[str]:
    """기사 한 건에서 그 행(라벨)의 발표치 후보 (정규화: '3.7%', '-0.1%', '193K').
    - 물가: 전년비·전월비 표현 바로 뒤 값만 (표현 없으면 안 씀), 뒤에 '하락·↓'면 음수, 근원/헤드라인 구분
    - 실업수당: '신규'·'계속' 구분, 앞에 '예상·이전·전주'가 붙은 값은 제외"""
    disp = INDICATORS[item["name"]][0]
    out = []
    if item["name"] == CLAIMS:
        for m in COUNT_RX.finditer(t):
            near = t[max(0, m.start() - 25): m.start()]
            if NOT_ACTUAL.search(near):
                continue
            cont = "계속" in near or "연속" in near
            if (label == CONT) != cont or ("실업수당" not in near and "청구" not in near):
                continue
            n = _count_of(m.group(1))
            if n and n >= 10000:
                out.append(f"{round(n / 1000)}K")
        return out
    spec = (ART_VALUE.get(disp) or {}).get(label)
    if not spec:
        return out
    rx, grp = spec
    for m in rx.finditer(t):
        near = t[max(0, m.start() - 20): m.start() + 4]
        if disp in CORE_PAIR and "근원" not in near:
            continue
        if disp in CORE_PAIR.values() and "근원" in near:
            continue
        v = m.group(grp)
        if (disp in CORE_PAIR or disp in CORE_PAIR.values()) and not v.startswith("-") \
                and DOWN.search(t[m.end(): m.end() + 6]):
            v = "-" + v
        out.append(f"{v}%")
    return out


def _fresh_articles(item: dict, articles: list[dict]) -> list[tuple[str, str]]:
    """발표 뒤 나온, 지표 단어·같은 기준 기간이 든 기사 [(언론사, 제목+요약)] (공식 출처 제외)."""
    disp, _, rx = INDICATORS[item["name"]]
    per = period(disp, item["kst"])
    after = item["kst"].timestamp() - 60
    out = []
    for a in articles:
        t = f"{a.get('title', '')} {a.get('summary', '')}"
        if a.get("official") or (a.get("published_ts") or 0) < after or not re.search(rx, t) or (per and per not in t):
            continue
        out.append((a.get("source") or t[:15], t))
    return out


def fill_from_articles(item: dict, rows: list[dict], articles: list[dict]) -> None:
    """빈 발표치를 기사 2곳 이상(서로 다른 언론사) 일치 값으로. 값이 갈리면 채우지 않음.
    발표 시각 이후 기사·같은 기준 기간만, 물가는 전년비·전월비 표현이 붙은 값만 (article_values)."""
    if all(r["actual"] for r in rows):
        return
    texts = _fresh_articles(item, articles)
    for r in rows:
        if r["actual"] or (len(rows) > 1 and item["name"] != CLAIMS and not r["label"]):
            continue
        seen: dict[str, set[str]] = {}
        for src, t in texts:
            for v in set(article_values(item, r["label"], t)):
                seen.setdefault(v, set()).add(src)
        ok = {v: s for v, s in seen.items() if len(s) >= 2}
        if len(ok) == 1:
            v, s = next(iter(ok.items()))
            r["actual"], r["filled_from"], r["filled_by"] = v, sorted(s)[0], sorted(s)
            r["surprise"] = releases.surprise(r["actual"], r["consensus"], _sdisp(item, r))


def corroborate(item: dict, rows: list[dict], articles: list[dict], loose: bool = False) -> list[list[str]]:
    """행마다 같은 값을 쓴 기사 언론사들 (발표 뒤 발행, 지표 단어·기준 기간 포함)."""
    disp, _, rx = INDICATORS[item["name"]]
    per = period(disp, item["kst"])
    after = item["kst"].timestamp() - 60
    out = []
    for r in rows:
        srcs = []
        for a in articles:
            t = f"{a.get('title', '')} {a.get('summary', '')}"
            if a.get("official"):                                      # 공식 출처: 지표·기간을 이미 확인한 값으로 대조
                if a.get("indicator") not in (None, item["name"]):
                    continue
                v = (a.get("values") or {}).get(r["label"])
                if v and r["actual"] and same_value(v, r["actual"]) and a["source"] not in srcs \
                        and a["source"] != r.get("filled_from"):
                    srcs.append(a["source"])
                continue
            if (a.get("published_ts") or 0) < after or not re.search(rx, t):
                continue
            if per and per not in t:                                   # G3: 같은 기준 기간
                continue
            if len(rows) > 1 and item["name"] != CLAIMS and not r["label"]:
                continue                                   # 전년비·전월비를 모르면 기사 값과 맞춰 볼 수 없음
            labeled = item["name"] == CLAIMS or (ART_VALUE.get(disp) or {}).get(r["label"]) and len(rows) > 1
            hit = (any(same_value(v, r["actual"]) for v in article_values(item, r["label"], t)) if labeled
                   else value_in(t, r["actual"], item["name"] in RATE_DECISIONS)) if r["actual"] else False
            if not hit and loose and labeled and r["actual"] and item["name"] != CLAIMS:
                # 라벨 없는 기사 숫자: 이 지표 행 가운데 이 행 값과만 같을 때 (예: 근원 2.9% → 전년비뿐)
                vals = unlabeled_values(item, t)
                same = [x for x in rows if x["actual"] and any(same_value(v, x["actual"]) for v in vals)]
                hit = len(same) == 1 and same[0] is r
            if hit:
                s = a.get("source") or t[:15]
                if s not in srcs and s != r.get("filled_from"):
                    srcs.append(s)
        out.append(srcs)
    return out


def _row_text(disp_name: str, r: dict, rate: bool = False, item: dict | None = None, multi: bool = False) -> str:
    if disp_name == "FOMC 기준금리":          # 미국 기준금리는 범위로: '4.00~4.25%(상단 기준 0.25%p 인상)' (12/10 요청)
        return releases._fomc_line({**r, "consensus": r.get("consensus") or "", "previous": r.get("previous") or ""})
    tail = r["surprise"]
    if item is not None and item["name"] == CLAIMS:     # '미국 신규 실업수당 청구건수(12월 5일 주간) 19만 3천 건' (12/11 요청)
        w = claims_week(item["kst"], r["label"])
        head = f"{CLAIMS_NAME[r['label']]}({w.month}월 {w.day}일 주간)"
        fmt = kr_count
    else:
        head = f"{disp_name}({r['label']})" if r["label"] else f"{disp_name}(전년비·전월비 구분 확인 필요)" if multi else disp_name
        fmt = lambda v: v      # noqa: E731
    if rate and _fnum(r["actual"]) is not None and _fnum(r["previous"]) is not None:
        a, p = _fnum(r["actual"]), _fnum(r["previous"])
        move = "동결" if a == p else "인상" if a > p else "인하"
        tail = ", ".join(x for x in (move, tail) if x)
    return (f"{head} {fmt(r['actual'])}" + (f" · 예상 {fmt(r['consensus'])}" if r["consensus"] else "")
            + (f" · 이전 {fmt(r['previous'])}" + ("(수정)" if r.get("previous_revised") else "") if r["previous"] else "")
            + (f" → {tail}" if tail else ""))


def render(group: list[dict], extra: list[str] | None = None) -> str:
    """① 숫자 속보 본문 (템플릿만)."""
    k = group[0]["item"]["kst"]
    lines = []
    for g in group:
        it = g["item"]
        name = name_with_period(INDICATORS[it["name"]][0], k)
        multi = len(g["rows"]) > 1 and it["name"] != CLAIMS
        for r in g["rows"]:
            if r["actual"]:
                lines.append(_row_text(name, r, it["name"] in RATE_DECISIONS, it, multi and not r["label"]))
    body = [f"🚨 {ln}" for ln in lines] + [f"• {x}" for x in extra or []]
    first = ["나스닥 경제지표 일정"] if any(r["actual"] and not r.get("filled_from") for g in group for r in g["rows"]) else []
    first += sorted({r["filled_from"] for g in group for r in g["rows"] if r.get("filled_from")})
    srcs = [s for s in dict.fromkeys(s for g in group for ss in g.get("sources", []) for s in ss) if s not in first]
    shown = list(dict.fromkeys(first + srcs[:2]))
    shown.sort(key=lambda s: s not in OFFICIAL_NAMES)                     # 공식 출처(연준 성명·BLS 등) 맨 앞
    body.append(f"({k.month}/{k.day} {k:%H:%M} 발표 · 출처: {', '.join(shown)})")
    return "\n".join(body)


FF_TITLE = {"미국 CPI": r"^CPI [my]/[my]$", "미국 근원 CPI": r"^Core CPI [my]/[my]$", "미국 신규 실업수당 청구건수": r"^Unemployment Claims$",
            "미국 비농업 고용": r"^Non-Farm Employment Change$", "미국 실업률": r"^Unemployment Rate$"}


def consensus_check(group: list[dict], ff_rows: list[dict]) -> tuple[str, bool]:
    """예상치 출처 (12/11 요청): 나스닥 예상치를 ForexFactory 와 대조. 다르면 경고."""
    notes, warn = [], False
    for g in group:
        it = g["item"]
        disp = INDICATORS[it["name"]][0]
        rx = FF_TITLE.get(disp)
        for r in g["rows"]:
            if not r["consensus"]:
                continue
            name = row_name(it, r, g["rows"])
            if it["name"] == CLAIMS and r["label"] == CONT:
                rx_r = None                                   # ForexFactory 에 계속 청구 없음
            elif r["label"] in ("전년비", "전월비"):
                rx_r = (rx or "").replace("[my]/[my]", "y/y" if r["label"] == "전년비" else "m/m")
            else:
                rx_r = rx
            ff = [f for f in ff_rows if rx_r and f.get("country") == "USD" and re.search(rx_r, str(f.get("title", "")))
                  and f.get("forecast")]
            if not ff:
                notes.append(f"{name} 나스닥 {r['consensus']}")
                continue
            fv = ff[0]["forecast"]
            if same_value(fv, r["consensus"]):
                notes.append(f"{name} 나스닥 {r['consensus']} = ForexFactory")
            else:
                warn = True
                notes.append(f"⚠️ {name} 나스닥 {r['consensus']} ≠ ForexFactory {fv} (나스닥 기준으로 판정)")
    return ("예상치 출처: " + "; ".join(notes)) if notes else "예상치 출처: 없음", warn


def multi_row(items: list[dict]) -> bool:
    """같은 지표 행이 2개 이상인 지표가 있나 (실업수당 계속 청구는 G1 을 막지 않는 보조 줄이라 제외)."""
    return any(len(it.get("rows") or []) >= 2 and it.get("name") != CLAIMS for it in items)


def wait_for(items: list[dict], c: dict) -> int:
    """G1 을 기다리는 최대 분: 여러 줄 지표면 wait_minutes_multi, 아니면 wait_minutes."""
    return int(c.get("wait_minutes_multi", c["wait_minutes"])) if multi_row(items) else int(c["wait_minutes"])


def gates(group: list[dict], text: str, c: dict, now: datetime) -> tuple[list[tuple[str, bool, str]], bool]:
    """([(G, 통과, 설명)], 기다리면 G1 이 맞을 수 있나). 행 이름은 row_name (같은 이름 두 줄 중복 방지)."""
    res, pending = [], False
    # G1
    miss, okl = [], []
    for g in group:
        for r, ss in zip(g["rows"], g["sources"]):
            nm = row_name(g["item"], r, g["rows"])
            if not r["actual"]:
                miss.append(f"{nm} 발표치 없음 (나스닥·공식 출처 없음, 기사 2곳 일치 없음)")
            elif len(ss) < 1:
                first = r.get("filled_from") or "나스닥"
                miss.append(f"{nm} {r['actual']}: 두 번째 출처(공식·기사) 없음 ({first} 1곳뿐)")
            else:
                okl.append(f"{nm} {r['actual']}: {r.get('filled_from') or '나스닥'} + {', '.join(ss)}")
    if miss:
        k = group[0]["item"]["kst"]
        pending = now < k + timedelta(minutes=wait_for([g["item"] for g in group], c))
        res.append(("G1", False, "; ".join(miss)))
    else:
        res.append(("G1", True, "; ".join(okl)))
    # G2
    bad, notes = [], []
    for g in group:
        for r in g["rows"]:
            nm = row_name(g["item"], r, g["rows"])
            lim = c["range_limit"].get(_sdisp(g["item"], r), c["range_limit"].get(INDICATORS[g["item"]["name"]][0]))
            d = gap(r["actual"], r["consensus"]) if r["actual"] and r["consensus"] else None
            if d is None:      # 12/10: 발표치가 비었는데 '예상치 없음'으로 표시됐음 → 무엇이 없는지 구분
                notes.append(f"{nm} {'발표치 없음' if not r['actual'] else '예상치 없음'}(비교 못 함)")
            elif lim is not None and d > lim:
                bad.append(f"{nm} 발표 {r['actual']} vs 예상 {r['consensus']} (차이 {d:g}, 기준 {lim:g})")
    notes += [g["item"]["dropped_note"] for g in group if g["item"].get("dropped_note")]
    res.append(("G2", not bad, "; ".join(bad) if bad else ("범위 안" + (f" ({'; '.join(notes)})" if notes else ""))))
    # G3
    bad = [INDICATORS[g["item"]["name"]][0] for g in group if not g["labels_ok"]]
    per = period(INDICATORS[group[0]["item"]["name"]][0], group[0]["item"]["kst"])
    srcs = sorted({r["label_src"] for g in group for r in g["rows"] if r.get("label_src")})
    res.append(("G3", not bad, f"전년비·전월비 구분 정보 없음: {', '.join(bad)} (ForexFactory·BLS 전달 값·크기 추정 모두 실패)" if bad else
                f"기준 기간 {per or '해당 없음'} · 기사도 같은 기간만 인정" + (f" · 전년비·전월비 구분: {', '.join(srcs)}" if srcs else "")))
    # G4
    m = FORBIDDEN.search(text) or releases.ADVICE.search(text)
    res.append(("G4", not m, f"금지 표현 '{m.group()}'" if m else "없음"))
    # G5
    k = group[0]["item"]["kst"]
    shown = []                                             # 한국식 단위·기준 주간으로 바꿔 쓴 값
    for g in group:
        if g["item"]["name"] == CLAIMS:
            for r in g["rows"]:
                w = claims_week(k, r["label"])
                shown += [kr_count(r[f]) for f in ("actual", "consensus", "previous") if r[f]] + [f"{w.month}월 {w.day}일"]
    allowed = releases._numset([f"{r['actual']} {r['consensus']} {r['previous']}" for g in group for r in g["rows"]]
                               + [f"{k.month}/{k.day} {k:%H:%M}", per] + shown + list(group[0].get("extra_nums", []))
                               + [releases._fomc_line(r) for g in group for r in g["rows"]
                                  if INDICATORS[g["item"]["name"]][0] == "FOMC 기준금리" and r["actual"]])
    extra = sorted(releases._numset([text]) - allowed - {"0"})
    res.append(("G5", not extra, f"수집 값에 없는 숫자 {', '.join(extra)}" if extra else "본문 숫자 = 수집 값"))
    return res, pending


def log_check(ev: dict, k: datetime, now: datetime, res: dict, articles: list[dict]) -> None:
    """06:40 보고용 기록: 확인할 때마다 게이트 결과(발표 뒤 몇 분), 출처가 처음 잡힌 시각."""
    mins = round((now - k).total_seconds() / 60, 1)
    ev.setdefault("checks", []).append({"min": mins, "gates": {g: ok for g, ok, _ in res["gates"]},
                                        "why": {g: w for g, ok, w in res["gates"] if not ok}})
    seen = ev.setdefault("seen", {})
    if "나스닥" not in seen and any(r["actual"] and not r.get("filled_from") for g in res.get("group", []) for r in g["rows"]):
        seen["나스닥"] = {"seen_min": mins, "published_min": mins, "official": False, "title": "나스닥 경제지표 일정 발표치"}
    for a in articles:
        src = a.get("source") or "?"
        if src not in seen and (a.get("published_ts") or 0) >= k.timestamp() - 60:
            seen[src] = {"seen_min": mins, "published_min": round(((a.get("published_ts") or 0) - k.timestamp()) / 60, 1),
                         "official": bool(a.get("official")), "title": (a.get("title") or "")[:60]}


def timeline_text(ev: dict, k: datetime) -> str:
    """게이트별 처음 통과(발표 뒤 분)와 출처가 잡힌 시각."""
    checks = ev.get("checks") or []
    lines = ["⏱ 게이트 통과 시각 (발표 뒤):"]
    for g in ("G1", "G2", "G3", "G4", "G5"):
        first = next((c["min"] for c in checks if c["gates"].get(g)), None)
        lines.append(f"  {g}: " + (f"{first:g}분" if first is not None else
                                   f"통과 못 함 (마지막 확인 {checks[-1]['min']:g}분)" if checks else "확인 없음"))
    seen = ev.get("seen") or {}
    if seen:
        lines.append("⏱ 출처가 잡힌 시각 (발표 뒤, 잡힘/기사 발행):")
        for src, v in sorted(seen.items(), key=lambda x: x[1]["seen_min"]):
            lines.append(f"  {'[공식] ' if v['official'] else ''}{src}: {v['seen_min']:g}분 / {v['published_min']:g}분")
    else:
        lines.append("⏱ 발표 뒤 잡힌 공식 출처·기사 없음")
    return "\n".join(lines)


def gate_report(title: str, res: list[tuple[str, bool, str]]) -> str:
    return title + "\n" + "\n".join(f"{'✅' if ok else '🚫'} {g}: {why}" for g, ok, why in res)


def evaluate(items: list[dict], now: datetime, c: dict, ff_rows: list[dict], articles: list[dict],
             extra: list[str] | None = None) -> dict:
    """같은 시각 발표 묶음 → {"text", "gates", "pending", "ok", "group", "consensus"}."""
    group = []
    official = [a for a in articles if a.get("official")]
    for it in items:
        rows, labels_ok = rows_of(it, ff_rows, official)
        fill_from_official(it, rows, articles)          # 1순위: 공식 출처 (FOMC 연준 성명, CPI·고용 BLS …)
        mark_revised(it, rows)
        fill_from_articles(it, rows, articles)          # 그래도 비면: 기사 2곳 일치
        srcs = corroborate(it, rows, articles, bool(c.get("corroborate_unlabeled", True)))
        if it["name"] == CLAIMS:            # 계속 청구는 보조 줄: 두 번째 출처까지 없으면 본문에서 빼고 보고에만 (G1 을 막지 않음)
            keep = [(r, ss) for r, ss in zip(rows, srcs) if r["label"] != CONT or (r["actual"] and ss)]
            dropped = [r for r in rows if all(r is not x for x, _ in keep)]
            rows, srcs = [r for r, _ in keep], [ss for _, ss in keep]
            if dropped:
                it = dict(it, dropped_note="계속 청구 " + (f"{dropped[0]['actual']}: 두 번째 출처 없음" if dropped[0]["actual"]
                                                        else "발표치 없음") + " → 본문에서 뺌")
        group.append({"item": it, "rows": rows, "labels_ok": labels_ok, "sources": srcs})
    if group:
        group[0]["extra_nums"] = list(extra or [])
    rows_ok = [g for g in group if any(r["actual"] for r in g["rows"])]
    text = render(rows_ok or group, extra) if rows_ok else ""
    res, pending = gates(group, text, c, now)
    others_ok = all(ok for g, ok, _ in res if g != "G1")
    cons, warn = consensus_check(group, ff_rows)
    return {"text": text, "gates": res, "pending": pending and others_ok,
            "ok": all(ok for _, ok, _ in res), "group": group, "consensus": cons, "consensus_warn": warn}


# ---------- ② 시장 반응 ----------
def reaction_symbols(items: list[dict]) -> tuple:
    kr = any(it["name"] == "한국은행 기준금리 결정" or it.get("flag") == "🇰🇷" for it in items)
    fx = ("KRW=X", "원/달러", "원") if kr else ("DX-Y.NYB", "달러인덱스", "%")
    return (("NQ=F", "나스닥100 선물", "%"), ("^TNX", "미국 10년물", "bp"), fx)


PRE_MINUTES = 1        # 발표 이 분 전부터 '발표 직전 시세'를 내부 저장 (12/10: 자동 속보는 발표 정각부터, ② 기준값은 미리)


def pre_due(items: list[dict], now: datetime, c: dict, st: dict) -> list[datetime]:
    """지금 '발표 직전 시세'를 저장할 발표 시각들 (발표 PRE_MINUTES 분 전 ~ 발표 전, 아직 저장 안 한 것)."""
    out = set()
    for it in items:
        k, t = it["kst"], tier(it["name"], c)
        if t and k >= start_of(c, t) and k - timedelta(minutes=PRE_MINUTES) <= now < k:
            if "pre" not in (day_state(st, k.date())["events"].get(k.isoformat()) or {}):
                out.add(k)
    return sorted(out)


def pre_prices(items: list[dict], now: datetime, bars_of) -> dict:
    """{종목: 지금 가격} - 발표 직전 시세 (채널에 안 보냄, ② 계산 기준값으로만)."""
    from .sources import yahoo
    out = {}
    for sym, _, _ in reaction_symbols(items) + (("KRW=X", "원/달러", "원"), ("DX-Y.NYB", "달러인덱스", "%")):
        if sym in out:
            continue
        try:
            v = yahoo.price_at(bars_of(sym), now.timestamp() + 1, max_gap=20 * 60)
        except Exception:  # noqa: BLE001
            v = None
        if v is not None:
            out[sym] = v
    return out


def reaction_text(items: list[dict], now: datetime, bars_of, pre: dict | None = None) -> tuple[str, list[str]]:
    """'📊 미국 11월 CPI 발표 15분 뒤 (22:30 직전 → 22:45)\n• 나스닥100 선물 -0.45% · ...' 와 못 구한 항목.
    pre: 발표 1분 전에 저장한 {종목: 가격} - 분봉에서 발표 직전 값을 못 찾으면 이것을 씀."""
    from .sources import yahoo
    k = items[0]["kst"]
    parts, missing = [], []
    for sym, label, unit in reaction_symbols(items):
        try:
            bars = bars_of(sym)
        except Exception:  # noqa: BLE001
            missing.append(label)
            continue
        before = yahoo.price_at(bars, k.timestamp(), max_gap=20 * 60)
        if before is None and pre and pre.get(sym) is not None:
            before = float(pre[sym])
        after = yahoo.price_at(bars, now.timestamp() + 1, max_gap=20 * 60)
        if before is None or after is None:
            missing.append(label)
            continue
        d = after - before
        parts.append(f"{label} {d * 100:+.1f}bp" if unit == "bp" else
                     f"{label} {d / before * 100:+.2f}%" if unit == "%" else f"{label} {d:+.2f}원")
    if not parts:
        return "", missing
    names = " · ".join(dict.fromkeys(name_with_period(INDICATORS[it["name"]][0], k) for it in items))
    mins = int(round((now - k).total_seconds() / 60))
    return (f"📊 {names} 발표 {mins}분 뒤 시장 (발표 직전 {k:%H:%M} → {now:%H:%M})\n• " + " · ".join(parts)), missing


def reaction_gates(text: str, nums: list[str]) -> list[tuple[str, bool, str]]:
    m = FORBIDDEN.search(text) or releases.ADVICE.search(text) or re.search(r"때문|영향|여파|탓|덕분|반영", text)
    res = [("G4", not m, f"금지·해석 표현 '{m.group()}'" if m else "숫자 사실만")]
    extra = sorted(releases._numset([text]) - releases._numset(nums) - {"0"})
    res.append(("G5", not extra, f"계산값에 없는 숫자 {', '.join(extra)}" if extra else "본문 숫자 = 계산 값"))
    return res


# ---------- 일정 ----------
def schedule(now: datetime, get=None, ff_fetch=None, notes: list[str] | None = None) -> list[dict]:
    """지금 앞뒤 미국 동부 날짜의 대상 지표 일정 (발표치 포함).
    12/23 [2]: 나스닥이 실패한 날은 ForexFactory 일정으로 대체 (발표치는 공식 출처·기사로 채움). 둘 다 안 되면 예외
    [실제: 12/23 22:30 근원 PCE·GDP·실업수당 자동 속보 없음, 같은 날 프리뷰 '나스닥 일정 응답 없음']."""
    from .sources import ffcal
    get = get or econcal._get
    out, seen = [], set()
    et = now.astimezone(econcal.ET).date()
    ff_rows = None
    for d in (et - timedelta(days=1), et):
        qd = econcal.econ_query_day(d)
        try:
            raw = get(econcal.ECON_URL, qd)
        except Exception as e:  # noqa: BLE001
            if ff_rows is None:
                try:
                    ff_rows = (ff_fetch or ffcal.fetch)() or []
                except Exception:  # noqa: BLE001
                    ff_rows = []
            if not ffcal.covers(ff_rows, d):
                raise
            raw = ffcal.to_nasdaq_rows(ff_rows, d)
            if notes is not None:
                notes.append(f"{d}: 나스닥 일정 실패({type(e).__name__}) → ForexFactory 일정")
        for it in econcal.parse_econ(raw, qd):
            if it["name"] in INDICATORS and it.get("kst") and (it["name"], it["kst"]) not in seen:
                seen.add((it["name"], it["kst"]))
                if it["name"] == CLAIMS:
                    attach_continuing(it, raw)
                out.append(it)
    return out


def attach_continuing(it: dict, raw: list[dict]) -> None:
    """같은 응답·같은 시각의 'Continuing Jobless Claims' 를 신규 청구 항목의 두 번째 행으로 (12/11 요청)."""
    gmt = next((r.get("gmt") for r in raw if r.get("country") == "United States"
                and r.get("eventName") == "Initial Jobless Claims"), None)
    for r in raw:
        if r.get("country") == "United States" and r.get("eventName") == CONT_EVENT and r.get("gmt") == gmt \
                and not any(x.get("event") == CONT_EVENT for x in it["rows"]):
            it["rows"].append({"event": CONT_EVENT, "consensus": econcal._clean(r.get("consensus")),
                               "previous": econcal._clean(r.get("previous")), "actual": econcal._clean(r.get("actual"))})


RELEASE = "release"          # 시작 설정값: 날짜 대신 '발표 시각 기준' (12/10 요청: 발표 정각부터 확인)
EPOCH = datetime(2000, 1, 1, tzinfo=econcal.KST)


def start_of(c: dict, t: int) -> datetime:
    """등급별로 켜지는 날짜. 'release' 면 제한 없음 (각 발표를 발표 시각부터 처리)."""
    v = (c.get("start_at_tier1") or c["start_at"]) if t == 1 else c["start_at"]
    return EPOCH if str(v) == RELEASE else datetime.fromisoformat(v)


def start_text(c: dict) -> str:
    """'시작: 1등급 발표 시각 기준 · 2등급 12/10 12:00'."""
    def one(t):
        s = start_of(c, t)
        return "발표 시각 기준" if s == EPOCH else f"{s:%m/%d %H:%M}"
    return f"시작: 1등급 {one(1)} · 2등급 {one(2)}"


def first_start(c: dict) -> datetime:
    return min(start_of(c, 1), start_of(c, 2))


def quiet(now: datetime, c: dict) -> bool:
    """00:00~07:00: 채널 자동 속보를 무음(disable_notification)으로, 실패하면 검수 요청 대신 아침 브리핑으로."""
    a, b = c.get("quiet_hours") or [0, 7]
    return a <= now.hour < b


def due_groups(items: list[dict], now: datetime, c: dict, st: dict) -> list[list[dict]]:
    """지금 처리할 발표 묶음 (같은 시각끼리). 시작 시각 이전·등급 밖·이미 처리한 것 제외."""
    groups: dict[datetime, list] = {}
    for it in items:
        k = it["kst"]
        t = tier(it["name"], c)
        if not t or k < start_of(c, t):
            continue
        until = max(c["reaction_minutes"] + 10, int(c.get("wait_minutes_multi", c["wait_minutes"])) + 5)   # 20분 대기보다 길게
        if not (k + timedelta(minutes=c["first_check_minutes"]) <= now <= k + timedelta(minutes=until)):
            continue
        groups.setdefault(k, []).append(it)
    out = []
    for k, g in sorted(groups.items()):
        ev = day_state(st, k.date())["events"].get(k.isoformat()) or {}
        if ev.get("done"):
            continue
        out.append(sorted(g, key=lambda i: c["tier1"].index(i["name"]) if i["name"] in c["tier1"] else 99))
    return out


def articles_for(items: list[dict], settings, search=None, max_age_hours: float = 2) -> list[dict]:
    """발표 직후 기사: 구글 뉴스(제목) + 네이버(요약, 키 있을 때)."""
    from .sources import experts, news
    qs = [q for it in items for q in INDICATORS[it["name"]][1]]
    out = official_sources([it for it in items if it.get("kst")], bls_key=getattr(settings, "bls_api_key", "")) \
        if search is None else []
    for q in dict.fromkeys(qs):
        try:
            for r in (search or news.search)(q, max_age_hours):
                out.append({"source": r.get("source", ""), "title": r.get("title", ""), "summary": r.get("summary", ""),
                            "published_ts": r.get("published_ts")})
        except Exception:  # noqa: BLE001
            pass
        if search is None and getattr(settings, "naver_client_id", ""):
            try:
                data = experts.search(q, settings.naver_client_id, settings.naver_client_secret, 20)
                for it in data.get("items", []):
                    out.append({"source": experts.press_name(it.get("originallink") or it.get("link", "")),
                                "title": experts.clean_text(it.get("title")), "summary": experts.clean_text(it.get("description")),
                                "published_ts": experts._parse_ts(it.get("pubDate", ""))})
            except Exception:  # noqa: BLE001
                pass
    from .sources.grade import excluded_source
    return [a for a in out if a.get("official") or not excluded_source(a.get("source") or "")]        # 2027-01-01 [E]2


FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
FED_PAGE = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{d:%Y%m%d}a.htm"
OFFICIAL_NAMES = {"연준 성명", "BLS", "미국 노동부", "한국은행", "BEA"}
# 동결 "…rate at 3-3/4 to 4 percent", 변경 "…rate by 1/4 percentage point to 4 to 4-1/4 percent" (12/9 성명 [실제])
FED_RANGE = re.compile(r"target range for the federal funds rate (?:at|(?:by [^,.]{0,40}?point )?to) (\d+(?:-\d/\d)?|\d/\d) to (\d+(?:-\d/\d)?|\d/\d) percent")


def _frac(s: str) -> float:
    """'3-3/4' → 3.75, '4' → 4.0, '1/4' → 0.25."""
    whole, _, frac = s.partition("-") if "/" in s and "-" in s else ((s, "", "") if "/" not in s else ("0", "", s))
    v = float(whole)
    if frac:
        n, d = frac.split("/")
        v += int(n) / int(d)
    return v


def fed_statement_range(text: str) -> tuple[float, float] | None:
    m = FED_RANGE.search(re.sub(r"\s+", " ", text))
    return (_frac(m.group(1)), _frac(m.group(2))) if m else None


def official_sources(items: list[dict], get_text=None, post_json=None, get_bytes=None, bls_key: str = "") -> list[dict]:
    """공식 발표 기관 값 (기사와 같은 꼴 + values): FOMC → 연준 성명, CPI·고용 → BLS, 실업수당 → 미국 노동부(DOL),
    한국은행 금리 → 한국은행 보도자료. 접속·해석이 안 되면 빠짐 (그때는 기사로 두 번째 출처 확인)."""
    import requests
    from email.utils import parsedate_to_datetime
    ua = {"User-Agent": "Mozilla/5.0"}
    # 연준 서버는 charset 없이 text/html 을 줘 requests 가 latin-1 로 읽음 → 좁은 공백(U+202F)이 깨짐. 바이트를 UTF-8 로
    get_text = get_text or (lambda url: requests.get(url, headers=ua, timeout=15).content.decode("utf-8", "replace"))
    get_bytes = get_bytes or (lambda url: requests.get(url, headers=ua, timeout=20).content)
    post_json = post_json or (lambda url, body: requests.post(url, json=body, headers=ua, timeout=20).json())
    out = []
    bls_items = [it for it in items if it["name"] in BLS_SERIES]
    bls_res = None
    if bls_items:
        try:
            bls_res = bls_fetch(bls_items, post_json, bls_key)
        except Exception:  # noqa: BLE001
            bls_res = None
    for it in items:
        try:
            if it["name"] in BLS_SERIES:
                src = bls_source(it, res=bls_res) if bls_res else None
                out += [src] if src else []
            elif it["name"] == "미국 신규 실업수당 청구건수":
                src = dol_source(it, get_bytes)
                out += [src] if src else []
            elif it["name"] == "한국은행 기준금리 결정":
                src = bok_source(it, get_text)
                out += [src] if src else []
            elif it["name"] in BEA_NAMES:                            # 12/23 [2]: PCE·GDP → BEA 보도자료
                src = bea_source(it, get_text)
                out += [src] if src else []
        except Exception:  # noqa: BLE001 - 공식 출처가 안 되면 기사 기준
            pass
        if it["name"] != "미국 FOMC 금리 결정":
            continue
        # 1) 성명 주소는 날짜로 정해져 있음 (미국 동부 결정일): RSS 갱신을 기다리지 않고 바로
        try:
            page = get_text(FED_PAGE.format(d=it["kst"].astimezone(econcal.ET).date()))
            rng = fed_statement_range(re.sub(r"<[^>]+>", " ", page or ""))
        except Exception:  # noqa: BLE001
            rng = None
        if rng:
            out.append(_fed_source(it, rng, it["kst"].timestamp()))
            continue
        try:
            feed = get_text(FED_FEED)
        except Exception:  # noqa: BLE001
            continue
        for block in re.findall(r"<item>(.*?)</item>", feed, flags=re.S):
            if "FOMC statement" not in block:
                continue
            link = re.search(r"<link>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</link>", block, flags=re.S)
            pub = re.search(r"<pubDate>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</pubDate>", block, flags=re.S)
            if not link or not pub:
                continue
            ts = parsedate_to_datetime(pub.group(1).strip()).timestamp()
            if abs(ts - it["kst"].timestamp()) > 30 * 60:               # 이번 회의 성명만
                continue
            try:
                rng = fed_statement_range(re.sub(r"<[^>]+>", " ", get_text(link.group(1).strip())))
            except Exception:  # noqa: BLE001
                rng = None
            if rng:
                out.append(_fed_source(it, rng, ts))
            break
    return out


# ---------- BLS (CPI·고용) ----------
BLS_URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_SERIES = {   # 지표 → {라벨: (시리즈, 계산)}
    "미국 소비자물가지수(CPI)": {"전년비": ("CUUR0000SA0", "yoy"), "전월비": ("CUSR0000SA0", "mom")},
    "미국 근원 소비자물가지수(CPI)": {"전년비": ("CUUR0000SA0L1E", "yoy"), "전월비": ("CUSR0000SA0L1E", "mom")},
    "미국 실업률": {"": ("LNS14000000", "level")},
    "미국 비농업 고용": {"": ("CES0000000001", "diff_k")},
}


def _bls_calc(data: list[dict], how: str, period: tuple[int, int]) -> str | None:
    """BLS 시리즈 값 → 발표 형식. 최신 값이 기대한 기간(연, 월)이 아니면 None (아직 갱신 전)."""
    vals = {(int(d["year"]), int(d["period"][1:])): float(d["value"]) for d in data
            if str(d.get("period", "")).startswith("M") and d.get("period") != "M13" and d.get("value") not in (None, "-")}
    if not vals or max(vals) != period:
        return None
    y, m = period
    cur = vals[period]
    prev = vals.get((y, m - 1) if m > 1 else (y - 1, 12))
    if how == "level":
        return f"{cur:.1f}%"
    if how == "yoy":
        base = vals.get((y - 1, m))
        return f"{(cur / base - 1) * 100:.1f}%" if base else None
    if how == "mom":
        return f"{(cur / prev - 1) * 100:.1f}%" if prev else None
    if how == "diff_k":
        return f"{int(round(cur - prev))}K" if prev is not None else None
    return None


BLS_URL_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_LIMIT = {False: 25, True: 500}      # 하루 요청 한도: 키 없음(v1) 25회, 무료 등록 키(v2) 500회 (BLS API FAQ)
BLS_RESERVE = 3                         # 한도 직전 이만큼은 남겨 둠 (/sourcecheck 등)
BLS_USAGE_FILE = DATA_DIR / "bls_usage.json"


def _bls_day() -> str:
    return datetime.now(econcal.ET).date().isoformat()        # 하루 기준: 미국 동부 날짜 (BLS 서버 기준 추정)


def bls_usage() -> dict:
    try:
        u = json.loads(BLS_USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        u = {}
    return u if u.get("date") == _bls_day() else {"date": _bls_day(), "count": 0, "limited": False}


def bls_count(limited: bool = False) -> dict:
    u = bls_usage()
    u["count"] += 1
    u["limited"] = u.get("limited") or limited
    BLS_USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    BLS_USAGE_FILE.write_text(json.dumps(u), encoding="utf-8")
    return u


def bls_fetch(items: list[dict], post_json, key: str = "") -> dict | None:
    """묶음 안 BLS 지표를 한 번의 요청으로 (CPI+근원 CPI = 1회). 한도 직전이면 요청하지 않음 → 기사 기준."""
    u = bls_usage()
    if u.get("limited") or u["count"] >= BLS_LIMIT[bool(key)] - BLS_RESERVE:
        return None
    series, years = set(), set()
    for it in items:
        k = it["kst"].astimezone(econcal.ET)
        y = k.year if k.month > 1 else k.year - 1
        years |= {y - 2, y - 1, y}                 # 전달 전년비(라벨 맞춤)까지 계산하려고 3년
        series |= {s for s, _ in BLS_SERIES[it["name"]].values()}
    body = {"seriesid": sorted(series), "startyear": str(min(years)), "endyear": str(max(years))}
    if key:
        body["registrationkey"] = key
    res = post_json(BLS_URL_V2 if key else BLS_URL, body)
    msg = " ".join(map(str, (res or {}).get("message") or []))
    bls_count(limited="threshold" in msg.lower())
    return res


def bls_source(it: dict, post_json=None, res: dict | None = None) -> dict | None:
    k = it["kst"].astimezone(econcal.ET)
    period = (k.year, k.month - 1) if k.month > 1 else (k.year - 1, 12)
    spec = BLS_SERIES[it["name"]]
    if res is None:
        res = bls_fetch([it], post_json)
    if (res or {}).get("status") != "REQUEST_SUCCEEDED":
        return None
    by = {s["seriesID"]: s.get("data") or [] for s in res.get("Results", {}).get("series", [])}
    values = {lab: _bls_calc(by.get(sid, []), how, period) for lab, (sid, how) in spec.items()}
    values = {lab: v for lab, v in values.items() if v}
    pp = (period[0], period[1] - 1) if period[1] > 1 else (period[0] - 1, 12)       # 전달 값 (라벨 맞춤용)
    prev = {}
    for lab, (sid, how) in spec.items():
        older = [d for d in by.get(sid, []) if (int(d["year"]), int(str(d.get("period", "M0"))[1:] or 0)) != period]
        prev[lab] = _bls_calc(older, how, pp) if older else None
    if not values:
        return None
    import time as _t
    return {"source": "BLS", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": values, "prev_values": {k: v for k, v in prev.items() if v},
            "title": f"BLS {period[1]}월 " + " ".join(f"{lab} {v}" for lab, v in values.items())}


# ---------- 미국 노동부 (신규 실업수당 청구) ----------
DOL_PDF = "https://www.dol.gov/ui/data.pdf"
DOL_RX = re.compile(r"week ending\s+([A-Z][a-z]+\s+\d{1,2}),?\s+the advance figure for seasonally adjusted\s+initial claims was\s+([\d,]+)", re.S)


DOL_CONT_RX = re.compile(r"advance number for seasonally adjusted insured unemployment during the week ending\s+"
                         r"([A-Z][a-z]+\s+\d{1,2})\s+was\s+([\d,]+)")


# 12/18 [H2]1: 전주 수정치 ('이전 19만 3천 건' → 실제 이전은 195K 로 수정 [실제: 경제 캘린더 화면 '이전 195'])
DOL_REV_RX = re.compile(r"previous week'?s (?:level|figure) was revised (up|down) by ([\d,]+) from ([\d,]+) to ([\d,]+)", re.I)


def dol_revised_previous(text: str) -> int | None:
    """노동부 자료의 전주 신규 청구 수정치 (첫 번째 'revised' 문장 = 신규 청구). 수정 없으면 None."""
    t = re.sub(r"\s+", " ", text)
    # 12/24 긴급: 신규 청구 문단(보험 실업 'insured unemployment' 문단 앞)만 봄. 신규 청구가 수정 없음이면
    # 계속 청구 수정 문장(1,671,000 등)이 첫 'revised' 로 잡혀 신규 청구 이전치가 됐음
    # [실제: 사용자 전달 12/24 아침 '181K · 예상 190K · 이전 1671K']
    cut = t.lower().find("insured unemployment")
    m = DOL_REV_RX.search(t[:cut] if cut > 0 else t)
    return int(m.group(4).replace(",", "")) if m else None


def dol_claims(text: str) -> tuple[str, int] | None:
    m = DOL_RX.search(re.sub(r"\s+", " ", text))
    return (m.group(1), int(m.group(2).replace(",", ""))) if m else None


def dol_continuing(text: str) -> tuple[str, int] | None:
    m = DOL_CONT_RX.search(re.sub(r"\s+", " ", text))
    return (m.group(1), int(m.group(2).replace(",", ""))) if m else None


def dol_source(it: dict, get_bytes) -> dict | None:
    import io
    import time as _t
    from pypdf import PdfReader
    raw = get_bytes(DOL_PDF)
    text = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages[:2])
    got = dol_claims(text)
    if not got:
        return None
    et = it["kst"].astimezone(econcal.ET).date()
    week_end = et - timedelta(days=(et.weekday() - 5) % 7 or 7)            # 발표 직전 토요일
    if got[0] != f"{week_end:%B} {week_end.day}":
        return None                                                       # 지난주 자료 (아직 갱신 전)
    values = {"": f"{round(got[1] / 1000)}K"}
    cont = dol_continuing(text)
    cw = week_end - timedelta(days=7)
    if cont and cont[0] == f"{cw:%B} {cw.day}":
        values[CONT] = f"{round(cont[1] / 1000):,}K"
    rev = dol_revised_previous(text)
    if rev and not (0.5 <= rev / got[1] <= 2):            # 신규 청구와 자릿수가 다른 수정치(계속 청구 등)는 버림
        rev = None
    return {"source": "미국 노동부", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": values,
            **({"revised_previous": {"": f"{round(rev / 1000)}K"}} if rev else {}),
            "title": f"신규 실업수당 청구 {got[1]:,}" + (f" · 계속 청구 {cont[1]:,}" if CONT in values else "")}


# ---------- BEA (PCE 물가·GDP) - 12/23 [2] ----------
# 보도자료 문장 형식은 BEA 정례 보도자료 문구 기준. 작업 환경에서 bea.gov 접속이 막혀 실제 원문으로는 확인 못 함
# → `python -m kyungbun check` 의 'BEA' 줄(배포 뒤 DM)로 서버에서 확인. 해석이 안 되면 None (기사로만 대조).
BEA_RSS = "https://apps.bea.gov/rss/rss.xml"
BEA_NAMES = {"미국 PCE 물가": "pce", "미국 근원 PCE 물가": "pce", "미국 GDP": "gdp"}
BEA_TITLE = {"pce": re.compile(r"Personal Income and Outlays", re.I), "gdp": re.compile(r"Gross Domestic Product|GDP", re.I)}
_MOVE = r"(?:(increased|decreased|rose|fell) (\d+\.\d) percent|(was unchanged))"
BEA_RX = {
    ("미국 PCE 물가", "전월비"): re.compile(r"(?<!Excluding food and energy, )the PCE price index " + _MOVE + r"(?! from one year ago)", re.I),
    ("미국 근원 PCE 물가", "전월비"): re.compile(r"Excluding food and energy, the PCE price index " + _MOVE + r"(?! from one year ago)", re.I),
    ("미국 PCE 물가", "전년비"): re.compile(r"From the same month one year ago, the PCE price index(?: for \w+)? " + _MOVE, re.I),
    ("미국 근원 PCE 물가", "전년비"): re.compile(r"Excluding food and energy, the PCE price index " + _MOVE + r" from one year ago", re.I),
    ("미국 GDP", "연율"): re.compile(r"Real gross domestic product \(GDP\) (increased|decreased) at an annual rate of (\d+\.\d) percent", re.I),
}


def _bea_value(m: re.Match) -> str | None:
    g = [x for x in m.groups() if x]
    if not g:
        return None
    word, num = g[0].lower(), next((x for x in g[1:] if re.fullmatch(r"\d+\.\d", x)), None)
    if word == "was unchanged":
        return "0.0%"
    if num is None:
        return None
    return f"{'-' if word in ('decreased', 'fell') else ''}{num}%"


def bea_values(name: str, text: str) -> dict:
    """BEA 보도자료 본문 → {라벨: 값}. 문장이 없으면 빈 dict."""
    t = re.sub(r"\s+", " ", text)
    out = {}
    for (nm, lab), rx in BEA_RX.items():
        if nm != name:
            continue
        m = rx.search(t)
        v = _bea_value(m) if m else None
        if v:
            out[lab] = v
    return out


def bea_source(it: dict, get_text) -> dict | None:
    """그날(미국 동부) BEA RSS 의 해당 보도자료 → 값. 같은 날 자료가 없으면 None."""
    import time as _t
    from email.utils import parsedate_to_datetime
    kind = BEA_NAMES[it["name"]]
    et = it["kst"].astimezone(econcal.ET).date()
    feed = get_text(BEA_RSS)
    for block in re.findall(r"<item>(.*?)</item>", feed or "", flags=re.S):
        ttl = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", block, flags=re.S)
        link = re.search(r"<link>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</link>", block, flags=re.S)
        pub = re.search(r"<pubDate>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</pubDate>", block, flags=re.S)
        if not (ttl and link and pub) or not BEA_TITLE[kind].search(ttl.group(1)):
            continue
        try:
            if parsedate_to_datetime(pub.group(1).strip()).astimezone(econcal.ET).date() != et:
                continue
        except (TypeError, ValueError):
            continue
        values = bea_values(it["name"], re.sub(r"<[^>]+>", " ", get_text(link.group(1).strip()) or ""))
        if values:
            return {"source": "BEA", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
                    "seen_ts": _t.time(), "summary": "", "values": values,
                    "title": f"BEA {ttl.group(1).strip()[:40]} " + " ".join(f"{k} {v}" for k, v in values.items())}
    return None


# ---------- 한국은행 (기준금리 결정) ----------
BOK_LIST = "https://www.bok.or.kr/portal/bbs/B0000245/list.do?menuNo=200761"     # 통화정책방향 (응답 형식은 서버에서 확인 필요)
BOK_RX = [re.compile(r"(\d\.\d{2})\s?%에서\s?(\d\.\d{2})\s?%로"),                 # 'x%에서 y%로' → y
          re.compile(r"기준금리를\s*현\s*수준\s*\(?\s*(\d\.\d{2})\s?%\s*\)?\s*(?:에서|으로)\s*유지")]


def bok_rate(text: str) -> str | None:
    t = re.sub(r"\s+", " ", text)
    m = BOK_RX[0].search(t)
    if m and "기준금리" in t[max(0, m.start() - 60): m.end()]:
        return f"{float(m.group(2)):.2f}%"
    m = BOK_RX[1].search(t)
    return f"{float(m.group(1)):.2f}%" if m else None


def bok_source(it: dict, get_text) -> dict | None:
    import time as _t
    html = get_text(BOK_LIST)
    d = it["kst"].date()
    # 오늘 날짜의 '통화정책방향' 글
    m = re.search(r'href="([^"]+)"[^>]*>[^<]*통화정책방향[^<]*</a>.{0,400}?' + re.escape(f"{d:%Y.%m.%d}"), html, re.S)
    if not m:
        return None
    url = m.group(1) if m.group(1).startswith("http") else "https://www.bok.or.kr" + m.group(1)
    v = bok_rate(re.sub(r"<[^>]+>", " ", get_text(url)))
    if not v:
        return None
    return {"source": "한국은행", "official": True, "indicator": it["name"], "published_ts": it["kst"].timestamp(),
            "seen_ts": _t.time(), "summary": "", "values": {"": v}, "title": f"한국은행 기준금리 {v}"}


def _fed_source(it: dict, rng: tuple[float, float], ts: float) -> dict:
    import time as _t
    return {"source": "연준 성명", "official": True, "indicator": it["name"], "published_ts": ts, "seen_ts": _t.time(),
            "summary": "", "title": f"FOMC 기준금리 {rng[0]:.2f}~{rng[1]:.2f}%", "values": {"": f"{rng[1]:.2f}%"}}


def correction(sent_group: list[dict], fresh: list[dict], ff_rows: list[dict]) -> str:
    """보낸 값과 다시 받은 나스닥 값이 다르면 정정 초안 본문, 같으면 ''."""
    fresh_by = {it["name"]: it for it in fresh}
    fixes = []
    for g in sent_group:
        it = fresh_by.get(g["name"])
        if not it:
            continue
        rows, _ = rows_of(it, ff_rows)
        k = datetime.fromisoformat(g["kst"])
        name = name_with_period(INDICATORS[g["name"]][0], k)
        for old, new in zip(g["rows"], rows):
            if new["actual"] and old["actual"] != new["actual"]:
                lab = f"({old['label']})" if old["label"] else ""
                fixes.append(f"• {name}{lab}: {new['actual']} (앞서 {old['actual']}로 잘못 전함)")
    return "🔁 정정\n" + "\n".join(fixes) if fixes else ""


def replay(settings, when: str, get=None, ff_fetch=None, search=None, bars_of=None, all_tiers: bool = True) -> str:
    """그 시각 발표 지표의 ①② 재현 (발송 안 함). 기사는 발표 뒤 wait_minutes 안에 나온 것만 써서
    '그때 자동으로 나갔을까'를 본다. 나스닥 발표치는 지금 받은 값이라 그 시각에 이미 있었는지는 알 수 없음."""
    from .sources import ffcal, yahoo
    c = cfg(settings)
    k = datetime.fromisoformat(when.replace(" ", "T"))
    if k.tzinfo is None:
        k = k.replace(tzinfo=settings.tz)
    group = [it for it in schedule(k + timedelta(minutes=5), get) if it["kst"] == k
             and (all_tiers or tier(it["name"], c))]
    if not group:
        return f"{k:%m/%d %H:%M} 발표 대상 지표 없음 (나스닥 일정)"
    try:
        ff_rows = (ff_fetch or ffcal.fetch)() or []
    except Exception:  # noqa: BLE001
        ff_rows = []
    wait = wait_for(group, c)
    check_at = k + timedelta(minutes=wait)
    age = max(2.0, (datetime.now(k.tzinfo) - k).total_seconds() / 3600 + 1)
    arts = [a for a in articles_for(group, settings, search, age) if (a.get("published_ts") or 0) <= check_at.timestamp()]
    res = evaluate(group, check_at, c, ff_rows, arts)
    ev: dict = {}
    sent_at = None
    for m in range(c["first_check_minutes"], wait + 1):            # 분마다 그때까지 나온 출처로 다시 판정
        t = k + timedelta(minutes=m)
        part = [a for a in arts if (a.get("published_ts") or 0) <= t.timestamp()]
        r = evaluate(group, t, c, ff_rows, part)
        log_check(ev, k, t, r, part)
        if r["ok"]:
            res, sent_at = r, m
            break
    tiers = ", ".join(f"{INDICATORS[i['name']][0]} {tier(i['name'], c) or '대상 아님'}등급" for i in group)
    out = [f"[지표 속보 재현] {k:%m/%d %H:%M} 발표 · {tiers}",
           f"(발표치: 지금 나스닥 값 / 기사: 발표 뒤 {wait}분 안에 나온 {len(arts)}건만 / 발송 안 함"
           f" / {'여러 줄 지표' if multi_row(group) else '한 줄 지표'} 대기 {wait}분)",
           "(주의: 나스닥·공식 출처(BLS·노동부)는 지금 받은 값이라 아래 '잡힌 시각' 0분은 그때 시각이 아님 → 서버 /flashlog 날짜)", "",
           "① " + (f"자동 발송 (발표 뒤 {sent_at}분)" if res["ok"] and sent_at is not None else
                   "자동 발송" if res["ok"] else f"검수 요청으로 전환 ({wait}분까지 G1 미통과)"), res["text"] or "(발표치 없음 → 속보 안 만듦)", "",
           gate_report("검증 게이트", res["gates"]), timeline_text(ev, k),
           f"무음 발송 대상: {'예 (00:00~07:00)' if quiet(k + timedelta(minutes=1), c) else '아니오'}"]
    if any(tier(i["name"], c) == 1 for i in group):
        at = k + timedelta(minutes=c["reaction_minutes"])
        text, missing = reaction_text(group, at, bars_of or (lambda s: yahoo._bars(s, "5d")))
        out += ["", "② " + (text or "시장 반응 값 없음") + (f"\n(못 구한 항목: {', '.join(missing)})" if missing else "")]
    return "\n".join(out)


# ---------- /sourcecheck ----------
SOURCES = [
    ("연준 성명 (RSS)", "FOMC", "https://www.federalreserve.gov/feeds/press_monetary.xml", lambda b: b"<rss" in b[:500]),
    ("BLS API (CPI·고용)", "CPI·고용", "https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000",
     lambda b: b"REQUEST_SUCCEEDED" in b),
    ("미국 노동부 DOL (실업수당 청구)", "실업수당", "https://www.dol.gov/ui/data.pdf", lambda b: b[:5] == b"%PDF-"),
    ("한국은행 (보도자료)", "한국은행 금리", "https://www.bok.or.kr/portal/bbs/B0000245/list.do?menuNo=200761",
     lambda b: "한국은행".encode() in b),
    ("나스닥 경제지표 일정", "전체(1번째 출처)", "https://api.nasdaq.com/api/calendar/economicevents", lambda b: b"data" in b[:200]),
]


def _default_get(url):
    import requests
    return requests.get(url, headers={"User-Agent": "Mozilla/5.0 (kyungbun-bot sourcecheck)", "Accept": "*/*"}, timeout=15)


def source_check(get=None, bls_key: str = "") -> list[dict]:
    """출처마다 응답 여부·HTTP 코드·응답 시간(ms)·내용 확인."""
    import time as _t
    import requests
    get = get or _default_get
    out = []
    for name, use, url, looks_ok in SOURCES:
        t0 = _t.monotonic()
        try:
            if "api.nasdaq.com" in url and get is _default_get:      # 나스닥은 브라우저 헤더·날짜가 있어야 응답
                r = requests.get(url, params={"date": date.today().isoformat()},
                                 headers={**econcal.HEADERS, "Connection": "close"}, timeout=15)
            elif "api.bls.gov" in url and get is _default_get and bls_key:     # 등록 키가 있으면 v2 로 점검
                r = requests.post(BLS_URL_V2, json={"seriesid": ["LNS14000000"], "registrationkey": bls_key},
                                  headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                bls_count(limited=b"threshold" in (r.content or b"").lower())
            else:
                r = get(url)
                if "api.bls.gov" in url and get is _default_get:
                    bls_count(limited=b"threshold" in (r.content or b"").lower())
            ms = int((_t.monotonic() - t0) * 1000)
            body = r.content or b""
            ok = r.status_code == 200 and looks_ok(body)
            out.append({"name": name, "use": use, "ok": ok, "status": r.status_code, "ms": ms,
                        "note": "" if ok else ("내용이 예상과 다름" if r.status_code == 200 else "")})
        except Exception as e:  # noqa: BLE001
            ms = int((_t.monotonic() - t0) * 1000)
            out.append({"name": name, "use": use, "ok": False, "status": None, "ms": ms, "note": type(e).__name__})
    return out


def source_check_text(rows: list[dict], now: datetime, bls_key: bool = False) -> str:
    lines = [f"🔌 지표 속보 출처 점검 ({now:%m/%d %H:%M})"]
    u, lim = bls_usage(), BLS_LIMIT[bool(bls_key)]
    for r in rows:
        st = f"HTTP {r['status']}" if r["status"] is not None else "응답 없음"
        lines.append(f"{'✅' if r['ok'] else '❌'} {r['name']} [{r['use']}] - {st}, {r['ms']:,}ms"
                     + (f" ({r['note']})" if r["note"] else ""))
    lines.append(f"📊 BLS 오늘({u['date']} 미국 동부 기준) 요청 {u['count']}회 / 한도 {lim}회 "
                 f"({'등록 키' if bls_key else '키 없음'}) · 남은 횟수 약 {max(lim - u['count'], 0)}회"
                 + (" · ⚠️ BLS가 한도 초과로 응답함" if u.get("limited") else "")
                 + " (BLS가 남은 횟수를 알려주지 않아 봇이 센 값)")
    lines.append("참고: ❌로 표시된 출처는 쓰지 않고 기사로 확인합니다 (그래도 없으면 자동 발송 안 함).")
    return "\n".join(lines)


def flashlog_text(st: dict, day: date) -> str:
    """/flashlog: 그날 지표 속보 처리 기록 (게이트별 통과 시각, 출처가 잡힌 시각, 발송·무음 여부)."""
    d = (st.get("days") or {}).get(day.isoformat()) or {}
    evs = d.get("events") or {}
    if not evs:
        return f"📒 {day:%m/%d} 지표 속보 기록 없음"
    out = [f"📒 {day:%m/%d} 지표 속보 기록 (자동 발송 {d.get('count', 0)}건)"]
    label = {"sent": "① 자동 발송", "review": "① 검수 요청", "morning": "① 자동 발송 안 함 → 아침 브리핑"}
    for key, ev in sorted(evs.items()):
        k = datetime.fromisoformat(key)
        out.append(f"\n[{k:%m/%d %H:%M} 발표] {label.get(ev.get('first'), '① 처리 전')}"
                   + (f" ({datetime.fromisoformat(ev['sent_at']):%H:%M:%S}, {'무음' if ev.get('silent') else '알림'})"
                      if ev.get("sent_at") else "") + (f" - {ev['reason']}" if ev.get("reason") else ""))
        out.append(timeline_text(ev, k))
        rx = ev.get("reaction")
        if rx:
            out.append(f"② {'자동 발송' if rx.get('ok') else '① 승인 대기로 보류' if rx.get('held') else '① 승인 때 함께 발송' if rx.get('sent') else '자동 발송 안 함'} ({datetime.fromisoformat(rx['at']):%H:%M}, "
                       f"{'무음' if rx.get('silent') else '알림'})")
        if ev.get("correction"):
            out.append("🔁 정정 초안 만듦")
    return "\n".join(out)


G1_CONFIRM = "두 번째 출처 없음 (G1 출처 2곳 일치 실패) — 그래도 발송?"


def g1_failed(gates) -> bool:
    """검수 요청 스냅샷의 게이트 [(G, 통과, 설명)] 중 G1 이 실패했나."""
    return any(str(g[0]).startswith("G1") and not g[1] for g in gates or [] if isinstance(g, (list, tuple)) and len(g) >= 2)


def flashlog_report(settings, day: date, st: dict | None = None) -> str:
    """CLI·배포 뒤 점검용 flashlog (읽기만): 그날 기록 + 지금 설정의 속보 대상 등급 (목록에 없는 지표는 '대상 아님')."""
    c = cfg(settings)
    st = st if st is not None else load_state()
    return "\n".join([flashlog_text(st, day), "",
                      "속보 대상 1등급: " + ", ".join(c["tier1"]),
                      "속보 대상 2등급: " + ", ".join(c["tier2"]),
                      "(두 목록에 없는 지표는 자동 속보 대상 아님 → 기록도 남지 않음)"])


# ---------- ③ 과거 사례 (12/9 결정: 미국 CPI 전년비만, 중앙값, 부합은 생략) ----------
HISTORY_FILE = Path(__file__).with_name("history_cpi_yoy.json")
HISTORY_ITEMS = {"미국 소비자물가지수(CPI)": "전년비"}
HISTORY_MIN = 5
HISTORY_OPPOSITE_MIN = 0.1     # 반대 방향이라고 쓰려면 그 구간 중앙값이 ±0.1% 이상 (±0.03% 같은 보합은 제외)
HISTORY_NOTE = "과거 패턴이 반복된다는 보장은 없습니다."


def history_rows(path: Path | None = None) -> list[dict]:
    return json.loads((path or HISTORY_FILE).read_text(encoding="utf-8"))["rows"]


def _median_of(rows: list[dict], k: str) -> float:
    import statistics
    return statistics.median(r[k] for r in rows if r.get(k) is not None)


HISTORY_RECENT = 2022             # 12/9 결정: 2022년 이후를 첫 줄로 (그 전과 반응이 달라짐)
HISTORY_EARLY = (2019, 2021)


def _group(rows: list[dict], surprise: str, a: int, b: int = 9999) -> dict | None:
    """그 결과가 나온 발표일 중 a~b년: 표본·상승/하락·중앙값 (5회 미만이면 None)."""
    g = [r for r in rows if r.get("s") == surprise and r.get("spx") is not None and a <= int(r["day"][:4]) <= b]
    if len(g) < HISTORY_MIN:
        return None
    return {"n": len(g), "up": sum(r["spx"] > 0 for r in g), "down": sum(r["spx"] < 0 for r in g),
            "spx": _median_of(g, "spx"), "ndx": _median_of(g, "ndx"), "tnx": _median_of(g, "tnx"),
            "since": min(r["day"] for r in g)[:4]}


def history_text(surprise: str, rows: list[dict] | None = None) -> str:
    """③ 문구 (12/9 결정 형식). 부합·표본 부족이면 ''.
    📊 과거 사례: CPI 전년비 예상 상회
    2022년 이후 19회: 발표일 S&P500 상승 4회 / 하락 15회 (중앙값 -0.40%) · 10년물 중앙값 +5.1bp
    2019년 이후 전체 37회: 상승 16회 / 하락 21회 (중앙값 -0.16%)
    (2019~2021년이 실제로 반대 방향일 때만) 물가 걱정이 적었던 2019~2021년에는 반대로 오르는 경우가 많았습니다.
    과거 패턴이 반복된다는 보장은 없습니다."""
    if surprise not in ("상회", "하회"):
        return ""
    rows = rows if rows is not None else history_rows()
    recent, whole = _group(rows, surprise, HISTORY_RECENT), _group(rows, surprise, 0)
    early = _group(rows, surprise, *HISTORY_EARLY)
    if not whole:
        return ""
    lines = [f"📊 과거 사례: CPI 전년비 예상 {surprise}"]
    if recent:
        lines.append(f"{HISTORY_RECENT}년 이후 {recent['n']}회: 발표일 S&P500 상승 {recent['up']}회 / 하락 {recent['down']}회 "
                     f"(중앙값 {recent['spx']:+.2f}%) · 10년물 중앙값 {recent['tnx']:+.1f}bp")
    lines.append(f"{whole['since']}년 이후 전체 {whole['n']}회: 상승 {whole['up']}회 / 하락 {whole['down']}회 "
                 f"(중앙값 {whole['spx']:+.2f}%)")
    if recent and early and _opposite(recent, early):
        word = "오르는" if early["up"] > early["down"] else "내리는"
        lines.append(f"물가 걱정이 적었던 {HISTORY_EARLY[0]}~{HISTORY_EARLY[1]}년에는 반대로 {word} 경우가 많았습니다.")
    lines.append(HISTORY_NOTE)
    return "\n".join(lines)


def _opposite(recent: dict, early: dict) -> bool:
    """2019~2021 이 실제로 반대 방향: 상승/하락 다수 쪽이 반대이고, 중앙값 부호도 반대이며 ±0.1% 이상."""
    def side(g):
        return 1 if g["up"] > g["down"] else -1 if g["down"] > g["up"] else 0
    return (side(recent) * side(early) == -1 and (recent["spx"] > 0) != (early["spx"] > 0)
            and abs(early["spx"]) >= HISTORY_OPPOSITE_MIN)


def history_for(sent_rows: list[dict]) -> tuple[str, str]:
    """① 행에서 ③ 대상(미국 CPI 전년비)의 결과 → (본문, 결과). 대상 아님·부합이면 본문 ''."""
    for g in sent_rows or []:
        label = HISTORY_ITEMS.get(g.get("name"))
        if not label:
            continue
        for r in g.get("rows") or []:
            res = str(r.get("surprise") or "").replace("예상", "").strip()      # '예상 상회' → '상회'
            if r.get("label") == label and r.get("actual") and res:
                return history_text(res), res
    return "", ""
