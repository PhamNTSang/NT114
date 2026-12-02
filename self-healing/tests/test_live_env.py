from types import SimpleNamespace

import selfheal.envs.live_env as le

CALM = {"anomaly": 0.4, "lat_p99": 25.0, "err_rate": 0.0, "proactive_alert": 0.0}
SETTINGS = SimpleNamespace(anomaly_threshold=0.7, slo_p99_ms=200.0, slo_err=0.01, step_sec=15)


class Clock:
    def __init__(self):
        self.t = 0.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make_env(reads, monkeypatch, forecast=True):
    """Moi lan _signals() doc 1 phan tu cua reads (lap lai phan tu cuoi)."""
    clock = Clock()
    monkeypatch.setattr(le, "time", clock)
    seq = list(reads)

    def metrics(dep):
        m = seq[0] if len(seq) == 1 else seq.pop(0)
        return dict(m)

    env = object.__new__(le.LiveK8sEnv)
    env.s, env.target, env.episode_id = SETTINGS, "frontend", "test"
    env.use_forecast_detection = forecast
    env.builder = SimpleNamespace(metrics=metrics)
    env.k8s = SimpleNamespace(view=lambda dep: SimpleNamespace(ready=1, replicas=1, bad_pods=0))
    env._healthy_now = lambda: True
    return env, clock


def test_calm_target_has_no_signal(monkeypatch):
    env, _ = make_env([CALM], monkeypatch)
    assert env._signals() == []


def test_each_detection_condition_is_a_signal(monkeypatch):
    for change in ({"anomaly": 0.72}, {"lat_p99": 322.0}, {"err_rate": 0.05}, {"proactive_alert": 1.0}):
        env, _ = make_env([{**CALM, **change}], monkeypatch)
        assert env._signals(), change


def test_forecast_alert_ignored_when_forecast_detection_off(monkeypatch):
    env, _ = make_env([{**CALM, "proactive_alert": 1.0}], monkeypatch, forecast=False)
    assert env._signals() == []


def test_steady_waits_until_anomaly_drops(monkeypatch):
    high = {**CALM, "anomaly": 0.74}
    env, clock = make_env([high, high, CALM, CALM, CALM, CALM], monkeypatch)
    env._wait_steady()
    assert clock.t == 6 * 15


def test_quiet_check_right_before_inject(monkeypatch):
    env, clock = make_env([{**CALM, "anomaly": 0.71}, CALM], monkeypatch)
    assert env._wait_quiet() is True
    assert clock.t == 5


def test_quiet_check_gives_up_and_reports(monkeypatch):
    env, clock = make_env([{**CALM, "anomaly": 0.9}], monkeypatch)
    assert env._wait_quiet(timeout=120) is False
    assert clock.t >= 120


def test_detection_uses_same_conditions(monkeypatch):
    env, clock = make_env([CALM, CALM, {**CALM, "lat_p99": 489.0}], monkeypatch)
    assert env._wait_detection(timeout=180) == 10


def test_mttr_counts_from_detection_including_llm_time():
    recovered = {"mttr_s": 60.0, "recovered": True}
    assert le.from_detection(recovered, 20.0)["mttr_s"] == 80.0
    assert le.from_detection({"mttr_s": 280.0, "recovered": False}, 20.0)["mttr_s"] == 300.0
    assert le.from_detection(recovered, 0.0)["mttr_s"] == 60.0


def test_wall_clock_mttr_uses_real_observation_times():
    # EKS dot 2 (KB3 frontend 12:04): 5 buoc theo so buoc = 75 s, thuc te cac buoc cham hon
    t_detect = 1000.0
    obs = [1017.0, 1032.0, 1060.0, 1075.0, 1101.0, 1126.0, 1141.0]   # obs[0] = sau chan doan LLM 17 s
    tr = le.EpisodeTracker(15, 300, 4, 1)
    for healthy in [False] * 5 + [True] * 4:
        tr.update(sla=healthy, healthy=healthy, replicas=1, proposed=0, executed=0)
    assert tr.recovered and tr.streak_start == 5
    step_based = le.from_detection(tr.metrics(), 17.0)["mttr_s"]                  # 17 + 5 x 15 = 92
    wall = le.wall_clock_mttr(tr.recovered, tr.streak_start, obs, t_detect, 300)
    assert step_based == 92.0 and wall == 126.0                                   # 1126 - 1000
    out = le.with_wall_clock(le.from_detection(tr.metrics(), 17.0), wall)
    assert out["mttr_s"] == 126.0 and out["mttr_step_s"] == 92.0
    # khong hoi phuc -> bi chan o cua so 300 s nhu cach cu
    assert le.wall_clock_mttr(False, 0, obs, t_detect, 300) == 300.0
    # moi buoc dung 15 s -> hai cach tinh trung nhau
    even = [1017.0 + 15 * k for k in range(7)]
    assert le.wall_clock_mttr(True, 5, even, t_detect, 300) == step_based


def test_window_is_wall_clock(monkeypatch):
    env, clock = make_env([CALM], monkeypatch)
    env.s = SimpleNamespace(**vars(SETTINGS), t_max_sec=300)
    env.t_detect = 1000.0
    tracker = le.EpisodeTracker(15, 300, 4, 1)
    tracker.steps = 18                           # 18 x 15 = 270 s theo so buoc: chua het ...
    clock.t = 1299.0
    assert not env._window_over() and not tracker.truncated
    clock.t = 1301.0                             # ... nhung dong ho that da qua 300 s -> dung
    assert env._window_over() and not tracker.truncated


def test_detection_flag(monkeypatch):
    env, _ = make_env([CALM, {**CALM, "anomaly": 0.8}], monkeypatch)
    env._wait_detection(timeout=180)
    assert env.detected is True
    # smoke kind 29/11: loi tiem khong co tac dung, cum yen ca 180 s
    env, clock = make_env([CALM], monkeypatch)
    env._wait_detection(timeout=180)
    assert env.detected is False and clock.t >= 180


def test_campaign_skips_undetected_live_episode():
    from selfheal.experiments.run_campaign import should_record
    assert should_record({"detected": True, "mttr_s": 80.0})
    assert not should_record({"detected": False, "mttr_s": 2.1})
    assert should_record({"mttr_s": 6.0})                  # Sim khong co khoa detected
