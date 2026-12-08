import logging
import time
import uuid

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from ..chaos.injector import ROOT_CAUSE, ChaosInjector
from ..config import SERVICES, SETTINGS
from ..executor import ActionExecutor
from ..experience import ExperienceStore, TimeseriesRecorder
from ..k8s_state import K8sState
from ..llm.collector import collect_context
from ..llm.schema import RCAResult
from ..observe import ObservationBuilder
from ..prom import PromClient
from ..reward import EpisodeTracker, RewardWeights, compute_reward, sla_ok
from ..safety import SafetyShield, ShieldResult, compute_mask, configmap_kill_switch
from ..spaces import N_ACTIONS, STATE_DIM, Action, encode_state

log = logging.getLogger("live_env")


def from_detection(metrics: dict, llm_s: float) -> dict:
    return {**metrics, "mttr_s": float(metrics["mttr_s"]) + llm_s}


def wall_clock_mttr(recovered: bool, streak_start: int, obs_times: list, t_detect: float,
                    t_max_s: float) -> float:
    """02/12: MTTR theo dong ho that, cung quy uoc voi ban theo buoc (moc = lan quan sat ngay truoc chuoi khoe,
    obs_times[0] = quan sat dau tien sau chan doan). Ban theo buoc gia dinh moi buoc dung 15 s; EKS dot 2 do
    duoc trung binh 16,2 s/buoc -> phan sau chan doan thap hon thuc te ~10%. Khong hoi phuc -> t_max_s."""
    if not recovered:
        return float(t_max_s)
    return float(obs_times[streak_start] - t_detect)


def with_wall_clock(metrics: dict, wall_mttr_s: float) -> dict:
    """mttr_s = dong ho that (chi so chinh tu EKS dot 3); mttr_step_s = cach tinh cu (so buoc x 15 s + LLM),
    giu de so voi EKS dot 1-2 va Sim (Sim moi buoc dung 15 s nen khong doi)."""
    return {**metrics, "mttr_step_s": float(metrics["mttr_s"]), "mttr_s": float(wall_mttr_s)}


class LiveK8sEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, injector: ChaosInjector, builder: ObservationBuilder, executor: ActionExecutor,
                 rca_client=None, scenarios=(1, 2, 3, 4, 5, 7), settings=SETTINGS,
                 weights: RewardWeights = RewardWeights(), use_forecast_detection: bool = True,
                 store: ExperienceStore | None = None, recorder: TimeseriesRecorder | None = None,
                 end_on_cascade: bool = True):
        super().__init__()
        # 08/12: False khi danh gia (run_campaign) - xem SimK8sEnv; fine-tune/thu thap giu True
        self.end_on_cascade = end_on_cascade
        self.injector, self.builder, self.executor = injector, builder, executor
        self.k8s: K8sState = builder.k8s
        self.rca_client, self.scenarios, self.s, self.w = rca_client, list(scenarios), settings, weights
        self.use_forecast_detection = use_forecast_detection
        self.store, self.recorder = store, recorder or TimeseriesRecorder()
        self.shield = SafetyShield(settings, kill_switch=configmap_kill_switch(self.k8s.core))
        self.observation_space = spaces.Box(0.0, 1.0, shape=(STATE_DIM,), dtype=np.float32)
        self.action_space = spaces.Discrete(N_ACTIONS)
        self.last_raw, self.last_view, self.last_obs = {}, None, None
        self.tags: dict = {}
        self.detected = True
        self.preflight_problems: list = []

    #  reset 
    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        opts = options or {}
        self.scenario = int(opts.get("scenario") or self.np_random.choice(self.scenarios))
        self.target = opts.get("target") or self.injector.pick_target(self.scenario)
        self.episode_id = uuid.uuid4().hex
        self.injector.cleanup_all()
        self.executor.restore_baseline()
        duration = int(self.np_random.integers(120, 241))
        self.preflight_problems = self._prepare_injection()
        if self.preflight_problems:
            # 02/12: cum van hong sau 3 lan -> KHONG tiem; episode ket thuc sau 1 buoc NO_OP, khong ghi ket qua
            # (run_campaign bo qua nhu luot khong phat hien) -> chay lai lenh de chay bu
            log.warning("BO QUA episode %s (KB%s %s): cum chua san sang sau 3 lan (%s) - KHONG tiem loi, "
                        "chay lai lenh de chay bu", self.episode_id, self.scenario, self.target,
                        "; ".join(self.preflight_problems))
            self.detected, self.t_detect, self.ttd_s, duration = False, time.time(), 0.0, 0
        else:
            t_inject = self.injector.inject(self.scenario, self.target, self.episode_id, duration)
            self.t_detect = self._wait_detection(timeout=180)
            self.ttd_s = self.t_detect - t_inject
        self.min_steps = duration // self.s.step_sec if self.scenario == 6 else 0
        base = self.executor.baseline_replicas.get(self.target, 1)
        self.tracker = EpisodeTracker(self.s.step_sec, self.s.t_max_sec, self.s.hold_steps, base)
        self.k8s.adjusts[self.target] = 0
        self.cooldown_until: dict = {}
        self.last_action_ts, self.last_action, self.high_err_steps = 0.0, Action.NO_OP, 0
        self.rca, self.rca_latency = ((RCAResult.unknown("preflight-skip"), 0.0) if self.preflight_problems
                                      else self._diagnose())
       
        self.tracker.t_max_s = max(self.s.step_sec, self.s.t_max_sec - self.rca_latency)
        if self.store:
            self.store.start(self.episode_id, {"scenario": self.scenario, "target": self.target,
                                               **self.tags})
        self.last_obs = self._observe()
        self.obs_times = [time.time()]           # 02/12: gio that cua tung lan quan sat (MTTR dong ho that)
        self._next_tick = time.time() + self.s.step_sec
        info = {"scenario": self.scenario, "target": self.target, "ttd_s": self.ttd_s,
                "rca": self.rca.category, "episode_id": self.episode_id}
        log.info("reset %s", info)
        return self.last_obs, info

    def _healthy_now(self) -> bool:
        m = self.builder.metrics("frontend")
        if not sla_ok(m["lat_p99"], m["err_rate"], self.s.slo_p99_ms, self.s.slo_err):
            return False
        for dep in SERVICES:
            v = self.k8s.view(dep)
            if v.ready < v.replicas or v.bad_pods:
                return False
        return True

    def _signals(self) -> list:
        m = self.builder.metrics(self.target)
        v = self.k8s.view(self.target)
        out = []
        if m["anomaly"] >= self.s.anomaly_threshold:
            out.append(f"anomaly={m['anomaly']:.2f}")
        if v.bad_pods > 0:
            out.append(f"bad_pods={v.bad_pods}")
        if not sla_ok(m["lat_p99"], m["err_rate"], self.s.slo_p99_ms, self.s.slo_err):
            out.append(f"slo p99={m['lat_p99']:.0f} err={m['err_rate']:.3f}")
        if self.use_forecast_detection and m["proactive_alert"] >= 1.0:
            out.append("forecast_alert")
        return out

    def _wait_steady(self, timeout: float = 600) -> None:
        
        deadline, streak, why = time.time() + timeout, 0, []
        while time.time() < deadline and streak < 4:
            why = self._signals()
            streak = streak + 1 if self._healthy_now() and not why else 0
            time.sleep(self.s.step_sec)
        if streak < 4:
            log.warning("Cluster chua on dinh sau %ss (%s) - van tiep tuc", timeout,
                        ", ".join(why) or "p99/pod")

    def _wait_quiet(self, timeout: float = 120) -> bool:
        deadline, why = time.time() + timeout, self._signals()
        while why and time.time() < deadline:
            time.sleep(5)
            why = self._signals()
        if why:
            log.warning("Van con tin hieu truoc khi tiem (%s) - TTD episode %s khong dang tin",
                        ", ".join(why), self.episode_id)
        return not why

    def _preflight(self) -> list:
        """02/12: dieu kien BAT BUOC truoc khi tiem. EKS dot 2 luc 12:49: loi mang cua luot truoc chua go het,
        4 lan doc nen co p99 10000 ms, 0,07 req/s, loi 80-100%; lan doc cuoi Prometheus khong co so lieu (toan
        0) nen _wait_quiet tuong la yen va van tiem. Dung trung vi 4 lan doc nen (1 lan P99 vot do nhieu khong
        chan) + 1 lan doc ngay luc nay (bat truong hop khong co traffic / khong co so lieu) + pod moi dich vu."""
        rows = getattr(self, "_baseline_rows", []) or [{}]
        med = {k: float(np.median([r.get(k, 0.0) for r in rows])) for k in ("rps", "err_rate", "lat_p99")}
        out = []
        if med["rps"] < self.s.preflight_min_rps:
            out.append(f"tai nen {med['rps']:.1f} req/s < {self.s.preflight_min_rps:g}")
        if med["err_rate"] > self.s.slo_err:
            out.append(f"ty le loi nen {med['err_rate']:.1%}")
        if med["lat_p99"] > self.s.slo_p99_ms:
            out.append(f"p99 nen {med['lat_p99']:.0f} ms")
        now = self.builder.metrics(self.target)
        if now["rps"] < self.s.preflight_min_rps:
            out.append(f"ngay truoc khi tiem chi {now['rps']:.1f} req/s (khong co traffic/so lieu)")
        for dep in SERVICES:
            v = self.k8s.view(dep)
            if v.ready < v.replicas or v.bad_pods:
                out.append(f"{dep} {v.ready}/{v.replicas} pod san sang, {v.bad_pods} pod loi")
        return out

    def _prepare_injection(self, attempts: int = 3) -> list:
        """Cho yen -> do nen -> kiem tra. Lan 2: do lai (nhieu P99 thuong het sau ~1 phut). Lan 3: don lai va
        khoi dong lai pod cua MOI dich vu - loi con sot (vd tc netem trong network namespace cua pod) khong hien
        o trang thai pod, va co the do episode cuoi cua lan chay truoc (phuong phap khac, process khac) de lai nen
        khong biet chac dich vu nao. Tra ve danh sach van de con lai (rong = duoc tiem)."""
        problems = []
        for attempt in range(attempts):
            if attempt == attempts - 1 and attempt > 0:
                self.injector.cleanup_all()
                self.executor.restore_baseline()
                for dep in SERVICES:
                    log.warning("Khoi dong lai pod %s truoc khi tiem: %s", dep, self.executor.restart_all_pods(dep))
            self._wait_steady()
            self._record_baseline(steps=4)
            self._wait_quiet()
            problems = self._preflight()
            if not problems:
                return []
            log.warning("Chua tiem episode %s (lan %d/%d): %s", self.episode_id, attempt + 1, attempts,
                        "; ".join(problems))
        return problems

    def _record_baseline(self, steps: int) -> None:
        rows = []
        for i in range(steps):
            m = self.builder.metrics(self.target)
            v = self.k8s.view(self.target)
            rows.append(m)
            self.recorder.write({**m, "episode_id": self.episode_id, "phase": "baseline",
                                 "scenario": self.scenario, "target": self.target, "step": i,
                                 "ts": time.time(), "replicas": v.replicas,
                                 "ready_ratio": v.ready / max(v.replicas, 1),
                                 "bad_pod_ratio": v.bad_pods / max(v.replicas, 1)})
            time.sleep(self.s.step_sec)
        self._baseline_rows = rows
        keys = ["rps", "lat_p99", "err_rate", "tgt_cpu", "tgt_mem"]
        self.baseline_metrics = {k: round(float(np.median([r.get(k, 0.0) for r in rows])), 4) for k in keys}

    def _wait_detection(self, timeout: float) -> float:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._signals():
                self.detected = True
                return time.time()
            time.sleep(5)
        # 29/11: loi tiem khong co tac dung (smoke kind: KB1 cartservice, pod van Ready 3 phut)
        # -> khong co su co de do; danh dau de khong ghi "hoi phuc" gia
        self.detected = False
        log.warning("Khong phat hien su co sau %ss (episode %s) - loi tiem co the khong co tac dung",
                    timeout, self.episode_id)
        return time.time()

    def _window_over(self) -> bool:
        """02/12: cua so quan sat 300 s tinh tu luc phat hien theo dong ho that (buoc cham thi het som hon
        so buoc x 15 s) - cung cua so cho moi phuong phap."""
        return time.time() - self.t_detect >= self.s.t_max_sec

    def _diagnose(self):
        if not self.rca_client:
            return RCAResult.unknown("llm-off"), 0.0
        started = time.time()
        ctx = collect_context(self.k8s, self.target, self.builder.metrics(self.target),
                              baseline=getattr(self, "baseline_metrics", None))
        ctx["_episode_id"] = self.episode_id      
        return self.rca_client.analyze(ctx), time.time() - started

    # quan sat 
    def _view(self):
        now = time.time()
        cooldowns = {a: until - now for a, until in self.cooldown_until.items() if until > now}
        return self.k8s.view(self.target, incident_open=not self.tracker.recovered,
                             seconds_since_last_action=now - self.last_action_ts, cooldowns=cooldowns)

    def _observe(self) -> np.ndarray:
        v = self._view()
        raw = self.builder.raw_features(self.target, self.rca, self.last_action,
                                        self.tracker.steps * self.s.step_sec, v)
        self.last_raw, self.last_view = raw, v
        return encode_state(raw)

    def action_masks(self) -> np.ndarray:
        return compute_mask(self._view())

    # step 
    def step(self, action):
        a = Action(int(action))
        if not self.detected:       # khong co su co: khong tac dong cum, ket thuc sau 1 buoc (do ton cum)
            a = Action.NO_OP
        v = self._view()
        mask = compute_mask(v)
        result = self.shield.check(v, a) if mask[a] else ShieldResult(False, "masked")
        executed = a if result.allowed else Action.NO_OP
        unsafe = a != Action.NO_OP and not result.allowed
        prev_obs = self.last_obs
        if executed != Action.NO_OP:
            detail = self.executor.execute(executed, self.target, pod_hint=self.builder.worst_pod(self.target))
            now = time.time()
            self.cooldown_until[executed] = now + self.s.cooldown_sec
            self.last_action_ts = now
            if executed == Action.RESOURCE_ADJUST:
                self.k8s.adjusts[self.target] = self.k8s.adjusts.get(self.target, 0) + 1
            log.info("executed %s on %s: %s", executed.name, self.target, detail)
        self.last_action = executed

        time.sleep(max(0.0, self._next_tick - time.time()))     
        self._next_tick += self.s.step_sec
        obs = self._observe()
        self.obs_times.append(time.time())
        raw, v2 = self.last_raw, self.last_view
        sla = sla_ok(raw["lat_p99"], raw["err_rate"], self.s.slo_p99_ms, self.s.slo_err)
        healthy = sla and v2.bad_pods == 0
        recovered_now = self.tracker.update(sla=sla, healthy=healthy, replicas=v2.replicas,
                                            proposed=a, executed=executed)
        self.high_err_steps = self.high_err_steps + 1 if raw["err_rate"] > 0.5 else 0
        cascade = self.high_err_steps >= 8
        self.tracker.cascade = self.tracker.cascade or cascade      # da tung xay ra thi giu co
        reward = compute_reward(sla=sla, recovered_now=recovered_now,
                                t_recover_s=self.tracker.t_recover_s or 0.0,
                                extra_replicas=v2.replicas - self.tracker.base_replicas,
                                unsafe=unsafe or cascade, t_max_s=self.s.t_max_sec, w=self.w)
        terminated = ((cascade and self.end_on_cascade) or not self.detected
                      or (self.tracker.recovered and self.tracker.steps >= self.min_steps))
        truncated = (not terminated) and (self.tracker.truncated or self._window_over())
        done = terminated or truncated

        self.recorder.write({**raw, "episode_id": self.episode_id, "phase": "incident",
                             "scenario": self.scenario, "target": self.target,
                             "step": self.tracker.steps, "ts": time.time(), "proposed": a.name,
                             "executed": executed.name, "reason": result.reason, "reward": reward})
        if self.store:
            self.store.add(prev_obs, int(executed), mask, reward, done)
        self.last_obs = obs
        info = {"executed": int(executed), "blocked": unsafe, "reason": result.reason, "sla": sla}
        if done:
            info["episode_metrics"] = {
                "scenario": self.scenario, "target": self.target, "episode_id": self.episode_id,
                "ttd_s": self.ttd_s, "rca_category": self.rca.category,
                "rca_correct": self.rca.category == ROOT_CAUSE[self.scenario],
                "rca_latency_s": self.rca_latency, "detected": self.detected,
                "skipped": "; ".join(self.preflight_problems),
                **with_wall_clock(from_detection(self.tracker.metrics(), self.rca_latency),
                                  wall_clock_mttr(self.tracker.recovered, self.tracker.streak_start,
                                                  self.obs_times, self.t_detect, self.s.t_max_sec))}
            if self.store:
                # khong phat hien = khong co su co -> khong dung lam bai mau thanh cong cho BC
                # tung loi day chuyen (chi xay ra khi end_on_cascade=False) cung khong tinh la bai mau tot
                self.store.finish(success=self.tracker.recovered and self.detected and not self.tracker.cascade,
                                  **info["episode_metrics"])
            self.injector.cleanup_all()
        return obs, float(reward), terminated, truncated, info


def build_live_env(llm: bool = True, locust_url: str = "http://localhost:8089", **kwargs) -> LiveK8sEnv:
    """Khoi tao day du cac thanh phan cho Live Mode """
    from ..llm.rca import make_rca_client

    k8s = K8sState()
    builder = ObservationBuilder(PromClient(kwargs.pop("prom_url", "http://localhost:9090"), strict=True), k8s)
    executor = ActionExecutor(k8s)
    executor.capture_baseline(SERVICES)
    rca = make_rca_client() if llm else None
    return LiveK8sEnv(ChaosInjector(locust_url=locust_url), builder, executor, rca_client=rca,
                      store=ExperienceStore("data/experience"), **kwargs)