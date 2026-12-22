"""Offline audit of run transcripts: where do Bake Score points come from?

    uv run python -m pizzalab.analysis.trace_audit results/logs/dev/*.eval [--oracle data/dev/oracle.jsonl]
    uv run python -m pizzalab.analysis.trace_audit ../harbor/jobs/<job>    # Harbor job directories work too

Re-grades, on the real grading seeds, each episode's first test-bake plan and
its final submission, plus the naive, spec-sheet and oracle plans, exactly as
the grader would. Columns: `score` is the headline Bake Score (0 = naive
recipe, 100 = oracle), `spec_reference` the spec-sheet plan on the same scale
and `lift_over_spec` their difference (D14), plus mean quality components.
`stale` marks episodes on an instance regenerated since the run (the brief the
model saw differs from the current one); summaries leave those out.
Dev split only (public secret). No model calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd
from inspect_ai.log import read_eval_log

from pizzalab.paths import REPO
from pizzalab.simcli import SimEval

COMPS = ["rise", "extensibility", "colour", "bottom", "timing", "fermentation", "char"]


def references(path=None) -> dict[str, dict]:
    out = {}
    with open(path or REPO / "data" / "dev" / "oracle.jsonl") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                out[r["instance_id"]] = r
    return out


def grade(sim: SimEval, iid: str, plan: dict, oracle: dict, spec: dict) -> dict:
    r = sim.call({"op": "grade", "instance_id": iid, "plan": plan, "oracle": oracle, "spec": spec})
    g = r["grade"]
    row = {
        "score": g["bake_score"],
        "spec_reference": g["spec_reference"],
        "lift_over_spec": g["lift_over_spec"],
        "violations": len(g["constraint_violations"]),
        "quality": g["quality_raw"],
    }
    acc = defaultdict(list)
    for p in r["per_seed_products"]:
        for c in COMPS:
            acc[c].append(p["components"][c])
        acc["fi"].append(p["fi"])
    row |= {c: sum(v) / len(v) for c, v in acc.items()}
    return row


def harbor_episodes(job: Path):
    """Episodes of a Harbor job, from what the kitchen recorded."""
    from pizzalab.harbor_run import collect, trial_dirs

    rows = collect([job]).set_index("log")
    for trial in trial_dirs(job):
        state = trial / "artifacts" / "state"
        if not (state / "episode.json").exists():
            continue
        r = rows.loc[trial.name]
        ep = json.loads((state / "episode.json").read_text())
        bakes_file = state / "bakes.jsonl"
        lines = bakes_file.read_text().splitlines() if bakes_file.exists() else []
        bakes = [json.loads(line)["plan"] for line in lines]
        yield r.model, r.instance_id, r.family, bakes, ep["plan"], (state / "brief.md").read_text()


def episodes(paths: list[str]):
    for path in paths:
        if Path(path).is_dir():
            yield from harbor_episodes(Path(path))
            continue
        log = read_eval_log(path)
        for s in log.samples or []:
            tools = [e for e in s.events if getattr(e, "event", None) == "tool"]
            bakes = [e.arguments["plan"] for e in tools if e.function == "run_test_bake"]
            sub = [e.arguments["plan"] for e in tools if e.function == "submit_plan"]
            briefs = [str(e.result) for e in tools if e.function == "get_brief"]
            brief = json.loads(briefs[0]).get("brief_md") if briefs else None
            yield log.eval.model, s.id, (s.metadata or {}).get("family"), bakes, (sub or [None])[-1], brief


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--oracle", default=None)
    ap.add_argument("--out", default=str(REPO / "results" / "trace_audit.parquet"))
    args = ap.parse_args(argv)
    refs = references(args.oracle)
    oracle = {i: r["plan"] for i, r in refs.items()}
    spec = {i: r["spec_plan"] for i, r in refs.items()}
    rows = []
    with SimEval(["dev"]) as sim:
        ids = sorted(oracle)
        for iid in ids:
            for kind, plan in [("naive", sim.naive(iid)), ("spec_sheet", spec[iid]), ("oracle", oracle[iid])]:
                rows.append(
                    {"model": kind, "instance_id": iid, "stage": kind}
                    | grade(sim, iid, plan, oracle[iid], spec[iid])
                )
        current = {i: sim.public(i)["brief_md"] for i in ids}
        for model, iid, fam, bakes, sub, brief in episodes(args.logs):
            stale = brief is not None and brief != current[iid]
            stages = []
            if bakes:
                stages.append(("first_bake", bakes[0]))
            if sub:
                stages.append(("final", sub))
            for stage, plan in stages:
                try:
                    r = grade(sim, iid, plan, oracle[iid], spec[iid])
                except RuntimeError as e:  # invalid plan
                    r = {"score": None, "error": str(e)[:80]}
                rows.append(
                    {"model": model, "instance_id": iid, "family": fam, "stage": stage, "stale": stale} | r
                )
    df = pd.DataFrame(rows)
    df["stale"] = df["stale"].fillna(False).astype(bool)
    out = args.out
    df.to_parquet(out)
    pd.set_option("display.width", 200)
    cols = ["score", "spec_reference", "lift_over_spec", "violations", "quality", *COMPS, "fi"]
    print(f"stale episodes left out: {int(df.stale.sum())}")
    print(df[~df.stale].groupby(["model", "stage"])[cols].mean().round(3).to_string())
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
