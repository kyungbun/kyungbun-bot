"""주간 등락의 기준일(A), 미국장 제목의 요일(A), 업종 제목과 부호(I). 모의 테스트.
값 표시: [실제: 야후] = 야후 일봉 종가, 2026-12-27 22시(KST) 작업 환경 조회 / [실제: 초안] = 12/27 21:00 주간 초안 / [임의]."""
import copy
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from kyungbun import audit, basis, blog, checks, collect, invariants, us_collect, validate
from kyungbun.sources import yahoo
from kyungbun.writer import TemplateWriter, sector_groups
from tests.test_weekly import _chart

D = date.fromisoformat
# 11/27~12/24 일봉 종가 [실제: 야후]
KOSPI = {"2026-11-27": 4915.68, "2026-11-30": 5221.17, "2026-12-01": 5284.58, "2026-12-02": 5348.86, "2026-12-03": 5518.27, "2026-12-04": 5241.55,
         "2026-12-07": 5223.94, "2026-12-08": 5328.41, "2026-12-09": 5260.88, "2026-12-10": 5351.09, "2026-12-11": 5064.32,
         "2026-12-14": 5131.24, "2026-12-15": 5010.04, "2026-12-16": 5039.69, "2026-12-17": 5153.66, "2026-12-18": 5150.48,
         "2026-12-21": 5290.34, "2026-12-22": 5173.41, "2026-12-23": 5223.44, "2026-12-24": 5246.43}
WEEK = ("2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24")
BARS = {"^KS11": KOSPI,                                                                                        # 아래 모두 [실제: 야후]
        "^KQ11": dict(zip(WEEK, (743.46, 746.92, 759.19, 744.27, 740.53, 737.23))),
        "^GSPC": dict(zip(WEEK, (7196.60, 7301.33, 7349.16, 7318.07, 7378.44, 7430.93))),
        "^IXIC": dict(zip(WEEK, (24420.18, 24888.18, 25017.28, 24745.98, 25028.96, 25187.15))),
        "^SOX": dict(zip(WEEK, (10180.03, 10194.41, 10125.62, 9662.64, 9831.27, 9743.25)))}
RIGHT = {"^KS11": "+1.86", "^KQ11": "-1.30", "^GSPC": "+1.78", "^IXIC": "+1.20", "^SOX": "-4.43"}
OLD = {"^KS11": "+1.80", "^KQ11": "-0.84", "^GSPC": "+3.26", "^IXIC": "+3.14", "^SOX": "-4.29"}                   # [실제: 초안]
ALWAYS = {"2026-12-17": 100.0, "2026-12-18": 200.0, "2026-12-19": 300.0, "2026-12-20": 400.0, "2026-12-26": 500.0}      # 비트코인·환율 [임의]


def rows(monkeypatch, bars, closed="2026-12-27", symbols=None, holidays=(), naver=None, snaps=None, asked=None, **kw):
    asked, errors = [] if asked is None else asked, []

    def ask(table):
        def close(code, d):
            asked.append((code, d.isoformat()))
            return (table or {}).get(d.isoformat())
        return close

    def get(url, **k):
        sym = next(s for s in bars if url == yahoo.URL.format(symbol=s))
        tz = "Asia/Seoul" if sym in basis.KR_INDEXES else "UTC" if sym in yahoo.ALWAYS_OPEN else "America/New_York"
        return _chart(list(bars[sym].items()), tz)
    monkeypatch.setattr(yahoo, "get_json", get)
    monkeypatch.setattr(collect, "naver_close_on", ask(naver))
    monkeypatch.setattr(collect, "_prev_close_from_snapshots", ask(snaps))
    symbols = symbols or [x for x in yahoo.WEEKLY_SYMBOLS if x[0] in bars]
    return collect._weekly_rows(symbols, D(closed), holidays, errors, **kw), errors


def weekly_snap(got, now=datetime(2026, 12, 27, 21, 0, tzinfo=basis.KST), **kw):
    snap = {"kind": "weekly", "as_of": f"{now:%Y-%m-%d %H:%M} KST", "weekday": basis.WEEKDAYS[now.weekday()], "basis": {"us_close": "12/24(목) 미국 종가 기준"}, **kw}
    collect._split_weekly(snap, got, now)
    return basis.normalize(snap)


def ids(snap, text="", level=None):
    return [f.id for f in invariants.check(text, snap) if level in (None, f.level)]


def move_base(snap, key, day, base):
    """기준일을 틀린 날로 바꾸고 등락률도 그 값으로 (값끼리는 맞음)."""
    out = copy.deepcopy(snap)
    for r in out[key]:
        v = base[r["symbol"]]
        r.update(week_ago=v, week_ago_date=day, change=r["price"] - v, change_pct=basis.pct(r["price"], v))
        r.pop("quote", None)
    return basis.normalize(out)


# ---------- 항목 1: 기준일 ----------
def test_A_week_base_real_values(monkeypatch):
    """12/25 휴장 주: 기준은 7일 전(12/17)이 아니라 12/18."""
    got, errors = rows(monkeypatch, BARS)
    assert errors == [] and {r["symbol"]: f"{r['change_pct']:+.2f}" for r in got} == RIGHT
    assert {(r["date"], r["week_ago_date"]) for r in got} == {("2026-12-24", "2026-12-18")}
    k = got[0]
    assert (k["week_high"], k["week_low"]) == (5290.34, 5173.41)                                   # 전에는 저점 5,150.48(12/18) [실제: 초안]
    snap = weekly_snap(got)
    text = TemplateWriter().write(snap, "up")
    assert "📊 지난주 성적표 (12/24(목) 종가, 12/18(금) 종가 대비)" in text
    assert "• 코스피 5,246.43 🔺+1.86% (주간 고점 5,290.34, 저점 5,173.41)" in text and "week_days" not in str(snap)
    assert validate.CLOSE_HEAD.search(snap["basis"]["last_week"])
    assert not [f for f in validate.check(text, snap) if f.startswith("[A]") or "숫자 불일치" in f]


def test_A_old_seven_day_rule_is_blocked(monkeypatch):
    """12/27 초안과 같은 틀린 기준(12/17)은 값끼리 맞아도 ❌. weekly · 월요일 morning · us_weekly 세 곳 모두."""
    base = {s: b["2026-12-17"] for s, b in BARS.items()}
    good = weekly_snap(rows(monkeypatch, BARS)[0])
    assert ids(good, level="fail").count("data.week_base") == 0
    bad = move_base(good, "last_week", "2026-12-17", base)
    assert {r["symbol"]: f"{r['change_pct']:+.2f}" for r in bad["last_week"]} == OLD               # 옛 초안 숫자가 그대로 나옴
    assert ids(bad, level="fail").count("data.week_base") == 5 and "data.pct" not in ids(bad)
    assert [f.id for f in invariants.snapshot_findings(bad)].count("data.week_base") == 5
    assert all(not f.command for f in invariants.check("", bad) if f.id == "data.week_base")
    kr = {"kind": "morning", "as_of": "2026-12-28 07:45 KST", "last_week_kr": good["last_week"][:2]}
    assert "data.week_base" not in ids(kr) and ids(move_base(kr, "last_week_kr", "2026-12-17", base), level="fail").count("data.week_base") == 2

    bars = {D(d): (c, c) for d, c in BARS["^GSPC"].items()}
    us, day = us_collect.week_rows([("^GSPC", "S&P500")], date(2026, 12, 24), [], bars_of=lambda s: bars)
    assert day == date(2026, 12, 18) and f"{us[0]['change_pct']:+.2f}" == "+1.78"
    snap = {"kind": "us_weekly", "as_of": "2026-12-26 09:00 KST", "us_week_indexes": us}
    assert "data.week_base" not in ids(snap)
    us[0].update(base_date="2026-12-17", prev_close=7196.60, change_pct=basis.pct(7430.93, 7196.60))
    assert "data.week_base" in ids(snap, level="fail")


@pytest.mark.parametrize("closed,last,base", [("2026-12-06", "2026-12-04", "2026-11-27"), ("2026-12-13", "2026-12-11", "2026-12-04"),
                                              ("2026-12-20", "2026-12-18", "2026-12-11")])
def test_A_normal_weeks_same_as_before(monkeypatch, closed, last, base):
    """금요일에 끝난 보통 주는 7일 규칙과 값이 같고 검사 0건 (코스피 [실제: 야후])."""
    bars = {d: c for d, c in KOSPI.items() if d <= last}
    got, errors = rows(monkeypatch, {"^KS11": bars}, closed)
    old = yahoo.parse_weekly(_chart(list(bars.items()), "Asia/Seoul"))
    assert errors == [] and got[0]["date"] == last and got[0]["week_ago_date"] == base == old["week_ago_date"]
    assert all(got[0][k] == old[k] for k in ("price", "week_ago", "change_pct", "week_high", "week_low"))
    assert "data.week_base" not in ids(weekly_snap(got, datetime.fromisoformat(f"{closed}T21:00:00+09:00")))


@pytest.mark.parametrize("sym,last,want,off", [
    ("^KS11", "2026-12-30", "2026-12-24", ()), ("^GSPC", "2026-12-31", "2026-12-24", ()),            # 1/1 이 낀 주
    ("^KS11", "2027-01-08", "2026-12-30", ()), ("^GSPC", "2027-01-08", "2026-12-31", ()),            # 그다음 주: 시장마다 다름
    ("^GSPC", "2027-01-22", "2027-01-15", ()),                                                      # 월요일(1/18) 미국 휴장
    ("^KS11", "2026-12-24", "2026-12-18", ("2026-12-21",)),                                         # 월요일 휴장 [임의]
    ("^KS11", "2026-12-24", "2026-12-11", tuple(f"2026-12-{d}" for d in range(14, 19)))])            # 앞 주 전체 휴장 [임의]
def test_A_week_base_calendar(sym, last, want, off):
    assert basis.week_base_day(sym, D(last), off) == D(want)


def test_A_whole_week_closed_uses_last_open_week(monkeypatch):
    """12/21~12/24 를 모두 휴장으로 둔 설정 [임의]: 마지막으로 열린 주(12/18 종가, 12/11 대비). 설정은 줄에 저장돼 검사도 같은 달력을 씀."""
    off = [f"2026-12-{d}" for d in (21, 22, 23, 24)]
    got, errors = rows(monkeypatch, {"^KS11": {d: c for d, c in KOSPI.items() if d <= "2026-12-18"}}, holidays=off)
    assert errors == [] and (got[0]["date"], got[0]["week_ago_date"], got[0]["extra_holidays"]) == ("2026-12-18", "2026-12-11", off)
    off = ["2026-12-18"]                                                                              # 기준일이 설정 휴장일 [임의] → 12/17
    got, _ = rows(monkeypatch, {"^KS11": KOSPI, "^GSPC": BARS["^GSPC"]}, holidays=off)
    assert [r["week_ago_date"] for r in got] == ["2026-12-17", "2026-12-18"] and "extra_holidays" not in got[1]      # 국내 설정은 미국에 안 씀
    assert "data.week_base" not in ids(weekly_snap(got))
    us, _ = rows(monkeypatch, {"^KS11": KOSPI, "^GSPC": BARS["^GSPC"]}, us_holidays=off)
    assert [r["week_ago_date"] for r in us] == ["2026-12-18", "2026-12-17"] and "data.week_base" not in ids(weekly_snap(us))


def test_A_markets_with_different_base(monkeypatch):
    """1/8 마감 주: 국내 기준 12/30, 미국 기준 12/31 → 제목은 시장별, 줄마다 기준 (값 [임의])."""
    days = [f"2027-01-0{d}" for d in range(4, 9)]
    bars = {"^KS11": {"2026-12-30": 5000.0, **dict.fromkeys(days, 5100.0)}, "^GSPC": {"2026-12-30": 7000.0, "2026-12-31": 7100.0, **dict.fromkeys(days, 7200.0)}}
    now = datetime(2027, 1, 10, 21, 0, tzinfo=basis.KST)
    got, errors = rows(monkeypatch, bars, "2027-01-10")
    snap = weekly_snap(got, now)
    text = TemplateWriter().write(snap, "up")
    assert errors == [] and "📊 지난주 성적표 (1/8(금) 종가, 시장별 지난주 마지막 종가 대비)" in text
    assert "• 코스피 5,100.00 🔺+2.00% (12/30(수) 종가 대비)" in text and "S&P500 7,200.00 🔺+1.41% (12/31(목) 종가 대비)" in text
    assert not [f for f in invariants.check(text, snap) if f.cls == "A"]
    assert "text.label" in ids(snap, text.replace("(12/30(수) 종가 대비)", "(12/31(목) 종가 대비)"), "fail")


def test_A_missing_base_bar(monkeypatch):
    gone = {s: {d: c for d, c in BARS[s].items() if d != "2026-12-18"} for s in ("^KS11", "^GSPC")}
    asked = []
    got, errors = rows(monkeypatch, gone, naver={"2026-12-18": 5150.48}, snaps={"2026-12-18": 7301.33}, asked=asked)      # [실제: 야후]
    assert errors == [] and [f"{r['change_pct']:+.2f}" for r in got] == ["+1.86", "+1.78"]
    assert asked == [("KOSPI", "2026-12-18"), ("^GSPC", "2026-12-18")]
    asked = []
    got, errors = rows(monkeypatch, gone, asked=asked)
    assert len(asked) == 2 and len(errors) == 2                                                       # 같은 날짜를 두 번 묻지 않음
    assert all(r["change_pct"] is None and r["week_ago_date"] is None and r["want_base_date"] == "2026-12-18" for r in got)
    snap = weekly_snap(got)
    text = TemplateWriter().write(snap, "flat")
    assert "코스피 5,246.43" in text and "None" not in text and "%" not in text.split("📊")[1].split("📅")[0]
    assert ids(snap, text, "fail").count("data.week_base") == 2
    snap = {"kind": "morning", "as_of": "2026-12-28 07:45 KST", "weekday": "월", "week_start": True, "last_week_kr": got[:1]}
    text = TemplateWriter().write(snap, "flat")
    assert "📊 지난주 코스피 5,246.43\n" in text and "None" not in text and "data.week_base" in ids(snap, text, "fail")


def test_A_last_and_base_bars_both_missing(monkeypatch):
    """마지막 날(월요일 12/28)을 채우면 기준일이 12/18 → 12/24 로 바뀌고, 그날도 비었으면 이어서 채움 (12/28 값 [임의])."""
    bars = {d: c for d, c in KOSPI.items() if d != "2026-12-24"}
    asked = []
    got, _ = rows(monkeypatch, {"^KS11": bars}, "2026-12-28", naver={"2026-12-28": 5300.0, "2026-12-24": 5246.43}, asked=asked)
    assert [d for _, d in asked] == ["2026-12-28", "2026-12-24"] and (got[0]["date"], got[0]["week_ago_date"], got[0]["week_ago"]) == ("2026-12-28", "2026-12-24", 5246.43)


def test_A_midweek_gap_drops_range(monkeypatch):
    got, errors = rows(monkeypatch, {"^KS11": {d: c for d, c in KOSPI.items() if d != "2026-12-22"}})
    assert f"{got[0]['change_pct']:+.2f}" == "+1.86" and got[0]["week_high"] is None and any("12/22" in e for e in errors)
    assert "주간 고점" not in TemplateWriter().write(weekly_snap(got), "up")


def test_A_always_open_unchanged(monkeypatch):
    """비트코인·환율은 전과 같이 7일 전 대비, 제목도 '1주 전 대비'."""
    bars = {"KRW=X": ALWAYS, "BTC-USD": ALWAYS, "^KS11": KOSPI}
    got, _ = rows(monkeypatch, bars)
    old = yahoo.parse_weekly(_chart(list(ALWAYS.items()), "UTC"))
    for r in got:
        if r["symbol"] in yahoo.ALWAYS_OPEN:
            assert all(r[k] == old[k] for k in old) and "want_base_date" not in r and r["week_ago_date"] == "2026-12-19"
    snap = weekly_snap(got)
    assert snap["basis"]["last_week_live"] == "1주 전 대비" and "data.week_base" not in ids(snap)
    live, _ = yahoo.weekly([("BTC-USD", "비트코인(달러)")], live={"BTC-USD": 600.0}, today=D("2026-12-27"), base_day=lambda s, d: 1 / 0)   # [임의]
    assert live[0]["price"] == 600.0 and live[0]["week_ago_date"] == "2026-12-20"


def monday(monkeypatch):
    got, _ = rows(monkeypatch, {s: BARS[s] for s in ("^KS11", "^KQ11")})
    prev = [{"code": c, "name": n, "price": BARS[s]["2026-12-24"], "prev_close": BARS[s]["2026-12-23"], "traded_at": "2026-12-24T15:30:00+09:00",
             "change_pct": basis.pct(BARS[s]["2026-12-24"], BARS[s]["2026-12-23"])} for s, c, n in (("^KS11", "KOSPI", "코스피"), ("^KQ11", "KOSDAQ", "코스닥"))]
    us = [basis.set_change({"symbol": s, "name": n, "basis": "미국 종가", "pinned_to": "2026-12-24"}, BARS[s]["2026-12-24"], BARS[s]["2026-12-23"], D("2026-12-23"))
          for s, n in (("^GSPC", "S&P500"), ("^IXIC", "나스닥"), ("^SOX", "필라델피아 반도체"))]
    return basis.normalize({"kind": "morning", "as_of": "2026-12-28 07:45 KST", "weekday": "월", "week_start": True, "kr_previous_close": prev, "last_week_kr": got,
                            "global_markets": us, "us_session": {"date": "12/24(목)", "label": "지난 목요일(12/24)"},
                            "kr_previous_session": {"date": "12/24(목)", "label": "지난 목요일(12/24)"},
                            "basis": {"us_close": "12/24(목) 미국 종가 기준", "kr_previous": "12/24(목) 종가 기준"},
                            "after_break": {"prev_day": "지난 목요일(12/24)", "text": ""}})


def test_A_monday_morning_not_blocked(monkeypatch):
    """12/28(월) 아침 글: 같은 코스피 값의 일간 줄(기준 12/23)과 주간 줄(기준 12/18)이 함께 있어도 맞는 글에 ❌ 0건."""
    snap = monday(monkeypatch)
    text = TemplateWriter().write(snap, "up")
    line = "📊 지난주 코스피 5,246.43 🔺+1.86% · 코스닥 737.23 🔽-1.30% (12/18(금) 종가 대비)"
    assert line in text and "• 코스피 5,246.43 🔺+0.44%" in text and "🇺🇸 지난 목요일(12/24) 미국장" in text
    assert validate.check(text, snap) == [] and not [w for w in validate.warnings(text, snap) if w.startswith("[A]")]
    bad = text.replace("(12/18(금) 종가 대비)", "(12/17(목) 종가 대비)")
    assert [f.id for f in invariants.check(bad, snap) if f.cls == "A" and f.level == "fail"] == ["text.label"]
    assert any("지난주 코스피·코스닥 줄에 기준" in f for f in validate.check(text.replace(" (12/18(금) 종가 대비)", ""), snap))
    daily = text.replace("• 코스피 5,246.43 🔺+0.44%", "• 코스피 5,246.43 🔺+0.44% (12/22(화) 서울 종가 대비)")      # 일간 줄은 전처럼 일간 기준과
    assert "text.label" in ids(snap, daily, "fail")
    full = text.replace("(12/18(금) 종가 대비)", "(12/24(목) 종가, 12/18(금) 종가 대비)")                        # 끝 날짜가 기준
    assert "text.label" not in ids(snap, full)


def test_A_new_check_does_not_stop_deploy(monkeypatch):
    """앞 배포 기록(ids 에 data.week_base 없음)과 비교: 12/27 꼴 스냅샷에서 ❌ 가 나와도 배포를 멈추지 않고 알리기만."""
    good = weekly_snap(rows(monkeypatch, BARS)[0])
    bad = move_base(good, "last_week", "2026-12-17", {s: b["2026-12-17"] for s, b in BARS.items()})
    found = [f for f in invariants.snapshot_findings(bad) if f.id == "data.week_base"]
    assert found and not any(f.in_main for f in found)
    new_ids = {"data.week_base", "text.session_day", "text.sector_sign"}
    item = "2026-12-27 weekly"
    base = {"commit": "", "errors": 0, "cases": {}}
    old = {**base, "items": {item: {}}, "by_check": {item: {}}, "ids": sorted(set(checks.CHECKS) - new_ids)}
    new = {**base, "items": {item: {}}, "by_check": {item: {"data.week_base": len(found)}}, "ids": sorted(checks.CHECKS)}
    assert audit.worse(old, new) == [] and any("data.week_base 5" in x for x in audit.changed(old, new))
    assert audit.worse({k: v for k, v in old.items() if k not in ("by_check", "ids")}, new) == []      # 옛 형식 기록


# ---------- 항목 2: 미국장 제목의 요일 ----------
@pytest.mark.parametrize("day,title", [("12/24(목)", "목요일 미국장"), ("12/4(금)", "금요일 미국장"), (None, "직전 미국장"), ("", "직전 미국장")])
def test_A_us_title(day, title):
    snap = {"kind": "weekly", "as_of": "2026-12-27 21:00 KST", "us_last_session": {"session_date": day, "indexes": [{"symbol": "^GSPC", "name": "S&P500", "price": 7430.93}]}}
    text = TemplateWriter().write(snap, "flat")
    assert basis.us_title(day) == title and f"🇺🇸 {title}" in text
    assert not {"text.session_day", "coverage.text"} & set(ids(snap, text))
    for mine in ("🇺🇸 크리스마스 전날 미국장", "🇺🇸 지난주 마지막 미국장"):                                        # 관리자가 고친 제목 [임의]
        assert not {"text.session_day", "coverage.text"} & set(ids(snap, text.replace(f"🇺🇸 {title}", mine)))
    assert "coverage.text" in ids(snap, text.replace(f"🇺🇸 {title}", "해외"))


def test_A_wrong_session_day_warns(monkeypatch):
    weekly = {"kind": "weekly", "as_of": "2026-12-27 21:00 KST", "us_last_session": {"session_date": "12/24(목)"}}
    old = "🗓 제목\n인사\n\n🇺🇸 금요일 미국장 (12/24(목) 미국 종가 기준)\n• S&P500 7,430.93 🔺+0.71%"                       # [실제: 초안]
    assert ids(weekly, old).count("text.session_day") == 1 and "text.session_day" not in ids(weekly, old, "fail")
    assert "text.session_day" not in ids(weekly, old.replace("금요일", "목요일"))
    snap = monday(monkeypatch)
    text = TemplateWriter().write(snap, "up")
    assert "text.session_day" not in ids(snap, text) and "text.session_day" in ids(snap, text.replace("지난 목요일(12/24) 미국장", "지난 금요일(12/24) 미국장"))


def test_A_no_fixed_weekday_title():
    from kyungbun import slots
    for f in ("writer.py", "slots.py", "coverage.py"):
        assert "금요일 미국장" not in (Path(slots.__file__).parent / f).read_text(encoding="utf-8"), f
    assert slots.facts({"kind": "weekly", "us_last_session": {"session_date": "12/24(목)"}})[0]["day.us"] == "12/24(목)"
    assert slots.facts({"kind": "morning", "us_session": {"date": "12/23(수)", "label": "간밤"}})[0]["day.us"] == "간밤"


# ---------- 항목 3: 업종 제목과 부호 ----------
def sec(*pcts):
    names = ["커뮤니케이션", "부동산", "금융", "산업재", "임의소비재", "기술", "소재", "에너지"]
    return [{"symbol": f"X{i}", "name": n, "price": 100.0, "change_pct": p} for i, (n, p) in enumerate(zip(names, pcts))]


UP = (1.21, 1.19, 1.04, 0.65, 0.52, 0.45)                                                                   # [실제: 초안]


@pytest.mark.parametrize("pcts,want", [                                                                      # 첫 줄 밖은 [임의]
    (UP, [("오른 업종", [1.21, 1.19, 1.04]), ("덜 오른 업종", [0.45, 0.52, 0.65])]),
    ((-0.2, -0.4, -0.7, -0.9, -1.0, -2.4), [("덜 내린 업종", [-0.2, -0.4, -0.7]), ("내린 업종", [-2.4, -1.0, -0.9])]),
    ((1.2, 0.6, 0.1, -0.2, -0.4, -0.7), [("오른 업종", [1.2, 0.6, 0.1]), ("내린 업종", [-0.7, -0.4, -0.2])]),
    ((1.2, -0.2, -0.4, -0.7, -0.9), [("오른 업종", [1.2]), ("내린 업종", [-0.9, -0.7, -0.4])]),
    ((1.2, 0.6, 0.5, 0.4, -0.7), [("오른 업종", [1.2, 0.6, 0.5]), ("내린 업종", [-0.7])]),
    ((0.8, 0.004, -0.004, -0.3), [("오른 업종", [0.8]), ("내린 업종", [-0.3])]),                              # 화면에 0.00% 로 찍히는 값은 안 실음
    ((0.8, 0.5, 0.3, 0.2, 0.0), [("오른 업종", [0.8, 0.5, 0.3]), ("덜 오른 업종", [0.2])]),                     # 두 번 싣지 않음
    ((-0.3, -0.5), [("내린 업종", [-0.5, -0.3])]),
    ((0.0, 0.0), [])])
def test_I_sector_titles_match_sign(pcts, want):
    assert [(t, [r["change_pct"] for r in rs]) for t, rs in sector_groups(sec(*pcts), 3)] == want
    snap = {"kind": "weekly", "as_of": "2026-12-27 21:00 KST", "us_last_session": {"sectors": sec(*pcts), "session_date": "12/24(목)"}}
    text = TemplateWriter().write(snap, "flat")
    assert re.findall(r"^(?:🔥|🧊) (.+)$", text, re.M) == [t for t, _ in want] and "text.sector_sign" not in ids(snap, text)


@pytest.mark.parametrize("text,n", [
    ("🧊 내린 업종\n• 기술(XLK) 🔺+0.45%\n• 임의소비재(XLY) 🔺+0.52%", 2),                                          # [실제: 초안]
    ("🔥 오른 업종\n• 기술(XLK) 🔽-0.45%", 1), ("🔥 덜 오른 업종\n• 기술(XLK) 🔽-0.45%", 1), ("🧊 덜 내린 업종\n• 기술(XLK) 🔺+0.45%", 1),      # [임의]
    ("🏢 업종\n• 오른 업종: 기술(XLK) 🔺+0.45% · 금융(XLF) 🔽-0.10%\n• 내린 업종: 에너지(XLE) 🔽-0.30%", 1),              # [임의]
    ("🏢 업종\n• 오른 업종: 기술 🔺+0.45% / 내린 업종: 에너지 🔽-0.30%", 0),                                          # [임의]
    ("🏢 업종 (종가 기준)\n• 강한 업종: 기술 🔺+0.45%\n• 약한 업종: 금융 🔺+0.10%", 0),                                 # 틀린 말이 아님 [임의]
    ("🧊 내린 업종\n• 기술(XLK) 0.00%\n\n🏢 빅테크\n• 애플 🔺+0.95%", 0)])
def test_I_sector_sign_check(text, n):
    for kind in ("weekly", "us_close", "us_weekly"):
        got = [f for f in invariants.check("제목\n인사\n\n" + text, {"kind": kind, "as_of": "2026-12-27 21:00 KST"}) if f.id == "text.sector_sign"]
        assert len(got) == n and all(f.level == "warn" and not f.command for f in got)


# ---------- 블로그가 읽는 줄 ----------
def test_blog_still_reads_sections(monkeypatch):
    snap = weekly_snap(rows(monkeypatch, BARS)[0], us_last_session={"session_date": "12/24(목)", "sectors": sec(*UP), "indexes": [{"symbol": "^GSPC", "name": "S&P500", "price": 7430.93, "change_pct": 0.71}]},
                       next_week_events=[{"date": "2026-12-31", "weekday": "목", "items": ["04:00 🇺🇸 FOMC 의사록 공개"]}])                  # [실제: 초안]
    text = TemplateWriter().write(snap, "up")
    assert blog.pick(text, r"🇺🇸", titled=True) == ["S&P500 7,430.93 🔺+0.71%"]
    assert blog.pick(text, r"📅|⏳", titled=True) == ["12/31(목) 04:00 🇺🇸 FOMC 의사록 공개"] and blog.sign_conflict(text) == []
    text = TemplateWriter().write(monday(monkeypatch), "up")
    assert len(blog.pick(text, r"🇺🇸", titled=True)) == 3 and blog.sign_conflict(text) == []
    # us_close·us_weekly 의 업종 줄도 부호에 맞게 (2027-01-01 [G]5)
    us = {"us_close": {"us_sectors": sec(*UP)}, "us_weekly": {"us_week_sectors": sec(*UP)}}
    for kind, extra in us.items():
        text = TemplateWriter().write({"kind": kind, "as_of": "2026-12-26 09:00 KST", "weekday": "토", **extra}, "flat")
        got = blog.pick(text, r"🏢", titled=True)
        assert [x.split(":")[0] for x in got] == ["강한 업종", "덜 오른 업종"] and blog.sign_conflict("\n".join(got)) == []
