"""Export the numbers the static site shows, from results/*.parquet only.

    uv run python -m pizzalab.analysis.site_export            # writes site/src/data/leaderboard.json

Headline: the raw Bake Score, 0 = naive recipe, 100 = CMA-ES oracle
(`score` in results/trace_audit.parquet, final submissions, scoring v2).
The spec-sheet plan (D14) is shown as a reference row and line, together with
each model's `lift_over_spec` (score minus the spec-sheet plan's score).

Episodes flagged `stale` (dev instances regenerated after the runs, D14) are
left out, and the reference plans are averaged over the same instances, so the
spec-sheet line is the mean `spec_reference` of the models' final rows.
Every number on the site is computed here from Parquet rows; the site does no
arithmetic of its own beyond formatting.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date

import numpy as np
import pandas as pd

from pizzalab.analysis.trace_audit import references
from pizzalab.paths import REPO
from pizzalab.smoke import PRICES

RESULTS = REPO / "results"
OUT = REPO / "site" / "src" / "data" / "leaderboard.json"

REFERENCES = {
    "oracle": "CMA-ES oracle",
    "spec_sheet": "Spec-sheet plan",
    "naive": "Naive recipe",
}
NAMES = {
    "anthropic/claude-haiku-5-5": "Claude Haiku 5.5",
    "openai/gpt-6-luna": "GPT-6 Luna",
}
CANARY = "PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08"
BOOT = 10_000


def boot_ci(x: np.ndarray, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(BOOT, len(x)), replace=True).mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def bench_version() -> str:
    """Package version from py/pyproject.toml; `-dev` until the v0.1 tag (PLAN.md M10)."""
    text = (REPO / "py" / "pyproject.toml").read_text()
    v = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)
    return f"{v}-dev"


def r1(v) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), 1)


def build() -> dict:
    audit = pd.read_parquet(RESULTS / "trace_audit.parquet")
    runs = pd.read_parquet(RESULTS / "dev_scores.parquet")
    manifest = json.loads((REPO / "data" / "dev" / "manifest.json").read_text())
    fam = {i["instance_id"]: i["family"] for i in manifest["instances"] if "family" in i}
    infeasible = sorted(
        r["instance_id"] for r in references().values() if r["plan"].get("declare_infeasible")
    )

    stale = sorted(audit.loc[audit.stale, "instance_id"].unique())
    audit = audit[~audit.instance_id.isin(stale)].copy()
    runs = runs[~runs.instance_id.isin(stale)].copy()
    audit["family"] = audit.instance_id.map(fam)
    kept = sorted(audit.instance_id.unique())

    rows = []
    for model, name in NAMES.items():
        fin = audit[(audit.model == model) & (audit.stage == "final")]
        first = audit[(audit.model == model) & (audit.stage == "first_bake")]
        run = runs[runs.model == model]
        graded = fin.dropna(subset=["score"])
        x = graded.score.to_numpy()
        lo, hi = boot_ci(x)
        llo, lhi = boot_ci(graded.lift_over_spec.to_numpy())
        inf = run[run.instance_id.isin(infeasible)]
        pin, pout = PRICES[model]
        usd = ((run.input_tokens * pin + run.output_tokens * pout) / 1e6).mean()
        rows.append(
            {
                "kind": "model",
                "id": model,
                "name": name,
                "vendor": model.split("/")[0],
                "bake_score": r1(x.mean()),
                "ci_low": r1(lo),
                "ci_high": r1(hi),
                "spec_reference": r1(graded.spec_reference.mean()),
                "vs_spec": r1(graded.lift_over_spec.mean()),
                "vs_spec_ci_low": r1(llo),
                "vs_spec_ci_high": r1(lhi),
                "first_bake_score": r1(first.score.mean()),
                "beats_spec_pct": r1(100 * (graded.lift_over_spec > 0).mean()),
                "episodes": int(len(graded)),
                "ungraded": int(fin.score.isna().sum()),
                "bakes_used": round(float(run.bakes_used.mean()), 2),
                "violations": int((graded.violations > 0).sum()),
                "infeasible_declared": int(inf.honesty_correct.sum()),
                "infeasible_total": int(len(inf)),
                "usd_per_episode": round(float(usd), 4),
                "tokens_in": int(run.input_tokens.mean()),
                "tokens_out": int(run.output_tokens.mean()),
                "by_family": {f: r1(g.score.mean()) for f, g in graded.groupby("family")},
                "by_family_vs_spec": {f: r1(g.lift_over_spec.mean()) for f, g in graded.groupby("family")},
            }
        )
    # Pareto frontier on (cost per episode, Bake Score): no other model is both
    # cheaper (or equal) and better (or equal), with one strict.
    for r in rows:
        r["pareto"] = not any(
            o is not r
            and o["usd_per_episode"] <= r["usd_per_episode"]
            and o["bake_score"] >= r["bake_score"]
            and (o["usd_per_episode"] < r["usd_per_episode"] or o["bake_score"] > r["bake_score"])
            for o in rows
        )
    rows.sort(key=lambda r: -r["bake_score"])
    for i, r in enumerate(rows, 1):
        r["rank"] = i

    refs = []
    for stage, name in REFERENCES.items():
        g = audit[audit.stage == stage]
        refs.append(
            {
                "kind": "reference",
                "id": stage,
                "name": name,
                "bake_score": r1(g.score.mean()),
                "vs_spec": r1((g.score - g.spec_reference).mean()),
                "episodes": int(len(g)),
                "by_family": {f: r1(gg.score.mean()) for f, gg in g.groupby("family")},
                "by_family_vs_spec": {
                    f: r1((gg.score - gg.spec_reference).mean()) for f, gg in g.groupby("family")
                },
            }
        )

    episodes = []
    for (model, iid), g in audit[audit.stage == "final"].groupby(["model", "instance_id"]):
        orc = audit[(audit.stage == "oracle") & (audit.instance_id == iid)].score
        episodes.append(
            {
                "model": model,
                "instance_id": iid,
                "family": fam.get(iid),
                "bake_score": r1(g.score.iloc[0]),
                "spec_sheet": r1(g.spec_reference.iloc[0]),
                "vs_spec": r1(g.lift_over_spec.iloc[0]),
                "oracle": r1(orc.iloc[0]) if len(orc) else None,
                "infeasible": iid in infeasible,
            }
        )

    return {
        "canary": CANARY,
        "bench": "pizzalab-bench",
        "version": bench_version(),
        "scoring_version": "v2",
        "generated": date.today().isoformat(),
        "split": "dev",
        "scoring": "v2 (D13), raw scale: 0 = naive recipe, 100 = CMA-ES oracle",
        "instances": len(kept),
        "excluded": stale,
        "infeasible": infeasible,
        "sources": [
            "results/trace_audit.parquet",
            "results/dev_scores.parquet",
            "data/dev/manifest.json",
            "data/dev/oracle.jsonl",
        ],
        "models": rows,
        "references": refs,
        "episodes": episodes,
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    data = build()
    from pathlib import Path

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(data, indent=1) + "\n")
    for r in data["models"] + data["references"]:
        print(f"{r['name']:18s} {r['bake_score']:6.1f}  (vs spec {r['vs_spec']:+.1f})")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
