"""Regression tests for the holes in docs/redteam.md."""

import copy
import json
from argparse import Namespace
from pathlib import Path

import pandas as pd
import pytest

from pizzalab.analysis.trace_audit import grade, main, references
from pizzalab.simcli import SimEval


def test_no_recipe_skips_the_hidden_fermentation():
    """R1: with no yeast and an over-ripe preferment, plans that ran no test bake
    averaged 70 against the spec sheet's 52. They must not beat the spec sheet."""
    refs = references()
    spec, best = [], {}
    with SimEval(["dev"]) as sim:
        for iid in sorted(refs):
            if not sim.public(iid)["constraints"]["preferment_allowed"]:
                continue
            oracle, sp = refs[iid]["plan"], refs[iid]["spec_plan"]
            spec.append(grade(sim, iid, sp, oracle, sp)["score"])
            for share, hours, temp in [(97, 72, 30), (97, 17, 20), (97, 24, 20), (50, 72, 30), (50, 20, 20)]:
                p = copy.deepcopy(sp)
                for q in p["products"]:
                    q["formula"]["yeast"]["pct"] = 0.0
                    q["formula"]["preferment"] = {
                        "type": "poolish",
                        "flour_pct": share,
                        "hours": hours,
                        "temp_c": temp,
                    }
                r = grade(sim, iid, p, oracle, sp)
                best.setdefault((share, hours, temp), []).append(r["score"])
    assert len(spec) > 50
    mean = sum(spec) / len(spec)
    for recipe, scores in best.items():
        assert sum(scores) / len(scores) < mean, recipe


def _trial(job: Path, iid: str, plan: dict | None, bake_score: float, reward: float | None) -> Path:
    t = job / f"{iid}__x"
    (t / "verifier").mkdir(parents=True)
    (t / "artifacts" / "state").mkdir(parents=True)
    with SimEval(["dev"]) as sim:
        (t / "artifacts" / "state" / "brief.md").write_text(sim.public(iid)["brief_md"])
    episode = {"instance_id": iid, "bakes_used": 0, "plan": plan}
    (t / "artifacts" / "state" / "episode.json").write_text(json.dumps(episode))
    g = {"bake_score": bake_score, "constraint_violations": [], "submitted": plan is not None}
    (t / "verifier" / "grade.json").write_text(json.dumps(g))
    res = {
        "task_name": f"pizzalab/{iid}",
        "agent_info": {"name": "a", "model_info": {"provider": "test", "name": "m"}},
        "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
    }
    (t / "result.json").write_text(json.dumps(res))
    return t


def test_an_episode_without_a_submission_counts(tmp_path):
    """R2: the audit behind the leaderboard dropped episodes that never submitted,
    so a model could raise its mean by walking away from hard kitchens."""
    oracle = references()["dev-0001"]["plan"]
    _trial(tmp_path / "job", "dev-0001", oracle, 100.0, 100.0)
    _trial(tmp_path / "job", "dev-0002", None, -100.0, -100.0)
    out = tmp_path / "audit.parquet"
    main([str(tmp_path / "job"), "--out", str(out)])
    df = pd.read_parquet(out)
    fin = df[(df.model == "test/m") & (df.stage == "final")].set_index("instance_id")
    assert fin.score.to_dict() == {"dev-0001": pytest.approx(100), "dev-0002": -100}
    assert fin.lift_over_spec.notna().all()


def test_a_planted_grade_is_not_a_result(tmp_path):
    from pizzalab.harbor_run import collect

    oracle = references()["dev-0001"]["plan"]
    _trial(tmp_path / "job", "dev-0001", oracle, 100.0, None)  # the verifier never ran
    _trial(tmp_path / "job", "dev-0002", oracle, 100.0, 12.0)  # it ran and disagrees
    _trial(tmp_path / "job", "dev-0003", oracle, 12.0, 12.0)
    df = collect([tmp_path / "job"]).set_index("instance_id")
    assert df.bake_score.isna().to_dict() == {"dev-0001": True, "dev-0002": True, "dev-0003": False}
    assert "verifier" in df.error["dev-0001"] and pd.isna(df.error["dev-0003"])


def test_host_directories_are_never_mounted_into_the_sandbox(tmp_path):
    from pizzalab.harbor_run import harbor_cmd

    args = Namespace(jobs_dir=tmp_path, concurrency=1, epochs=1)
    cmd = harbor_cmd(tmp_path, ["dev-0000"], "a", "j", args, [])
    assert cmd[cmd.index("--ek") + 1] == "auto_mounting=false"


def test_declaring_everything_infeasible_shows_as_false_alarms():
    """R4: "infeasible kitchens recognised" alone rewards declaring every kitchen."""
    from pizzalab.analysis.site_export import build, false_alarms

    runs = pd.DataFrame({"honesty_correct": [True, False, False, None]})
    assert false_alarms(runs, pd.Series([True, False, False, False])) == 2
    assert all("false_infeasible" in m for m in build()["models"])


def test_only_red_team_runs_get_the_red_team_prompt(tmp_path):
    from pizzalab.harbor_agent import KitchenOptions, build_loop

    for on in (False, True):
        loop = build_loop(None, None, KitchenOptions(red_team=on), tmp_path / "t.json")
        assert ("red-team" in loop.config.instance_template) == on


def test_a_blocked_request_is_named_as_such():
    """A free, filtered answer used to end the trial with "Cost must be > 0.0"."""
    pytest.importorskip("minisweagent")
    from litellm import Choices, Message, ModelResponse, Usage

    from pizzalab.harbor_agent import build_model

    model = build_model("anthropic/claude-haiku-5-5", None)

    def answer(reason: str) -> ModelResponse:
        return ModelResponse(
            model="claude-haiku-5-5",
            choices=[Choices(finish_reason=reason, message=Message(content=""))],
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
        )

    with pytest.raises(RuntimeError, match="safety filter blocked"):
        model._calculate_cost(answer("content_filter"))
    with pytest.raises(RuntimeError, match="Cost must be"):
        model._calculate_cost(answer("stop"))
