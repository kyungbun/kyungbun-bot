from types import SimpleNamespace

from kyungbun.sources import yahoo


def test_429_retries_alternate_host_and_counts(monkeypatch):
    calls = []
    codes = [429, 429, 200]

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        code = codes.pop(0)
        def rfs():
            if code >= 400:
                raise RuntimeError(f"{code} Too Many Requests")
        return SimpleNamespace(status_code=code, raise_for_status=rfs, json=lambda: {"ok": 1})
    monkeypatch.setattr(yahoo.requests, "get", fake_get)
    monkeypatch.setattr(yahoo, "RETRY_WAITS", (0, 0, 0))
    monkeypatch.setattr(yahoo, "MIN_GAP", 0)
    url = yahoo.URL.format(symbol="^KS11")
    assert yahoo.get_json(url, {"range": "1mo"}) == {"ok": 1}
    assert "query1" in calls[0] and "query2" in calls[1] and "query1" in calls[2]
    assert yahoo.stats() == {"429": 2, "recovered": 1}
    assert yahoo.get_json(url, {"range": "1mo"}) == {"ok": 1} and len(calls) == 3          # 캐시


def test_429_gives_up_after_retries(monkeypatch):
    def fake_get(url, params=None, headers=None, timeout=None):
        def rfs():
            raise RuntimeError("429 Too Many Requests")
        return SimpleNamespace(status_code=429, raise_for_status=rfs, json=lambda: {})
    monkeypatch.setattr(yahoo.requests, "get", fake_get)
    monkeypatch.setattr(yahoo, "RETRY_WAITS", (0, 0, 0))
    monkeypatch.setattr(yahoo, "MIN_GAP", 0)
    try:
        yahoo.get_json(yahoo.URL.format(symbol="X"), {"range": "1d"})
        raise AssertionError("실패해야 함")
    except RuntimeError as e:
        assert "429" in str(e)
    assert yahoo.stats() == {"429": 4, "failed": 1}
