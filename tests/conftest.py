import pytest

from kyungbun import remarks


@pytest.fixture(autouse=True)
def _isolated_remarks(tmp_path, monkeypatch):
    """테스트가 실제 data/recent_remarks.json 을 건드리지 않게."""
    monkeypatch.setattr(remarks, "FILE", tmp_path / "recent_remarks.json")
