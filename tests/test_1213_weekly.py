"""12/13 [4] 주간 브리핑: 지난주 돌아보기, 환율 설명문 축약, 다음 주 주목 포인트 한국 시장 줄.
사이드카 12/11 09:07 은 [실제: 구글 뉴스 12/11 10:2x, verification_log 12/11], 수급·발표 값은 [임의]."""
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kyungbun import validate, weekreview
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
SUN = datetime(2026, 12, 13, 21, 0, tzinfo=KST)
FIX = Path(__file__).parent / "fixtures"


def test_week_days():
    assert weekreview.week_days(date(2026, 12, 13)) == [date(2026, 12, d) for d in range(7, 12)]
    assert weekreview.week_days(date(2026, 12, 27))[-1] == date(2026, 12, 24)        # 12/25 휴장 [실제: 공휴일]


def _flows(f, i, k):          # [임의] 억원
    return {"KOSPI": {"외국인(억원)": f, "기관(억원)": i, **({"개인(억원)": k} if k is not None else {})}}


def test_flows_sum_and_drop_actor_with_missing_day():
    days = weekreview.week_days(date(2026, 12, 13))
    data = {d: _flows(-1000.0, 500.0, 500.0 if d != days[2] else None) for d in days}
    out = weekreview.flows(days, load=data.get)
    assert out[0]["text"] == "코스피 외국인 -5,000억 · 기관 +2,500억 (12/7~12/11 5거래일 마감 확정치 합계)"   # 개인: 하루 없음 → 생략
    assert weekreview.flows(days, load=lambda d: None) == []


def test_halts_from_state_or_snapshot(tmp_path):
    days = weekreview.week_days(date(2026, 12, 13))
    snap = {"market_halts": [{"text": "코스피 매도 사이드카 발동 (09:07)"}]}
    (tmp_path / "2026-12-11_1600_closing.json").write_text(json.dumps(snap), encoding="utf-8")
    out = weekreview.halts(days, snap_dir=tmp_path)
    assert out == [{"date": "2026-12-11", "text": "12/11(금) 코스피 매도 사이드카 발동 (09:07)"}]


def test_build_empty_section_omitted():
    s = type("S", (), {"extra_holidays": []})()
    out = weekreview.build(s, SUN, [], snap_dir=Path("/nonexistent"), collect=lambda *a, **k: ([], []))
    assert out["week_review"] == {}


def _snap():
    snap = json.loads((FIX / "snapshot_weekly.json").read_text(encoding="utf-8"))
    snap["week_review"] = {"releases": ["미국 11월 CPI: 전년비 3.7%(예상 3.7%) · 전월비 -0.1%(예상 -0.1%) → 예상 부합 (12/10 22:30 발표)"],
                           "halts": [{"date": "2026-12-11", "text": "12/11(금) 코스피 매도 사이드카 발동 (09:07)"}],
                           "flows": [{"code": "KOSPI", "text": "코스피 외국인 -5,000억 (12/7~12/11 5거래일 마감 확정치 합계)"}]}
    return snap


def test_template_writer_and_validation():
    snap = _snap()
    text = TemplateWriter().write(snap, "flat")
    assert "🔁 지난주 돌아보기" in text and "• 12/11(금) 코스피 매도 사이드카 발동 (09:07)" in text
    assert validate.check_week_review(text, snap) == []
    assert any("지난주 돌아보기" in f for f in validate.check_week_review(text.replace("🔁 지난주 돌아보기", "🔁 지난주"), snap))
    assert validate.check_week_review(text, dict(snap, week_review={})) == []


def test_kr_point_required():
    snap = {"kind": "weekly"}
    no = "👀 다음 주 경분이가 주목하는 포인트\n• 🇺🇸 PPI 발표\n• 🇪🇺 ECB 금리 결정\n"
    assert validate.check_weekly_kr_point(no, snap)
    yes = no + "• 🇰🇷 12/17(목) 국내 선물·옵션 동시만기\n"
    assert validate.check_weekly_kr_point(yes, snap) == []
    assert validate.check_weekly_kr_point(no, {"kind": "closing"}) == []


def test_full_validate_on_template_weekly():
    """돌아보기 줄이 다른 검사(숫자 대조 등)에 걸리지 않는지: 템플릿 초안 전체 검증에서 새로 생긴 실패가 없어야 함."""
    snap = _snap()
    base = validate.check(TemplateWriter().write(dict(snap, week_review={}), "flat"), dict(snap, week_review={}))
    now = validate.check(TemplateWriter().write(snap, "flat"), snap)
    new = [f for f in now if f not in base]
    assert [f for f in new if "주목 포인트" not in f] == [], new


def test_remarks_sent_between(tmp_path):
    """[5] 서버 발송본 한마디 뽑기 (문장은 [임의])."""
    from kyungbun import remarks
    f = tmp_path / "drafts.json"
    f.write_text(json.dumps({
        "a": {"kind": "morning", "status": "published", "created_at": "2026-12-08T07:46:00+09:00", "mood": "down",
              "text": "본문\n🐱 경분이 한마디: 첫 문장입니다.\n\n⚠️ 면책"},
        "b": {"kind": "closing", "status": "rejected", "created_at": "2026-12-08T16:05:00+09:00", "mood": "up",
              "text": "🐱 경분이 한마디: 안 나간 문장"},
        "c": {"kind": "weekly", "status": "published", "created_at": "2026-12-14T21:01:00+09:00", "mood": "flat",
              "text": "🐱 경분이 한마디: 기간 밖"}}), encoding="utf-8")
    rows = remarks.sent_between(date(2026, 12, 7), date(2026, 12, 13), f)
    assert [(r["date"], r["kind"], r["remark"]) for r in rows] == [("2026-12-08", "morning", "첫 문장입니다.")]
