"""02/12: tim nguyen nhan P99 nhieu tren cum that (EKS dot 1-2: ~10-15% lan doc P99 > 200 ms khi cum yen, moi lan
vot 15-60 s, khong do tai). Doc lai N phut gan nhat tu Prometheus (query_range, khong can chay lien tuc) va so:
  (A) CPU bi bop (CFS throttling) cua tung container - gioi han CPU 200m;
  (B) CPU bi may ao lay lai (steal) cua tung node - c7i-flex chi chay het toc do ~95% thoi gian.
Neu luc P99 vot ma throttling (A) hoac steal (B) tang ro so voi luc binh thuong -> bang chung cho gia thuyet do.
Chay:  python -m selfheal.experiments.diag_p99 --minutes 60   (can port-forward Prometheus: kltn.sh pf)"""
import argparse
import json
import time
from pathlib import Path

import pandas as pd
import requests

STEP = 15
QUERIES = {
    "p99": "selfheal:ingress_latency_p99_ms:1m",
    "rps": "selfheal:ingress_rps:1m",
    # ty le chu ky 100 ms bi bop CPU, theo DEPLOYMENT (cAdvisor qua kubelet). 03/12: Online Boutique dat ten moi
    # container la "server" -> gom theo container lan 10 dich vu vao 1 chuoi; lay ten deployment tu ten pod
    "throttle": ('sum by (deployment) (label_replace(rate(container_cpu_cfs_throttled_periods_total{'
                 'namespace="online-boutique",container!="",container!="POD"}[1m]), "deployment", "$1", "pod", '
                 '"^(.+)-[a-z0-9]+-[a-z0-9]+$")) / clamp_min(sum by (deployment) (label_replace(rate('
                 'container_cpu_cfs_periods_total{namespace="online-boutique",container!="",container!="POD"}[1m]), '
                 '"deployment", "$1", "pod", "^(.+)-[a-z0-9]+-[a-z0-9]+$")), 1e-9)'),
    # ty le CPU bi hypervisor lay lai, theo node (node-exporter)
    "steal": 'avg by (instance) (rate(node_cpu_seconds_total{mode="steal"}[1m]))',
    "node_busy": 'avg by (instance) (1 - rate(node_cpu_seconds_total{mode="idle"}[1m]))',
}
LABEL = {"throttle": "deployment", "steal": "instance", "node_busy": "instance"}


def fetch(prom: str, minutes: float, end: float | None = None) -> pd.DataFrame:
    end = end or time.time()
    start = end - minutes * 60
    cols = {}
    for name, query in QUERIES.items():
        r = requests.get(f"{prom}/api/v1/query_range", timeout=60,
                         params={"query": query, "start": start, "end": end, "step": STEP})
        r.raise_for_status()
        result = r.json()["data"]["result"]
        if not result:
            print(f"[diag] CANH BAO: '{name}' khong co du lieu (metric chua duoc thu?)")
        for series in result:
            key = name if name not in LABEL else f"{name}:{series['metric'].get(LABEL[name], '?')}"
            cols[key] = pd.Series({float(t): float(v) for t, v in series["values"]})
    return pd.DataFrame(cols).sort_index()


def summarize(df: pd.DataFrame, slo_ms: float = 200.0) -> dict:
    """So trung binh luc P99 vot (> SLO) voi luc binh thuong cho tung chuoi throttle/steal/node_busy."""
    spike = df["p99"] > slo_ms
    out = {"minutes": round(len(df) * STEP / 60, 1), "reads": int(len(df)),
           "spike_pct": round(100 * float(spike.mean()), 1), "rps_median": round(float(df["rps"].median()), 1),
           "series": {}}
    for col in df.columns:
        if ":" not in col:
            continue
        s = df[col]
        out["series"][col] = {"mean": round(float(s.mean()), 4), "p95": round(float(s.quantile(0.95)), 4),
                              "max": round(float(s.max()), 4),
                              "when_spike": round(float(s[spike].mean()), 4) if spike.any() else None,
                              "when_normal": round(float(s[~spike].mean()), 4) if (~spike).any() else None}
    return out


def verdict(summary: dict) -> list[str]:
    """Goi y doc ket qua (khong thay cho nhan xet cua nguoi phan tich)."""
    lines = []
    for col, v in summary["series"].items():
        if v["when_spike"] is None or v["when_normal"] is None:
            continue
        kind = col.split(":")[0]
        if kind == "throttle" and v["when_spike"] >= 0.05 and v["when_spike"] >= 2 * max(v["when_normal"], 0.005):
            lines.append(f"(A) {col}: bi bop CPU {v['when_spike']:.1%} chu ky luc P99 vot, "
                         f"{v['when_normal']:.1%} luc binh thuong")
        if kind == "steal" and v["when_spike"] >= 0.02 and v["when_spike"] >= 2 * max(v["when_normal"], 0.002):
            lines.append(f"(B) {col}: steal {v['when_spike']:.1%} luc P99 vot, {v['when_normal']:.1%} luc binh thuong")
    return lines or ["Khong thay throttling/steal tang ro luc P99 vot -> chua ung ho (A) hay (B); xem file CSV"]


def main(prom: str, minutes: float, out_dir: str = "data/diag") -> None:
    if not 5 <= minutes <= 2700:          # Prometheus gioi han 11000 diem/chuoi: 2700 phut x 4 diem/phut = 10800
        raise SystemExit("[diag] --minutes phai trong khoang 5-2700")
    try:
        df = fetch(prom, minutes)
    except requests.RequestException as exc:
        raise SystemExit(f"[diag] Khong goi duoc Prometheus {prom} ({exc}) - chay 'bash scripts/kltn.sh pf' truoc")
    if df.empty or "p99" not in df:
        raise SystemExit("[diag] Khong lay duoc P99 - kiem tra port-forward Prometheus (kltn.sh pf)")
    stamp = time.strftime("%Y%m%d-%H%M")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    df.to_csv(Path(out_dir) / f"p99_{stamp}.csv")
    s = summarize(df)
    s["verdict"] = verdict(s)
    (Path(out_dir) / f"p99_{stamp}.json").write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[diag] {s['minutes']} phut, {s['reads']} lan doc, P99 > 200 ms: {s['spike_pct']}%, "
          f"tai {s['rps_median']} req/s")
    top = sorted(s["series"].items(), key=lambda kv: -(kv[1]["when_spike"] or 0))[:8]
    for col, v in top:
        print(f"  {col:45s} TB {v['mean']:.3f}  luc vot {v['when_spike']}  binh thuong {v['when_normal']}")
    for line in s["verdict"]:
        print("[diag]", line)
    print(f"[diag] Da luu {out_dir}/p99_{stamp}.csv va .json")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--prom", default="http://localhost:9090")
    ap.add_argument("--minutes", type=float, default=60)
    a = ap.parse_args()
    main(a.prom, a.minutes)
