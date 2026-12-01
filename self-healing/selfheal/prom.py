import math
import time

import requests

from .config import SETTINGS


class PromClient:
    """strict=True (LiveEnv chay tren laptop qua port-forward): mat ket noi -> thu lai roi NEM LOI.
    01/12 EKS dot 2: port-forward chet, moi truy van tra 0 -> P99 = 0 bi coi la "khoe", LiveEnv van
    tiem loi va se ghi hoi phuc gia. Controller trong cum giu cach cu (strict=False)."""

    def __init__(self, url: str = SETTINGS.prometheus_url, timeout: float = 5.0, strict: bool = False,
                 retries: int = 3, backoff: float = 2.0):
        self.url, self.timeout = url.rstrip("/"), timeout
        self.strict, self.retries, self.backoff = strict, retries, backoff

    def query_vector(self, expr: str) -> list[tuple[dict, float]]:
        last = None
        for attempt in range(self.retries if self.strict else 1):
            try:
                r = requests.get(f"{self.url}/api/v1/query", params={"query": expr}, timeout=self.timeout)
                r.raise_for_status()
                out = []
                for res in r.json()["data"]["result"]:
                    value = float(res["value"][1])
                    if not (math.isnan(value) or math.isinf(value)):
                        out.append((res["metric"], value))
                return out
            except (KeyError, ValueError):
                return []
            except requests.RequestException as exc:
                if not self.strict:
                    return []
                last = exc
                time.sleep(self.backoff)
        raise RuntimeError(f"Mat ket noi Prometheus {self.url} sau {self.retries} lan thu ({last}). "
                           "Kiem tra port-forward: bash scripts/kltn.sh pf")

    def query(self, expr: str, default: float = 0.0) -> float:
        vec = self.query_vector(expr)
        return vec[0][1] if vec else default