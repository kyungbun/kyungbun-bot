"""'경분이 한마디'를 매일 다르게 쓰기 위한 최근 문장 기록 (data/recent_remarks.json).

- AI가 쓸 때: 최근 문장 목록을 같이 보내 같은 말·같은 구조를 반복하지 않게 합니다.
- AI 없이 쓸 때: 아래 문장 모음에서 최근에 안 쓴 것을 고릅니다.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

from . import phrases
from .config import DATA_DIR

FILE = DATA_DIR / "recent_remarks.json"
FILE_US = DATA_DIR / "recent_remarks_us.json"      # 미국 채널 한마디 (국내 기록과 섞지 않음, 2026-12-19)


def file_for(kind: str | None) -> Path:
    from .config import market_of
    return FILE_US if market_of(kind or "") == "us" else FILE
KEEP = 30
MARK = "경분이 한마디:"

# AI 없이 쓸 때 쓰는 문장 모음 (비상용). 12/13 톤 원칙: 독자 감정 짐작·행동 권유 없이, 시장을 보는 관점만.
# 분위기별 감정 공식(하락=위로, 상승=자제)을 따르지 않도록 같은 성격의 문장을 분위기마다 나눠 둠.
POOL = {
    "down": [
        "하루 등락보다 며칠에 걸친 수급 방향이 더 많은 것을 말해 줄 때가 많습니다.",
        "지수가 같이 빠진 날에도 업종별로 낙폭 차이는 꽤 벌어지곤 합니다.",
        "큰 하락이 나온 날의 거래대금은 다음 며칠 흐름을 읽는 단서가 되기도 합니다.",
        "하락한 날에는 낙폭이 큰 업종과 작은 업종의 간격이 평소보다 벌어지곤 합니다.",
    ],
    "up": [
        "오른 날에도 업종을 나눠 보면 내린 업종이 함께 있는 경우가 많습니다.",
        "상승 폭이 큰 날일수록 외국인과 기관의 방향이 같았는지가 다음 흐름의 단서가 됩니다.",
        "지수 상승이 몇몇 대형주에 몰렸는지 넓게 퍼졌는지는 다음 날 흐름과 자주 연결됩니다.",
        "오른 날에도 거래대금이 줄었다면 그 상승은 다른 의미일 수 있습니다.",
    ],
    "flat": [
        "지수가 제자리여도 그 안에서 업종 간 자금 이동은 계속되고 있을 때가 많습니다.",
        "지수 변동이 작은 날에도 종목별 등락 폭은 크게 벌어지곤 합니다.",
        "보합 마감 아래에서도 외국인과 기관의 순매수 방향은 갈려 있을 수 있습니다.",
        "변동이 작은 날의 수급 기록은 큰 움직임이 나온 날보다 오래 이어지기도 합니다.",
    ],
}

# 미국 채널 비상용 문장 (같은 톤 원칙: 감정 짐작·권유 없이 관점만)
US_POOL = {
    "down": [
        "지수가 함께 밀린 날에도 업종 ETF별 낙폭 차이는 꽤 벌어지곤 합니다.",
        "하락한 날에는 낙폭이 큰 업종과 작은 업종의 간격이 평소보다 벌어지곤 합니다.",
        "대형 기술주 하락이 지수 하락 폭의 큰 몫을 차지하는 날이 적지 않습니다.",
    ],
    "up": [
        "오른 날은 지수보다 상승이 몇 개 업종에 걸쳐 있었는지가 더 오래 남는 정보입니다.",
        "지수 상승이 대형주에 몰렸는지 넓게 퍼졌는지는 러셀2000과 나란히 놓으면 드러나곤 합니다.",
        "지수가 오른 날에도 금리와 달러는 서로 다른 쪽으로 움직이곤 합니다.",
    ],
    "flat": [
        "지수가 제자리여도 업종 ETF 사이의 자금 이동은 계속되고 있을 때가 많습니다.",
        "지수 변동이 작은 날에도 종목별 등락 폭은 크게 벌어지곤 합니다.",
        "변동이 작은 날에도 금리와 달러의 움직임은 다음 흐름의 단서가 되기도 합니다.",
    ],
}

# ---- 한마디 구조 검사 (12/13 P1-3) ----
# 문구 하나를 금지하면 비슷한 말로 바뀌어 나감(12/10 '보셔도 괜찮겠습니다' 금지 뒤 '살펴보셔도/확인하셔도 괜찮겠습니다').
# 그래서 특정 문구 대신 문장 구조를 검사: ① 독자 감정 짐작 ② 행동 권유로 끝맺음 ③ 최근 발송 5개와 같은 끝맺음 패턴.
EMOTION_GUESS = phrases.regex("emotion")          # 목록은 phrases.yaml (모든 줄에 적용)
ADVICE = phrases.regex("advice")

# 12/17 [0]: [F]6(수급과 지수 방향 인과 단정 금지)이 지시문만 있어 '오전 상승은 기관 순매수 +2,087억이 받친 모습' 통과
# [실제: 12/17 10:00 한마디], 12/16 12:30 '…순매수의 차이가 지수 방향을 갈랐습니다' [실제] → 문장 구조로 검사
FLOW_ACTOR = re.compile(r"(?:외국인|기관|개인|기타법인|연기금|금융투자)[^.!?]{0,20}?(?:순매수|순매도|매수|매도|수급)")
INDEX_MOVE = re.compile(r"지수|코스피|코스닥|상승|하락|반등|오름|내림|방향|강세|약세|올랐|내렸|밀렸")
CAUSAL = re.compile(r"받치|받쳐|받쳤|받친|떠받|이끌|이끈|끌어올|끌어내|밀어올|밀어내|갈랐|가른|가르|견인|때문|덕분|탓|힘입|좌우|결정지|"
                    r"짓눌|눌렀|발목|버팀목|원동력|동력")
# 12/17 [G]5: 기간이 다른 누적을 '같은 기간'으로 묶음 [실제: 12/17 마감 '외국인 9거래일 … 같은 기간 기관은 4거래일']
SAME_PERIOD = re.compile(r"같은\s?기간|동기간|그\s?기간\s?동안")


# 12/18 [H5](a): 지시문 규칙을 문장에 억지로 붙인 흔적 [실제: 12/18 10:00 '두 주체의 방향은 같습니다(기간은 서로 다름)',
# 12/18 12:30 '…오전 지수가 +0.30%에 머문 숫자와 같은 시간에 나타났습니다'] → 검증 실패
RULE_LEAK = phrases.regex("rule_leak")
# 12/18 [H5](b): 같은 비교 틀 반복 [실제: 12/17·12/18 아침 연속 '반도체지수 상승률이 OO의 N배']
FRAMES = {"N배 비교": r"\d+(?:\.\d+)?\s?배", "차이 금액": r"차이(?:는|가)\s?(?:약\s?)?[\d,]+",
          "N거래일 연속": r"\d+\s?거래일\s?(?:연속|째)|\d+\s?거래일째", "처음·만에": r"만에\s|처음", "보다 큰·작은": r"보다\s?(?:크|작|많|적|높|낮)",
          "비중·몇 분의": r"비중|분의\s?\d|절반",
          # 2027-01-01 [B]: 사실 후보(facts.py) 유형도 같은 표로 판단 [실제: 12/29·12/30·12/31 미국 프리뷰 '프리마켓 시세를 확인한 종목 중 … 방향이 갈립니다']
          "방향 반대": r"방향이\s?반대|반대\s?방향|방향이\s?갈|엇갈|갈렸|갈립", "몇 개 중": r"(?:종목|업종|지수|\d개)\s?(?:가운데|중)(?=\s|에)|\d종목\s모두",
          "같은 시각": r"같은\s?시각|동시", "주간 등락": r"이번\s?주\s?[🔺🔽]?[+-]?\d+\.\d+%|이번\s?주\s?등락률", "주간 합계": r"이번\s?주[^.]{0,12}합계",
          "두 시장 수급": r"코스피에서[^.]{0,30}코스닥에서", "개장까지": r"개장[^.]{0,12}\s전|개장보다", "연속 뒤 전환": r"(?:이어진|연속)[^.]{0,20}(?:바뀌|전환|돌아)"}
FRAME_LOOKBACK = 3


# 2027-01-01 [B]4: 한마디엔 인과 연결어를 쓰지 않음 (사실 후보에 '원인' 유형이 없음). 수급·지수 낱말이 없어도 잡는다
CAUSE_ANY = re.compile(r"때문|덕분|탓(?:에|으로|입)|힘입|여파로|영향(?:으로|을\s?(?:받|준|주|미))|반영(?:된|한|돼|되어|하며|하면)|받치|받쳐|받쳤|받친|떠받|이끌|이끈|"
                       r"끌어올|끌어내|밀어올|갈랐|가른|좌우|견인|주도(?:한|했|하)|결정지|짓눌|버팀목|원동력|발목")
# [B]·[C]1: 앞일을 흐리게 덧붙이는 전망 꼬리 [실제: 12/15 10:00 첫 문장 '이후 수급에 따라 달라질 수 있습니다']
FORECAST_TAIL = phrases.regex("forecast_tail")
# 지수 이름 없이 성격만 맞댄 비교 [실제: 12/29 07:18 '대형주와 중소형주 사이 흐름이 달랐고']
CAP_ONLY = re.compile(r"대형주[^.\n]{0,8}중소형주|중소형주[^.\n]{0,8}대형주")
CAP_NAMES = re.compile(r"S&P\s?500|다우|나스닥|러셀|코스닥|코스피")


def rule_leak(remark: str) -> str:
    m = RULE_LEAK.search(remark)
    return m.group(0) if m else ""


def frames(remark: str) -> set[str]:
    return {k for k, rx in FRAMES.items() if re.search(rx, remark)}


def frame_repeat(remark: str, recent: list[str] | None) -> list[str]:
    """최근 3개 한마디와 같은 비교 틀 (경고만)."""
    mine = frames(remark)
    hit = sorted({f for r in (recent or [])[-FRAME_LOOKBACK:] if r != remark for f in frames(r) & mine})
    return [f"틀 반복: '{'·'.join(hit)}' 비교가 최근 {FRAME_LOOKBACK}개 한마디 안에 있음"] if hit else []


def flow_cause(s: str) -> str:
    """수급 숫자·주체와 지수 방향을 인과로 잇는 문장이면 그 인과 낱말."""
    if FLOW_ACTOR.search(s) and INDEX_MOVE.search(s):
        m = CAUSAL.search(s)
        return m.group(0) if m else ""
    return ""


def same_period_mismatch(remark: str) -> str:
    """'같은 기간'이라 하면서 서로 다른 N거래일·N일이 함께 나오면 그 숫자들."""
    if not SAME_PERIOD.search(remark):
        return ""
    ns = sorted(set(re.findall(r"(\d+)\s?(?:거래일|영업일|일\s?연속|일째)", remark)), key=int)
    return "·".join(ns) if len(ns) > 1 else ""


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def ending_pattern(text: str) -> str:
    """끝맺음 패턴: 마지막 문장의 끝 어절 + 그 앞 어절의 끝 두 글자 ('살펴보셔도 괜찮겠습니다' → '셔도 괜찮겠습니다')."""
    sents = _sentences(text)
    if not sents:
        return ""
    words = re.sub(r"[.!?…~\s]+$", "", sents[-1]).split()
    if not words:
        return ""
    return (words[-2][-2:] + " " if len(words) > 1 else "") + words[-1]


def tone_problems(remark: str, recent_sent: list[str] | None = None) -> list[str]:
    """한마디 구조 문제 목록 (비면 통과). recent_sent: 최근 발송 한마디 (최대 5개, 지금 것은 빼고)."""
    out = []
    for s in _sentences(remark):
        m = EMOTION_GUESS.search(s)
        if m:
            out.append(f"감정 짐작: '{m.group(0)}' (독자 마음·기분을 짐작하지 않음)")
            break
    for s in _sentences(remark):
        m = ADVICE.search(s)
        if m:
            out.append(f"권유 어미: '{m.group(0).strip()}' (행동 권유로 끝내지 않음)")
            break
    for s in _sentences(remark):
        w = flow_cause(s)
        if w:
            out.append(f"수급 인과 단정: '{w}' (주체별 순매수·순매도와 지수 방향을 원인·결과로 잇지 않음)")
            break
    else:
        if m := CAUSE_ANY.search(remark):
            out.append(f"인과 연결어: '{m.group(0)}' (한마디는 사실만, 원인·결과로 잇지 않음)")
    if m := FORECAST_TAIL.search(remark):
        out.append(f"전망 꼬리: '{m.group(0)}'")
    if any(CAP_ONLY.search(s) and not CAP_NAMES.search(s) for s in _sentences(remark)):
        out.append("지수 성격만 비교: 어느 지수인지 이름 없음 (대형주·중소형주)")
    leak = rule_leak(remark)
    if leak:
        out.append(f"규칙 문구 새어 나옴: '{leak}' (지시문 규칙을 문장·괄호에 붙이지 않음)")
    ns = same_period_mismatch(remark)
    if ns:
        out.append(f"기간 혼동: 서로 다른 기간({ns})을 '같은 기간'으로 묶음")
    out += same_ending(remark, recent_sent)
    return out


def same_ending(remark: str, recent_sent: list[str] | None = None) -> list[str]:
    """최근 발송 5개와 같은 끝맺음 (12/14 결정: 검증 실패 아닌 검수 경고, 1주 관찰)."""
    pat = ending_pattern(remark)
    same = [r for r in (recent_sent or [])[-5:] if r != remark and pat and ending_pattern(r) == pat]
    return [f"최근 발송 한마디와 같은 끝맺음 '{pat}' ({len(same)}개)"] if same else []


def sent_recent(n: int = 5, drafts_file: Path | None = None, market: str = "kr", before: str = "") -> list[str]:
    """최근 채널 발송본(published) 한마디 n개 (오래된 것부터). market: 같은 채널(국내/미국) 발송본만.
    before: 'YYYY-MM-DDTHH:MM' 보다 앞서 만든 것만 (지난 날짜 재현)."""
    from datetime import date, timedelta

    from .config import market_of
    day = date.fromisoformat(before[:10]) if before else date.today()
    rows = sent_between(day - timedelta(days=30), day + timedelta(days=1), drafts_file)
    return [r["remark"] for r in rows if market_of(r.get("kind", "")) == market
            and (not before or str(r["created_at"])[:16] < before)][-n:]


def recent(n: int = 14, path: Path | None = None) -> list[str]:
    path = path or FILE
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))[-n:]
    except (ValueError, OSError):
        return []


def add(text: str, path: Path | None = None) -> None:
    if not text:
        return
    from .state import readonly
    if readonly():
        return
    path = path or FILE
    items = [t for t in recent(KEEP, path) if t != text] + [text]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items[-KEEP:], ensure_ascii=False, indent=1), encoding="utf-8")


def extract(briefing: str) -> str:
    """브리핑 본문에서 '경분이 한마디:' 뒤 문장을 꺼냅니다 (다음 줄로 이어지면 그 줄까지)."""
    m = re.search(rf"{re.escape(MARK)}\s*(.+?)(?:\n\s*\n|\n⚠️|$)", briefing, re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def pick(mood: str, rng: random.Random | None = None, path: Path | None = None, market: str = "kr") -> str:
    """최근에 안 쓴 문장 중 하나 (모두 썼으면 가장 오래전에 쓴 것)."""
    rng = rng or random.Random()
    used = recent(KEEP, path)
    src = US_POOL if market == "us" else POOL
    pool = src.get(mood, src["flat"])
    fresh = [p for p in pool if p not in used]
    if fresh:
        return rng.choice(fresh)
    return min(pool, key=lambda p: used.index(p) if p in used else -1)


def sent_between(start, end, drafts_file: Path | None = None) -> list[dict]:
    """채널로 나간(published) 초안의 한마디 [{date, kind, mood, remark}] (톤 분석용, 읽기만 함, AI·외부 요청 없음)."""
    p = drafts_file or DATA_DIR / "drafts.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return []
    out = []
    for d in raw.values():
        day = str(d.get("created_at", ""))[:10]
        if d.get("status") != "published" or d.get("test") or not (start.isoformat() <= day <= end.isoformat()):
            continue
        r = extract(d.get("text", ""))
        if r:
            body = d.get("text", "").split(MARK)[0]
            out.append({"date": day, "kind": d.get("kind", ""), "mood": d.get("mood", ""), "remark": r,
                        "created_at": d.get("created_at", ""), "body": body})
    return sorted(out, key=lambda x: x["created_at"])


SUBJECTS = re.compile(r"외국인|기관|개인|기타법인|연기금|코스피|코스닥|반도체|삼성전자|SK하이닉스|원/달러|환율|나스닥|S&P500|필라델피아")
FIGURE = re.compile(r"\d+\s?거래일|[+-]?\d[\d,]*(?:\.\d+)?\s?(?:%|억|조|원|bp|포인트)|(?:이틀|사흘|나흘|닷새|엿새|이레|열흘)")


TIME_TOKEN = re.compile(r"\b\d{1,2}:\d{2}\b")
RELATION = re.compile(r"동시|같은\s?시각|같은\s?날|보다|대비|차이|반면|달리|만에|처음|첫\s|엇갈|겹|앞서|뒤따|거꾸로|반대")


def body_overlap(remark: str, body: str) -> list[str]:
    """한마디가 본문을 되풀이만 하나 (관찰용 - 검증·발송엔 안 씀).
    12/16 [F] 기준: 한마디의 숫자가 모두 본문에 있고, 본문에 없는 새 사실(본문에 없는 시각, 비교·관계 표현)이 하나도 없을 때만
    ['외국인 + 6거래일'] (본문 한 줄에 같은 주체와 숫자가 같이 있는 쌍). 12/14 기준은 7개 중 5개가 걸려 너무 잦았음
    [실제: 12/15 17:07 DM, 12/15 마감 '13:31 동시 저점' 같은 새 관점도 걸림]."""
    subs = set(SUBJECTS.findall(remark))
    figs = {re.sub(r"\s", "", f) for f in FIGURE.findall(remark)}
    if not subs or not figs:
        return []
    flat_body = re.sub(r"\s", "", body or "")
    if not all(fg in flat_body for fg in figs):
        return []                                    # 본문에 없는 숫자 = 새 사실
    if any(t not in (body or "") for t in TIME_TOKEN.findall(remark)) or RELATION.search(remark):
        return []                                    # 새 시각·비교·관계
    out = []
    for ln in (body or "").splitlines():
        flat = re.sub(r"\s", "", ln)
        for sj in subs:
            if sj not in ln:
                continue
            for fg in figs:
                if fg in flat and f"{sj} + {fg}" not in out:
                    out.append(f"{sj} + {fg}")
    return out


def check_report(rows: list[dict]) -> str:
    """remarks --check: 실제 발송본 한마디마다 구조 검사 결과 (최근 발송 5개 비교는 그 시점 앞의 발송본으로). AI 없음."""
    dups = 0
    out, caught, warned, kinds = [], 0, 0, {"감정 짐작": 0, "권유 어미": 0, "같은 끝맺음": 0, "수급 인과": 0,
                                            "기간 혼동": 0, "규칙 문구": 0, "인과 연결어": 0,
                                            "전망 꼬리": 0, "지수 성격": 0, "메타 문장": 0, "틀 반복": 0}
    pats: dict[str, int] = {}
    for i, r in enumerate(rows):
        probs = tone_problems(r["remark"], [x["remark"] for x in rows[max(0, i - 5):i]])
        probs += [f"메타 문장: {h.text}" for h in phrases.check(r["remark"], ("meta_compare", "level_claim"))]
        probs += frame_repeat(r["remark"], [x["remark"] for x in rows[max(0, i - FRAME_LOOKBACK):i]])
        pat = ending_pattern(r["remark"])
        pats[pat] = pats.get(pat, 0) + 1
        for k in kinds:
            kinds[k] += any(p.startswith(k) or k in p for p in probs)
        fail = [p for p in probs if "같은 끝맺음" not in p and not p.startswith("틀 반복")]   # 같은 끝맺음·틀 반복은 경고(⚠️)
        caught += bool(fail)
        warned += bool(probs) and not fail
        dup = body_overlap(r["remark"], r.get("body", ""))
        dups += bool(dup)
        out.append(f"{'❌' if fail else '⚠️' if probs else '✅'} {r['date']} {r['kind']}: {r['remark']}"
                   + "".join(f"\n    - {p}" for p in probs)
                   + (f"\n    - 본문 중복 의심(관찰용, 검증 아님): {', '.join(dup)}" if dup else ""))
    top = sorted(pats.items(), key=lambda x: -x[1])[:5]
    head = (f"[구조 검사] {len(rows)}개 중 {caught}개 걸림(검증 실패) · 경고만 {warned}개 · "
            + " · ".join(f"{k} {v}" for k, v in kinds.items())
            + f" · 본문 중복 의심 {dups}"
            + "\n[끝맺음 패턴 상위] " + " · ".join(f"'{p}' {n}" for p, n in top))
    return head + "\n" + "\n".join(out)
