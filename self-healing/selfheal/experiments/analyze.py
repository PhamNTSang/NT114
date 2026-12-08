import glob
from pathlib import Path

import pandas as pd
from scipy.stats import mannwhitneyu, wilcoxon

ORDER = ["hybrid", "rule", "rl", "keda", "hpa", "native"]
TESTS = {"mttr_s": "less", "scr": "greater", "rc_replica_s": "less"}   


def load(pattern: str = "results/*.csv") -> pd.DataFrame:
    # chi doc file ket qua episode (sim_*.csv, live_*.csv), khong doc cac bang tong hop do chinh file nay ghi ra
    frames = [pd.read_csv(f) for f in glob.glob(pattern) if Path(f).name.startswith(("sim_", "live_"))]
    df = pd.concat(frames, ignore_index=True)
    df["tag"] = df["tag"].fillna("")
    df["variant"] = df["method"] + df["tag"]
    return df


def summary(df: pd.DataFrame) -> pd.DataFrame:
    agg = {"MTTR_mean": ("mttr_s", "mean"), "MTTR_std": ("mttr_s", "std"), "SCR": ("scr", "mean"),
           "RC": ("rc_replica_s", "mean"), "RSR": ("recovered", "mean"), "AE": ("ae", "mean"),
           "SVR": ("svr", "mean"), "N": ("scenario", "size")}
    if "cascade" in df:
        # 08/12: danh gia khong con cat episode khi loi day chuyen (end_on_cascade=False) ->
        # RSR = hoi phuc trong 300 s; RSR_strict = dung dinh nghia de cuong (hoi phuc VA khong tung
        # loi day chuyen); Cascade = ti le episode tung co >= 2 phut loi > 50%
        casc = df["cascade"].astype(str).str.lower().eq("true")
        df = df.assign(cascade_f=casc.astype(float),
                       rsr_strict=(df["recovered"].astype(str).str.lower().eq("true") & ~casc).astype(float))
        agg["RSR_strict"] = ("rsr_strict", "mean")
        agg["Cascade"] = ("cascade_f", "mean")
    if "ttd_s" in df:
        agg["TTD"] = ("ttd_s", "mean")
    if "rca_correct" in df:
        # 30/11: chi rl/hybrid dung chan doan LLM; Sim van goi LLM gia lap cho moi phuong phap nen
        # native/hpa/keda/rule/_nollm tung hien RCA ~94% -> de trong (NaN) cho dung nghia
        df = df.assign(rca_correct=df["rca_correct"].astype(float).where(uses_llm(df)))
        agg["RCA"] = ("rca_correct", "mean")
    return df.groupby(["mode", "variant"]).agg(**agg).round(3)


def uses_llm(df: pd.DataFrame) -> pd.Series:
    return df["method"].isin(["rl", "hybrid"]) & (df["tag"] != "_nollm")


def per_scenario(df: pd.DataFrame, metric: str = "mttr_s") -> pd.DataFrame:
    base = df[df.tag == ""]
    return base.pivot_table(index=["mode", "scenario"], columns="method", values=metric, aggfunc="mean").round(1)


def holm(pvalues) -> list[float]:
    p = list(pvalues)
    m, adj, running = len(p), [0.0] * len(p), 0.0
    for rank, i in enumerate(sorted(range(m), key=lambda k: p[k])):
        running = max(running, min(1.0, (m - rank) * p[i]))
        adj[i] = running
    return adj


def significance(df: pd.DataFrame, ours: str = "hybrid") -> pd.DataFrame:
    rows = []
    for mode, d in df[df.tag == ""].groupby("mode"):
        a = d[d.method == ours]
        for other in [m for m in ORDER if m != ours and m in set(d.method)]:
            b = d[d.method == other]
            for metric, alt in TESTS.items():
                stat, p = mannwhitneyu(a[metric], b[metric], alternative=alt)
                rows.append({"mode": mode, "baseline": other, "metric": metric, "U": round(stat, 1),
                             "p_value": p})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["p_holm"] = out.groupby("mode")["p_value"].transform(lambda s: pd.Series(holm(s), index=s.index))
    out["significant_0.05"] = out["p_holm"] < 0.05
    return out


def ablation_tests(df: pd.DataFrame, full: str = "_full") -> pd.DataFrame:
    """Moi bien the ablation vs ban day du, ghep cap theo (scenario, rep) vi cung seed -> Wilcoxon, hieu chinh Holm."""
    d = df[(df["mode"] == "sim") & (df.method == "rl")]
    if full not in set(d.tag):
        return pd.DataFrame()
    base = d[d.tag == full].set_index(["scenario", "rep"])
    rows = []
    for tag in ["_nollm", "_nobc", "_nofc"]:
        v = d[d.tag == tag].set_index(["scenario", "rep"])
        if v.empty:
            continue
        for metric in TESTS:
            a, b = v[metric].align(base[metric], join="inner")
            diff = a - b
            p = 1.0 if (diff == 0).all() else wilcoxon(a, b).pvalue
            rows.append({"variant": tag, "metric": metric, "n": len(diff), "mean_full": b.mean(),
                         "mean_variant": a.mean(), "diff_pct": 100 * diff.mean() / max(b.mean(), 1e-9),
                         "p_value": p})
    out = pd.DataFrame(rows)
    if not out.empty:
        out["p_holm"] = holm(out["p_value"])
        out["significant_0.05"] = out["p_holm"] < 0.05
    return out.round(4)


def forecast_ttd(df: pd.DataFrame, scenario: int = 6, tag: str = "_nofc") -> pd.DataFrame:
    """Muc tieu 5 (02/12): TTD cua hybrid tren cum that co / khong co canh bao du bao o KB6 (tai dot bien).
    Ghep cap theo rep: 'live-nofc' dung cung seed va dich vu voi 'live-campaign hybrid'. Wilcoxon mot phia
    (co du bao phat hien som hon). Voi n = 5, p nho nhat co the la 1/32 ~ 0,031 (ca 5 cap deu som hon)."""
    d = df[(df["mode"] == "live") & (df.method == "hybrid") & (df.scenario == scenario)]
    if tag not in set(d.tag):
        return pd.DataFrame()
    a, b = d[d.tag == ""].set_index("rep")["ttd_s"].align(d[d.tag == tag].set_index("rep")["ttd_s"], join="inner")
    if a.empty:
        return pd.DataFrame()
    diff = a - b
    p = 1.0 if (diff == 0).all() else wilcoxon(a, b, alternative="less").pvalue
    return pd.DataFrame([{"scenario": scenario, "n_pairs": len(a), "ttd_forecast_mean": a.mean(),
                          "ttd_noforecast_mean": b.mean(), "ttd_forecast_median": a.median(),
                          "ttd_noforecast_median": b.median(), "diff_mean": diff.mean(),
                          "pairs_earlier_with_forecast": int((diff < 0).sum()), "p_value": p}]).round(4)


def main() -> None:
    df = load()
    out = Path("results")
    s, sc, sig, abl = summary(df), per_scenario(df), significance(df), ablation_tests(df)
    fttd = forecast_ttd(df)
    s.to_csv(out / "summary.csv")
    sc.to_csv(out / "per_scenario_mttr.csv")
    sig.to_csv(out / "significance.csv", index=False)
    if not abl.empty:
        abl.to_csv(out / "ablation_significance.csv", index=False)
    if not fttd.empty:
        fttd.to_csv(out / "forecast_ttd.csv", index=False)
    elif (out / "forecast_ttd.csv").exists():
        # 03/12: chay thu kind de lai file cu sau khi da don live_*.csv -> xoa de khong lan vao ket qua dot 3
        (out / "forecast_ttd.csv").unlink()
    (out / "summary.tex").write_text(s.to_latex(float_format="%.2f"), encoding="utf-8")
    print(s, "\n\n", sc, "\n\n", sig, "\n\n", abl, "\n\n", fttd, sep="")


if __name__ == "__main__":
    main()