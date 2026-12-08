"""regen 2026-12-08 보고서 피드백 1~3. 값 표시: [실제: 출처] / [임의]."""
import json
from datetime import date
from pathlib import Path

from kyungbun import closingctx as cc, collect, regen, validate
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

FIX = Path(__file__).parent / "fixtures"
# [실제: 12/8 12:30 발송본, 사용자 전달] 코스피 개인 -66 / 외국인 -6,785 / 기관 +3,019 (억원)
MIDDAY_FLOWS = {"KOSPI": {"개인(억원)": -66.0, "외국인(억원)": -6785.0, "기관(억원)": 3019.0}}


def test_midday_flow_lead_is_estimated_other():
    lead = cc.flow_lead(MIDDAY_FLOWS)["KOSPI"]
    assert lead["lead"] == "기타법인" and lead["amount"] == 3832              # -(-66-6785+3019)
    assert lead["text"] == "코스피 순매수 1위 기타법인(추정) +3,832억 (2위 기관 +3,019억, 1.3배)"


def test_midday_opening_institution_hero_fails():
    snap = {"kind": "midday", "flow_lead": cc.flow_lead(MIDDAY_FLOWS)}
    # [실제: 12/8 regen 12:30 첫 문장 일부, 사용자 전달]
    bad = "🔔 12/8(화) 경분이 점심 시황\n🌤 외국인이 대규모로 팔았지만 기관 매수가 지수를 받치는 모습입니다.\n• 코스피"
    assert any("수급 해석 오류" in f for f in validate.check_flow_lead(bad, snap))
    ok = "🔔 12/8(화) 경분이 점심 시황\n🌤 외국인 매도에도 기타법인(추정) 매수가 기관보다 크게 들어와 지수를 받쳤습니다.\n• 코스피"
    assert validate.check_flow_lead(ok, snap) == []
    assert validate.check_flow_lead(bad, {"kind": "morning", "flow_lead": snap["flow_lead"]}) == []


def test_regen_morning_does_not_refetch_calendar(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("regen 이 일정을 새로 받으면 안 됨")
    monkeypatch.setattr(collect, "morning_events", boom)
    monkeypatch.setattr(collect, "_last_week_kr", boom)
    snap = json.loads((FIX / "snapshot_morning.json").read_text(encoding="utf-8"))
    # [임의] 스냅샷 일정 값 그대로 남는지
    snap["today_events"] = ["12:00 중국 무역수지 (예상 118.50B)"]
    snap.pop("missing_values", None)
    out = regen.upgrade(snap, make_settings(), None, refetch=True)
    assert out["today_events"] == ["12:00 중국 무역수지 (예상 118.50B)"]
    snap2 = {k: v for k, v in snap.items() if k not in ("today_events", "tomorrow_events")}
    out2 = regen.upgrade(snap2, make_settings(), None, refetch=True)
    assert any("일정" in m for m in out2["missing_values"])
    assert "[실제 값 없음]" in TemplateWriter().write(out2, "flat")


def test_regen_closing_gets_p14_sections(tmp_path, monkeypatch):
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)
    snap = json.loads((FIX / "snapshot_closing.json").read_text(encoding="utf-8"))
    for k in ("flow_lead", "intraday_path", "theme_outcome", "alert_outcome", "tomorrow_events", "upcoming_key"):
        snap.pop(k, None)
    snap["investor_flows"] = {"KOSPI": {"개인(억원)": -12000.0, "외국인(억원)": -216.0, "기관(억원)": 3073.0,
                                        "기타법인(억원)": 9143.0}}     # 기관·기타법인 [실제: 12/8 마감 발송본], 개인·외국인 [임의]
    out = regen.upgrade(snap, make_settings(), None, refetch=True, snap_dir=tmp_path)
    assert out["flow_lead"]["KOSPI"]["lead"] == "기타법인"
    assert "intraday_path" in out and "theme_outcome" in out and "morning_vs_close" in out
    assert any("다음 거래일 일정" in m for m in out["missing_values"])
    text = TemplateWriter().write(out, "flat")
    assert "다음 거래일 일정 (그날 마감 수집 기록에 없음): [실제 값 없음]" in text
