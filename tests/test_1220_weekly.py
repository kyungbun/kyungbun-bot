"""12/20 주간 브리핑 점검 (모의 테스트). 날짜·요일은 [실제: 달력], 그 밖의 값은 [임의]."""
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from kyungbun import daylog, postcheck, releases, weekreview

KST = ZoneInfo("Asia/Seoul")
SUN = datetime(2026, 12, 20, 21, 0, tzinfo=KST)           # 일요일 [실제: 달력]


class _S:
    raw = {"calendar": {}}
    extra_holidays = []
    tz = KST


def test_weekly_unconfirmed_merged_and_no_empty_time(monkeypatch):
    # 12/20 작업 환경 preview weekly: 날짜마다 '결과 확인 못 함 ... ( 발표)' 10줄 [실제: 작업 환경 실행, 나스닥 응답 없음]
    days = weekreview.week_days(SUN.date())
    rels = [releases.unconfirmed("실적", f"미국 {d.month}/{d.day}(현지) 대형주 실적", "", "나스닥 실적 일정 응답 없음")
            for d in days]
    rels += [releases.unconfirmed("지표", f"미국 {d.month}/{d.day}(현지) 경제지표", "", "나스닥·ForexFactory 일정 모두 응답 없음")
             for d in days]
    rels.append({"time": "12/17 22:30", "lines": ["미국 신규 실업수당 청구건수 181K"]})          # [임의]
    lines, _ = weekreview.release_lines(_S(), SUN, [], days, collect=lambda *a, **k: (rels, []))
    assert lines == [
        "미국 12/14~12/18(현지) 대형주 실적: 결과 확인 못 함 (나스닥 실적 일정 응답 없음)",
        "미국 12/14~12/18(현지) 경제지표: 결과 확인 못 함 (나스닥·ForexFactory 일정 모두 응답 없음)",
        "미국 신규 실업수당 청구건수 181K (12/17 22:30 발표)",
    ], lines
    assert not any("( 발표)" in l for l in lines)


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
