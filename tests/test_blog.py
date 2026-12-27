"""네이버 블로그 초안·교차검증 (2026-12-27).

지수·환율·수급·미국 종가 [실제: tests/fixtures/blog_market_202612.json, 네이버·야후 2026-12-27 조회]. 발송본 원문은 저장소에 없어 실제 값을
운영 코드로 발송본 형식에 넣은 글을 쓴다(tests/blog_material.py). 특징주·일정·AI 응답 문장은 [임의]. 모두 모의 테스트.
"""
import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.test_bot_flow import ADMIN, CHANNEL, FakeBot, botmod, make_settings, update_for
from tests.test_bot_flow import setup  # noqa: F401

from tests import blog_material as B
from kyungbun import blog, blog_bot, blog_check, blog_dart, config, flash, postcheck, usage

D24, NOW = date(2026, 12, 24), datetime(2026, 12, 27, 21, 0, tzinfo=B.KST)
DAYS = [date(2026, 12, d) for d in (18, 21, 22, 23, 24)]

FIRST = ("kr_close", "weekly", "calendar", "release")


@pytest.fixture
def s():
    st = config.load_settings()
    st.extra_holidays = B.HOL
    kinds = {k: {**v, "enabled": k in FIRST} for k, v in st.raw["blog"]["kinds"].items()}       # 운영 설정은 꺼짐: 켰을 때의 동작을 시험
    st.raw = {**st.raw, "blog": {**st.raw["blog"], "enabled": True, "kinds": kinds}}
    B.save_states()
    rows = [B.draft("closing", d, B.closing(d)) for d in DAYS]
    rows += [B.draft("morning", d, B.morning(d), "07:50") for d in DAYS[2:]]
    B.write_drafts(blog.DRAFTS, rows)
    return st


def gen(s, kind="kr_close", day=D24, writer=None, now=NOW, deps=None, **kw):
    return blog.generate(kind, day, s, writer, now, deps={**B.deps(), **(deps or {})}, **kw)


def marks(r, mark):
    return [c["text"] for c in r["checks"] if c["mark"] == mark]


def test_config_first_stage_on_second_stage_off(s):
    c = blog.cfg(s)
    assert c["enabled"] and [k for k, v in c["kinds"].items() if v["enabled"]] == ["kr_close", "weekly", "calendar", "release"]
    assert {k: v["at"].strftime("%H:%M") for k, v in c["kinds"].items()} == {
        "kr_close": "20:40", "weekly": "11:40", "calendar": "21:40", "release": "07:50", "us_close": "07:40", "kr_corp": "21:00",
        "bigtech": "07:50", "outlook": "15:00"}
    s.raw = {"blog": {"deliver_to": "channel"}}
    with pytest.raises(ValueError):
        blog.cfg(s)


@pytest.mark.parametrize("day,title", [(date(2026, 12, 21), "[국내 마감] 12/21(월) 코스피 +2.72% 5,290.34 마감 | "),
                                       (date(2026, 12, 22), "[국내 마감] 12/22(화) 코스피 -2.21% 5,173.41 마감 | "),
                                       (D24, "[국내 마감] 12/24(목) 코스피 +0.44% 5,246.43 마감 | ")])
def test_kr_close_format(s, day, title):
    r = gen(s, day=day)
    t = r["text"]
    assert t.startswith(title) and not marks(r, "❌"), marks(r, "❌")
    assert not blog.MARKDOWN.search(t) and "**" not in t
    assert blog.PROMO in t and blog.DISCLAIMER in t and "https://t.me/kyungbun_kr" in t
    order = ["📌 오늘의 3줄 요약", "📊 오늘의 성적표", "🔄 아침 신호" if day != DAYS[1] else "📊", "🔥 특징주", "💰 수급", "👀", "🐱 경분이의", "📢 매일", "⚠️ 이 글은", "#경분이네"]
    at = [t.index(x) for x in order if x != "📊"]
    assert at == sorted(at) and f"\n\n\n{blog.SEP}\n\n" in t
    assert blog.file_of(day, "kr_close").read_text(encoding="utf-8") == t and json.loads(blog.file_of(day, "kr_close", "json").read_text(encoding="utf-8"))["checks"]


def test_before_holiday_uses_next_trading_day(s):
    t = gen(s)["text"]
    assert "👀 다음 거래일 12/28(월) 체크포인트" in t and "내일" not in t
    assert "👀 내일 체크포인트" in gen(s, day=date(2026, 12, 22))["text"]


def test_holiday_and_no_post(s):
    with pytest.raises(blog.NoMaterial, match="휴장일이라 국내 마감 초안 없음"):
        gen(s, day=date(2026, 12, 25))
    with pytest.raises(blog.NoMaterial, match="발송본이 없어"):
        gen(s, day=date(2026, 12, 17))
    rows = json.loads(blog.DRAFTS.read_text(encoding="utf-8"))
    for r in rows.values():
        r["status"] = "pending"                    # 승인 안 된 초안은 재료가 아님
    blog.DRAFTS.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(blog.NoMaterial):
        gen(s)


def check_text(s, r, old, new, **deps):
    assert old in r["text"]
    out, _ = blog_check.run(r["mat"], r["text"].replace(old, new, 1), s, NOW, {**B.deps(), **deps})
    return {"checks": out}


@pytest.mark.parametrize("old,new,why", [
    ("오늘도 끝까지", "코스피가 3.33% 뛰었어요. 오늘도 끝까지", "재료에 없는 숫자 '3.33%'"),          # [임의]
    ("오늘도 끝까지", "외국인이 9,999억 팔았어요. 오늘도 끝까지", "재료에 없는 숫자 '9,999억'"),        # [임의]
    ("오늘도 끝까지", "목표는 6,000원이에요. 오늘도 끝까지", "재료에 없는 숫자 '6,000원'"),            # [임의]
    ("오늘도 끝까지", "코스피는 +0.44% 하락했어요. 오늘도 끝까지", "부호와 방향이 다름"),
    ("오늘도 끝까지", "코스닥은 +0.45%예요. 오늘도 끝까지", "재료와 부호가 다름"),
    ("12/24(목)", "12/24(금)", "실제로는 목요일"),
    ("다음 거래일 12/28(월)", "다음 거래일 12/24(목)", "다음 거래일은 12/28(월)"),
    ("오늘도 끝까지", "내일도 장이 열려요. 오늘도 끝까지", "은 휴장일"),
    ("9일 연속 순매수", "8일 연속 순매수", "다시 세면 9일 연속"),
    ("오늘도 끝까지", "지금 매수하세요. 오늘도 끝까지", "권유·단정 표현"),
    ("오늘도 끝까지", "**오늘도** 끝까지", "마크다운"),
    (blog.DISCLAIMER, "", "면책 문구 없음"),
    ("https://t.me/kyungbun_kr", "", "텔레그램 링크 없음"),
])
def test_check_catches(s, old, new, why):
    bad = marks(check_text(s, gen(s), old, new), "❌")
    assert any(why in b for b in bad), bad


def test_wrong_name_is_warned(s):
    r = check_text(s, gen(s), "오늘도 끝까지", "코스닥은 0.44% 움직였어요. 오늘도 끝까지")          # 0.44 는 코스피 값 [실제: 네이버 12/24]
    assert any("다른 이름에" in x for x in marks(r, "⚠️"))


def test_independent_sources(s):
    r = gen(s)
    assert any("코스피 12/24(목) 5,246.43 = 네이버 5,246.43 · 야후 5,246.43" in x for x in marks(r, "✅"))
    assert any("1,340.20" in x and "±3원" in x for x in marks(r, "⚠️"))                  # 네이버 고시와 야후가 실제로 5원 넘게 다름
    assert any("연속 일수·누적 5/5건" in x for x in marks(r, "✅"))
    off = {"naver_index_rows": lambda c, d: {"2026-12-24": {"close": 5300.0, "pct": 1.5}}}      # [임의]
    assert any("≠ 네이버" in x for x in marks(gen(s, deps=off), "❌"))


def test_source_failure_is_unknown_not_fail(s):
    def boom(*a):
        raise RuntimeError("https://x/?crtfc_key=SECRET")
    r = blog.generate("kr_close", D24, s, None, NOW, deps={k: boom for k in blog_check.DEPS})
    assert not marks(r, "❌") and len(marks(r, "❔")) >= 4
    assert "SECRET" not in blog.report_text(r) and "조회 실패" in blog.report_text(r)


def test_final_flows_warning_and_rewrite(s):
    fin = {"KOSPI": {"외국인": -4757.0, "기관": 15421.0, "개인": -11889.0}, "KOSDAQ": {"외국인": 388.0, "기관": -494.0, "개인": 529.0}}   # 외국인 값은 12/21 것 [임의]
    r = gen(s, deps={"naver_flows": lambda c, d: fin[c]})
    assert any("외국인 본문 -3,987억 / 확정 -4,757억" in x for x in marks(r, "⚠️"))
    r2 = gen(s, deps={"naver_flows": lambda c, d: fin[c]}, final_flows=r["mat"]["final_available"])
    assert "외국인 -4,757억" in r2["text"] and "-3,987억" not in r2["text"] and not marks(r2, "❌")
    early = gen(s, now=datetime(2026, 12, 24, 17, 0, tzinfo=B.KST))
    assert any("18:00 이후" in x for x in marks(early, "❔"))


def test_weekly_recalculates(s):
    r = gen(s, "weekly", date(2026, 12, 26))
    t = r["text"]
    assert t.startswith("[주간 시황] 12/21~12/24 코스피 +1.86% | ")                       # 5,246.43 / 5,150.48 [실제: 네이버]
    assert "코스피: 외국인 -1조 9,832억 · 기관 +3조 8,045억 · 개인 -2조 590억" in t and not marks(r, "❌"), marks(r, "❌")
    assert "12/25" not in t and any("(5,246.43 - 5,150.48) ÷ 5,150.48" in x for x in marks(r, "✅"))
    r["mat"]["calcs"][0]["text"] = "🔺+9.99%"                                              # [임의]
    assert any("다시 계산하면" in c["text"] and c["mark"] == "❌" for c in blog_check.run(r["mat"], t, s, NOW, B.deps())[0])


class FakeAI:
    """AI 응답 흉내 [임의]: 자리표시자를 그대로 쓰는 답."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def _ask(self, user, purpose, system=""):
        self.asked.append((user, purpose))
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return a(user) if callable(a) else a


def answer(user, **over):
    import re
    key = re.search(r"\{(L\d+\.\d+)=🔺?\+?0\.44%\}|\{(L\d+\.\d+)=\+0\.44%\}", user)
    k = key[1] or key[2]
    return json.dumps({"hook": "기관이 받친 하루", "intro": f"코스피가 {{{k}}} 올랐어요.", "summary": ["지수는 엇갈렸어요.", "기관이 샀어요.", "환율은 내렸어요."],
                       "flow": "아침 신호처럼 반도체가 힘을 냈어요.", "theme": "", "money": "기관이 사고 개인이 팔았어요.", "expert": "",
                       "checkpoints": ["외국인 수급", "환율", "반도체"], "outro": "푹 쉬세요.", "tags": ["반도체"], **over}, ensure_ascii=False)


def test_ai_slots_and_retry(s):
    w = FakeAI(lambda u: answer(u, intro="코스피가 0.44% 올랐어요."), answer)              # 첫 답은 숫자를 직접 씀 → 다시 물음
    r = gen(s, writer=w)
    assert len(w.asked) == 2 and w.asked[0][1] == "blog_kr_close" and "규칙에 어긋났다" in w.asked[1][0]
    assert "| 기관이 받친 하루\n" in r["text"] and "코스피가 🔺+0.44% 올랐어요." in r["text"] and "#반도체" in r["text"] and not marks(r, "❌")
    r = gen(s, writer=FakeAI("죄송합니다"))
    assert any("비상 초안" in n for n in r["notes"]) and r["text"].startswith("[국내 마감]")
    r = gen(s, writer=FakeAI(lambda u: answer(u, outro="무조건 오를 거예요.")))
    assert "무조건" not in r["text"] and any("뺀 칸" in n for n in r["notes"])


def test_short_and_split(s):
    r = gen(s)
    b = blog.generate("kr_close", D24, s, None, NOW, brief=True, mat=json.loads(json.dumps(r["mat"])), deps=B.deps())
    assert len(b["text"]) < len(r["text"]) and any("짧게: 원래 글의" in n for n in b["notes"]) and "💰 수급" in b["text"] and not marks(b, "❌") and blog.DISCLAIMER in b["text"]
    long = r["text"].replace("• 가나전자", "• 가나전자 " + "긴 설명 " * 700)                  # [임의] 길이만
    parts = blog.split(long)
    assert len(parts) > 1 and all(len(p) <= 3800 for p in parts) and parts[0].startswith(f"[1/{len(parts)}]\n")
    mid = "\n\n\n".join([f"{blog.SEP}\n\n섹션 {i}\n" + "가" * 1500 for i in range(6)])
    for p in blog.split(mid)[1:]:
        assert p.split("\n")[1] == blog.SEP                                               # 섹션 경계에서만 자름
    assert "".join(p.split("\n", 1)[1] for p in blog.split(mid)).count("가") == 9000


def test_calendar_two_sources(s):
    start = date(2026, 12, 28)
    k = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=B.KST)      # noqa: E731
    raw = [{"kst": k(d, h, m), "kst_date": date(2026, 12, d), "name": n, "text": f"{h:02d}:{m:02d} {n}", "priority": 1, "rows": [{}]}       # [임의]
           for d, h, m, n in ((29, 22, 30, "미국 소비자물가(CPI)"), (30, 22, 30, "미국 GDP"), (31, 4, 0, "FOMC 의사록 공개"))]
    raw.append({"kst": None, "kst_date": date(2026, 12, 31), "name": "국내 증시 휴장", "text": "🇰🇷 국내 증시 휴장", "priority": 1, "market_holiday": True})
    row = lambda d, t, n: {"date": f"2026-12-{d}", "time": t, "name": n, "et": ""}      # noqa: E731
    both = [row(29, "22:30", "미국 소비자물가(CPI)"), row(30, "22:30", "미국 GDP")]
    r = blog.generate("calendar", date(2026, 12, 27), s, None, NOW, deps={
        "calendar": lambda a, b: (raw, []) if a == start else 1 / 0, "fomc_days": set,
        "nasdaq_items": lambda a, b: (both + [row(31, "04:00", "FOMC 의사록 공개")], set()),
        "ff_items": lambda a, b: ([both[0], row(30, "22:00", "미국 GDP")], set())})
    assert r["text"].split("\n")[2].startswith("[경제 일정] 12/28~01/03 ") and "🛌 휴장·조기 폐장" in r["text"]
    assert any("미국 GDP" in x and "시각이 다름 (ForexFactory 22:00)" in x for x in marks(r, "❌"))
    assert any("의사록 공개: 나스닥에만 있음" in x for x in marks(r, "⚠️")) and any("1건은 두 출처" in x for x in marks(r, "✅"))
    assert "장바구니 물가" in r["text"] and r["text"].startswith("⚠️ 확인 필요: 1건\n\n")


def test_release_uses_sent_flash_only(s):
    day, at = date(2026, 12, 11), "2026-12-10T22:30:00+09:00"
    ev = {"first": "sent", "text": "🚨 미국 소비자물가(CPI) 발표\n• 전월 대비 +0.2% (예상 +0.3%) → 예상보다 낮음",                 # [임의]
          "sent_rows": [{"name": "미국 소비자물가(CPI)"}], "reaction": {"text": "📊 발표 15분 뒤\n• 나스닥100 선물 +0.50%", "ok": True, "sent": True}}
    flash.STATE_FILE.write_text(json.dumps({"days": {"2026-12-10": {"events": {at: ev}}}}), encoding="utf-8")
    name = next(n for n in flash.INDICATORS if flash.tier(n, flash.cfg(s)) == 1 and "소비자물가" in n)
    ev["sent_rows"][0]["name"] = name
    flash.STATE_FILE.write_text(json.dumps({"days": {"2026-12-10": {"events": {at: ev}}}}), encoding="utf-8")
    r = gen(s, "release", day, now=datetime(2026, 12, 11, 7, 50, tzinfo=B.KST))
    assert r["text"].startswith("[경제 지표] 12/10(목) ") and "나스닥100 선물 +0.50%" in r["text"] and not marks(r, "❌"), marks(r, "❌")
    with pytest.raises(blog.NoMaterial):
        gen(s, "release", day + timedelta(days=1))


def test_us_close_and_outlook_and_bigtech(s, tmp_path):
    us = "\n".join(["☀️ 12/24(목) 경분이 미국장 마감 브리핑", "🙂 간밤 뉴욕증시는 올랐습니다.", "", "🇺🇸 미국 12/23(수) 장 마감", *B.us_rows(date(2026, 12, 23))])
    wk = "🗓 12/27(일) 경분이 주간 브리핑\n🙂 좋은 저녁입니다.\n\n🇺🇸 금요일 미국장\n• S&P500 7,430.93 🔺+0.71%"                        # [실제: 야후 12/24]
    snap = tmp_path / "e.json"
    snap.write_text(json.dumps({"symbol": "NVDA", "actual": 1.5, "earnings": {"name": "엔비디아", "symbol": "NVDA", "et_day": "2026-12-23"}}), encoding="utf-8")   # [임의]
    rows = list(json.loads(blog.DRAFTS.read_text(encoding="utf-8")).values()) + [
        B.draft("us_close", D24, us, "07:30"), B.draft("weekly", date(2026, 12, 27), wk, "21:10"),
        B.draft("us_earn", D24, "🚨 엔비디아 실적\n• EPS 1.50달러 (예상 1.40달러)", "06:20", snapshot_path=str(snap))]                      # [임의]
    B.write_drafts(blog.DRAFTS, rows)
    r = gen(s, "us_close")
    assert r["text"].startswith("[미국 마감] 12/23(수) S&P500 +0.82% 7,378.44 마감 | ") and not marks(r, "❌"), marks(r, "❌")
    with pytest.raises(blog.NoMaterial, match="휴장"):
        gen(s, "us_close", date(2026, 12, 26))
    r = gen(s, "bigtech", deps={"yahoo_eps": lambda *a: (1.3, "2026-10-31"), "nasdaq_eps": lambda x: [{"dateReported": "12/23/2026", "eps": 1.5}]})
    assert r["text"].startswith("[빅테크 실적] 엔비디아 12/23(수) 발표") and any("야후 희석 EPS 1.3" in x for x in marks(r, "⚠️")) and not marks(r, "❌")
    assert any("매출·가이던스" in n for n in r["notes"])
    r = gen(s, "outlook", date(2026, 12, 27), deps={"calendar": lambda a, b: ([], []), "nasdaq_items": lambda a, b: ([], set()), "ff_items": lambda a, b: ([], set())})
    assert r["text"].startswith("[월간 전망] 2026년 12월 결산·1월 전망 | ") and not marks(r, "❌"), marks(r, "❌")
    assert any("월간 등락률을 쓰지 않음" in n or "종가 없음" in n for n in r["notes"])


DOC = "단일판매ㆍ공급계약 체결 계약금액(원) 123,456,000,000 최근매출액(원) 1,000,000,000,000 매출액대비(%) 12.35"            # [임의]
EARN = "단위 : 백만원, % 매출액 당해실적 1,200 1,100 9.1% - 1,000 20.0% - 누계실적 영업이익 당해실적 -50 10 - 적자전환 30 - 적자전환"        # [임의]


def test_dart_parsing_and_check(s):
    f = blog_dart.facts("공급계약", DOC)
    assert [x["text"] for x in f] == ["1,234억원".replace("1,234", "1,235"), "12.35%"]
    e = {x["name"]: x["text"] for x in blog_dart.facts("잠정실적", EARN)}
    assert e["매출"] == "12억원" and e["매출 전년 대비"] == "+20.0%" and "영업이익 전년 대비" not in e
    assert blog_dart.type_of("[기재정정]주요사항보고서(자기주식취득결정)") == "자사주 취득" and not blog_dart.type_of("주요사항보고서(자기주식처분결정)")
    assert blog_dart.type_of("단일판매ㆍ공급계약체결") == "공급계약" and blog_dart.type_of("영업(잠정)실적(공정공시)") == "잠정실적"
    item = {"company": "가나전자", "corp_code": "1", "code": "000010", "no": "20261223000001", "type": "공급계약", "title": "단일판매ㆍ공급계약체결",
            "date": "2026-12-23", "move": 7.1, "facts": f, "link": blog_dart.dart.VIEW.format(no="20261223000001")}                       # [임의]
    good = {"corp_name": "가나전자", "rcept_dt": "20261223", "report_nm": "단일판매ㆍ공급계약체결"}
    s.dart_api_key = "k"
    r = gen(s, "kr_corp", D24, deps={"dart": lambda st, a, b: ([item], []), "dart_item": lambda st, i: good})
    assert r["text"].startswith("[국내 기업] 12/21~12/24 ") and item["link"] in r["text"] and not marks(r, "❌"), marks(r, "❌")
    r = gen(s, "kr_corp", D24, deps={"dart": lambda st, a, b: ([item], []), "dart_item": lambda st, i: {**good, "corp_name": "다른회사"}})
    assert any("회사명 다름" in x for x in marks(r, "❌"))


# ---------- 일정·봇 ----------
def at(d, hm):
    return datetime.fromisoformat(f"2026-12-{d:02d}T{hm}:00+09:00")


def test_due(s):
    assert blog.due(at(24, "20:39"), s, 1) == [] and blog.due(at(24, "20:40"), s, 1) == [("kr_close", "run")]
    assert ("kr_close", "holiday") in blog.due(at(25, "20:40"), s, 1) and blog.due(at(27, "20:45"), s, 1) == []      # 일요일엔 휴장 안내 없음
    assert blog.due(at(26, "11:41"), s, 1) == [("weekly", "waiting")]                  # 미국 주간 발송 전
    blog.mark(date(2026, 12, 26), "weekly", status="waiting")
    assert blog.due(at(26, "12:00"), s, 1) == [] and blog.due(at(26, "23:51"), s, 1) == [("weekly", "gave_up")]
    rows = json.loads(blog.DRAFTS.read_text(encoding="utf-8"))
    d = B.draft("us_weekly", date(2026, 12, 26), "글", "13:00")
    blog.DRAFTS.write_text(json.dumps({**rows, d["id"]: d}), encoding="utf-8")
    assert blog.due(at(26, "13:01"), s, 1) == [("weekly", "run")]                      # 승인 직후
    blog.mark(D24, "kr_close", status="running", pid=1, tries=1)
    assert blog.due(at(24, "20:41"), s, 1) == [] and blog.due(at(24, "20:41"), s, 2) == [("kr_close", "run")]      # 재시작 뒤 이어서
    blog.mark(D24, "kr_close", tries=2)
    assert blog.due(at(24, "20:41"), s, 2) == []


def test_day_rules(s):
    assert blog.day_matches("last_sun", date(2026, 12, 27), s) and not blog.day_matches("last_sun", date(2026, 12, 20), s)
    assert blog.day_matches("us_trading_next", date(2026, 12, 25), s) and not blog.day_matches("us_trading_next", date(2026, 12, 26), s)


class BlogBot(FakeBot):
    async def send_document(self, chat_id, document, **kw):
        return await self.send_message(chat_id, "[file]" + kw["filename"], body=document.read().decode("utf-8"))


@pytest.fixture
def b(setup, s, monkeypatch):      # noqa: F811
    bot = setup[0]
    s.admin_chat_id, s.channel_kr = ADMIN, CHANNEL
    bot.s, bot.writer = s, None
    bot._now = lambda: at(24, "20:40")
    monkeypatch.setattr(blog_check, "DEPS", {**blog_check.DEPS, **B.deps()})
    monkeypatch.setattr(usage, "balance", lambda *a, **k: None)
    return bot, BlogBot()


def ctx(bot, *args):
    return SimpleNamespace(bot=bot, args=list(args))


def test_tick_sends_to_admin_only(b):
    bot, fb = b
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert fb.sent and {m.chat_id for m in fb.sent} == {ADMIN} and all("parse_mode" not in m.kw for m in fb.sent)
    assert fb.sent[0].text == "📝 블로그 초안 | 카테고리: 시황 → 국내 마감 | 첫 줄은 제목 칸으로" and fb.sent[1].text.startswith("[1/1]\n[국내 마감]")
    assert fb.sent[-2].text.startswith("🔎 교차검증") and "출처·조회 시각" in fb.sent[-2].text
    data = [x.callback_data for row in fb.sent[-2].kw["reply_markup"].inline_keyboard for x in row]
    assert data[:2] == ["blog:re:kr_close:2026-12-24", "blog:short:kr_close:2026-12-24"] and all(len(x.encode()) <= 64 for x in data)
    assert fb.sent[-1].text == "[file]blog_20261224_kr_close.txt" and fb.sent[-1].kw["body"].startswith("[국내 마감]")
    n = len(fb.sent)
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert len(fb.sent) == n and "국내 마감 ✅ 보냄 20:40" in bot.blog_status(at(24, "21:00"))
    asyncio.run(bot.blog_button(fb, data[1].split(":")))
    assert any("짧게: 원래 글의" in m.text for m in fb.sent[n:]) and {m.chat_id for m in fb.sent} == {ADMIN}


def test_tick_holiday_budget_failure_pause(b, monkeypatch):
    bot, fb = b
    bot._now = lambda: at(25, "20:40")
    asyncio.run(bot.blog_tick(ctx(fb)))
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert [m.text for m in fb.sent] == ["📝 12/25(금) 오늘은 휴장일이라 국내 마감 초안 없음"]
    bot._now, bot.paused = (lambda: at(24, "20:40")), True
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert len(fb.sent) == 1
    bot.paused = False
    monkeypatch.setattr(usage, "balance", lambda *a, **k: {"low": True, "balance": 0.5})            # [임의]
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert len(fb.sent) == 2 and "초안을 건너뜁니다" in fb.sent[-1].text
    monkeypatch.setattr(usage, "balance", lambda *a, **k: None)
    monkeypatch.setattr(blog, "generate", lambda *a, **k: 1 / 0)
    asyncio.run(bot._blog_make(fb, "kr_close", D24, auto=True))
    assert "🚨 국내 마감 블로그 초안 실패" in fb.sent[-1].text


def test_commands(b):
    bot, fb = b
    said = []

    async def reply(text, **kw):
        said.append(text)
    up = update_for(ADMIN, message=SimpleNamespace(reply_text=reply, text=""))
    asyncio.run(bot.cmd_blog(up, ctx(fb, "kr_close", "2026-12-25")))
    assert "휴장일" in fb.sent[-1].text
    asyncio.run(bot.cmd_blog(up, ctx(fb, "없는종류")))
    assert said[-1].startswith("사용법: /blog")
    asyncio.run(bot.cmd_blogcheck(up, ctx(fb, "kr_close", "2026-12-24")))
    assert "저장된 초안이 없어" in fb.sent[-1].text and not blog.file_of(D24, "kr_close").exists()
    asyncio.run(bot.cmd_blog(up, ctx(fb, "kr_close", "2026-12-24")))
    asyncio.run(bot.cmd_blogcheck(up, ctx(fb, "kr_close", "2026-12-24")))
    assert fb.sent[-1].text.startswith("🔎 교차검증") and "저장된 초안이 없어" not in fb.sent[-1].text
    asyncio.run(bot.cmd_blogon(up, ctx(fb, "us_close")))
    assert "미국 마감 자동 초안 켬" in said[-1] and blog.cfg(bot.s)["kinds"]["us_close"]["enabled"]
    asyncio.run(bot.cmd_blogoff(up, ctx(fb, "us_close")))
    assert not blog.cfg(bot.s)["kinds"]["us_close"]["enabled"]
    n = len(fb.sent)
    asyncio.run(bot.cmd_blog(update_for(999, message=SimpleNamespace(reply_text=reply, text="")), ctx(fb, "kr_close")))
    assert len(fb.sent) == n


def test_readonly_and_whitelist(s, monkeypatch):
    monkeypatch.setattr(blog.state, "readonly", lambda: True)
    gen(s)
    assert not blog.DIR.exists()
    assert postcheck.parse("blog kr_close 2026-12-24 --no-ai")[0] == ["blog", "kr_close", "2026-12-24", "--no-ai"]
    assert postcheck.parse("blog x 2026-12-24")[0] is None and postcheck.BLOG_KINDS == tuple(blog.KINDS)


def test_old_files_removed_and_cost(s):
    import os
    blog.DIR.mkdir(parents=True)
    old = blog.file_of(date(2026, 11, 1), "kr_close")
    old.write_text("x", encoding="utf-8")
    os.utime(old, (NOW.timestamp() - 40 * 86400,) * 2)
    gen(s)
    assert not old.exists() and blog.file_of(D24, "kr_close").exists()
    rep = blog.cost_report([{"purpose": "blog_kr_close", "input": 6000, "output": 1500, "usd": 0.027}])            # [임의]
    assert "국내 마감: 호출 1회, 평균 입력 6,000·출력 1,500 토큰" in rep and "주간 시황: 기록 없음" in rep


# ---------- 전체 스위치 끔 (2026-12-27 사용자 요청: 초안은 Claude 앱 예약 작업으로 받음) ----------
def test_config_is_off():
    raw = config.load_settings().raw["blog"]
    assert raw["enabled"] is False and set(raw["kinds"]) == set(blog.KINDS) and not any(k["enabled"] for k in raw["kinds"].values())


@pytest.mark.parametrize("on,count", [(False, 0), (True, 1)])
def test_job_only_when_enabled(on, count, caplog):
    st = make_settings()
    st.raw = {"blog": {"enabled": on}}
    with caplog.at_level("INFO"):
        app = botmod.BriefingBot(st).build()
    assert sum(j.name == "blog" for j in app.job_queue.jobs()) == count and ("blog: off" in caplog.text) is not on


def test_off_answers_one_line_without_any_call(b, monkeypatch):
    bot, fb = b
    bot.s.raw = {**bot.s.raw, "blog": config.load_settings().raw["blog"]}
    blog.set_enabled("kr_close", True)                       # 예전에 /blogon 으로 켠 기록이 남아 있어도
    calls = []
    for mod, name in ((blog, "generate"), (blog_check, "run"), (blog_bot, "recheck"), (postcheck, "run")):
        monkeypatch.setattr(mod, name, lambda *a, **k: calls.append(a))
    bot.writer = SimpleNamespace(_ask=lambda *a, **k: calls.append(a))
    up, c = update_for(ADMIN, message=SimpleNamespace(text="")), ctx(fb, "kr_close", "2026-12-24")

    async def answer_():
        return None
    acts = [lambda: bot.cmd_blog(up, c), lambda: bot.cmd_blogcheck(up, c), lambda: bot.cmd_run(up, ctx(fb, "blog", "kr_close", "2026-12-24", "--no-ai"))]
    acts += [lambda a=a: bot.on_button(update_for(ADMIN, callback_query=SimpleNamespace(data=f"blog:{a}:kr_close:2026-12-24", answer=answer_)), c)
             for a in ("re", "short", "final")]
    for act in acts:
        fb.sent.clear()
        asyncio.run(act())
        assert [m.text for m in fb.sent] == ["📝 블로그 초안은 Claude 앱으로 받도록 꺼져 있어요 (config blog.enabled)"]
    before = blog._overrides()
    for act in (bot.cmd_blogon, bot.cmd_blogoff):
        fb.sent.clear()
        asyncio.run(act(up, ctx(fb, "us_close")))
        assert len(fb.sent) == 1 and "전체 스위치(config blog.enabled)가 꺼져 있어요" in fb.sent[0].text
    fb.sent.clear()
    asyncio.run(bot.blog_tick(ctx(fb)))
    assert not fb.sent and not calls and blog._overrides() == before
    assert "블로그 초안: 꺼짐 (Claude 앱 예약 작업 사용)" in bot.blog_status(at(24, "21:00"))
