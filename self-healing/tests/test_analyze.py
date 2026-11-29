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
