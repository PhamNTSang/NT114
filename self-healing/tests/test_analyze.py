import pandas as pd

from selfheal.experiments.analyze import holm, significance


def test_holm_matches_textbook_example():
    adj = holm([0.01, 0.04, 0.03, 0.005])
    assert [round(x, 3) for x in adj] == [0.03, 0.06, 0.06, 0.02]


def test_significance_uses_adjusted_p():
    rows = []
    for method, mttr in (("hybrid", 10.0), ("native", 200.0), ("rule", 11.0)):
        for i in range(8):
            rows.append({"mode": "sim", "method": method, "tag": "", "mttr_s": mttr + i,
                         "scr": 0.9 if method == "hybrid" else 0.5, "rc_replica_s": 300.0})
    sig = significance(pd.DataFrame(rows))
    assert {"p_value", "p_holm", "significant_0.05"} <= set(sig.columns)
    assert (sig.p_holm >= sig.p_value).all()
    native = sig[(sig.baseline == "native") & (sig.metric == "mttr_s")].iloc[0]
    assert native["significant_0.05"]


def _rows(method, tag, mttr, rca=True, n=6):
    return [{"mode": "sim", "method": method, "tag": tag, "rep": i % 3, "scenario": 1 + i // 3,
             "mttr_s": mttr + i, "scr": 0.8, "rc_replica_s": 100.0 + i, "recovered": True, "ae": 1,
             "svr": 0.0, "rca_correct": rca} for i in range(n)]


def test_rca_only_for_methods_using_llm():
    from selfheal.experiments.analyze import summary
    df = pd.DataFrame(_rows("hybrid", "", 10) + _rows("native", "", 200) + _rows("rl", "_nollm", 12, rca=False))
    df["variant"] = df.method + df.tag
    s = summary(df)
    assert s.loc[("sim", "hybrid"), "RCA"] == 1.0
    assert pd.isna(s.loc[("sim", "native"), "RCA"]) and pd.isna(s.loc[("sim", "rl_nollm"), "RCA"])


def test_forecast_ttd_pairs_by_rep_only_kb6_live_hybrid():
    from selfheal.experiments.analyze import forecast_ttd

    def row(tag, rep, ttd, scenario=6, mode="live", method="hybrid"):
        return {"mode": mode, "method": method, "tag": tag, "rep": rep, "scenario": scenario, "ttd_s": ttd}
    rows = [row("", r, 20.0 + r) for r in range(5)] + [row("_nofc", r, 40.0 + r) for r in range(5)]
    rows += [row("", 0, 999.0, scenario=3), row("", 0, 999.0, method="rule"), row("_nofc", 0, 1.0, mode="sim")]
    out = forecast_ttd(pd.DataFrame(rows)).iloc[0]
    assert out.n_pairs == 5 and out.pairs_earlier_with_forecast == 5
    assert out.ttd_forecast_mean == 22.0 and out.ttd_noforecast_mean == 42.0
    assert round(out.p_value, 4) == round(1 / 32, 4)           # ca 5 cap som hon -> p nho nhat voi n = 5
    assert forecast_ttd(pd.DataFrame([row("", 0, 20.0)])).empty  # chua chay live-nofc -> bo qua


def test_ablation_tests_paired_with_full():
    from selfheal.experiments.analyze import ablation_tests
    df = pd.DataFrame(_rows("rl", "_full", 10) + _rows("rl", "_nobc", 10) + _rows("rl", "_nollm", 30))
    abl = ablation_tests(df)
    nobc = abl[(abl.variant == "_nobc") & (abl.metric == "mttr_s")].iloc[0]
    assert nobc.p_value == 1.0 and nobc.diff_pct == 0          # giong het ban day du
    nollm = abl[(abl.variant == "_nollm") & (abl.metric == "mttr_s")].iloc[0]
    assert nollm.diff_pct > 0 and {"p_holm", "significant_0.05"} <= set(abl.columns)


def test_forecast_segments_split_on_time_gaps():
    # 06/12: tap kiem dinh LSTM = cac khoi tach roi; hinh khong duoc noi lien qua cho dut
    import numpy as np
    from selfheal.experiments.plots import forecast_segments
    ts = np.r_[np.arange(0, 45, 15), np.arange(5000, 5060, 15), np.arange(9000, 9030, 15)].astype(float)
    assert forecast_segments(ts) == [(0, 3), (3, 7), (7, 9)]
    assert forecast_segments(np.arange(0, 150, 15.0)) == [(0, 10)]


def test_rsr_strict_excludes_episodes_that_cascaded():
    from selfheal.experiments.analyze import summary
    rows = _rows("native", "", 200, n=4)
    for r, casc, rec in zip(rows, [True, True, False, False], [True, False, True, False]):
        r["cascade"], r["recovered"] = casc, rec
    df = pd.DataFrame(rows)
    df["variant"] = df.method + df.tag
    s = summary(df).loc[("sim", "native")]
    assert s["RSR"] == 0.5 and s["RSR_strict"] == 0.25 and s["Cascade"] == 0.5
