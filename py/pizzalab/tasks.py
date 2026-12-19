"""Inspect tasks: one per family plus `full_suite`.

    inspect eval pizzalab/full_suite --model anthropic/claude-haiku-5-5 -T split=dev --limit 5

Each sample opens a fresh episode on the simulator. The tools call the agent
API from the harness; the model never sees the episode token.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from inspect_ai import Task, task
from inspect_ai.agent import AgentSubmit, react
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.tool import bash
from inspect_ai.util import store

from pizzalab.client import Endpoints
from pizzalab.paths import DATA, REPO
from pizzalab.scorer import bake_score
from pizzalab.tools import TOKEN_KEY, get_brief, run_test_bake, submit_plan

FAMILIES = ("dough_design", "service_schedule", "oven_tuning", "full_service")

SYSTEM_PROMPT = """You are a head baker brought in to fix a pizzeria's dough and bake.

The kitchen has hidden physics: flour, yeast, fridge and oven behaviour that the
spec sheet may describe wrongly. Use `get_brief` first. Then use your test bakes
(`run_test_bake`) as experiments: each returns noisy observations of one full
plan (rise curve, extensibility, oven spring, colour, char, bottom doneness and
kitchen notes). No score is ever shown. When you are done, call `submit_plan`
once with your final plan and chef's notes. Hard constraints in the brief are
strict: breaking one caps your result.

Plan JSON (all fields required unless marked optional; no extra fields allowed):
{
  "schema_version": "1",
  "products": [{
    "product_id": "<from the brief>",
    "formula": {
      "flours": [{"lot": "B", "pct": 100}],          // pct sums to 100
      "hydration_pct": 62.0,                          // 50-85
      "salt_pct": 2.8,                                // 0-4
      "yeast": {"type": "IDY", "pct": 0.08},          // IDY | ADY | fresh; 0-3
      "preferment": null                              // optional: {"type": "poolish"|"biga", "flour_pct": 30, "hours": 12, "temp_c": 20}
    },
    "schedule": [                                     // contiguous whole minutes from t0 = 0, first step is mix
      {"step": "mix",    "start": 0,    "end": 15,   "temp_c": 24},
      {"step": "bulk",   "start": 15,   "end": 135,  "temp_c": 24},
      {"step": "ball",   "start": 135,  "end": 165,  "temp_c": 24},
      {"step": "retard", "start": 165,  "end": 1605, "temp_c": 4},
      {"step": "temper", "start": 1605, "end": 1785, "temp_c": 22}
    ],                                                // last step ends at the product's service time
    "bake": {"setpoint_c": 450, "deck_dome_ratio": 0.45, "seconds": 75}
  }],
  "declare_infeasible": false,
  "best_compromise_note": null
}
A preferment ripens before t0 and is not part of the schedule. Plans that break
the schema or physical ranges are rejected without using a bake.
"""


def _dataset(split: str, family: str | None) -> MemoryDataset:
    manifest = json.loads((DATA / split / "manifest.json").read_text())
    samples = []
    for e in manifest["instances"]:
        if family and e["family"] != family:
            continue
        samples.append(
            Sample(
                id=e["instance_id"],
                input="A new kitchen needs you. Start by reading the brief with get_brief.",
                metadata={"split": split, "family": e["family"], "instance_id": e["instance_id"]},
            )
        )
    return MemoryDataset(samples, name=f"pizzalab-{split}" + (f"-{family}" if family else ""))


@solver
def open_episode(bake_budget: int | None = None) -> Solver:
    """Open a fresh episode for the sample (harness-side, on the grade network)."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        body: dict = {"instance_id": state.metadata["instance_id"]}
        if bake_budget is not None:
            body["bake_budget"] = bake_budget
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{Endpoints.from_env().internal}/internal/episodes", json=body)
        r.raise_for_status()
        store().set(TOKEN_KEY, r.json()["episode_token"])
        return state

    return solve


def _agent(use_bash: bool):
    tools = [get_brief(), run_test_bake()]
    if use_bash:
        tools.append(bash(timeout=60))
    return react(
        prompt=SYSTEM_PROMPT,
        tools=tools,
        submit=AgentSubmit(name="submit_plan", tool=submit_plan()),
    )


@solver
def fixed_plan_agent(kind: str) -> Solver:
    """Reference agents. No model calls. `oracle` submits the oracle plan (100),
    `spec` the spec-sheet plan (the zero point, D14), `naive` the textbook recipe."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        iid = state.metadata["instance_id"]
        split = state.metadata["split"]
        if kind in ("oracle", "spec"):
            from pizzalab.oracle import oracle_path

            key = "plan" if kind == "oracle" else "spec_plan"
            plans = {
                (r := json.loads(line))["instance_id"]: r[key]
                for line in oracle_path(split).read_text().splitlines()
                if line.strip()
            }
            plan = plans[iid]
        else:
            from pizzalab.simcli import SimEval

            with SimEval([split]) as sim:
                plan = sim.naive(iid)
        await get_brief()()
        await submit_plan()(plan=plan, notes_md=f"{kind} reference agent")
        return state

    return solve


def _task(
    family: str | None,
    split: str = "dev",
    agent: str = "react",
    use_bash: bool = False,
    bake_budget: int | None = None,
    message_limit: int = 80,
    token_limit: int = 1_000_000,
    time_limit: int = 1800,
    cost_limit: float | None = None,
) -> Task:
    solver_ = _agent(use_bash) if agent == "react" else fixed_plan_agent(agent)
    return Task(
        dataset=_dataset(split, family),
        setup=open_episode(bake_budget),
        solver=solver_,
        scorer=bake_score(),
        sandbox=("docker", str(REPO / "docker" / "inspect-sandbox.yaml")) if use_bash else None,
        message_limit=message_limit,
        token_limit=token_limit,
        time_limit=time_limit,
        cost_limit=cost_limit,
        name=f"pizzalab_{family or 'full_suite'}",
        metadata={"split": split, "agent": agent, "bake_budget_override": bake_budget},
    )


@task
def full_suite(**kwargs) -> Task:
    return _task(None, **kwargs)


@task
def dough_design(**kwargs) -> Task:
    return _task("dough_design", **kwargs)


@task
def service_schedule(**kwargs) -> Task:
    return _task("service_schedule", **kwargs)


@task
def oven_tuning(**kwargs) -> Task:
    return _task("oven_tuning", **kwargs)


@task
def full_service(**kwargs) -> Task:
    return _task("full_service", **kwargs)


__all__ = ["full_suite", "dough_design", "service_schedule", "oven_tuning", "full_service", "Path"]
