import numpy as np
from stable_baselines3.common.env_checker import check_env

from selfheal.envs.sim_env import SimK8sEnv
from selfheal.spaces import Action


def run(env, policy, scenario, seed=0):
    obs, _ = env.reset(seed=seed, options={"scenario": scenario})
    done = False
    while not done:
        obs, _, term, trunc, info = env.step(policy(env))
        assert env.observation_space.contains(obs)
        done = term or trunc
    return info["episode_metrics"]


def test_check_env():
    check_env(SimK8sEnv(), warn=True)


def test_random_masked_policy_all_scenarios():
    rng = np.random.default_rng(0)
    env = SimK8sEnv()
    for scenario in range(1, 8):
        metrics = run(env, lambda e: int(rng.choice(np.flatnonzero(e.action_masks()))), scenario)
        assert 0.0 <= metrics["scr"] <= 1.0


def test_bad_deployment_needs_rollback():
    env = SimK8sEnv(use_llm=False)
    assert not run(env, lambda e: Action.NO_OP, scenario=7, seed=1)["recovered"]
    first = {"done": False}

    def rollback_once(e):
        if not first["done"]:
            first["done"] = True
            return Action.ROLLBACK
        return Action.NO_OP

    assert run(env, rollback_once, scenario=7, seed=1)["recovered"]

def test_profile_follows_scenario_targets_like_live():
    from selfheal.chaos.targets import TARGET_POOL
    from selfheal.sim.dynamics import SimParams
    params = SimParams.load("models/sim_params.json")
    env = SimK8sEnv(params=params, base_replicas=1)
    for scenario in range(1, 8):
        for seed in range(10):
            env.reset(seed=seed, options={"scenario": scenario})
            name = next(n for n, p in params.profiles.items()
                        if p["cost_cores_per_rps"] == env.p.cost_cores_per_rps)
            assert name in TARGET_POOL[scenario], (scenario, name)
            assert env.svc.base == 1


def test_explicit_target_and_kb6_overloads_frontend():
    from selfheal.sim.dynamics import SimParams
    params = SimParams.load("models/sim_params.json")
    env = SimK8sEnv(params=params, base_replicas=1)
    env.reset(seed=0, options={"scenario": 6, "target": "frontend"})
    assert env.p.cost_cores_per_rps == params.profiles["frontend"]["cost_cores_per_rps"]
    m = run(env, lambda e: int(Action.NO_OP), 6)
    assert m["mttr_s"] > 0                                 


def _noop_until_cascade(end_on_cascade):
    """KB1 + khong lam gi tren Sim da hieu chinh: native bi loi day chuyen (~13/15 lan o chien dich cu)."""
    from selfheal.sim.dynamics import SimParams
    params = SimParams.load("models/sim_params.json")
    env = SimK8sEnv(params=params, use_llm=False, base_replicas=1, end_on_cascade=end_on_cascade)
    for seed in range(10_100, 10_115):
        m = run(env, lambda e: Action.NO_OP, scenario=1, seed=seed)
        if m["cascade"]:
            return m, seed
    raise AssertionError("khong tim duoc seed co loi day chuyen")


def test_training_env_still_ends_on_cascade():
    m, _ = _noop_until_cascade(True)
    assert m["steps"] == 8 and not m["recovered"] and m["mttr_s"] == 300


def test_evaluation_only_records_cascade():
    # 08/12: danh gia khong cat episode -> chay toi hoi phuc / het 300 s, co cascade van giu (sticky)
    m, _ = _noop_until_cascade(False)
    assert m["cascade"] and m["steps"] > 8
    assert m["recovered"] or m["steps"] >= 20
