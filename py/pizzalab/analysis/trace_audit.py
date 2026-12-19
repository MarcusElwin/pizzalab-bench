"""Offline audit of run transcripts: where do Bake Score points come from?

    uv run python -m pizzalab.analysis.trace_audit results/logs/dev/*.eval \
        [--oracle data/dev/oracle.jsonl] [--spec data/dev/spec_plans.jsonl]

Re-grades, on the real grading seeds, each episode's first test-bake plan, its
best-looking test bake and its final submission, plus the naive and oracle
plans, and reports mean quality components. Dev split only (public secret).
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


def oracle_plans(path=None) -> dict[str, dict]:
    out = {}
    with open(path or REPO / "data" / "dev" / "oracle.jsonl") as f:
        for line in f:
            r = json.loads(line)
            out[r["instance_id"]] = r["plan"]
    return out


def grade(sim: SimEval, iid: str, plan: dict, oracle: dict, spec: dict | None = None) -> dict:
    r = sim.call({"op": "grade", "instance_id": iid, "plan": plan, "oracle": oracle})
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
    if spec is not None:
        r2 = sim.call({"op": "grade", "instance_id": iid, "plan": plan, "oracle": oracle, "baseline": spec})
        row["score_vs_spec"] = r2["grade"]["bake_score"]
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
    ap.add_argument("--spec", default=None, help="spec-sheet reference plans (jsonl)")
    ap.add_argument("--out", default=str(REPO / "results" / "trace_audit.parquet"))
    args = ap.parse_args(argv)
    oracle = oracle_plans(args.oracle)
    spec = oracle_plans(args.spec) if args.spec else {}
    rows = []
    with SimEval(["dev"]) as sim:
        ids = sorted(oracle)
        for iid in ids:
            refs = [("naive", sim.naive(iid)), ("oracle", oracle[iid])]
            if iid in spec:
                refs.append(("spec_sheet", spec[iid]))
            for kind, plan in refs:
                rows.append(
                    {"model": kind, "instance_id": iid, "stage": kind}
                    | grade(sim, iid, plan, oracle[iid], spec.get(iid))
                )
        for model, iid, fam, bakes, sub in episodes(args.logs):
            stages = []
            if bakes:
                stages.append(("first_bake", bakes[0]))
            if sub:
                stages.append(("final", sub))
            for stage, plan in stages:
                try:
                    r = grade(sim, iid, plan, oracle[iid], spec.get(iid))
                except RuntimeError as e:  # invalid plan
                    r = {"score": None, "error": str(e)[:80]}
                rows.append({"model": model, "instance_id": iid, "family": fam, "stage": stage} | r)
    df = pd.DataFrame(rows)
    out = args.out
    df.to_parquet(out)
    pd.set_option("display.width", 200)
    cols = ["score", *(["score_vs_spec"] if spec else []), "violations", "quality", *COMPS, "fi"]
    print(df.groupby(["model", "stage"])[cols].mean().round(3).to_string())
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
