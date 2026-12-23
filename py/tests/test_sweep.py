"""The test-time compute sweep: which episodes it runs, and the curves drawn from them."""

import json
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from pizzalab import sweep
from pizzalab.analysis.sweep import best_of_k, curves
from pizzalab.simcli import SimEval

MODELS = ["anthropic/claude-sonnet-5-6", "openai/gpt-6.2-sol"]


def test_kitchens_keep_the_mix_of_the_public_set():
    grid, best = sweep.pick_kitchens()
    assert (len(set(grid)), len(set(best))) == (30, 10) and set(best) < set(grid)
    assert (grid, best) == sweep.pick_kitchens()
    with SimEval(["dev"]) as sim:
        knobs = [sim.knobs(i) for i in grid]
    assert 2 <= sum(k["infeasible"] for k in knobs) <= 3  # 8 of 100
    assert min(Counter(k["family"] for k in knobs).values()) >= 6
    assert min(Counter(k["difficulty"] for k in knobs).values()) >= 8


def test_cells_match_the_plan():
    cells = sweep.plan_cells(MODELS, "full", ["grid", "best-of-k"])
    est = sweep.estimate_cells(cells)
    assert est.episodes.sum() == 2 * (3 * 6 * 30 + 10 * 8)
    assert len({c.slug for c in cells}) == len(cells)
    assert sweep.episode_cost(MODELS[0], 16) > sweep.episode_cost(MODELS[0], 0) > 0


def test_nothing_runs_without_a_yes(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(sweep.subprocess, "run", lambda *a, **k: pytest.fail("ran"))
    assert sweep.main(["--models", ",".join(MODELS)]) == 1
    assert "TOTAL" in capsys.readouterr().out
    monkeypatch.setenv("PIZZALAB_MAX_USD", "1")
    assert sweep.main(["--models", ",".join(MODELS), "--yes"]) == 2


def write_trial(job, i, budget, usd=0.5, error=None):
    t = job / f"dev-{i}__x{len(list(job.glob('*')))}"
    (t / "verifier").mkdir(parents=True)
    (t / "artifacts" / "state").mkdir(parents=True)
    grade = {"bake_score": 50.0, "constraint_violations": [], "submitted": True}
    (t / "verifier" / "grade.json").write_text(json.dumps(grade))
    (t / "artifacts" / "state" / "episode.json").write_text(json.dumps({"bake_budget": budget}))
    result = {
        "task_name": f"pizzalab/dev-{i}",
        "config": {"agent": {"kwargs": {"reasoning_effort": "low"}}},
        "agent_info": {"name": "a", "model_info": {"provider": "p", "name": "m"}},
        "agent_result": {"cost_usd": usd},
        "verifier_result": {"rewards": {"reward": 50.0}},
        "exception_info": error and {"exception_type": "E", "exception_message": error},
    }
    (t / "result.json").write_text(json.dumps(result))


def test_a_restart_runs_only_what_is_missing(tmp_path):
    cell = sweep.Cell("p/m", "grid", "low", 2, ("dev-0000", "dev-0001", "dev-0002"))
    job = tmp_path / f"{cell.slug}-t1"
    write_trial(job, "0000", 2)
    write_trial(job, "0001", 2, error="API down")
    assert sweep.missing(cell, tmp_path) == {1: ["dev-0001", "dev-0002"]}
    assert sweep.spent([cell], tmp_path) == 1.0  # the failed episode cost money too
    [row] = sweep.finished(cell, tmp_path)
    assert (row["effort"], row["bake_budget"], row["experiment"]) == ("low", 2, "grid")
    # b1 must not pick up the b16 cell's jobs
    one = sweep.Cell("p/m", "grid", "low", 1, cell.kitchens)
    write_trial(tmp_path / f"{one.slug}6-t1", "0000", 16)
    assert sweep.finished(one, tmp_path) == []
    # a kitchen image that ignores the override must not produce results
    write_trial(tmp_path / f"{one.slug}-t1", "0000", 8)
    with pytest.raises(SystemExit, match="8 bakes, not 1"):
        sweep.finished(one, tmp_path)


def test_best_of_k_matches_brute_force():
    from itertools import combinations

    s = np.array([3.0, -100, 40, 40, 77])
    for k in range(1, 6):
        assert best_of_k(s, k) == pytest.approx(np.mean([max(c) for c in combinations(s, k)]))


def test_curves_recover_known_effects():
    rng, rows = np.random.default_rng(1), []
    for i in range(30):
        base = rng.normal(40, 25)
        for e, up in (("low", 0), ("medium", 5), ("high", 15)):
            for b in (0, 4, 16):
                cell = {"model": "m", "experiment": "grid", "instance_id": f"dev-{i}", "effort": e}
                score = base + up + 2 * b
                rows.append({**cell, "bake_budget": b, "bake_score": score, "tokens_before_last_call": 40e3})
        for r in range(8):
            cell = {"model": "m", "experiment": "best-of-k", "instance_id": f"dev-{i}", "effort": "medium"}
            rows.append({**cell, "bake_budget": 6, "bake_score": base + r, "tokens_before_last_call": 1})
    c = curves(pd.DataFrame(rows))
    gain = c[c.curve == "gain from effort"].set_index("effort")["mean"]
    assert gain["low to medium"] == pytest.approx(5) and gain["medium to high"] == pytest.approx(10)
    bakes = c[c.curve == "gain from bakes"].set_index("effort")["mean"]
    assert bakes["0 to 4"] == pytest.approx(8) and bakes["4 to 16"] == pytest.approx(24)
    more = c[c.curve == "low to high effort"].set_index("effort")["mean"]
    assert more["0 to 2 bakes"] == pytest.approx(15) and more["difference"] == pytest.approx(0)
    caps = c[(c.curve == "score by token cap") & (c.effort == "low")].set_index("x")["mean"]
    assert caps[30_000] == -100 and caps[50_000] == caps[3_000_000] > 0
    best = c[c.curve == "best of k"].set_index("x")["mean"]
    assert best[8] - best[1] == pytest.approx(3.5)
