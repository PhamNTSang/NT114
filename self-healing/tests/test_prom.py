import pytest
import requests

from selfheal import prom


def test_strict_client_raises_when_prometheus_unreachable(monkeypatch):
    # 01/12 EKS dot 2: port-forward chet -> truoc day tra 0 (P99 = 0 "khoe") va van tiem loi
    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(prom.requests, "get", down)
    monkeypatch.setattr(prom.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="port-forward"):
        prom.PromClient("http://localhost:9090", strict=True).query("up")


def test_default_client_keeps_old_behaviour(monkeypatch):
    # controller trong cum (image da khoa) giu cach cu: loi -> gia tri mac dinh
    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(prom.requests, "get", down)
    assert prom.PromClient("http://x").query("up", default=0.0) == 0.0


def test_strict_client_recovers_after_transient_error(monkeypatch):
    calls = {"n": 0}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"result": [{"metric": {}, "value": [0, "42"]}]}}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.ConnectionError("blip")
        return Resp()
    monkeypatch.setattr(prom.requests, "get", flaky)
    monkeypatch.setattr(prom.time, "sleep", lambda s: None)
    assert prom.PromClient("http://x", strict=True).query("up") == 42.0
