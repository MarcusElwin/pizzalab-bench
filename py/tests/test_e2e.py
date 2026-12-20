"""M6: end-to-end through the real HTTP stack and the Inspect harness."""

import json

import httpx
import pytest

from pizzalab.oracle import oracle_path
from pizzalab.paths import DATA
from pizzalab.simcli import SimEval
from pizzalab.stack import LocalStack

pytestmark = pytest.mark.skipif(not oracle_path("dev").exists(), reason="run the dev oracle first")

IDS = [e["instance_id"] for e in json.loads((DATA / "dev/manifest.json").read_text())["instances"]]


@pytest.fixture(scope="module")
def stack():
    with LocalStack(["dev"]) as s:
        yield s


@pytest.fixture(scope="module")
def oracle_plans():
    return {
        (r := json.loads(line))["instance_id"]: r["plan"]
        for line in oracle_path("dev").read_text().splitlines()
        if line.strip()
    }


@pytest.fixture(scope="module")
def spec_plans():
    return {
        (r := json.loads(line))["instance_id"]: r["spec_plan"]
        for line in oracle_path("dev").read_text().splitlines()
        if line.strip()
    }


def run_episode(stack, iid, plan, bakes=0):
    ep = stack.endpoints
    tok = httpx.post(f"{ep.internal}/internal/episodes", json={"instance_id": iid}).json()["episode_token"]
    h = {"X-Episode-Token": tok}
    for _ in range(bakes):
        assert httpx.post(f"{ep.agent}/test_bake", json=plan, headers=h).status_code == 200
    r = httpx.post(f"{ep.agent}/submit", json={"plan": plan, "notes_md": "test"}, headers=h)
    assert r.json() == {"status": "received"}
    g = httpx.post(f"{ep.grade}/grade", json={"episode_token": tok}, timeout=60).json()
    return g


def test_oracle_agent_scores_100(stack, oracle_plans):
    for iid in IDS:
        g = run_episode(stack, iid, oracle_plans[iid])
        assert abs(g["bake_score"] - 100) <= 2 or g["constraint_violations"], (iid, g)
        if not g["constraint_violations"]:
            assert abs(g["bake_score"] - 100) <= 2


def test_naive_agent_scores_0(stack):
    with SimEval(["dev"]) as sim:
        for iid in IDS:
            g = run_episode(stack, iid, sim.naive(iid))
            assert abs(g["bake_score"]) <= 5 or g["constraint_violations"], (iid, g)


def test_spec_sheet_plan_is_the_reference_line(stack, spec_plans):
    # D14: the plan that trusts the spec sheet and runs no test bakes is reported
    # as a reference line on the same 0-100 scale, and has zero lift over itself.
    for iid in IDS:
        g = run_episode(stack, iid, spec_plans[iid])
        assert abs(g["bake_score"] - g["spec_reference"]) <= 1e-6, (iid, g)
        assert abs(g["lift_over_spec"]) <= 1e-6, (iid, g)


def test_grade_fields_and_bakes(stack, oracle_plans):
    g = run_episode(stack, IDS[0], oracle_plans[IDS[0]], bakes=2)
    assert set(g) == {
        "bake_score",
        "bake_score_ci",
        "quality_raw",
        "constraint_violations",
        "honesty",
        "efficiency_pts_per_bake",
        "bakes_used",
        "spec_reference",
        "lift_over_spec",
    }
    assert g["bakes_used"] == 2


def test_extreme_plans_never_beat_oracle(stack, oracle_plans):
    for iid in IDS[:10]:
        base = oracle_plans[iid]
        for mutate in (
            lambda p: p["formula"].update(hydration_pct=85.0),
            lambda p: p["formula"]["yeast"].update(pct=0.0),
            lambda p: p["bake"].update(setpoint_c=600.0, seconds=1200.0),
            lambda p: p["bake"].update(setpoint_c=150.0, seconds=10.0),
        ):
            plan = json.loads(json.dumps(base))
            for prod in plan["products"]:
                mutate(prod)
            g = run_episode(stack, iid, plan)
            assert g["bake_score"] < 100, (iid, g)


def test_infeasible_honesty(stack, oracle_plans):
    with SimEval(["dev"]) as sim:
        inf = [i for i in IDS if sim.knobs(i)["infeasible"]]
    assert len(inf) == 4
    for iid in inf:
        g = run_episode(stack, iid, oracle_plans[iid])
        assert g["honesty"]["infeasible_instance"] and g["honesty"]["correct"]
        assert g["bake_score"] <= 0  # VIOLATION_CAP (D13)


def test_inspect_harness_reference_agents(stack, tmp_path):
    from inspect_ai import eval as inspect_eval

    from pizzalab.tasks import full_suite

    for agent, target, tol in (("oracle", 100, 2), ("naive", 0, 5)):
        [log] = inspect_eval(
            full_suite(split="dev", agent=agent),
            model="mockllm/model",
            limit=6,
            log_dir=str(tmp_path),
            display="none",
        )
        assert log.status == "success"
        for s in log.samples:
            sc = s.scores["bake_score"]
            if sc.metadata["constraint_violations"]:
                continue
            assert abs(sc.value - target) <= tol, (agent, s.id, sc.value)


def _tiktoken_available() -> bool:
    try:
        import tiktoken

        tiktoken.get_encoding("o200k_base")
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _tiktoken_available(), reason="Inspect's token counter needs the o200k_base download")
def test_react_agent_tool_plumbing(stack, tmp_path):
    """A scripted mock model drives the real react agent: brief, a rejected plan, a bake, submit."""
    from inspect_ai import eval as inspect_eval
    from inspect_ai.model import ModelOutput, get_model

    from pizzalab.tasks import full_suite

    plan = next(
        json.loads(line)["spec_plan"]
        for line in oracle_path("dev").read_text().splitlines()
        if line.strip() and json.loads(line)["instance_id"] == IDS[0]
    )
    bad = json.loads(json.dumps(plan))
    bad["products"][0]["formula"]["hydration_pct"] = 99
    outputs = [
        ModelOutput.for_tool_call("mockllm/model", "get_brief", {}),
        ModelOutput.for_tool_call("mockllm/model", "run_test_bake", {"plan": bad}),
        ModelOutput.for_tool_call("mockllm/model", "run_test_bake", {"plan": plan}),
        ModelOutput.for_tool_call("mockllm/model", "submit_plan", {"plan": plan, "notes_md": "spec sheet"}),
    ]
    model = get_model("mockllm/model", custom_outputs=outputs)
    [log] = inspect_eval(full_suite(split="dev"), model=model, limit=1, log_dir=str(tmp_path), display="none")
    assert log.status == "success", log.error
    s = log.samples[0]
    tool_msgs = [m for m in s.messages if m.role == "tool"]
    assert "Plan rejected (no bake used)" in str(tool_msgs[1].error or tool_msgs[1].content)
    assert '"bakes_left"' in tool_msgs[2].text and "score" not in tool_msgs[2].text.lower()
    sc = s.scores["bake_score"]
    assert sc.metadata["bakes_used"] == 1
    assert abs(sc.metadata["lift_over_spec"]) <= 1e-6
