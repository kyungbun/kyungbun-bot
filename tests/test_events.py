

def test_bot_writes_local_file_and_reads_legacy(tmp_path, monkeypatch):
    from datetime import date
    from kyungbun import events
    events.save({"2026-12-10": ["예전 일정"]}, events.LEGACY_FILE)
    assert events.on(date(2026, 12, 10)) == ["예전 일정"]               # 이어받기
    events.add(date(2026, 12, 11), "새 일정")
    assert events.EVENTS_FILE.exists()
    assert "새 일정" not in events.LEGACY_FILE.read_text(encoding="utf-8")   # 저장소 파일은 안 건드림
    assert events.on(date(2026, 12, 10)) == ["예전 일정"]
