"""12/21 브리핑 검토 반영 (모의 테스트).
값 표시: [실제: 출처] = 사용자가 전달한 12/21 실제 초안 값·달력, [임의] = 테스트용으로 정한 값."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import closingctx, collect, freshness, validate
from kyungbun.sources import yahoo
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
MON_0745 = datetime(2026, 12, 21, 7, 45, tzinfo=KST)              # 월요일 [실제: 달력]


class _S:
    raw = {"calendar": {}}
    extra_holidays = []
    tz = KST


# ---------- [1] 월요일 07:45 선물: 휴장 전 마지막 시세 ----------
def test_futures_before_reopen_marked_and_basis_uses_quote_time(monkeypatch):
    sat_0659 = datetime(2026, 12, 19, 6, 59, tzinfo=KST).timestamp()   # 금요일 뉴욕 17:00 직전 마지막 봉 [임의 시각]
    fri_close = datetime(2026, 12, 19, 6, 0, tzinfo=KST).timestamp()   # 금요일 뉴욕 16:00 = 토 06:00 KST [실제: 달력]
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {
        "price": 26500.0, "base": 26400.0, "change": 100.0, "change_pct": 0.3788,     # [임의]
        "base_ts": fri_close, "price_ts": sat_0659})
    rows = [{"symbol": "NQ=F", "name": "나스닥100 선물"}, {"symbol": "EWY", "name": "EWY", "price": 130.0}]
    out = collect.apply_futures_since_close(rows, MON_0745, KST, [])
    fut = next(r for r in out if r["symbol"] == "NQ=F")
    assert fut["vs"] == "휴장 전 마지막 시세 12/19(토) 06:59, 지난 금요일(12/18) 미국 정규장 마감 이후"
    for r in out:
        r["section"] = "kr_open"
    basis = collect.kr_open_basis("12/18(금)", MON_0745, out)
    assert basis == "EWY 12/18(금) 미국 종가 · 선물 휴장 전 마지막 시세 12/19(토) 06:59"
    assert "12/21 07:45" not in basis                      # [실제: 12/21 아침 '선물 12/21 07:45'로 잘못 나옴]
    snap = {"kind": "morning", "global_markets": out}
    assert validate.check_morning_basis("• 나스닥100 선물 26,500 🔺+0.38%", snap)
    assert not validate.check_morning_basis(f"• 나스닥100 선물 26,500 🔺+0.38% ({fut['vs']})", snap)


def test_futures_weekday_keeps_run_time_style(monkeypatch):
    tue = datetime(2026, 12, 22, 7, 45, tzinfo=KST)
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {
        "price": 1.0, "base": 1.0, "change": 0.0, "change_pct": 0.0,                   # [임의]
        "base_ts": datetime(2026, 12, 22, 6, 0, tzinfo=KST).timestamp(), "price_ts": tue.timestamp() - 600})
    out = collect.apply_futures_since_close([{"symbol": "ES=F", "name": "S&P500 선물"}], tue, KST, [])
    assert out[0]["vs"] == "미국 정규장 마감 06:00 이후 · 07:35 시세"
    out[0]["section"] = "kr_open"
    assert collect.kr_open_basis("12/21(월)", tue, out) == "EWY 12/21(월) 미국 종가 · 선물 12/22 07:35"


# ---------- [2] 발표 결과 전부 '결과 확인 못 함' → 섹션 숨김 ----------
def test_all_unconfirmed_releases_hidden():
    from kyungbun import releases
    snap = {"releases": [releases.unconfirmed("x", "ECB 금리 결정", "", "나스닥 일정 응답 없음")]}   # [임의]
    collect.hide_unconfirmed_releases(snap)
    assert snap["releases"] == [] and snap["releases_hidden"] and "섹션 숨김" in snap["release_warnings"][0]
    snap2 = {"releases": [releases.unconfirmed("x", "ECB", "", "이유"), {"time": "12/17 22:30", "lines": ["실업수당 181K"]}]}
    collect.hide_unconfirmed_releases(snap2)
    assert len(snap2["releases"]) == 2                     # 하나라도 결과가 있으면 그대로


# ---------- [3] 지난주 코스피·코스닥 '(1주 전 대비)' ----------
def test_last_week_line_has_basis():
    snap = {"kind": "morning", "as_of": "2026-12-21 07:45 KST", "week_start": True,
            "last_week_kr": [{"name": "코스피", "price": 5150.48, "change_pct": 1.70},          # [실제: 12/20 주간 preview]
                             {"name": "코스닥", "price": 746.92, "change_pct": 5.52}]}
    text = TemplateWriter().write(snap, "flat")
    assert "📊 지난주 코스피 5,150.48 🔺+1.70% · 코스닥 746.92 🔺+5.52% (1주 전 대비)" in text
    assert validate.check_morning_basis("📊 지난주 코스피 5,150.48 🔺+1.70% · 코스닥 746.92 🔺+5.52%", snap)


# ---------- [4] 비트코인 24시간 전 대비 ----------
def test_bitcoin_24h_basis():
    now = datetime(2026, 12, 21, 18, 19, tzinfo=KST)
    day_ago = now.timestamp() - 86400
    bars = [(day_ago - 300, 46410.25), (now.timestamp() - 300, 45370.42)]   # [실제: 야후 BTC-USD 5분봉 12/21 18:19 조회]
    rows = [{"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 45370.42, "change_pct": -2.23}]
    collect.apply_btc_24h(rows, now, [], bars_of=lambda s: bars)
    # 12/21 regen [K7]①: 기준 봉 시각을 날짜와 함께 (24시간 전 봉 = 12/20 18:19)
    assert rows[0]["vs"] == "12/20 18:19 대비" and round(rows[0]["change_pct"], 2) == -2.24
    rows2 = [{"symbol": "BTC-USD", "name": "비트코인(달러)", "price": 1.0}]
    collect.apply_btc_24h(rows2, now, [], bars_of=lambda s: [])
    assert rows2[0]["vs"] == "12/21 09:00 대비"           # 18:19 KST = UTC 12/21 09:19 → UTC 0시 = 12/21 09:00 KST
    snap = {"kind": "morning", "global_markets": rows}
    assert validate.check_morning_basis("• 비트코인 45,370.42 🔽-2.24%", snap)


# ---------- [5] 월요일·휴장 다음 날: '간밤'·'전일' 대신 날짜 ----------
def test_after_break_words_and_dates(monkeypatch):
    snap = {"kind": "closing", "after_break": {"prev_day": "지난 금요일(12/18)"}}
    fails = validate.check_break_words("• 나스닥100 선물 (전일 미국 정규장 마감 대비)\n간밤 미국장", snap)
    assert len(fails) == 2 and "지난 금요일(12/18)" in fails[0]
    assert not validate.check_break_words("간밤", {"kind": "closing"})
    mon_16 = datetime(2026, 12, 21, 16, 0, tzinfo=KST)
    monkeypatch.setattr(yahoo, "since_us_close", lambda sym, ts: {
        "price": 1.0, "base": 1.0, "change": 0.0, "change_pct": 0.0, "price_ts": mon_16.timestamp() - 60,   # [임의]
        "base_ts": datetime(2026, 12, 19, 6, 0, tzinfo=KST).timestamp()})
    out = collect.apply_futures_since_close([{"symbol": "NQ=F", "name": "나스닥100 선물"}], mon_16, KST, [],
                                            vs="전일 미국 정규장 마감 대비")
    assert out[0]["vs"] == "지난 금요일(12/18) 미국 정규장 마감 대비"
    early = {"kind": "early", "as_of": "2026-12-21 10:00 KST",
             "morning_followup": {"semis": {"sox_change_pct": 3.1, "stocks": ["삼성전자"], "failed": [],     # [임의]
                                            "session_label": "지난 금요일(12/18)"}},
             "watch_stocks": [{"name": "삼성전자", "change_pct": 2.58}]}                                   # [실제: 사용자 전달]
    assert "(지난 금요일(12/18) 필라델피아 반도체 🔺+3.10%)" in TemplateWriter().write(early, "flat")
    ctx = collect.trading_context(date(2026, 12, 21))
    assert ctx["trading_days_left_this_week"]["days"] == ["12/22(화)", "12/23(수)", "12/24(목)"]   # [실제: 달력]


# ---------- [6] 원/달러 '원' 단위 ----------
def test_fx_unit():
    assert validate.check_fx_unit("• 원/달러 1,332.58 🔽-0.37%")
    assert validate.check_fx_unit("• 원/달러 아침 1,312.29 → 지금 1,309.50 (-2.79원)")
    assert not validate.check_fx_unit("• 원/달러 1,332.58원 🔽-0.37% (12/18(금) 서울 종가 대비)")   # [실제: 사용자 전달]


# ---------- [7] 1조 이상 '1조 2,983억' ----------
def test_jo_format():
    assert closingctx.fmt_eok(12983) == "+1조 2,983억" and closingctx.fmt_eok(-115799) == "-11조 5,799억"
    assert validate.check_jo_format("기관이 12,983억 순매수")
    assert not validate.check_jo_format("기관 +1조 2,983억 · 외국인 -4,240억")


# ---------- [16] 수급 블록 (12/21 실제 마감시황 초안 값) ----------
def _flows_1221():
    # [실제: 사용자 전달 12/21 마감시황 초안 수급] 기타법인은 3주체 합의 반대(추정)
    return {"KOSPI": {"외국인(억원)": -4240, "기관(억원)": 12983, "개인(억원)": -9099},
            "KOSDAQ": {"외국인(억원)": -1026, "기관(억원)": 1285, "개인(억원)": 47}}


def test_flow_blocks_target_format():
    streaks = [{"code": "KOSPI", "actor": "기관", "days": 6, "side": "순매수", "total": 34923,          # [실제: 사용자 전달]
                "amounts": [("2026-12-21", 12983)]},
               {"code": "KOSPI", "actor": "외국인", "days": 11, "side": "순매도", "total": -115799,
                "amounts": [("2026-12-21", -4240), ("2026-12-18", -5863)]}]
    other = {"KOSPI": {"days": 11, "side": "순매수", "total": 73784, "estimated": True, "amounts": []}}
    turns = [{"code": "KOSDAQ", "actor": "외국인", "days": 2, "prev_side": "순매수", "side": "순매도"}]
    b = closingctx.flow_blocks(_flows_1221(), streaks=streaks, other=other, turns=turns)
    body = "\n".join(closingctx.flow_block_text(b))
    assert body == """💰 코스피 수급
• 기관 +1조 2,983억 (6일 연속 순매수 · 누적 +3조 4,923억)
• 기타법인(추정) +356억 (11일 연속 순매수 · 누적 +7조 3,784억)
• 외국인 -4,240억 (11일 연속 순매도 · 누적 -11조 5,799억)
• 개인 -9,099억

💰 코스닥 수급
• 기관 +1,285억
• 개인 +47억
• 기타법인(추정) -306억
• 외국인 -1,026억 (2일 연속 순매수 뒤 매도 전환)
"""
    assert b["KOSPI"]["daily"] and "12/18 -5,863억 · 12/21 -4,240억" in b["KOSPI"]["daily"][1]   # 관리자 메시지용
    snap = {"flow_blocks": b}
    assert validate.check_flow_blocks(body, snap) == []
    # 금액·누적이 다르면 실패 (수급 합계·누적 검사)
    bad = body.replace("누적 -11조 5,799억", "누적 -11조 5,000억")
    assert any("DATA 와 다름" in f for f in validate.check_flow_blocks(bad, snap))
    daily = body + "\n• 외국인 일별: 12/07 -5,863억 · 12/08 -1조 48억 · 12/09 -9,219억"           # [실제: test_closing_p14 값]
    assert any("일별 내역" in f for f in validate.check_flow_blocks(daily, snap))
    assert validate.check_jo_format(body) == []


def test_flow_blocks_intraday_and_short_streak():
    runs = [{"code": "KOSPI", "actor": "외국인", "days": 5, "side": "순매도"},          # [임의]
            {"code": "KOSPI", "actor": "기관", "days": 2, "side": "순매수"}]             # 3일 미만 → 괄호 없음
    b = closingctx.flow_blocks({"KOSPI": _flows_1221()["KOSPI"]}, live=True, runs=runs)
    assert b["KOSPI"]["title"] == "💰 코스피 수급 (장중 잠정)"
    assert "• 외국인 -4,240억 (5일 연속 순매도 흐름)" in b["KOSPI"]["lines"]
    assert "• 기관 +1조 2,983억" in b["KOSPI"]["lines"]
    text = "💰 코스피 수급 (장중 잠정)\n" + "\n".join(b["KOSPI"]["lines"]) + \
           "\n• 코스피 외국인 5거래일 연속 순매도 흐름 (오늘 장중 -2,345억 잠정, 확정은 마감 기준)"
    assert any("잠정 중복" in f for f in validate.check_flow_blocks(text, {"flow_blocks": b}))


# ---------- [9] 장중 전문가 시각: 지금 움직임과 반대면 제외, 장 시작 전 기사 ----------
def test_intraday_expert_filter():
    now = datetime(2026, 12, 21, 12, 30, tzinfo=KST).timestamp()
    v_semi = {"firm": "A증권", "name": "가", "quote": "반도체 업종은 약세 흐름이 이어질 것으로 본다.",          # [임의]
              "published_ts": now - 3600}
    v_ok = {"firm": "B증권", "name": "나", "quote": "코스피는 상승 흐름을 이어갈 것으로 보인다.", "published_ts": now - 3600}
    v_early = {"firm": "C증권", "name": "다", "quote": "지수는 상승 출발할 것",
               "published_ts": datetime(2026, 12, 21, 7, 0, tzinfo=KST).timestamp()}
    kept, notes = freshness.intraday_filter([v_semi, v_ok, v_early], 2.72,
                                            {"삼성전자": 2.58, "SK하이닉스": 1.9}, now)   # 삼성전자 +2.58% [실제: 사용자 전달]
    assert kept == [v_ok]
    assert "반도체" in notes[0] and "삼성전자 +2.58%" in notes[0] and "장 시작 전" in notes[1]


# ---------- [11] 마감 체크포인트: 새벽 발표·같은 날 지표·제목 ----------
def test_closing_checkpoint_rollover_and_companions(monkeypatch):
    def item(kst, name, pri):
        return {"kst": kst, "kst_date": kst.date(), "text": f"{kst:%H:%M} 🇺🇸 {name}", "name": name,
                "priority": pri, "flag": "🇺🇸", "rows": []}
    items = [item(datetime(2026, 12, 23, 0, 0, tzinfo=KST), "미국 소비자신뢰지수", 2),     # [실제: 12/20 주간 preview 일정]
             item(datetime(2026, 12, 23, 22, 30, tzinfo=KST), "미국 근원 PCE 물가", 1),
             item(datetime(2026, 12, 23, 22, 30, tzinfo=KST), "미국 GDP", 2),
             item(datetime(2026, 12, 24, 22, 30, tzinfo=KST), "미국 신규 실업수당 청구건수", 2)]
    monkeypatch.setattr(collect, "_calendar_items", lambda *a, **k: ([dict(i) for i in items], []))
    now = datetime(2026, 12, 21, 16, 0, tzinfo=KST)
    ev = collect.morning_events(_S(), [], now.date(), False, next_day=date(2026, 12, 22), now=now, closing=True)
    assert any(e.startswith("12/23(수) 00:00 🇺🇸 미국 소비자신뢰지수") for e in ev["tomorrow_events"]), ev
    assert any("미국 GDP" in u for u in ev["upcoming_key"]) and any("근원 PCE" in u for u in ev["upcoming_key"])
    snap = {"kind": "closing", "checkpoint_title": "내일 체크포인트", "tomorrow_events": ev["tomorrow_events"],
            "upcoming_key": ev["upcoming_key"]}
    assert any("GDP" in f for f in validate.check_upcoming_kept("👀 내일 체크포인트\n• 12/23(수) 00:00 미국 소비자신뢰지수\n"
                                                                "• 12/23(수) 근원 PCE 물가 (D-2)", snap))
    # 아침(closing=False)은 예전 규칙 그대로
    ev2 = collect.morning_events(_S(), [], now.date(), False, next_day=date(2026, 12, 22), now=now)
    assert not ev2["tomorrow_events"]


# ---------- [12]~[15] 한마디 ----------
def test_remark_facts():
    snap = {"kind": "morning", **collect.trading_context(date(2026, 12, 21)),
            "rankings": {"KOSPI 상승률 상위": []}}
    t = "🐱 경분이 한마디: 25일 연말 휴장 전에 반영될 거래일은 24일 하루입니다."     # [실제: 12/21 아침 한마디 취지]
    assert any("성탄절" in f for f in validate.check_remark_facts(t, snap))
    assert not validate.check_remark_facts("🐱 경분이 한마디: 12/25 성탄절 휴장과 12/31 연말 휴장이 있습니다.", snap)
    assert any("단순 차이" in f for f in validate.check_remark_facts("🐱 경분이 한마디: 기관과 외국인 차이 61억입니다.", snap))
    assert any("시가총액 순위" in f for f in validate.check_remark_facts("• 시총 상위 종목이 강했습니다", snap))
    assert any("평가형" in f for f in validate.check_remark_facts("삼성전자는 시가총액 1위답게 버텼습니다", snap))
