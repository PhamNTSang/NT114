"""03/12: cac hinh rieng cua bao cao tien do (ngoai 6 hinh do plots.py ve). Ghi vao report/figures/.
  fig_loop.png        so do vong lap controller (ve tay, khong can du lieu)
  fig_kb3.png         dong thoi gian KB3 currencyservice tren kind 28/11 (clip 1) - so P99 chep tu luc quay
                      (cum kind khong con), moc su kien lay tu data/demo_kind/run_2811_kb3_clip/controller.log
  eks2_fp.png         bao dong gia EKS dot 2 (data/eks2_fp/)
  eks2_incidents.png  MTTR tung su co fine-tune EKS dot 2 (data/experience, data/live/timeseries.csv,
                      excluded_episodes.csv)
  eks2_versions.png   chi phi Sim tung phien ban + % quyet dinh khac v001 (models/registry.json, models/policy_v*.zip)
Chay:  python -m selfheal.experiments.report_figures      (hoac bash scripts/kltn.sh figures)"""
import datetime as dt
import glob
import json
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch

from .plots import EKS2_MAIN_RUN, GRID, INK, INK_2, KB_COLOR, OUT, SCENARIO_LABEL, excluded_ids

TZ = dt.timezone(dt.timedelta(hours=7))
BLUE, ORANGE, GREEN, RED, GREY, NAVY = "#2a78d6", "#eb6834", "#1baf7a", "#d63a3a", "#8c8c8c", "#1f3864"


def _save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=200, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    print("  ", OUT / name)


#  1. so do vong lap
def _box(ax, x, y, w, h, title, sub, color):
    ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.02,rounding_size=0.06",
                                fc="white", ec=color, lw=2))
    ax.text(x, y + 0.12, title, ha="center", va="center", fontsize=11, weight="bold", color=color)
    ax.text(x, y - 0.17, sub, ha="center", va="center", fontsize=8.5, color="#333333")


def _arrow(ax, a, b, color="black", rad=0.0):   # 05/12: mui ten mau den (truoc la xam)
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=14, lw=1.6, color=color,
                                 connectionstyle=f"arc3,rad={rad}"))


def loop_diagram() -> None:
    fig, ax = plt.subplots(figsize=(9, 4.6))
    ax.set_xlim(0, 9); ax.set_ylim(0, 4.6); ax.axis("off")
    for x, y, t, s, c in [(1.2, 3.4, "1. Phát hiện", "P99/lỗi, anomaly,\npod lỗi, dự báo", BLUE),
                          (4.5, 3.4, "2. Chẩn đoán", "LLM đọc metric,\nlog, events → JSON", ORANGE),
                          # 05/12: HybridPolicy -> rule khi LLM tra "unknown" va do tin cay < 0,6
                          (7.8, 3.4, "3. Quyết định", "RL chọn 1 / 7 hành động\n(rule nếu LLM không chắc)", GREEN),
                          (7.8, 1.0, "4. Hành động", "Mask + Shield →\ngọi Kubernetes API", RED),
                          # 05/12: dong khi khoe lien tuc 60 s HOAC het 300 s (tr.recovered or tr.truncated)
                          (4.5, 1.0, "5. Kiểm chứng", "khỏe 60 s hoặc\nhết 300 s → đóng", NAVY),
                          (1.2, 1.0, "6. Học", "lưu trải nghiệm\ncho fine-tune", GREY)]:
        _box(ax, x, y, 2.3, 1.0, t, s, c)
    for a, b in [((2.4, 3.4), (3.3, 3.4)), ((5.7, 3.4), (6.6, 3.4)), ((7.8, 2.85), (7.8, 1.55)),
                 ((6.6, 1.0), (5.7, 1.0)), ((3.3, 1.0), (2.4, 1.0)), ((1.2, 1.55), (1.2, 2.85))]:
        _arrow(ax, a, b)
    # nhan tren mui ten 1 -> 2: LLM chi duoc goi khi mo su co
    ax.text(2.85, 3.47, "mở sự cố", ha="center", va="bottom", fontsize=8, color="black")
    ax.text(2.85, 3.33, "LLM chẩn\nđoán 1 lần", ha="center", va="top", fontsize=8, color="black")
    # 05/12: nhan tren mui ten 5 -> 6: luc dong su co LLM duoc goi lan 2 de viet giai thich gui Slack (explain())
    ax.text(2.85, 1.07, "đóng sự cố", ha="center", va="bottom", fontsize=8, color="black")
    ax.text(2.85, 0.93, "LLM viết\ngiải thích\n→ Slack", ha="center", va="top", fontsize=8, color="black")
    # mui ten do 5 -> 3: chua khoe thi RL quyet dinh lai o buoc ke tiep
    _arrow(ax, (5.2, 1.55), (7.2, 2.85), color=RED, rad=-0.2)
    ax.text(5.65, 2.2, "chưa khỏe →\nRL quyết định lại\nở bước 15 s kế tiếp", ha="right", va="bottom",
            fontsize=8.5, color="black")
    ax.text(4.5, 4.35, "Vòng lặp của controller (mỗi bước 15 giây)", ha="center", fontsize=12, weight="bold",
            color=NAVY)
    _save(fig, "fig_loop.png")

# 2. KB3 tren kind 28/11 
def kb3_timeline() -> None:
    # P99 moi 30 s tu luc quay clip 1 (watch), cum kind da xoa nen chep lai; moc su kien: controller.log (gio VN)
    t0 = dt.datetime(2026, 11, 28, 10, 13, 30)
    p99 = [27, 25, 1814, 750, 475, 768, 229, 97, 25, 36, 79]
    xs = [t0 + dt.timedelta(seconds=30 * i) for i in range(len(p99))]
    fig, ax = plt.subplots(figsize=(9, 3.9))
    ax.plot(xs, p99, color=BLUE, lw=2.2, marker="o", ms=4, label="P99 tại Ingress (ms)")
    ax.axhline(305, color=RED, ls="--", lw=1.4, label="SLO 305 ms (kind)")
    ax.set_yscale("log"); ax.set_ylim(15, 4000); ax.set_ylabel("ms (thang log)")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    # 05/12: to vung thoi gian loi dang chay - CPU stress tu het luc 10:15:49, TRUOC khi P99 ve duoi SLO (10:16:30)
    def at(hms):
        return dt.datetime(2026, 11, 28, *map(int, hms.split(":")))
    ax.axvspan(at("10:13:49"), at("10:15:49"), color=GREY, alpha=0.15, zorder=0,
               label="Lỗi CPU stress đang chạy (120 s)")
    # (gio, nhan, mau, do cao chu): dat chu tranh duong P99 - tren 1000 ms hoac duoi 50 ms
    events = [("10:13:49", "Tiêm CPU stress", GREY, 3300), ("10:14:47", "Mở sự cố + LLM: cpu 0,86", ORANGE, 2400),
              ("10:14:48", "SCALE_UP 1→2", GREEN, 40), ("10:15:03", "RESOURCE_ADJUST", GREEN, 29),
              ("10:15:18", "TRAFFIC_SHIFT", GREEN, 21), ("10:15:49", "Stress tự hết", GREY, 3300),
              ("10:16:05", "RESOURCE_ADJUST", GREEN, 2400), ("10:16:20", "SCALE_DOWN 2→1", GREEN, 1700),
              ("10:17:23", "Đóng sự cố (khỏe đủ 60 s)", NAVY, 1100)]
    for hms, label, c, y in events:
        ax.axvline(at(hms), color=c, lw=0.9, alpha=0.7)
        ax.text(at(hms), y, " " + label, fontsize=7.5, color=c, va="center")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=3, fontsize=8, frameon=False)
    ax.set_title("Một sự cố thật: KB3 vào currencyservice trên kind, 28/11/2026 (clip 1)", fontsize=11, color=NAVY)
    _save(fig, "fig_kb3.png")


# 3. bao dong gia EKS dot 2 
def eks2_false_positives(root: str = "data/eks2_fp/data/llm") -> None:
    files = glob.glob(f"{root}/ctrl-*.json")
    if not files:
        print("   bo qua eks2_fp.png: khong co", root)
        return
    rows = []
    for f in files:
        j = json.load(open(f, encoding="utf-8"))
        c, m = j["context"], j["context"].get("metrics", {})
        kind = ("Pod lỗi" if c.get("deployment", {}).get("bad_pods", 0) else
                "SLO" if (m.get("lat_p99", 0) > 200 or m.get("err_rate", 0) > 0.01) else
                "Anomaly" if m.get("anomaly", 0) >= 0.7 else "Khác")
        # ban ghi RCA khong co gio -> lay gio sua file (giu nguyen khi giai nen tar; doi neu copy tay)
        rows.append({"t": dt.datetime.fromtimestamp(Path(f).stat().st_mtime, TZ),
                     "dep": c.get("monitored_deployment"), "kind": kind})
    fp = pd.DataFrame(rows).sort_values("t")
    start, t0 = dt.datetime(2026, 12, 1, 8, 9, tzinfo=TZ), dt.datetime(2026, 12, 1, 8, 57, tzinfo=TZ)
    deps = ["frontend", "checkoutservice", "paymentservice", "recommendationservice"]
    mk = {"SLO": ("o", ORANGE), "Anomaly": ("s", BLUE), "Pod lỗi": ("^", INK), "Khác": ("x", INK_2)}
    fig, ax = plt.subplots(figsize=(9.6, 2.5))
    for _, r in fp.iterrows():
        ax.scatter(r.t, deps.index(r.dep) if r.dep in deps else len(deps), marker=mk[r.kind][0],
                   color=mk[r.kind][1], s=42, alpha=1.0 if r.t >= t0 else 0.45, zorder=3)
    n_warm, n_main = int((fp.t < t0).sum()), int((fp.t >= t0).sum())
    ax.axvspan(start, t0, color=GRID, alpha=0.6, zorder=0)
    ax.text(dt.datetime(2026, 12, 1, 8, 33, tzinfo=TZ), 3.55, f"48 phút đầu (không tính): {n_warm}", ha="center",
            fontsize=8, color=INK_2)
    ax.text(dt.datetime(2026, 12, 1, 9, 28, tzinfo=TZ), 3.55,
            f"Đo chính thức 08:57–10:00: {n_main} ({n_main / (63 / 60):.1f}/giờ)".replace(".", ","),
            ha="center", fontsize=8, color=INK)
    ax.set_yticks(range(len(deps)), deps, fontsize=8)
    ax.set_ylim(-0.6, 3.9)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=TZ))
    ax.set_xlim(dt.datetime(2026, 12, 1, 8, 5, tzinfo=TZ), dt.datetime(2026, 12, 1, 10, 2, tzinfo=TZ))
    ax.legend(handles=[Line2D([], [], marker=mk[k][0], color=mk[k][1], ls="", label=f"Theo {k}")
                       for k in ("SLO", "Anomaly")], fontsize=8, loc="center right", bbox_to_anchor=(1.0, 0.42))
    ax.grid(axis="y", visible=False)
    _save(fig, "eks2_fp.png")


#  4. tung su co fine-tune EKS dot 2 (ca lan chay dau bi dung) 
def eks2_episodes(root: str = "data/experience", ts_path: str = "data/live/timeseries.csv") -> pd.DataFrame:
    rows = [json.loads(str(np.load(f, allow_pickle=False)["meta"])) for f in glob.glob(f"{root}/*.npz")]
    d = pd.DataFrame([m for m in rows if m.get("phase") == "finetune" and m.get("detected", True)])
    if d.empty:
        return d
    end = pd.read_csv(ts_path).groupby("episode_id").ts.max()
    d["t_end"] = d.episode_id.map(end)
    d = d.dropna(subset=["t_end"]).sort_values("t_end").reset_index(drop=True)
    d["run"] = np.where(d.t_end >= pd.Timestamp(EKS2_MAIN_RUN).timestamp(), "chinh", "dau")
    d["time"] = [dt.datetime.fromtimestamp(t, TZ).strftime("%H:%M") for t in d.t_end]
    d["excluded"] = d.episode_id.isin(excluded_ids())
    return d


def eks2_incidents() -> None:
    det = eks2_episodes()
    if det.empty:
        print("   bo qua eks2_incidents.png: khong co su co fine-tune")
        return
    fig, ax = plt.subplots(figsize=(9.6, 3.6))
    for k, r in det.iterrows():
        if r.excluded:
            ax.bar(k, r.mttr_s, color="white", width=0.72, edgecolor=INK_2, hatch="//", linewidth=0.8)
            ax.text(k, 150, "loại: cụm hỏng trước khi tiêm", ha="center", va="center", rotation=90, fontsize=6.5,
                    color=INK, bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
            continue
        ax.bar(k, r.mttr_s, color=KB_COLOR[int(r.scenario)], width=0.72, edgecolor="white",
               hatch="//" if r.run == "dau" else None, alpha=1.0 if r.recovered else 0.35)
        if not r.recovered:
            ax.text(k, 150, "không\nhồi phục", ha="center", va="center", fontsize=7, color=INK)
        elif not r.rca_correct:
            ax.text(k, r.mttr_s + 4, "RCA\nsai", ha="center", va="bottom", fontsize=7, color=INK_2)
    key = list(zip(det.run, det["round"]))
    bounds = [i for i in range(1, len(det)) if key[i] != key[i - 1]]
    for b in bounds:
        ax.axvline(b - 0.5, color=INK_2, lw=0.8, ls="--")
    for s, e in zip([0] + bounds, bounds + [len(det)]):
        run, rnd = key[s]
        ax.text((s + e - 1) / 2, 385, "Lần chạy\nđầu (đã dừng)" if run == "dau" else f"Vòng {rnd}",
                ha="center", va="top", fontsize=8.5, color=INK)
    ax.set_ylim(0, 390)
    ax.set_xticks(range(len(det)), det.time, rotation=90, fontsize=7.5)
    ax.set_ylabel("MTTR (giây)")
    ax.set_xlabel("Giờ kết thúc sự cố (01/12)")
    present = sorted(set(det.scenario.astype(int)))
    ax.legend(handles=[Patch(color=KB_COLOR[k], label=f"KB{k} {SCENARIO_LABEL[k]}") for k in present],
              ncol=6, fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.42))
    ax.grid(axis="x", visible=False)
    _save(fig, "eks2_incidents.png")


#  5. phien ban + muc thay doi quyet dinh 
def eks2_versions(registry_path: str = "models/registry.json", root: str = "data/experience") -> None:
    reg = json.loads(Path(registry_path).read_text())
    vers = [v["version"] for v in reg["versions"]]
    missing = [v for v in vers if not Path(f"models/{v}.zip").exists()]
    if missing:      # policy_v*.zip khong len Git - lay tu ban sao luu EKS dot 2 (SaoLuu/eks2_finetune_01-12.tar.gz)
        print("   bo qua eks2_versions.png: thieu", ", ".join(f"models/{v}.zip" for v in missing))
        return
    import torch
    from sb3_contrib import MaskablePPO
    obs, masks = [], []
    for f in glob.glob(f"{root}/*.npz"):
        z = np.load(f, allow_pickle=True)
        obs.append(z["obs"]); masks.append(z["masks"])
    O, M = torch.as_tensor(np.concatenate(obs).astype(np.float32)), np.concatenate(masks).astype(bool)

    def argmax(path):
        with torch.no_grad():
            m = MaskablePPO.load(path, device="cpu")
            return m.policy.get_distribution(O, action_masks=M).distribution.probs.numpy().argmax(1)

    acts = {v: argmax(f"models/{v}.zip") for v in vers}
    changed = [100 * float((acts[v] != acts[vers[0]]).mean()) for v in vers]
    rc = [v["score"]["rc"] for v in reg["versions"]]
    s0 = reg["versions"][0]["score"]
    short = [v.replace("policy_", "") for v in vers]
    cols = ["#9ec5f4"] + [BLUE] * (len(vers) - 2) + [GREEN]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9.6, 3.3))
    a1.bar(short, rc, color=cols, width=0.6, edgecolor="white")
    for k, val in enumerate(rc):
        a1.text(k, val + 0.15, f"{val:.1f}", ha="center", va="bottom", fontsize=8.5, color=INK)
    a1.set_ylim(min(rc) - 3, max(rc) + 1.5)
    a1.set_ylabel("Chi phí Sim (replica·s)")
    a1.set_title(f"Chi phí tài nguyên trong Sim\n(MTTR {s0['mttr']:.2f} s, hồi phục {s0['rsr']:.0%}, "
                 f"SLA {s0['scr']:.1%} – không đổi)".replace(".", ","), fontsize=9.5)
    a2.bar(short, changed, color=cols, width=0.6, edgecolor="white")
    for k, val in enumerate(changed):
        a2.text(k, val + 0.1, f"{val:.1f} %".replace(".", ","), ha="center", va="bottom", fontsize=8.5, color=INK)
    a2.set_ylim(0, max(changed) * 1.3 + 0.5)
    a2.set_ylabel("% quyết định khác bản gốc")
    a2.set_title(f"Quyết định trên {len(O)} trạng thái thật\nkhác so với v001 (bản gốc)", fontsize=9.5)
    for ax in (a1, a2):
        ax.grid(axis="x", visible=False)
    _save(fig, "eks2_versions.png")


def main() -> None:
    print("Ve hinh bao cao tien do ->", OUT)
    loop_diagram()
    kb3_timeline()
    eks2_false_positives()
    eks2_incidents()
    eks2_versions()


if __name__ == "__main__":
    main()
