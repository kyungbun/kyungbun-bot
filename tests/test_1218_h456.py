"""12/18 [H4]·[H5]·[H6] (모의 테스트). 값 출처는 줄마다 [실제: 출처] / [임의]."""
import json
from datetime import date
from zoneinfo import ZoneInfo

from kyungbun import collect, postcheck, recheck, remarks, sentlog, validate
from kyungbun.writer import expert_line

KST = ZoneInfo("Asia/Seoul")
# EWY 일봉 (종가, 수정 종가) [실제: 야후 EWY 12/17 조회]
EWY_BARS = {date(2026, 12, 14): (139.47, 123.388), date(2026, 12, 15): (119.32, 119.32), date(2026, 12, 16): (123.53, 123.53)}
DIV = {"div": 16.082, "div_dates": [1797345000.0], "split": 1.0}                     # [실제: 야후 events]


# [H4]1 미국 종가 등락률을 그 거래일 일봉으로 고정
def test_pin_us_close_uses_daily_bars():
    rows = [{"symbol": "^GSPC", "basis": "미국 종가", "price": 7000.0, "change_pct": -0.15},          # 장 밖 1일 시세 등락 [실제: 12/17 23:05 DM -0.15%], 값 [임의]
            {"symbol": "^TNX", "basis": "미국 종가", "price": 4.97, "change_bp": 1.0},                 # [임의]
            {"symbol": "KRW=X", "basis": "실시간", "price": 1400.0, "change_pct": 0.1}]               # [임의] 실시간은 손대지 않음
    bars = {"^GSPC": {date(2026, 12, 15): (6918.6, 6918.6), date(2026, 12, 16): (7000.0, 7000.0)},  # [임의] → +1.18%
            "^TNX": {date(2026, 12, 15): (4.894, 4.894), date(2026, 12, 16): (4.97, 4.97)}}
    collect.pin_us_close(rows, date(2026, 12, 16), [], bars_of=bars.__getitem__)
    assert round(rows[0]["change_pct"], 2) == 1.18 and rows[0]["pinned_to"] == "2026-12-16"
    assert rows[1]["change_bp"] == 7.6 and rows[1]["change_pct"] is None
    assert rows[2]["change_pct"] == 0.1


def test_pin_keeps_dividend_adjusted_change():
    rows = [{"symbol": "EWY", "basis": "미국 종가", "price": 119.32, "change_pct": -3.30}]
    collect.pin_us_close(rows, date(2026, 12, 15), [], bars_of=lambda s: EWY_BARS)
    assert round(rows[0]["change_pct"], 2) == -3.30                                                # 분배락 날도 -3.30% [실제]


# [H4]2 EWY: 가격 있는 마지막 발송본까지 거슬러 봄
def test_prev_sent_skips_priceless_morning(monkeypatch):
    from kyungbun import repeat
    sent = [{"kind": "morning", "created_at": "2026-12-15T07:46:00", "text": "• 한국 ETF(EWY) 139.47 🔽-2.05%"},  # 가격 [실제]
            {"kind": "morning", "created_at": "2026-12-16T07:46:00", "text": "• 한국 ETF(EWY) 🔽-3.30%"}]          # 가격 없음 [실제]
    monkeypatch.setattr(repeat, "_published", lambda path: sent)
    assert collect._prev_sent_ewy(date(2026, 12, 17)) == (139.47, "2026-12-15")


def test_ewy_two_sessions_back_explained_by_distribution():
    rows = [{"symbol": "EWY", "price": 123.53, "change_pct": 3.5283, "pinned_to": "2026-12-16"}]     # [실제: 12/17 아침]
    msg, w = collect.ewy_price_check(rows, date(2026, 12, 17), KST, prev=(139.47, "2026-12-15"),
                                     events_of=lambda s, t: DIV, bars_of=lambda s: EWY_BARS)
    assert "12/14→12/16 수정 종가" in msg and "12/15 분배금 16.08달러 반영하면 123.53" in msg and rows[0]["price"] == 123.53


# [H4]3 전문가 줄
def test_expert_line_no_name_repeat_and_short():
    x = {"firm": "키움증권", "name": "한지영", "source": "연합뉴스",                                   # 이름·회사 [실제: 12/17 DM]
         "quote": "한지영 키움증권 연구원은 " + "반도체 업종 변동성이 커질 수 있다. " * 6}           # 문장 [임의]
    line = expert_line(x)
    assert line.startswith("• 키움증권 한지영: 반도체") and line.count("한지영") == 1 and len(line) < 130


# [H4]4 일정 줄의 PCE 는 '다룸'이 아님
def test_schedule_lines_not_counted_as_event():
    body = "⏳ 다가오는 주요 일정\n• 12/23(수) 22:30 🇺🇸 미국 근원 PCE 물가 (D-5)\n\n🐱 경분이 한마디: 오늘은 조용했습니다."  # 일정 줄 [실제 형식]
    assert sentlog.events_in(body) == []
    assert sentlog.events_in("• 간밤 PCE 물가가 예상보다 높았습니다") == ["PCE"]                     # [임의]


# [H5] 규칙 문구 새어 나옴·틀 반복
def test_rule_leak_and_frame_repeat():
    s1 = "외국인은 순매도, 기관은 순매수로 두 주체의 방향은 같습니다(기간은 서로 다름)."              # '(기간은 서로 다름)' [실제: 12/18 10:00], 앞 [임의]
    s2 = "차이는 약 39억원으로, 오전 지수가 +0.30%에 머문 숫자와 같은 시간에 나타났습니다."         # [실제: 12/18 12:30]
    for s in (s1, s2):
        assert any(p.startswith("규칙 문구 새어 나옴") for p in remarks.tone_problems(s, []))
    assert remarks.tone_problems("기타법인(추정)은 9거래일째 순매수입니다.", []) == []                 # [임의] '(추정)'은 통과
    prev = ["필라델피아 반도체지수 상승률이 나스닥의 2.5배였습니다."]                               # 틀 [실제: 12/17 아침], 문장 [임의]
    assert remarks.frame_repeat("반도체지수 상승률이 코스피의 3배입니다.", prev)                     # [실제 틀: 12/18 아침]
    assert remarks.frame_repeat("외국인은 9거래일째 순매도입니다.", prev) == []
    assert validate.check_rule_leak("📊 수급\n• 외국인 순매도 (기준 시점 다름)\n🐱 경분이 한마디: 조용합니다.", {})


# [H6] 발송본 재검사
def test_recheck_lists_only_new_failures(tmp_path):
    snap = tmp_path / "s.json"
    snap.write_text(json.dumps({"kind": "morning"}), encoding="utf-8")
    drafts = {"a": {"status": "published", "kind": "morning", "created_at": "2026-12-17T07:46:00", "text": "본문 A",
                    "snapshot_path": str(snap), "checks": ["발표 결과: 옛 실패"]},
              "b": {"status": "published", "kind": "closing", "created_at": "2026-12-17T16:00:00", "text": "본문 B",
                    "snapshot_path": str(snap), "checks": []},
              "c": {"status": "published", "kind": "midday", "created_at": "2026-12-01T12:30:00", "text": "오래됨",
                    "snapshot_path": str(snap)}}                                                   # 7일 밖 [임의]
    p = tmp_path / "drafts.json"
    p.write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    fake = lambda text, s: ["발표 결과: 옛 실패 다시", "한마디 톤: 규칙 문구 새어 나옴"] if text == "본문 A" else []   # noqa: E731 [임의]
    out = recheck.run(7, today=date(2026, 12, 18), drafts_path=p, check=fake)
    assert out.startswith("[발송본 재검사] 최근 7일 2개 중 새로 실패 1개")
    assert "한마디 톤: 규칙 문구 새어 나옴" in out and "옛 실패 다시" not in out


def test_every_deploy_item_runs_once_per_commit(tmp_path):
    plan = tmp_path / "plan.yaml"
    plan.write_text("items:\n  - id: every-x\n    every_deploy: true\n    cmd: recheck --days 7\n", encoding="utf-8")
    done, sent = tmp_path / "done.json", []
    runner = lambda a: (0, "ok")                                                                      # noqa: E731
    assert postcheck.run_pending(sent.append, plan, done, runner=runner, commit="abc1234 커밋") == ["every-x@abc1234"]
    assert postcheck.run_pending(sent.append, plan, done, runner=runner, commit="abc1234 커밋") == []
    assert postcheck.run_pending(sent.append, plan, done, runner=runner, commit="def5678 다음") == ["every-x@def5678"]
