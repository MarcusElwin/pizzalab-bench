"""Offline audit of run transcripts: where do Bake Score points come from?

    uv run python -m pizzalab.analysis.trace_audit results/logs/dev/*.eval [--oracle data/dev/oracle.jsonl]

Re-grades, on the real grading seeds, each episode's first test-bake plan and
its final submission, plus the naive, spec-sheet and oracle plans, and reports
the Bake Score (zero = spec-sheet plan, D14), the score against the old naive
zero point, and mean quality components. Dev split only (public secret).
No model calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict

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
    r = sim.call({"op": "grade", "instance_id": iid, "plan": plan, "oracle": oracle, "baseline": spec})
    g = r["grade"]
    row = {
        "score": g["bake_score"],
        "violations": len(g["constraint_violations"]),
        "quality": g["quality_raw"],
    }
    acc = defaultdict(list)
    for p in r["per_seed_products"]:
        for c in COMPS:
            acc[c].append(p["components"][c])
        acc["fi"].append(p["fi"])
    row |= {c: sum(v) / len(v) for c, v in acc.items()}
    r2 = sim.call({"op": "grade", "instance_id": iid, "plan": plan, "oracle": oracle})
    row["score_vs_naive"] = r2["grade"]["bake_score"]
    return row


def episodes(paths: list[str]):
    for path in paths:
        log = read_eval_log(path)
        for s in log.samples or []:
            tools = [e for e in s.events if getattr(e, "event", None) == "tool"]
            bakes = [e.arguments["plan"] for e in tools if e.function == "run_test_bake"]
            sub = [e.arguments["plan"] for e in tools if e.function == "submit_plan"]
            yield log.eval.model, s.id, (s.metadata or {}).get("family"), bakes, (sub or [None])[-1]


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
        for model, iid, fam, bakes, sub in episodes(args.logs):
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
                rows.append({"model": model, "instance_id": iid, "family": fam, "stage": stage} | r)
    df = pd.DataFrame(rows)
    out = args.out
    df.to_parquet(out)
    pd.set_option("display.width", 200)
    cols = ["score", "score_vs_naive", "violations", "quality", *COMPS, "fi"]
    print(df.groupby(["model", "stage"])[cols].mean().round(3).to_string())
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
