"""Test-time compute sweep (PLAN.md M8): does more thinking, or more test bakes, raise scores?

    uv run python -m pizzalab.sweep --models anthropic/claude-sonnet-5-6,openai/gpt-6.2-sol
    uv run python -m pizzalab.sweep --models ... --grid small      # half the episodes
    uv run python -m pizzalab.sweep --models ... --estimate        # print the price and stop

Two experiments on public kitchens:

- `grid`: reasoning effort x test bakes, one episode per kitchen and cell. The bake
  budget is enforced by the kitchen (PIZZALAB_BAKE_BUDGET) and stated in the brief.
- `best-of-k`: 8 episodes per kitchen on 10 of the kitchens, medium effort, own budget.

Token caps need no runs of their own: `analysis/sweep.py` works them out from the
grid (D28). The command prints the estimate and waits for a yes. It stops between cells
once the money spent reaches --max-usd. Started again, it runs only what is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from pizzalab.cost import PRICES, max_usd
from pizzalab.harbor_run import AGENT, JOBS, harbor_cmd, harbor_env, trial_dirs, trial_row
from pizzalab.harbor_tasks import export
from pizzalab.paths import DATA, RESULTS
from pizzalab.simcli import SimEval

SPLIT = "dev"
EFFORTS = ("low", "medium", "high")
GRIDS = {"full": (0, 1, 2, 4, 8, 16), "small": (0, 4, 16)}
N_GRID, N_BEST, K_MAX = 30, 10, 8
# Cost of an episode relative to medium effort. Measured in the December 2026 sweep:
# Claude Haiku 5.5 0.74 and 2.0, GPT-6 Luna 0.37 and 1.5. The higher pair is kept.
EFFORT_FACTOR = {"low": 0.75, "medium": 1.0, "high": 2.0}


@dataclass(frozen=True)
class Cell:
    model: str
    experiment: str  # "grid" or "best-of-k"
    effort: str
    bakes: int | None  # None = the kitchen's own budget
    kitchens: tuple[str, ...]
    epochs: int = 1

    @property
    def slug(self) -> str:
        bakes = "own" if self.bakes is None else self.bakes
        name = re.sub(r"[^a-z0-9.]+", "-", self.model.lower())
        return f"sweep-{self.experiment}-{name}-{self.effort}-b{bakes}"


def spread(rows: list[tuple], n: int) -> list[str]:
    """`n` ids at even steps through the sorted rows, so each kind keeps its share."""
    rows = sorted(rows)
    return [rows[int((i + 0.5) * len(rows) / n)][-1] for i in range(n)]


def pick_kitchens() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """30 public kitchens and 10 of those, spread over family, difficulty and feasibility.

    Uses no scores. Within a kind the order is a hash of the id.
    """
    ids = [e["instance_id"] for e in json.loads((DATA / SPLIT / "manifest.json").read_text())["instances"]]
    with SimEval([SPLIT]) as sim:
        rows = {}
        for i in ids:
            k = sim.knobs(i)
            order = hashlib.sha256(f"sweep|{i}".encode()).hexdigest()
            rows[i] = (k["infeasible"], k["family"], k["difficulty"], order, i)
    grid = spread(list(rows.values()), N_GRID)
    best = spread([rows[i] for i in grid], N_BEST)
    return tuple(sorted(grid)), tuple(sorted(best))


def plan_cells(models: list[str], grid: str, experiments: list[str]) -> list[Cell]:
    ids, best = pick_kitchens()
    cells = []
    for m in models:
        if "grid" in experiments:
            cells += [Cell(m, "grid", e, b, ids) for b in GRIDS[grid] for e in EFFORTS]
        if "best-of-k" in experiments:
            cells.append(Cell(m, "best-of-k", "medium", None, best, K_MAX))
    return cells


def episode_cost(model: str, bakes: int | None) -> float:
    """Measured USD per medium-effort episode, as a straight line in the bake budget."""
    df = pd.read_parquet(RESULTS / "harbor_dev_scores.parquet")
    df = df[(df.model == model) & df.cost_usd.notna()]
    if model not in PRICES or df.empty:
        raise SystemExit(f"no measured public run for {model}; run it with pizzalab.harbor_run first")
    if bakes is None:
        return float(df.cost_usd.mean())
    budget = df.instance_id.map(
        lambda i: json.loads((DATA / SPLIT / "tasks" / f"{i}.json").read_text())["bake_budget"]
    )
    slope = budget.cov(df.cost_usd) / budget.var()
    return float(df.cost_usd.mean() + slope * (bakes - budget.mean()))


def estimate_cells(cells: list[Cell]) -> pd.DataFrame:
    rows = []
    for c in cells:
        n = len(c.kitchens) * c.epochs
        usd = n * episode_cost(c.model, c.bakes) * EFFORT_FACTOR[c.effort]
        rows.append({"model": c.model, "experiment": c.experiment, "episodes": n, "usd": usd})
    return pd.DataFrame(rows).groupby(["model", "experiment"], as_index=False).sum()


def sweep_row(trial: Path) -> dict:
    """A results row plus what the sweep varied, read from the trial, not from its name."""
    from pizzalab.harbor_agent import message_tokens

    row = trial_row(trial)
    kwargs = json.loads((trial / "result.json").read_text())["config"]["agent"].get("kwargs") or {}
    row["effort"] = kwargs.get("reasoning_effort")
    row["experiment"] = "best-of-k" if trial.parent.name.startswith("sweep-best-of-k-") else "grid"
    episode = trial / "artifacts" / "state" / "episode.json"
    row["bake_budget"] = json.loads(episode.read_text()).get("bake_budget") if episode.exists() else None
    # Tokens used before the last model call: a token cap at or below this would
    # have stopped the episode before it submitted.
    raw, used, before = trial / "agent" / "mini-swe-agent.trajectory.json", 0, None
    if raw.exists():
        for m in json.loads(raw.read_text())["messages"]:
            t = message_tokens(m)
            if t[0] + t[2]:
                before, used = used, used + t[0] + t[2]
    row["tokens_before_last_call"] = before
    return row


def finished(cell: Cell, jobs_dir: Path) -> list[dict]:
    """The cell's episodes that ended without an error, at most `epochs` per kitchen."""
    rows: list[dict] = []
    for job in sorted(jobs_dir.glob(f"{cell.slug}-t*")):
        for t in trial_dirs(job):
            r = sweep_row(t)
            if r["error"] or r["bake_score"] is None or r["instance_id"] not in cell.kitchens:
                continue
            if cell.bakes is not None and r["bake_budget"] != cell.bakes:
                raise SystemExit(
                    f"{t}: the kitchen gave {r['bake_budget']} bakes, not {cell.bakes}; "
                    "rebuild the kitchen image (harbor/README.md)"
                )
            if sum(x["instance_id"] == r["instance_id"] for x in rows) < cell.epochs:
                rows.append(r)
    return rows


def spent(cells: list[Cell], jobs_dir: Path) -> float:
    """USD of every episode of these cells so far, failed ones included."""
    trials = [t for c in cells for j in jobs_dir.glob(f"{c.slug}-t*") for t in trial_dirs(j)]
    return sum(trial_row(t)["cost_usd"] or 0.0 for t in trials)


def missing(cell: Cell, jobs_dir: Path) -> dict[int, list[str]]:
    """Kitchens that still need episodes, grouped by how many."""
    done = [r["instance_id"] for r in finished(cell, jobs_dir)]
    out: dict[int, list[str]] = {}
    for i in cell.kitchens:
        if n := cell.epochs - done.count(i):
            out.setdefault(n, []).append(i)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True, help="comma-separated provider/model names")
    ap.add_argument("--grid", choices=list(GRIDS), default="full")
    ap.add_argument("--experiments", default="grid,best-of-k")
    ap.add_argument("--token-limit", type=int, default=1_000_000)
    ap.add_argument("--cost-limit", type=float, default=1.0, help="USD per episode")
    ap.add_argument("--max-usd", type=float, default=0, help="stop here (default: 1.4 x the estimate)")
    ap.add_argument("--concurrency", type=int, default=12)
    ap.add_argument("--jobs-dir", type=Path, default=JOBS)
    ap.add_argument("--estimate", action="store_true", help="print the estimate and stop")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = ap.parse_args(argv)

    experiments = args.experiments.split(",")
    if unknown := set(experiments) - {"grid", "best-of-k"}:
        raise SystemExit(f"unknown experiments: {sorted(unknown)}")
    cells = plan_cells([m.strip() for m in args.models.split(",")], args.grid, experiments)
    est = estimate_cells(cells)
    total = float(est.usd.sum())
    ceiling = args.max_usd or 1.4 * total
    print("Estimated cost of the sweep:")
    print(est.to_string(index=False, formatters={"usd": "${:.2f}".format}))
    print(f"  TOTAL {int(est.episodes.sum())} episodes, ${total:.2f}; stops at ${ceiling:.2f}")
    print(f"  measured cost at medium effort; effort factors: {EFFORT_FACTOR}")
    if ceiling > max_usd():
        print(f"Refusing: the ceiling exceeds PIZZALAB_MAX_USD=${max_usd():.0f}", file=sys.stderr)
        return 2
    if args.estimate:
        return 0
    if not args.yes and input("Type 'yes' to run: ").strip().lower() != "yes":
        print("Not confirmed; nothing was run.")
        return 1

    env, tasks, stopped = harbor_env(SPLIT), export(SPLIT), False
    for c in cells:
        for epochs, ids in missing(c, args.jobs_dir).items():
            if (usd := spent(cells, args.jobs_dir)) >= ceiling:
                print(f"Stopping: ${usd:.2f} spent, ceiling ${ceiling:.2f}", file=sys.stderr)
                stopped = True
                break
            job = f"{c.slug}-t{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}"
            limits = {
                "reasoning_effort": c.effort,
                "token_limit": args.token_limit,
                "cost_limit": args.cost_limit,
            }
            extra = ["-m", c.model, *(x for k, v in limits.items() for x in ("--ak", f"{k}={v}"))]
            args.epochs = epochs
            cell_env = {**env, "PIZZALAB_BAKE_BUDGET": "" if c.bakes is None else str(c.bakes)}
            subprocess.run(harbor_cmd(tasks, ids, AGENT, job, args, extra), env=cell_env)
        if stopped:
            break

    rows = [r for c in cells for r in finished(c, args.jobs_dir)]
    expected = sum(len(c.kitchens) * c.epochs for c in cells)
    if rows:
        RESULTS.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_parquet(RESULTS / f"sweep_{SPLIT}_scores.parquet")
        print(f"wrote results/sweep_{SPLIT}_scores.parquet")
    print(f"{len(rows)} of {expected} episodes finished, ${spent(cells, args.jobs_dir):.2f} spent")
    return int(stopped or len(rows) < expected)


if __name__ == "__main__":
    raise SystemExit(main())
