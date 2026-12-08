import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap

from .analyze import ORDER, load

OUT = Path("report/figures")
INK, INK_2, GRID = "#0b0b0b", "#52514e", "#e4e3df"

METHOD_COLOR = {"hybrid": "#2a78d6", "rule": "#eb6834", "rl": "#1baf7a",
                "keda": "#eda100", "hpa": "#e87ba4", "native": "#008300"}
METHOD_LABEL = {"hybrid": "Hybrid RL + LLM", "rule": "Rule-based", "rl": "RL (không fallback)",
                "keda": "KEDA", "hpa": "HPA", "native": "K8s mặc định"}
SCENARIO_LABEL = {1: "Pod failure", 2: "Container kill", 3: "CPU stress", 4: "Memory/OOM",
                  5: "Network delay", 6: "Tải đột biến", 7: "Bad deploy"}
BLUE_RAMP = ListedColormap(["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"])

plt.rcParams.update({
    "figure.dpi": 100, "savefig.dpi": 300, "font.size": 10, "font.family": "DejaVu Sans",
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titlecolor": INK, "axes.titlesize": 11,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "xtick.color": INK_2, "ytick.color": INK_2, "axes.spines.top": False, "axes.spines.right": False,
    "legend.frameon": False, "lines.linewidth": 2.0,
})


def save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(OUT / f"{name}.png", facecolor="white")
    plt.close(fig)


def methods_in(df):
    return [m for m in ORDER if m in set(df.method)]


def mttr_box(df: pd.DataFrame, mode: str) -> None:
    d = df[(df["mode"] == mode) & (df.tag == "")]
    ms = methods_in(d)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    bp = ax.boxplot([d[d.method == m].mttr_s for m in ms], patch_artist=True, widths=0.6,
                    medianprops={"color": INK, "linewidth": 1.5}, flierprops={"markersize": 3})
    for patch, m in zip(bp["boxes"], ms):
        patch.set(facecolor=METHOD_COLOR[m], alpha=0.85, edgecolor="white", linewidth=1)
    ax.set_xticks(range(1, len(ms) + 1), [METHOD_LABEL[m] for m in ms], rotation=15)
    ax.set_ylabel("MTTR (giây, thấp hơn là tốt)")
    ax.set_title(f"Phân bố MTTR theo phương pháp – {mode.upper()}")
    save(fig, f"mttr_box_{mode}")


def metric_bars(df: pd.DataFrame, mode: str) -> None:
    d = df[(df["mode"] == mode) & (df.tag == "")]
    ms = methods_in(d)
    panels = [("scr", "SLA Compliance Rate", "{:.0%}"), ("recovered", "Recovery Success Rate", "{:.0%}"),
              ("rc_replica_s", "Resource Cost (replica·giây)", "{:.0f}")]
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.4))
    for ax, (col, title, fmt) in zip(axes, panels):
        vals = [d[d.method == m][col].mean() for m in ms]
        bars = ax.bar(range(len(ms)), vals, color=[METHOD_COLOR[m] for m in ms], width=0.75,
                      edgecolor="white", linewidth=1)
        for b, v in zip(bars, vals):                       
            ax.text(b.get_x() + b.get_width() / 2, b.get_height(), fmt.format(v),
                    ha="center", va="bottom", fontsize=8, color=INK_2)
        ax.set_xticks(range(len(ms)), [METHOD_LABEL[m] for m in ms], rotation=35, ha="right", fontsize=8)
        ax.set_title(title)
        ax.grid(axis="x", visible=False)
    fig.suptitle(f"So sánh các phương pháp – {mode.upper()}", color=INK)
    save(fig, f"bars_{mode}")


def scenario_heatmap(df: pd.DataFrame, mode: str) -> None:
    d = df[(df["mode"] == mode) & (df.tag == "")]
    ms = methods_in(d)
    table = d.pivot_table(index="scenario", columns="method", values="mttr_s", aggfunc="mean")[ms]
    fig, ax = plt.subplots(figsize=(7, 3.8))
    im = ax.imshow(table.values, cmap=BLUE_RAMP, aspect="auto")
    ax.set_xticks(range(len(ms)), [METHOD_LABEL[m] for m in ms], rotation=20, ha="right")
    ax.set_yticks(range(len(table)), [SCENARIO_LABEL[s] for s in table.index])
    ax.grid(False)
    vmax = np.nanmax(table.values)
    for i in range(table.shape[0]):
        for j in range(table.shape[1]):
            v = table.values[i, j]
            ax.text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=8,
                    color="white" if v > 0.55 * vmax else INK)
    fig.colorbar(im, ax=ax, label="MTTR trung bình (giây)")
    ax.set_title(f"MTTR theo kịch bản – {mode.upper()}")
    save(fig, f"heatmap_{mode}")


def learning_curves(tags: dict[str, str], window: int = 200) -> None:
    """tags: {"PPO": "ppo", "BC + PPO": "bc"} -> doc logs/monitor/<prefix>_s*/ cua 3 seed."""
    from stable_baselines3.common.monitor import load_results
    colors = ["#2a78d6", "#eb6834"]
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for (label, prefix), color in zip(tags.items(), colors):
        runs = []
        for d in sorted(Path("logs/monitor").glob(f"{prefix}_s*")):
            r = load_results(str(d))
            runs.append((r.l.cumsum().to_numpy(), r.r.rolling(window, min_periods=1).mean().to_numpy()))
        if not runs:
            continue
        xs = np.linspace(0, min(x[-1] for x, _ in runs), 300)     
        c = np.array([np.interp(xs, x, y) for x, y in runs])
        ax.plot(xs, c.mean(0), color=color, label=label)
        ax.fill_between(xs, c.min(0), c.max(0), color=color, alpha=0.15, linewidth=0)
    ax.set_xlabel("Số bước huấn luyện")
    ax.set_ylabel("Reward trung bình / episode")
    ax.set_title("Learning curve: PPO vs BC + PPO (3 seed, dải = min–max)")
    ax.legend(loc="lower right")
    save(fig, "learning_curve")


# 02/12: EKS dot 2 co 2 lan chay fine-tune - lan dau (10:08) dung giua chung vi KB1 khong tiem duoc, model bi bo;
# lan chinh bat dau 11:54. Su co cua ca hai deu mang nhan round = 1 (chua co ma lan chay) -> chi lay tu luc nay.
EKS2_MAIN_RUN = "2026-12-01T11:54:00+07:00"
KB_COLOR = {1: "#2a78d6", 2: "#eb6834", 3: "#d6336c", 4: "#7048e8", 5: "#1baf7a", 6: "#52514e", 7: "#eda100"}


EXCLUDED_PATH = "excluded_episodes.csv"


def excluded_ids(path: str = EXCLUDED_PATH) -> set:
    """02/12: luot bi loai khoi so lieu chinh theo tieu chi khach quan (ly do + bang chung trong file).
    Khong xoa du lieu goc; hinh/bang van hien luot do (danh dau) va bao kem so khi tinh ca luot do."""
    return set(pd.read_csv(path).episode_id) if Path(path).exists() else set()


def finetune_rounds(root: str = "data/experience", ts_path: str = "data/live/timeseries.csv",
                    since: str | None = EKS2_MAIN_RUN, excluded_path: str = EXCLUDED_PATH) -> pd.DataFrame:
    """Su co Live cua lan fine-tune gan nhat, doc tu nhan {"phase": "finetune", "run": ..., "round": k} trong .npz.
    Co ma lan chay ("run", tu 02/12) -> lay lan chay moi nhat; du lieu cu khong co -> loc theo gio bat dau `since`
    (gio dau tien cua episode trong timeseries). Xep theo thoi gian. Cot `excluded`: luot nam trong danh sach loai."""
    rows = []
    for f in sorted(Path(root).glob("*.npz")):
        meta = json.loads(str(np.load(f, allow_pickle=False)["meta"]))
        if meta.get("phase") == "finetune" and meta.get("detected", True):   # bo luot loi tiem khong tac dung
            rows.append(meta)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    start = (pd.read_csv(ts_path).groupby("episode_id").ts.min() if Path(ts_path).exists()
             else pd.Series(dtype=float))
    df["t_start"] = df.episode_id.map(start)
    if "run" in df and df["run"].notna().any():
        df = df[df["run"] == df["run"].dropna().max()]
    elif since:
        df = df[df.t_start >= pd.Timestamp(since).timestamp()]
    df = df.assign(excluded=df.episode_id.isin(excluded_ids(excluded_path)))
    return df.sort_values(["round", "t_start"]).reset_index(drop=True)


def finetune_progress(registry_path: str = "models/registry.json", root: str = "data/experience") -> None:
    """Hinh C9.4. Trai: MTTR tung su co that theo thu tu, mau theo kich ban, vach chia vong (02/12: thay cot
    MTTR trung binh theo vong - moi vong gap kich ban khac nhau nen trung binh vong khong so sanh duoc).
    Phai: diem Sim cua tung phien ban (chi phi; MTTR/RSR ghi tren cot)."""
    eps = finetune_rounds(root)
    reg = json.loads(Path(registry_path).read_text())
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [2.2, 1]})
    if not eps.empty:
        for k, r in eps.iterrows():
            if r.excluded:          # cum hong san truoc khi tiem (excluded_episodes.csv) - van hien, danh dau ro
                a1.bar(k, r.mttr_s, color="white", width=0.72, edgecolor=INK_2, hatch="//", linewidth=0.8)
                a1.text(k, r.mttr_s / 2, "loại: cụm hỏng trước khi tiêm", ha="center", va="center",
                        rotation=90, fontsize=6.5, color=INK,
                        bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
                continue
            a1.bar(k, r.mttr_s, color=KB_COLOR.get(int(r.scenario), INK_2), width=0.72, edgecolor="white",
                   alpha=1.0 if r.recovered else 0.35)
            if not r.recovered:
                a1.text(k, r.mttr_s / 2, "không\nhồi phục", ha="center", va="center", fontsize=7, color=INK)
        top = eps.mttr_s.max() * 1.25
        for rnd, g in eps.groupby("round"):
            a1.text(g.index.to_numpy().mean(), top * 0.97, f"Vòng {rnd}", ha="center", va="top", fontsize=9)
            if g.index.min() > 0:
                a1.axvline(g.index.min() - 0.5, color=INK_2, lw=0.8, ls="--")
        a1.set_ylim(0, top)
        a1.set_xticks(range(len(eps)), [f"KB{int(s)}" for s in eps.scenario], rotation=90, fontsize=7.5)
        a1.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=KB_COLOR[s]) for s in sorted(set(eps.scenario))],
                  labels=[SCENARIO_LABEL[s] for s in sorted(set(eps.scenario))], fontsize=7, ncol=4,
                  loc="upper center", bbox_to_anchor=(0.5, -0.2))
    a1.set_ylabel("MTTR Live (giây)")
    n_ex = int(eps["excluded"].sum()) if not eps.empty else 0
    a1.set_title(f"Sự cố thật trong fine-tune (n = {len(eps) - n_ex}" + (f", loại {n_ex})" if n_ex else ")"))
    vs = reg["versions"]
    colors = ["#1baf7a" if v["version"] == reg["current"] else "#2a78d6" for v in vs]
    rc = [v["score"]["rc"] for v in vs]
    a2.bar(range(len(vs)), rc, color=colors, width=0.6, edgecolor="white")
    for i, v in enumerate(vs):
        a2.text(i, rc[i], f"{rc[i]:.1f}\nMTTR {v['score']['mttr']:.1f}s\nRSR {v['score']['rsr']:.0%}",
                ha="center", va="bottom", fontsize=7, color=INK_2)
    a2.set_ylim(min(rc) * 0.9, max(rc) * 1.06)
    a2.set_xticks(range(len(vs)), [v["version"].replace("policy_", "") + ("\n(gốc)" if i == 0 else "")
                                   for i, v in enumerate(vs)])
    a2.set_ylabel("Chi phí Sim (replica·s)")
    a2.set_title("Điểm Sim từng phiên bản\n(xanh lá = đang dùng)")
    for ax in (a1, a2):
        ax.grid(axis="x", visible=False)
    save(fig, "finetune_progress")


def rca_confusion(path: str = "data/llm_eval.csv") -> None:
    df = pd.read_csv(path)
    labels = ["cpu", "memory", "pod_crash", "network", "bad_deployment", "unknown"]
    cm = pd.crosstab(df.truth, df.pred).reindex(index=labels[:-1], columns=labels, fill_value=0)
    norm = cm.div(cm.sum(axis=1).replace(0, 1), axis=0)
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.imshow(norm.values, cmap=BLUE_RAMP, vmin=0, vmax=1)
    ax.set_xticks(range(len(labels)), labels, rotation=30, ha="right")
    ax.set_yticks(range(len(labels) - 1), labels[:-1])
    ax.grid(False)
    for i in range(norm.shape[0]):
        for j in range(norm.shape[1]):
            ax.text(j, i, f"{cm.values[i, j]}", ha="center", va="center", fontsize=8,
                    color="white" if norm.values[i, j] > 0.55 else INK)
    ax.set_xlabel("LLM dự đoán")
    ax.set_ylabel("Lỗi được tiêm (ground truth)")
    ax.set_title(f"Ma trận nhầm lẫn RCA – accuracy {df.correct.mean():.0%}")
    save(fig, "rca_confusion")


def forecast_segments(ts: np.ndarray, step: float = 15.0) -> list[tuple[int, int]]:
    """Tap kiem dinh = cac khoi 1 gio tach roi (train_lstm: moi khoi thu 5). Tra ve [(dau, cuoi+1)] cua tung doan
    lien tuc - cach nhau > 1,5 buoc la doan moi."""
    cut = np.where(np.diff(ts) > 1.5 * step)[0] + 1
    bounds = [0, *cut.tolist(), len(ts)]
    return list(zip(bounds[:-1], bounds[1:]))


def forecast_plot(path: str = "models/forecaster/val_predictions.npz", eks_csv: str = "data/forecast_eks.csv",
                  gap: int = 25) -> None:
    """06/12: truoc day noi lien 400 diem dau -> 3 doan 45 phut o 3 thoi diem (kind / EKS) thanh 1 duong, cu roi o
    buoc 180 trong nhu su kien that. Nay ve tung doan rieng, co khoang trong + vach ngan + nhan nguon/thoi gian."""
    d = np.load(path)
    ts = d["ts"]
    eks_start = float(pd.read_csv(eks_csv, index_col=0).index.min()) if Path(eks_csv).exists() else None
    segs = forecast_segments(ts)
    fig, axes = plt.subplots(3, 1, figsize=(9, 5.6), sharex=True)
    names = ["CPU tổng (tỉ lệ)", "P99 (ms)", "Error rate"]
    x0, starts = 0, []
    for s, e in segs:
        xs = np.arange(x0, x0 + (e - s))
        for k, ax in enumerate(axes):
            ax.plot(xs, d["true"][s:e, k], color=INK_2, linewidth=1.3, label="Thực tế" if s == 0 else None)
            ax.plot(xs, d["pred"][s:e, k], color="#2a78d6", linewidth=1.5,
                    label="Dự báo +5 phút" if s == 0 else None)
        starts.append((x0, x0 + (e - s), ts[s], ts[e - 1]))
        x0 += (e - s) + gap
    tz = pd.Timestamp(0, unit="s", tz="UTC").tz_convert("Asia/Ho_Chi_Minh").tz
    for i, (a, b, t0, t1) in enumerate(starts):
        src = "" if eks_start is None else ("kind · " if t0 < eks_start else "EKS · ")
        lab = (f"{src}{pd.Timestamp(t0, unit='s', tz='UTC').tz_convert(tz):%d/%m %H:%M}"
               f"–{pd.Timestamp(t1, unit='s', tz='UTC').tz_convert(tz):%H:%M}")
        axes[0].text((a + b) / 2, 1.04, lab, transform=axes[0].get_xaxis_transform(), ha="center", va="bottom",
                     fontsize=8, color=INK)
        if i:
            for ax in axes:
                ax.axvline(a - gap / 2, color=INK_2, lw=0.8, ls="--")
    for ax, name in zip(axes, names):
        ax.set_ylabel(name, fontsize=8)
        ax.grid(axis="x", visible=False)
    axes[-1].set_xticks([(a + b) / 2 for a, b, *_ in starts], [f"Đoạn {i + 1}" for i in range(len(starts))])
    axes[-1].set_xlabel(f"Tập kiểm định: {len(segs)} đoạn tách rời, mỗi điểm cách nhau 15 giây")
    axes[1].legend(loc="upper right", ncol=2, fontsize=8)
    fig.suptitle("Dự báo LSTM +5 phút so với thực tế (tập kiểm định)", color=INK, y=1.0)
    save(fig, "forecast")


def sim_vs_live(df: pd.DataFrame, method: str = "hybrid") -> None:
    d = df[(df.method == method) & (df.tag == "")]
    scen = sorted(set(d[d["mode"] == "live"].scenario))
    fig, ax = plt.subplots(figsize=(7, 3.4))
    w = 0.38
    for k, (mode, color) in enumerate([("sim", "#2a78d6"), ("live", "#eb6834")]):
        vals = [d[(d["mode"] == mode) & (d.scenario == s)].mttr_s.mean() for s in scen]
        ax.bar(np.arange(len(scen)) + (k - 0.5) * w, vals, width=w, color=color,
               edgecolor="white", linewidth=1, label=mode.upper())
    ax.set_xticks(range(len(scen)), [SCENARIO_LABEL[s] for s in scen], rotation=15)
    ax.set_ylabel("MTTR trung bình (giây)")
    ax.set_title(f"Sim-to-real gap – {METHOD_LABEL[method]}")
    ax.legend()
    ax.grid(axis="x", visible=False)
    save(fig, "sim_vs_live")


def ablation(df: pd.DataFrame) -> None:
    d = df[(df["mode"] == "sim") & (df.method == "rl")]
    # "_full" = ban day du truoc fine-tune, cung seed voi cac ablation (kltn.sh sim-campaign)
    full = "_full" if "_full" in set(d.tag) else ""
    variants = {full: "Đầy đủ", "_nollm": "Không LLM", "_nobc": "Không BC", "_nofc": "Không forecast"}
    present = [t for t in variants if t in set(d.tag)]
    if not present:
        return
    # 30/11: them chi phi tai nguyen + khoang tin cay 95% (truoc chi co MTTR, 4 cot gan bang nhau, khong do lech)
    panels = [("mttr_s", "MTTR trung bình (giây)", "{:.1f}s"), ("rc_replica_s", "Chi phí (replica·giây)", "{:.0f}")]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    for ax, (col, label, fmt) in zip(axes, panels):
        groups = [d[d.tag == t][col] for t in present]
        means = [g.mean() for g in groups]
        ci = [1.96 * g.std(ddof=1) / np.sqrt(len(g)) if len(g) > 1 else 0.0 for g in groups]
        bars = ax.bar(range(len(present)), means, yerr=ci, capsize=4, color="#2a78d6", width=0.6,
                      edgecolor="white", error_kw={"ecolor": INK_2, "elinewidth": 1})
        for b, v, e in zip(bars, means, ci):
            ax.text(b.get_x() + b.get_width() / 2, v + e, fmt.format(v), ha="center", va="bottom",
                    fontsize=8, color=INK_2)
        ax.set_xticks(range(len(present)), [variants[t] for t in present], rotation=10)
        ax.set_ylabel(label)
        ax.grid(axis="x", visible=False)
    fig.suptitle("Ablation study (Sim Mode) – cột = trung bình, vạch = khoảng tin cậy 95%")
    save(fig, "ablation")


def main() -> None:
    df = load()
    for mode in sorted(set(df["mode"])):
        mttr_box(df, mode)
        metric_bars(df, mode)
        scenario_heatmap(df, mode)
    if {"sim", "live"} <= set(df["mode"]):
        sim_vs_live(df)
    ablation(df)
    learning_curves({"PPO": "ppo", "BC + PPO": "bc"})
    if Path("data/llm_eval.csv").exists():
        rca_confusion()
    if Path("models/forecaster/val_predictions.npz").exists():
        forecast_plot()
    if Path("models/registry.json").exists():
        finetune_progress()
    print("Saved figures to", OUT)


if __name__ == "__main__":
    main()