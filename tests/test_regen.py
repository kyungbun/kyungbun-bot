"""regen: 저장된 초안·스냅샷으로 수정 전/후 비교."""
import json
from pathlib import Path

from kyungbun import regen
from kyungbun.writer import TemplateWriter
from tests.test_bot_flow import make_settings

FIX = Path(__file__).parent / "fixtures"


def test_regen_compares_before_after(tmp_path, monkeypatch):
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)
    monkeypatch.setattr(regen, "OUT", tmp_path / "regen")
    (tmp_path / "snapshots").mkdir()
    drafts = {}
    for i, kind in enumerate(regen.KINDS4):
        snap = json.loads((FIX / f"snapshot_{kind}.json").read_text(encoding="utf-8"))
        sp = tmp_path / "snapshots" / f"2026-12-07_0{i}00_{kind}.json"
        sp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
        drafts[kind] = {"kind": kind, "text": f"예전 {kind} 초안\n🔥 특징주\n• 근거 있는 종목 없음으로 생략",
                        "status": "published", "created_at": f"2026-12-07T0{i}:00:00+09:00", "snapshot_path": str(sp)}
    (tmp_path / "drafts.json").write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    out = []
    res = regen.run(make_settings(), __import__("datetime").date(2026, 12, 7), TemplateWriter(), dm=False,
                    refetch=False, say=out.append)
    assert [r["kind"] for r in res] == list(regen.KINDS4)
    for r in res:
        assert r["before"].startswith("예전") and r["before_checks"]      # 예전 초안은 내부 문구로 실패
        # 예시 스냅샷들은 서로 따로 만든 가짜 숫자라 '아침 기준가와 다름' 경고는 정상 → 그 외 실패가 없어야 함
        others = [c for c in r["after_checks"] if not c.startswith("기준가/수급 경고: 코스")]
        assert others == [], (r["kind"], others)
    assert (tmp_path / "regen" / "2026-12-07_closing.json").exists() and "[수정 후]" in out[0]


def test_regen_report_and_expert_audit(tmp_path, monkeypatch):
    """예전 스냅샷의 전문가 기사: 검색 날짜는 오늘인데 원문은 지난주 → 제외되고 보고서에 사유가 남음."""
    from datetime import date
    from kyungbun.sources import experts
    monkeypatch.setattr(regen, "DATA_DIR", tmp_path)
    monkeypatch.setattr(regen, "OUT", tmp_path / "regen")
    (tmp_path / "snapshots").mkdir()
    snap = json.loads((FIX / "snapshot_morning.json").read_text(encoding="utf-8"))
    ts = snap["as_of_ts"]
    snap["expert_views"] = [
        {"firm": "키움증권", "name": "한지영", "headline": "다음 주 FOMC 25bp 인상 유력", "source": "한국경제",
         "summary": "한지영 키움증권 연구원은 다음 주 25bp 인상이 유력하다고 말했다.", "link": "https://n.news.naver.com/old",
         "naver_link": "https://n.news.naver.com/old", "published_ts": ts - 3600},
        {"firm": "삼성증권", "name": "김예시", "headline": "관망", "source": "매일경제", "summary": "",
         "link": "https://n.news.naver.com/nodate", "published_ts": ts - 3600}]
    pages = {"https://n.news.naver.com/old": ('<x data-date-time="2026-12-02 08:00:00"></x><article id="dic_area">'
                                              '한지영 키움증권 연구원은 다음 주 25bp 인상이 유력하다고 말했다.</article>'),
             "https://n.news.naver.com/nodate": '<article id="dic_area">김예시 삼성증권 연구원은 관망을 권했다.</article>'}
    monkeypatch.setattr(experts, "fetch_article", lambda u: (experts._page_ts(pages[u]), experts._body(pages[u])))
    sp = tmp_path / "snapshots" / "2026-12-07_0740_morning.json"
    sp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "drafts.json").write_text(json.dumps({"a": {
        "kind": "morning", "text": "☀️ 아침\n🎙 전문가 시각\n• 키움증권 한지영: FOMC 25bp 인상 유력 (한국경제)",
        "status": "published", "created_at": "2026-12-07T07:50:00+09:00", "snapshot_path": str(sp)}}, ensure_ascii=False),
        encoding="utf-8")
    res = regen.run(make_settings(), date(2026, 12, 7), TemplateWriter(), dm=False, refetch=False, say=lambda *_: None)
    r = res[0]
    assert any("수집된 기사에 없는 사람" in c for c in r["before_checks"])      # 예전 글의 전문가 줄은 이제 실패
    assert "한지영" not in r["after"]
    report = (tmp_path / "regen" / "2026-12-07_regen_report.txt").read_text(encoding="utf-8")
    assert "전문가 기사 점검" in report and "원문 확인 안 함" in report


def test_audit_experts_reasons(monkeypatch):
    from kyungbun.sources import experts
    from zoneinfo import ZoneInfo
    pages = {"u1": ('<x data-date-time="2026-12-02 08:00:00"></x><article id="dic_area">'
                    '한지영 키움증권 연구원은 다음 주 인상이 유력하다고 말했다.</article>'),
             "u2": '<article id="dic_area">김예시 삼성증권 연구원은 관망을 권했다.</article>'}
    monkeypatch.setattr(experts, "fetch_article", lambda u: (experts._page_ts(pages[u]), experts._body(pages[u])))
    now = 1796597100.0
    views = [{"firm": "키움증권", "name": "한지영", "headline": "h", "link": "u1", "published_ts": now - 3600},
             {"firm": "삼성증권", "name": "김예시", "headline": "h", "link": "u2", "published_ts": now - 3600}]
    kept, audit = regen.audit_experts(views, now, 16, ZoneInfo("Asia/Seoul"))
    assert kept == []
    assert "원문 발행 12/02 08:00" in audit[0] and "16시간 초과" in audit[0]
    assert "발행일을 확인할 수 없음" in audit[1]
