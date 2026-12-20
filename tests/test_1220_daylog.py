"""12/20 주간 브리핑 미도착 점검용 daylog (모의 테스트). 날짜는 [실제: 달력], 초안·로그 내용은 [임의]."""
import json
from datetime import date

from kyungbun import daylog, postcheck


def test_daylog_reports_snapshot_draft_and_log(tmp_path):
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "2026-12-20_2100_weekly.json").write_text("{}", encoding="utf-8")
    (tmp_path / "drafts.json").write_text(json.dumps({"ab12": {
        "id": "ab12", "kind": "weekly", "status": "expired", "created_at": "2026-12-20T21:04:00+09:00",
        "deadline": "2026-12-20T22:30:00+09:00", "checks": ["발표 결과 누락: 'x'"]}}), encoding="utf-8")   # [임의]
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "bot.log").write_text(
        "2026-12-20 21:00:00,001 INFO kyungbun.bot: briefing job start: weekly\n"
        "2026-12-19 21:00:00,001 INFO kyungbun.bot: briefing job start: weekly\n", encoding="utf-8")   # [임의]
    out = daylog.run(date(2026, 12, 20), "weekly", data_dir=tmp_path)
    assert "2026-12-20_2100_weekly.json" in out
    assert "마감 취소" in out and "검증 실패: 발표 결과 누락" in out
    assert "briefing job start: weekly" in out and "2026-12-19" not in out.split("봇 로그")[1]
    empty = daylog.run(date(2026, 12, 21), "weekly", data_dir=tmp_path)
    assert "수집이 돌지 않았거나" in empty and "관리자 검수 메시지까지 가지 않음" in empty


def test_daylog_whitelisted():
    args, why = postcheck.parse("daylog 2026-12-20 --kind weekly")
    assert args == ["daylog", "2026-12-20", "--kind", "weekly"], why
    assert postcheck.parse("daylog 2026-12-20 --kind flash")[0] is None
