"""블로그 '국내 기업' 주간 공시 (2026-12-27): DART 목록(유형 B 주요사항·I 거래소공시) → 고르기 → 원문에서 핵심 숫자.

원문 양식은 회사마다 조금씩 달라서, 정해진 이름표(계약금액(원) 등) 바로 뒤 숫자만 읽고 못 찾으면 '핵심 숫자 확인 못 함'으로 둔다.
오류 메시지에 인증키가 든 주소가 섞이지 않게 예외는 종류 이름만 남긴다.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests

from .sources import dart, get_json, naver, req_timeout, to_float

DOC_URL = "https://opendart.fss.or.kr/api/document.xml"
TYPES = (("자사주 소각", r"주식\s?소각\s?결정"), ("자사주 취득", r"자기주식\s?취득(?:신탁계약\s?체결)?\s?결정"), ("유상증자", r"유상증자\s?결정|유무상증자\s?결정"),
         ("공급계약", r"단일판매ㆍ?·?\s?공급계약\s?체결"), ("잠정실적", r"영업\s?\(잠정\)\s?실적"), ("합병·분할", r"회사\s?(?:합병|분할(?:합병)?)\s?결정"))
TYPE_HELP = {
    "자사주 소각": "자사주 소각은 회사가 가진 자기 주식을 없애는 일이에요. 남은 주식 한 주의 몫이 커져요.",
    "자사주 취득": "자사주 취득은 회사가 자기 주식을 시장에서 사들이는 일이에요. 나중에 없앨지 보관할지도 함께 봐야 해요.",
    "유상증자": "유상증자는 새 주식을 팔아 돈을 모으는 일이에요. 주식 수가 늘어서 기존 주주의 몫은 줄 수 있어요.",
    "공급계약": "공급계약은 물건이나 서비스를 팔기로 한 약속이에요. 계약 금액이 지난해 매출에 견줘 얼마나 큰지 봐야 해요.",
    "잠정실적": "잠정실적은 확정 전에 먼저 알리는 성적표예요. 나중에 숫자가 조금 바뀔 수 있어요.",
    "합병·분할": "합병은 회사를 합치는 일, 분할은 나누는 일이에요. 주식을 어떤 비율로 바꿔 주는지가 핵심이에요."}
MAX_ITEMS, MAX_PAGES, MAX_CANDIDATES, TOP_CAP = 10, 30, 80, 100
MOVE_PCT = 5.0


def type_of(title: str) -> str:
    t = re.sub(r"\s+", " ", title)
    if "자회사" in t or "첨부" in t or "처분" in t or "해지" in t:
        return ""
    return next((k for k, rx in TYPES if re.search(rx, t)), "")


def _list(key: str, **params) -> dict:
    try:
        data = get_json(dart.URL, params={"crtfc_key": key, "page_count": 100, **params})
    except Exception as e:  # noqa: BLE001 - 주소(인증키)가 든 메시지를 남기지 않음
        raise RuntimeError(f"DART 접속 실패({type(e).__name__})") from None
    if data.get("status") not in ("000", "013"):
        raise RuntimeError(f"DART status {data.get('status')}: {data.get('message')}")
    return data


def week_list(key: str, start: date, end: date) -> list[dict]:
    out = []
    for cls in ("Y", "K"):
        for ty in ("B", "I"):
            for page in range(1, MAX_PAGES + 1):
                d = _list(key, bgn_de=f"{start:%Y%m%d}", end_de=f"{end:%Y%m%d}", corp_cls=cls, pblntf_ty=ty, page_no=page)
                out += d.get("list") or []
                if page >= int(d.get("total_page") or 1):
                    break
    return out


def document(key: str, no: str) -> str:
    try:
        r = requests.get(DOC_URL, params={"crtfc_key": key, "rcept_no": no}, timeout=req_timeout())
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            info = max(z.infolist(), key=lambda i: i.file_size)
            if info.file_size > 20_000_000:
                raise ValueError("원문이 너무 큼")
            raw = z.read(info)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"DART 원문 실패({type(e).__name__})") from None
    for enc in ("utf-8", "euc-kr"):
        try:
            return plain(raw.decode(enc))
        except UnicodeDecodeError:
            continue
    return plain(raw.decode("utf-8", "replace"))


def plain(doc: str) -> str:
    doc = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", doc)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", doc))).strip()


N = r"(-?\d[\d,]*(?:\.\d+)?)"


def _after(text: str, label: str, gap: int = 25) -> float | None:
    m = re.search(label + r"[^\d\-]{0,%d}" % gap + N, text)
    return to_float(m[1]) if m else None


def won_text(won: float) -> str:
    """원 → '1조 2,345억원' (억 미만은 만원 단위로)."""
    from .closingctx import fmt_eok
    if abs(won) < 1e8:
        return f"{round(won / 1e4):,}만원"
    return fmt_eok(won / 1e8).lstrip("+") + "원"


def _won(name: str, won: float | None) -> list[dict]:
    return [{"name": name, "text": won_text(won), "won": won}] if won else []


def _earning(text: str, label: str, unit: float) -> list[dict]:
    """'매출액 당해실적 당기 전기 전기대비% (흑자적자전환) 전년동기 전년동기대비% …' → 당기 금액과 전년 동기 대비(다시 계산해 표의 값과 맞을 때만)."""
    m = re.search(label + r"\s*당해\s?실적\s*((?:(?:-?\d[\d,]*(?:\.\d+)?%?|-|흑자전환|적자전환|적자지속|흑자지속)\s*){3,9})", text)
    if not m:
        return []
    toks = m[1].split()
    nums = [to_float(t.rstrip("%")) if re.search(r"\d", t) else None for t in toks]
    if nums[0] is None:
        return []
    name = "매출" if "매출" in label else "영업이익"
    out = _won(name, nums[0] * unit)
    for i in range(3, len(nums) - 1):
        base, pct = nums[i], nums[i + 1]
        if base and base > 0 and pct is not None and abs((nums[0] / base - 1) * 100 - pct) <= 0.6:
            out.append({"name": f"{name} 전년 대비", "text": f"{pct:+.1f}%", "pct_args": [nums[0], base]})
            break
    return out


def facts(kind: str, text: str) -> list[dict]:
    """[{name, text, won?}] 공시 종류별 핵심 숫자."""
    if kind == "공급계약":
        out = _won("계약금액", _after(text, r"계약금액\s?(?:총액)?\s?\(원\)"))
        r = _after(text, r"매출액\s?대비\s?\(%\)")
        return out + ([{"name": "최근 매출액 대비", "text": f"{r:g}%"}] if r is not None else [])
    if kind == "자사주 취득":
        return _won("취득 예정 금액", _after(text, r"취득예정금액\s?\(원\)\s*(?:보통주식)?") or _after(text, r"계약금액\s?\(원\)"))
    if kind == "자사주 소각":
        return _won("소각 예정 금액", _after(text, r"소각예정금액\s?\(원\)"))
    if kind == "유상증자":
        n = _after(text, r"신주의\s?종류와\s?수\s*보통주식?\s?\(주\)")
        return [{"name": "새로 찍는 보통주", "text": f"{n:,.0f}주"}] if n else []
    if kind == "잠정실적":
        u = re.search(r"단위\s?:\s?(백만원|억원|천원|원)", text)
        unit = {"백만원": 1e6, "억원": 1e8, "천원": 1e3, "원": 1.0}.get(u[1] if u else "")
        return _earning(text, "매출액", unit) + _earning(text, "영업이익", unit) if unit else []
    m = re.search(r"(?:합병|분할)\s?비율\s*([^.가-힣]{0,20}\d[\d.,]*\s?:\s?\d[\d.,]*)", text)
    return [{"name": "비율", "text": m[1].strip()}] if m else []


def day_moves(code: str) -> dict[str, float]:
    rows = get_json(f"{naver.BASE}/stock/{code}/price", params={"pageSize": 10, "page": 1})
    return {str(r.get("localTradedAt"))[:10]: to_float(r.get("fluctuationsRatio")) for r in rows or []}


def collect(settings, start: date, end: date) -> tuple[list[dict], list[str]]:
    key, missing, cands = settings.dart_api_key, [], {}
    for r in week_list(key, start, end):
        kind = type_of(r.get("report_nm", ""))
        if kind and r.get("stock_code", "").strip():
            cands[(r["corp_code"], kind)] = {**r, "type": kind}               # 같은 회사·종류면 뒤(정정 포함) 것 하나
    try:
        caps = {r["code"]: i for m in ("KOSPI", "KOSDAQ") for i, r in enumerate(naver.ranking("marketValue", m, TOP_CAP))}
    except Exception as e:  # noqa: BLE001
        caps = {}
        missing.append(f"시가총액 순위를 받지 못함({type(e).__name__}) → 등락률로만 고름")
    rows = sorted(cands.values(), key=lambda r: (caps.get(r["stock_code"], 999), -int(r["rcept_no"])))
    if len(rows) > MAX_CANDIDATES:
        missing.append(f"조건에 맞는 공시 {len(rows)}건 중 {MAX_CANDIDATES}건만 당일 등락을 확인함")
        rows = rows[:MAX_CANDIDATES]

    def move(r):
        d = r["rcept_dt"]
        try:
            return day_moves(r["stock_code"]).get(f"{d[:4]}-{d[4:6]}-{d[6:]}")
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(4) as ex:
        for r, mv in zip(rows, ex.map(move, rows)):
            r["move"] = mv
    pri = [r for r in rows if r["stock_code"] in caps or abs(r["move"] or 0) >= MOVE_PCT]
    rest = [r for r in rows if r not in pri]
    out = []
    for r in (pri + rest)[:MAX_ITEMS]:
        try:
            got = facts(r["type"], document(key, r["rcept_no"]))
        except RuntimeError as e:
            got = []
            missing.append(f"{r['corp_name']} {e}")
        d = r["rcept_dt"]
        out.append({"company": r["corp_name"], "corp_code": r["corp_code"], "code": r["stock_code"], "no": r["rcept_no"], "type": r["type"],
                    "title": " ".join(r["report_nm"].split()), "date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "move": r["move"], "facts": got,
                    "link": dart.VIEW.format(no=r["rcept_no"])})
        if not got:
            missing.append(f"{r['corp_name']} {r['type']}: 원문에서 핵심 숫자 확인 못 함")
    return out, missing


def line(i: dict) -> str:
    from .blog import short
    nums = " · ".join(f"{f['name']} {f['text']}" for f in i["facts"]) or "핵심 숫자는 원문에서 확인해 주세요"
    mv = f" · 당일 주가 {i['move']:+.2f}%" if i.get("move") is not None else ""
    return f"{i['company']} ({short(date.fromisoformat(i['date']))} 접수) {i['title']} - {nums}{mv}"


def refetch(key: str, i: dict) -> dict | None:
    """접수번호로 목록을 다시 받아 그 행을 돌려줌 (검증용)."""
    day = i["date"].replace("-", "")
    d = _list(key, corp_code=i["corp_code"], bgn_de=day, end_de=day, page_no=1)
    return next((r for r in d.get("list") or [] if r.get("rcept_no") == i["no"]), None)
