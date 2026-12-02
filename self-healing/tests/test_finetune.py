import json

import pytest

from selfheal.agent import finetune, registry


class FakeModel:
    def save(self, path):                       
        open(f"{path}.zip", "wb").write(b"model")


@pytest.fixture
def tmp_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "ROOT", tmp_path)
    monkeypatch.setattr(registry, "REGISTRY", tmp_path / "registry.json")
    (tmp_path / "current.zip").write_bytes(b"bc_s1")
    return tmp_path


def test_empty_registry_scores_current_model_first(tmp_registry):
    calls = []
    base = {"mttr": 8.0, "rsr": 1.0}
    score = finetune.ensure_baseline(FakeModel(), evaluate=lambda p: calls.append(p) or base,
                                     path=str(tmp_registry / "current.zip"))
    reg = json.loads((tmp_registry / "registry.json").read_text())
    assert score == base and len(calls) == 1
    assert reg["current"] == "policy_v001" and reg["versions"][0]["score"] == base


def test_worse_candidate_is_not_promoted_after_baseline(tmp_registry):
   
    finetune.ensure_baseline(FakeModel(), evaluate=lambda p: {"mttr": 8.0, "rsr": 1.0})
    worse = {"mttr": 20.0, "rsr": 0.9}
    assert not registry.not_worse(worse, registry.current_score())


def test_existing_registry_is_not_rescored(tmp_registry):
    finetune.ensure_baseline(FakeModel(), evaluate=lambda p: {"mttr": 8.0, "rsr": 1.0})
    called = []
    finetune.ensure_baseline(FakeModel(), evaluate=lambda p: called.append(p) or {})
    assert not called


def test_round_has_planned_number_of_incidents():
    assert finetune.steps_per_round(12, 11, 64) == 128
    assert finetune.steps_per_round(1, 11, 64) == 64        
    assert finetune.steps_per_round(8, 11, 64) == 64


def test_scenarios_option_can_drop_kb1():
    # 01/12 EKS dot 2: KB1 khong tiem duoc (Chaos Mesh 2.7.2 + preStop sleep) -> chay voi --scenarios 2,3,4,5,7
    assert finetune.parse_scenarios("2,3,4,5,7") == (2, 3, 4, 5, 7)
    assert finetune.parse_scenarios("1,2,3,4,5,7") == (1, 2, 3, 4, 5, 7)
    assert finetune.steps_per_round(6, 11, 64) == 64


def _episode(tmp_path, eid, rnd, t, run=None, scenario=3, detected=True):
    import json
    import numpy as np
    meta = {"phase": "finetune", "round": rnd, "episode_id": eid, "scenario": scenario, "detected": detected,
            "recovered": True, "mttr_s": 90.0}
    if run:
        meta["run"] = run
    np.savez(tmp_path / f"{eid}.npz", meta=np.array(json.dumps(meta)))
    return {"episode_id": eid, "ts": t}


def test_finetune_figure_excludes_stopped_first_run(tmp_path):
    # EKS dot 2: lan chay dau (truoc 11:54) bi dung, su co cua no cung mang nhan round = 1
    import pandas as pd
    from selfheal.experiments.plots import finetune_rounds
    t = pd.Timestamp("2026-12-01T11:54:00+07:00").timestamp()
    ts = [_episode(tmp_path, "dau1", 1, t - 3000), _episode(tmp_path, "dau2", 1, t - 1000),
          _episode(tmp_path, "c1", 1, t + 600), _episode(tmp_path, "c2", 2, t + 5000),
          _episode(tmp_path, "c3", 1, t + 1200), _episode(tmp_path, "hut", 1, t + 2000, detected=False)]
    pd.DataFrame(ts).to_csv(tmp_path / "ts.csv", index=False)
    eps = finetune_rounds(str(tmp_path), str(tmp_path / "ts.csv"))
    assert list(eps.episode_id) == ["c1", "c3", "c2"]          # chi lan chinh, xep theo vong roi thoi gian


def test_finetune_figure_uses_latest_run_id(tmp_path):
    import pandas as pd
    from selfheal.experiments.plots import finetune_rounds
    ts = [_episode(tmp_path, "cu", 1, 1.0), _episode(tmp_path, "a", 1, 2.0, run="20261208-0900"),
          _episode(tmp_path, "b", 1, 3.0, run="20261208-1400"), _episode(tmp_path, "c", 2, 4.0, run="20261208-1400")]
    pd.DataFrame(ts).to_csv(tmp_path / "ts.csv", index=False)
    eps = finetune_rounds(str(tmp_path), str(tmp_path / "ts.csv"))
    assert list(eps.episode_id) == ["b", "c"]


def test_finetune_figure_marks_excluded_episode(tmp_path):
    # 02/12: luot KB2 currencyservice 12:57 (cum hong truoc khi tiem) bi loai khoi so lieu chinh nhung van hien
    import pandas as pd
    from selfheal.experiments.plots import finetune_rounds
    t = pd.Timestamp("2026-12-01T11:54:00+07:00").timestamp()
    ts = [_episode(tmp_path, "ok", 1, t + 100), _episode(tmp_path, "nhiem", 1, t + 200, scenario=2)]
    pd.DataFrame(ts).to_csv(tmp_path / "ts.csv", index=False)
    pd.DataFrame([{"episode_id": "nhiem", "phase": "finetune", "criterion": "x", "evidence": "y"}]).to_csv(
        tmp_path / "ex.csv", index=False)
    eps = finetune_rounds(str(tmp_path), str(tmp_path / "ts.csv"), excluded_path=str(tmp_path / "ex.csv"))
    assert list(eps.episode_id) == ["ok", "nhiem"] and list(eps.excluded) == [False, True]


def test_real_exclusion_list_is_well_formed():
    import pandas as pd
    ex = pd.read_csv("excluded_episodes.csv")
    assert {"episode_id", "phase", "decided", "criterion", "evidence"} <= set(ex.columns)
    assert ex.episode_id.is_unique and ex.criterion.str.len().min() > 20 and ex.evidence.str.len().min() > 20
