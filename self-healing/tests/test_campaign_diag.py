import pandas as pd

from selfheal.experiments import diag_p99


def test_diag_summary_flags_throttling_during_spikes():
    df = pd.DataFrame({"p99": [25, 25, 600, 700, 25, 25], "rps": [18] * 6,
                       "throttle:frontend": [0.01, 0.0, 0.30, 0.40, 0.02, 0.01],
                       "throttle:cartservice": [0.0] * 6,
                       "steal:10.0.1.5:9100": [0.0, 0.001, 0.0, 0.001, 0.0, 0.0]})
    s = diag_p99.summarize(df)
    assert s["spike_pct"] == 33.3 and s["series"]["throttle:frontend"]["when_spike"] == 0.35
    lines = diag_p99.verdict(s)
    assert any(l.startswith("(A) throttle:frontend") for l in lines)
    assert not any("steal" in l for l in lines)


def test_diag_verdict_when_nothing_stands_out():
    df = pd.DataFrame({"p99": [25, 600, 25], "rps": [18] * 3, "throttle:frontend": [0.0] * 3,
                       "steal:n1": [0.0] * 3})
    assert diag_p99.verdict(diag_p99.summarize(df))[0].startswith("Khong thay")


def test_diag_fetch_builds_one_column_per_container_and_node(monkeypatch):
    def fake_get(url, timeout, params):
        q = params["query"]
        if "throttled" in q:
            result = [{"metric": {"deployment": "frontend"}, "values": [[1.0, "0.1"], [16.0, "0.2"]]},
                      {"metric": {"deployment": "cartservice"}, "values": [[1.0, "0"], [16.0, "0"]]}]
        elif "steal" in q or "idle" in q:
            result = [{"metric": {"instance": "n1"}, "values": [[1.0, "0"], [16.0, "0.01"]]}]
        else:
            result = [{"metric": {}, "values": [[1.0, "25"], [16.0, "600"]]}]
        return type("R", (), {"raise_for_status": lambda self: None,
                              "json": lambda self: {"data": {"result": result}}})()
    monkeypatch.setattr(diag_p99.requests, "get", fake_get)
    df = diag_p99.fetch("http://x", minutes=10, end=100.0)
    assert {"p99", "rps", "throttle:frontend", "throttle:cartservice", "steal:n1", "node_busy:n1"} <= set(df.columns)
    assert list(df.index) == [1.0, 16.0] and df.loc[16.0, "throttle:frontend"] == 0.2


def test_diag_throttle_is_grouped_by_deployment_not_container():
    # 03/12 kind: moi container Online Boutique ten "server" -> gom theo container lan 10 dich vu thanh 1 chuoi
    q = diag_p99.QUERIES["throttle"]
    assert "sum by (deployment)" in q and "label_replace" in q and "sum by (container)" not in q
    assert diag_p99.LABEL["throttle"] == "deployment"
