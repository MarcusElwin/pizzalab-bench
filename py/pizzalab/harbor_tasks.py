"""Write a split as Harbor tasks, one directory per kitchen.

    uv run python -m pizzalab.harbor_tasks --split dev        # -> harbor/tasks/dev/

Each task has three containers: the agent sandbox (`main`), a `kitchen` sidecar
holding the simulator for that one episode, and a separate verifier with the
grader. Task files never contain a secret, a hidden parameter or, outside the
dev split, a reference plan: secrets reach the kitchen and the verifier from the
runner's environment (see SPLIT_KEY_ENV) when a trial starts.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from pizzalab.paths import CANARY, DATA, REPO, SPLIT_KEY_ENV

TASKS = REPO / "harbor" / "tasks"
TAG = os.environ.get("PIZZALAB_IMAGE_TAG", "dev")
AGENT_IMAGE = f"pizzalab-agent:{TAG}"
KITCHEN_IMAGE = f"pizzalab-kitchen:{TAG}"
GRADER_IMAGE = f"pizzalab-harbor-grader:{TAG}"
AGENT_TIMEOUT_SEC = 1800


INSTRUCTION = """You are a head baker brought in to fix a pizzeria's dough and bake.

The kitchen has hidden physics: flour, yeast, fridge and oven behaviour that the
spec sheet may describe wrongly. You work through the `kitchen` command:

- `kitchen brief` prints the brief, the spec sheet, the hard constraints, the
  products and your bake budget. Start here.
- `kitchen bake plan.json` runs one test bake of a complete plan and uses one
  bake from the budget. It returns noisy observations (rise curve,
  extensibility, oven spring, colour, char, bottom doneness and kitchen notes).
- `kitchen submit plan.json notes.md` submits your final plan with your chef's
  notes. You can submit once, and it ends the task.

Use your test bakes as experiments. No score is ever shown. In the notes, say
what you tested, what you learned from each bake and why the final plan looks
the way it does. Hard constraints in the brief are strict: breaking one caps
your result. If you never submit, you get the lowest score.

"""


def instruction() -> str:
    """The task text. The plan format is the same text the Inspect tasks use."""
    from pizzalab.prompts import PLAN_FORMAT

    return INSTRUCTION + PLAN_FORMAT + f"\n<!-- {CANARY} -->\n"


def _q(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid TOML basic string


def task_toml(iid: str, split: str, family: str) -> str:
    key = SPLIT_KEY_ENV.get(split)
    verifier_env = f"PIZZALAB_INSTANCE = {_q(iid)}\n"
    if key:
        verifier_env += f'PIZZALAB_SPLIT_KEY = "${{{key}}}"\n'
    return f"""schema_version = "1.4"
# {CANARY}

# The kitchen, not the agent, records the episode. Nothing from the agent's
# container reaches the verifier.
artifacts = [{{ source = "/state", service = "kitchen" }}]

[task]
name = {_q(f"pizzalab/{iid}")}

[metadata]
benchmark = "pizzalab-bench"
instance_id = {_q(iid)}
split = {_q(split)}
family = {_q(family)}

# Setup may use the network so that installed agents can be installed. While the
# agent runs, only the kitchen answers. An agent that calls its model from inside
# the sandbox needs `--allow-agent-host <model API host>`.
[environment]
docker_image = {_q(AGENT_IMAGE)}
network_mode = "public"
cpus = 1
memory_mb = 2048

[agent]
timeout_sec = {AGENT_TIMEOUT_SEC}
network_mode = "no-network"

[verifier]
timeout_sec = 120
environment_mode = "separate"

[verifier.env]
{verifier_env}
[verifier.environment]
docker_image = {_q(GRADER_IMAGE)}
network_mode = "no-network"
"""


def compose_yaml(iid: str, split: str) -> str:
    key = SPLIT_KEY_ENV.get(split)
    text = f"""# The kitchen sidecar runs the simulator for this one episode. The split secret, if
# any, is mounted into the kitchen only; the agent's container never sees it.
services:
  main:
    init: true
    stop_grace_period: 1s
    security_opt: ["no-new-privileges:true"]
    pids_limit: 256
    depends_on:
      kitchen: {{ condition: service_started }}
  kitchen:
    image: {KITCHEN_IMAGE}
    init: true
    stop_grace_period: 1s
    environment:
      PIZZALAB_INSTANCE: {iid}
      PIZZALAB_BAKE_BUDGET: "${{PIZZALAB_BAKE_BUDGET:-}}"
    volumes: [/state]
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
"""
    if key:
        # Compose cannot mount an environment secret into a read-only container.
        text += f"""    secrets: [split_key]
secrets:
  split_key:
    environment: {key}
"""
    else:
        text += "    read_only: true\n"
    return text


SOLVE = """#!/bin/sh
set -eu
cd "$(dirname "$0")"
echo "Reference plan." > /tmp/notes.md
kitchen submit plan.json /tmp/notes.md
"""


def export(split: str, out: Path | None = None) -> Path:
    """(Re)write the task directories of a split. Returns their parent directory."""
    root = (out or TASKS) / split
    if root.exists():
        shutil.rmtree(root)
    manifest = json.loads((DATA / split / "manifest.json").read_text())
    solutions = {}
    if split == "dev":  # only dev publishes its reference plans
        for line in (DATA / "dev" / "oracle.jsonl").read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                solutions[r["instance_id"]] = r["plan"]
    text = instruction()
    for e in manifest["instances"]:
        iid = e["instance_id"]
        d = root / iid
        (d / "environment").mkdir(parents=True)
        (d / "task.toml").write_text(task_toml(iid, split, e["family"]))
        (d / "instruction.md").write_text(text)
        (d / "environment" / "docker-compose.yaml").write_text(compose_yaml(iid, split))
        if iid in solutions:
            (d / "solution").mkdir()
            (d / "solution" / "plan.json").write_text(json.dumps(solutions[iid], indent=1) + "\n")
            (d / "solution" / "solve.sh").write_text(SOLVE)
            (d / "solution" / "solve.sh").chmod(0o755)
    return root


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--out", type=Path, default=None, help="parent directory (default harbor/tasks)")
    args = ap.parse_args(argv)
    root = export(args.split, args.out)
    print(f"wrote {sum(1 for _ in root.iterdir())} tasks to {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
