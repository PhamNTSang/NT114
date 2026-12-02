import argparse
import time

import numpy as np
from sb3_contrib import MaskablePPO
from sb3_contrib.common.wrappers import ActionMasker
from stable_baselines3.common.vec_env import DummyVecEnv

from ..envs.live_env import build_live_env
from ..envs.wrappers import mask_fn
from ..experiments.suite import evaluate_suite, summarize
from ..policies.base import RLPolicy
from . import registry
from .bc import bc_pretrain, load_live_demos


def sample_old(data: dict, n: int, rng) -> dict:
    idx = rng.choice(len(data["actions"]), size=min(n, len(data["actions"])), replace=False)
    return {k: v[idx] for k, v in data.items()}


def sim_score(path: str) -> dict:
    return summarize(evaluate_suite(RLPolicy(path)))


def ensure_baseline(model, evaluate=sim_score, path: str = "models/current.zip") -> dict:

    score = registry.current_score()
    if score is None:
        score = evaluate(path)
        version = registry.register(model, score, note=f"truoc finetune ({path})")
        registry.promote(version)
        print(f"[baseline] {version} = {path}: {score}")
    return score


def steps_per_round(episodes: int, steps_per_episode: int, n_steps: int) -> int:
    return max(n_steps, (episodes * steps_per_episode) // n_steps * n_steps)



def parse_scenarios(text: str) -> tuple:
    return tuple(int(s) for s in text.split(",") if s.strip())


def main(rounds: int, episodes_per_round: int, steps_per_episode: int = 11,
         scenarios: tuple = (1, 2, 3, 4, 5, 7)) -> None:
    rng = np.random.default_rng(0)
    # 01/12: cho phep bo kich ban khong tiem duoc tren cum (KB1: Chaos Mesh 2.7.2 + preStop sleep)
    live = build_live_env(llm=True, scenarios=scenarios)
    print(f"[finetune] kich ban: {list(scenarios)}")
    venv = DummyVecEnv([lambda: ActionMasker(live, mask_fn)])
    model = MaskablePPO.load("models/current.zip", env=venv, device="cpu",
                             custom_objects={"n_steps": 64, "batch_size": 32, "learning_rate": 1e-4})
    ensure_baseline(model)
    old = load_live_demos("data/experience")
    n_new = steps_per_round(episodes_per_round, steps_per_episode, model.n_steps)
    print(f"[finetune] {rounds} vong x {n_new} buoc (~{n_new / steps_per_episode:.0f} su co/vong)")
    run = time.strftime("%Y%m%d-%H%M")      # 02/12: ma lan chay - EKS dot 2 co 2 lan chay cung nhan round = 1
    print(f"[finetune] ma lan chay: {run}")
    for r in range(rounds):
        live.tags = {"phase": "finetune", "run": run, "round": r + 1}
        model.learn(total_timesteps=n_new, reset_num_timesteps=False)
        if old:
            bc_pretrain(model, sample_old(old, int(n_new * 3 / 7), rng), epochs=3, lr=1e-5,
                        verbose=False)                                          
        model.save("models/_candidate")
        score = sim_score("models/_candidate.zip")
        version = registry.register(model, score, note=f"finetune round {r + 1}")
        if registry.not_worse(score, registry.current_score()):
            registry.promote(version)
            print(f"[round {r + 1}] PROMOTE {version}: {score}")
        else:
            print(f"[round {r + 1}] giu phien ban cu, {version} kem hon: {score}")
        old = load_live_demos("data/experience")         


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--episodes-per-round", type=int, default=12)
    ap.add_argument("--scenarios", default="1,2,3,4,5,7")
    a = ap.parse_args()
    main(a.rounds, a.episodes_per_round, scenarios=parse_scenarios(a.scenarios))