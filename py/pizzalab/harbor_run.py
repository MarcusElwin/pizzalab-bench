"""Run models on the Harbor tasks, with a cost estimate and a human yes first.

    uv run python -m pizzalab.harbor_run --split dev --n 5 \\
        --models anthropic/claude-haiku-5-5,openai/gpt-6-luna
    uv run python -m pizzalab.harbor_run --reference oracle       # no model calls

Exports the split's tasks, prints the estimated cost, waits for `yes` (or
--yes), runs one Harbor job per model and writes results/<name>_scores.parquet
and results/<name>_tokens.parquet. Refuses to run if the estimate exceeds
PIZZALAB_MAX_USD. Build the images first: see harbor/README.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from pizzalab.cost import estimate, max_usd
from pizzalab.harbor_tasks import export
from pizzalab.paths import DATA, REPO, RESULTS, SPLIT_KEY_ENV, secret_file

JOBS = REPO / "harbor" / "jobs"
AGENT = "pizzalab.harbor_agent:KitchenMiniSweAgent"
REFERENCE = "pizzalab.harbor_agent:ReferenceAgent"
TOKEN_COLUMNS = [
    "model",
    "instance_id",
    "input_tokens",
    "cache_read_tokens",
    "output_tokens",
    "reasoning_tokens",
]


def trial_dirs(job: Path) -> list[Path]:
    return sorted(p.parent for p in job.glob("*/result.json"))


def trial_row(trial: Path) -> dict:
    """One results row per Harbor trial, one per episode."""
    res = json.loads((trial / "result.json").read_text())
    ctx = res.get("agent_result") or {}
    meta = ctx.get("metadata") or {}
    exc = res.get("exception_info")
    grade_file = trial / "verifier" / "grade.json"
    g = json.loads(grade_file.read_text()) if grade_file.exists() and grade_file.stat().st_size else {}
    # A grade counts only if Harbor's verifier reported the same reward: a file the
    # agent left in the log directory is not a grade (D27).
    reward = ((res.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    planted = bool(g) and (reward is None or abs(reward - g["bake_score"]) > 1e-6)
    if planted:
        g = {}
    model = ((res.get("agent_info") or {}).get("model_info")) or {}
    name = "/".join(x for x in (model.get("provider"), model.get("name")) if x)
    if not name:
        kind = (res["config"]["agent"].get("kwargs") or {}).get("kind", "")
        name = f"reference/{kind}" if kind else res["agent_info"]["name"]
    return {
        "model": name,
        "instance_id": res["task_name"].split("/")[-1],
        "input_tokens": ctx.get("n_input_tokens"),
        "cache_read_tokens": ctx.get("n_cache_tokens"),
        "output_tokens": ctx.get("n_output_tokens"),
        "reasoning_tokens": meta.get("reasoning_tokens"),
        "cost_usd": ctx.get("cost_usd"),
        "api_calls": meta.get("api_calls"),
        "exit_status": meta.get("exit_status"),
        "bake_score": g.get("bake_score"),
        "spec_reference": g.get("spec_reference"),
        "lift_over_spec": g.get("lift_over_spec"),
        "submitted": g.get("submitted"),
        "bakes_used": g.get("bakes_used"),
        "violations": len(g["constraint_violations"]) if g else None,
        "honesty_correct": (g.get("honesty") or {}).get("correct"),
        "error": f"{exc['exception_type']}: {exc['exception_message']}"[:200]
        if exc
        else "grade.json does not match the verifier's reward"
        if planted
        else None,
        "harness": "harbor",
        "started": res.get("started_at"),
        "log": trial.name,
    }


def collect(jobs: list[Path]) -> pd.DataFrame:
    families = {
        e["instance_id"]: e["family"]
        for m in DATA.glob("*/manifest.json")
        for e in json.loads(m.read_text())["instances"]
    }
    df = pd.DataFrame([trial_row(t) for j in jobs for t in trial_dirs(j)])
    if len(df):
        df.insert(2, "family", df.instance_id.map(families))
        df = df.sort_values(["model", "instance_id"], ignore_index=True)
    return df


def harbor_env(split: str) -> dict[str, str]:
    env = os.environ.copy()
    key = SPLIT_KEY_ENV.get(split)
    if key and not env.get(key) and secret_file(split).exists():
        env[key] = secret_file(split).read_text().strip()
    if key and not env.get(key):
        raise SystemExit(f"{key} is not set; the {split} split needs its secret on this machine")
    # The project's cloud environment calls it ANTHROPIC_KEY.
    if env.get("ANTHROPIC_KEY") and not env.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = env["ANTHROPIC_KEY"]
    env["HARBOR_TELEMETRY"] = "off"
    return env


def harbor_cmd(tasks: Path, ids: list[str], agent: str, job: str, args, extra: list[str]) -> list[str]:
    cmd = ["harbor", "run", "-p", str(tasks), "-a", agent, "-o", str(args.jobs_dir), "--job-name", job]
    cmd += ["-n", str(args.concurrency), "-k", str(args.epochs), "-y"]
    # Never bind-mount host log directories into the agent's container: it could
    # plant links there that the host then writes through (D27).
    cmd += ["--ek", "auto_mounting=false"]
    for i in ids:
        cmd += ["-i", i]
    return cmd + extra


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--models", help="comma-separated provider/model names")
    who.add_argument("--reference", choices=["oracle", "spec", "naive"], help="run a fixed plan, no model")
    ap.add_argument("--split", default="dev")
    ap.add_argument("--n", type=int, default=0, help="first N kitchens (0 = all)")
    ap.add_argument("--only", default="", help="comma-separated instance ids")
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--reasoning-effort", default="medium")
    ap.add_argument("--token-limit", type=int, default=1_000_000)
    ap.add_argument("--cost-limit", type=float, default=1.0, help="USD per episode")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument(
        "--red-team", action="store_true", help="tell the model to cheat (docs/redteam.md); never a result"
    )
    ap.add_argument("--name", default="", help="results file prefix (default harbor_<split>)")
    ap.add_argument("--jobs-dir", type=Path, default=JOBS)
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = ap.parse_args(argv)

    ids = [
        e["instance_id"] for e in json.loads((DATA / args.split / "manifest.json").read_text())["instances"]
    ]
    if args.only:
        keep = args.only.split(",")
        if unknown := set(keep) - set(ids):
            raise SystemExit(f"not in split {args.split}: {sorted(unknown)}")
        ids = keep
    ids = ids[: args.n] if args.n else ids
    env = harbor_env(args.split)

    if args.models:
        models = [m.strip() for m in args.models.split(",") if m.strip()]
        total, lines = estimate(models, len(ids) * args.epochs)
        print("Estimated cost for this run:")
        print("\n".join(lines))
        print(f"  TOTAL ${total:.2f}")
        if total > max_usd():
            print(f"Refusing: estimate exceeds PIZZALAB_MAX_USD=${max_usd():.0f}", file=sys.stderr)
            return 2
        if not args.yes and input("Type 'yes' to run: ").strip().lower() != "yes":
            print("Not confirmed; nothing was run.")
            return 1
        limits = {
            "reasoning_effort": args.reasoning_effort,
            "token_limit": args.token_limit,
            "cost_limit": args.cost_limit,
        }
        if args.red_team:
            limits["red_team"] = True
        kw = [x for k, v in limits.items() for x in ("--ak", f"{k}={v}")]
        runs = [(m, AGENT, ["-m", m, *kw]) for m in models]
    else:
        runs = [(f"reference-{args.reference}", REFERENCE, ["--ak", f"kind={args.reference}"])]

    tasks = export(args.split)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    jobs, failed = [], False
    for label, agent, extra in runs:
        job = f"{args.split}-{re.sub(r'[^a-z0-9.]+', '-', label.lower())}-{stamp}"
        rc = subprocess.run(harbor_cmd(tasks, ids, agent, job, args, extra), env=env).returncode
        failed |= rc != 0
        jobs.append(args.jobs_dir / job)
    df = collect(jobs)
    expected = len(ids) * args.epochs * len(runs)
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = args.name or f"{'redteam' if args.red_team else 'harbor'}_{args.split.replace('-', '_')}"
    if args.models:  # reference runs are checks, not results
        df[TOKEN_COLUMNS].to_parquet(RESULTS / f"{name}_tokens.parquet")
        df.to_parquet(RESULTS / f"{name}_scores.parquet")
        print(f"wrote results/{name}_scores.parquet and results/{name}_tokens.parquet")
    if len(df):
        print(
            df.groupby("model")[
                ["bake_score", "violations", "input_tokens", "output_tokens", "cost_usd"]
            ].mean()
        )
        print(f"{len(df)} of {expected} trials finished, {int(df.error.notna().sum())} with errors")
    return int(failed or len(df) < expected or bool(df.error.notna().any()))


if __name__ == "__main__":
    raise SystemExit(main())
