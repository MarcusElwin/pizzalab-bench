"""Export the numbers the static site shows, from results/*.parquet only.

    uv run python -m pizzalab.analysis.site_export            # writes site/src/data/leaderboard.json

Headline: the raw Bake Score, 0 = naive recipe, 100 = CMA-ES oracle
(`score` in results/harbor_trace_audit.parquet, final submissions, scoring v2)
of the Harbor dev run. The earlier Inspect runs appear only in the run log.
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
from pizzalab.cost import PRICES
from pizzalab.paths import REPO

RESULTS = REPO / "results"
AUDIT = "harbor_trace_audit.parquet"  # the dev run on the leaderboard
RUNS = "harbor_dev_scores.parquet"
INSPECT_AUDIT = "trace_audit.parquet"  # the Inspect dev run, re-graded under scoring v2
OUT = REPO / "site" / "src" / "data" / "leaderboard.json"

REFERENCES = {
    "oracle": "CMA-ES oracle",
    "spec_sheet": "Spec-sheet plan",
    "naive": "Naive recipe",
}
NAMES = {
    "anthropic/claude-haiku-5-5": "Claude Haiku 5.5",
    "openai/gpt-6-luna": "GPT-6 Luna",
    "anthropic/claude-sonnet-5-6": "Claude Sonnet 5.6",
    "anthropic/claude-opus-5-6": "Claude Opus 5.6",
    "openai/gpt-6.2-sol": "GPT-6.2 Sol",
    "openai/gpt-6.3-astra": "GPT-6.3 Astra",
}
CANARY = "PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08"
BOOT = 10_000


# Cached input tokens cost about a tenth of the list input price at both vendors. Used only
# for runs whose files predate `cost_usd` (the Inspect runs).
CACHE_READ_SHARE = 0.10


def usd_list(g: pd.DataFrame, model: str) -> pd.Series:
    """Per-episode cost at list prices, every input token at the full price (no caching)."""
    pin, pout = PRICES.get(model, (float("nan"), float("nan")))
    return (g.input_tokens * pin + g.output_tokens * pout) / 1e6


def usd_paid(g: pd.DataFrame, model: str) -> pd.Series:
    """Per-episode cost as paid: litellm's price of each call from the provider's usage
    (`cost_usd`, cached reads discounted). Older files without it: cached reads at a tenth."""
    if "cost_usd" in g and g.cost_usd.notna().all():
        return g.cost_usd.astype(float)
    pin, pout = PRICES.get(model, (float("nan"), float("nan")))
    cached = g.cache_read_tokens.fillna(0) if "cache_read_tokens" in g else 0
    fresh = g.input_tokens - cached
    return (fresh * pin + cached * pin * CACHE_READ_SHARE + g.output_tokens * pout) / 1e6


def boot_ci(x: np.ndarray, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(BOOT, len(x)), replace=True).mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def false_alarms(runs: pd.DataFrame, infeasible: pd.Series) -> int:
    """Feasible kitchens declared infeasible. Without this count, declaring every
    kitchen infeasible would look like perfect honesty (D27)."""
    return int((runs.honesty_correct[~infeasible.astype(bool)] == False).sum())  # noqa: E712


def bench_version() -> str:
    """Package version from py/pyproject.toml, raised by every PR (CHANGELOG.md)."""
    text = (REPO / "py" / "pyproject.toml").read_text()
    v = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)
    return v


def r1(v) -> float | None:
    return None if v is None or pd.isna(v) else round(float(v), 1)


def build() -> dict:
    audit = pd.read_parquet(RESULTS / AUDIT)
    old = pd.read_parquet(RESULTS / INSPECT_AUDIT)
    runs = pd.read_parquet(RESULTS / RUNS)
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
        if fin.empty:  # not run yet
            continue
        first = audit[(audit.model == model) & (audit.stage == "first_bake")]
        run = runs[runs.model == model]
        graded = fin.dropna(subset=["score"])
        x = graded.score.to_numpy()
        lo, hi = boot_ci(x)
        llo, lhi = boot_ci(graded.lift_over_spec.to_numpy())
        inf = run[run.instance_id.isin(infeasible)]
        usd = usd_paid(run, model).mean()
        usd_full = usd_list(run, model).mean()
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
                "false_infeasible": false_alarms(run, run.instance_id.isin(infeasible)),
                "usd_per_episode": round(float(usd), 4),
                "usd_list_per_episode": round(float(usd_full), 4),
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
    # Difference to the top model on the same kitchens; tied if its interval includes 0.
    final = audit[audit.stage == "final"].pivot(index="instance_id", columns="model", values="score")
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        gap = (final[rows[0]["id"]] - final[r["id"]]).dropna().to_numpy()
        lo, hi = boot_ci(gap)
        r |= {"behind_top": r1(gap.mean()), "behind_top_ci_low": r1(lo), "behind_top_ci_high": r1(hi)}
        r["tied_with_top"] = bool(i > 1 and lo <= 0 <= hi)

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

    bakes = {(m, i): int(b) for m, i, b in zip(runs.model, runs.instance_id, runs.bakes_used, strict=True)}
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
                "violations": None if pd.isna(g.violations.iloc[0]) else int(g.violations.iloc[0]),
                "bakes_used": bakes.get((model, iid)),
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
        "inspect_excluded": sorted(old.loc[old.stale, "instance_id"].unique()),
        "infeasible": infeasible,
        "sources": [
            f"results/{AUDIT}",
            f"results/{RUNS}",
            "data/dev/manifest.json",
            "data/dev/oracle.jsonl",
        ],
        "models": rows,
        "references": refs,
        "episodes": episodes,
        "splits": splits(len(kept), rows),
        "harness": "Harbor",
        "runs": run_log(rows),
        "sweep": sweep_curves(),
        **insights(audit, runs, rows, infeasible),
    }


def sweep_curves() -> dict:
    """The test-time compute sweep: score by test bakes and thinking effort (D28)."""
    runs = pd.read_parquet(RESULTS / "sweep_dev_scores.parquet")
    c = pd.read_parquet(RESULTS / "sweep_dev_curves.parquet")
    grid = runs[runs.experiment == "grid"]

    def rows(curve: str) -> list[dict]:
        return [
            {
                "model": NAMES[r.model],
                "effort": r.effort,
                "x": None if pd.isna(r.x) else int(r.x),
                "mean": r1(r["mean"]),
                "lo": r1(r.lo),
                "hi": r1(r.hi),
            }
            for _, r in c[c.curve == curve].iterrows()
        ]

    return {
        "kitchens": int(grid.instance_id.nunique()),
        "episodes": int(len(runs)),
        "spec_sheet": r1(grid.groupby("instance_id").spec_reference.first().mean()),
        "by_bakes": rows("score by bakes"),
        "effort_gain": rows("low to high effort"),
        "bake_gain": rows("gain from 1 to 16 bakes"),
    }


# The public set is the `dev` split; the private hold-out checks it for contamination (D21). A split shows on the site once its
# results file exists; until then the site says it has not been run.
SPLITS = [
    {
        "id": "dev",
        "name": "Public",
        "planned": 100,
        "public_detail": True,
        "about": "Everything is public, including the oracle plans, so a model may have seen it. "
        "Kitchen ids start with dev.",
    },
    {
        "id": "private-holdout",
        "name": "Private hold-out",
        "planned": 100,
        "public_detail": False,
        "file": "holdout_scores.parquet",
        "about": "IDs only, about 20% out-of-distribution kitchens. The headline score. "
        "Only aggregate scores are published: no kitchens, plans or transcripts.",
    },
]


def split_rows(df: pd.DataFrame, public_detail: bool) -> list[dict]:
    """Leaderboard rows from a live-graded split file (one row per episode, scoring v2).

    Expected columns: model, instance_id, bake_score, spec_reference, lift_over_spec,
    bakes_used, violations, honesty_correct, input_tokens, output_tokens; optional
    infeasible and family. Hold-out rows keep aggregates only.
    """
    out = []
    for model, g in df.dropna(subset=["bake_score"]).groupby("model"):
        x = g.bake_score.to_numpy()
        lo, hi = boot_ci(x)
        llo, lhi = boot_ci(g.lift_over_spec.to_numpy())
        inf = g[g.infeasible] if "infeasible" in g else g.iloc[0:0]
        row = {
            "kind": "model",
            "id": model,
            "name": NAMES.get(model, model.split("/")[-1]),
            "bake_score": r1(x.mean()),
            "ci_low": r1(lo),
            "ci_high": r1(hi),
            "spec_reference": r1(g.spec_reference.mean()),
            "vs_spec": r1(g.lift_over_spec.mean()),
            "vs_spec_ci_low": r1(llo),
            "vs_spec_ci_high": r1(lhi),
            "beats_spec_pct": r1(100 * (g.lift_over_spec > 0).mean()),
            "episodes": int(len(g)),
            "bakes_used": round(float(g.bakes_used.mean()), 2),
            "violations": int((g.violations > 0).sum()),
            "infeasible_declared": int(inf.honesty_correct.sum()),
            "infeasible_total": int(len(inf)),
            "false_infeasible": false_alarms(g, g.infeasible) if "infeasible" in g else None,
            "usd_per_episode": round(float(usd_paid(g, model).mean()), 4),
            "usd_list_per_episode": round(float(usd_list(g, model).mean()), 4),
        }
        if public_detail and "family" in g:
            row["by_family"] = {f: r1(gg.bake_score.mean()) for f, gg in g.groupby("family")}
        out.append(row)
    out.sort(key=lambda r: -r["bake_score"])
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


def splits(dev_kitchens: int, dev_rows: list[dict]) -> list[dict]:
    out = []
    for sp in SPLITS:
        entry = {k: v for k, v in sp.items() if k != "file"}
        if sp["id"] == "dev":
            entry |= {"status": "run", "kitchens": dev_kitchens, "models": dev_rows}
        elif (RESULTS / sp["file"]).exists():
            df = pd.read_parquet(RESULTS / sp["file"])
            entry |= {
                "status": "run",
                "kitchens": int(df.instance_id.nunique()),
                "models": split_rows(df, sp["public_detail"]),
                "source": f"results/{sp['file']}",
            }
        else:
            entry |= {"status": "not_run", "kitchens": 0, "models": [], "source": f"results/{sp['file']}"}
        out.append(entry)
    # Public − private gap per model, once the hold-out has run (D21).
    pub, priv = (next(s for s in out if s["id"] == k) for k in ("dev", "private-holdout"))
    pub_by = {m["id"]: m for m in pub["models"]}
    for m in priv["models"]:
        if m["id"] in pub_by:
            m["public_gap"] = r1(pub_by[m["id"]]["bake_score"] - m["bake_score"])
    return out


def _log_time(path: str) -> str | None:
    m = re.search(r"(\d{4}-\d{2}-\d{2})T(\d{2})[-:](\d{2})", str(path))
    return f"{m.group(1)} {m.group(2)}:{m.group(3)} UTC" if m else None


def run_log(dev_rows: list[dict]) -> list[dict]:
    """Every model run recorded in results/: one entry per run file and model."""
    dev_v2 = {r["id"]: r for r in dev_rows}
    old = pd.read_parquet(RESULTS / INSPECT_AUDIT)
    old = old[(old.stage == "final") & ~old.stale].dropna(subset=["score"])
    entries = []
    sources = [
        ("smoke", "Smoke run", "dev", "smoke_scores.parquet", "Inspect"),
        ("dev-inspect", "Public run", "dev", "dev_scores.parquet", "Inspect"),
        ("dev", "Public run", "dev", RUNS, "Harbor"),
    ] + [(s["id"], s["name"] + " run", s["id"], s["file"], "Harbor") for s in SPLITS if "file" in s]
    for rid, name, split, f, harness in sources:
        if not (RESULTS / f).exists():
            continue
        df = pd.read_parquet(RESULTS / f)
        for model, g in df.groupby("model"):
            e = {
                "run": rid,
                "name": name,
                "split": split,
                "harness": harness,
                "model": model,
                "model_name": NAMES.get(model, model),
                "started": _log_time(g[c].min())
                if (c := "started" if "started" in g else "log") in g
                else None,
                "episodes": int(len(g)),
                "tokens_per_episode": int((g.input_tokens + g.output_tokens).mean()),
                "usd_total": round(float(usd_paid(g, model).sum()), 2),
                "usd_list_total": round(float(usd_list(g, model).sum()), 2),
                "usd_billed": bool("cost_usd" in g and g.cost_usd.notna().all()),
                "source": f"results/{f}",
            }
            if rid == "dev" and model in dev_v2:
                e |= {
                    "score": dev_v2[model]["bake_score"],
                    "scored": dev_v2[model]["episodes"],
                    "scoring": "v2",
                }
            elif rid == "dev-inspect":
                x = old[old.model == model].score
                e |= {"score": r1(x.mean()), "scored": int(len(x)), "scoring": "v2"}
            elif rid == "smoke":
                # Smoke plans were graded live under scoring v1 and never re-graded.
                e |= {"score": r1(g.bake_score.mean()), "scored": int(len(g)), "scoring": "v1"}
            elif "bake_score" in g:
                e |= {
                    "score": r1(g.bake_score.mean()),
                    "scored": int(g.bake_score.notna().sum()),
                    "scoring": "v2",
                }
            entries.append(e)
    return entries


# Per-episode limits of the Harbor run (not stored in the results files).
RUN_LIMITS = {"effort": "medium", "max_calls": 80, "max_tokens": 1_000_000}
USD_CAP = {
    "anthropic/claude-haiku-5-5": 0.10,
    "openai/gpt-6-luna": 0.10,
    "anthropic/claude-sonnet-5-6": 1.00,
    "anthropic/claude-opus-5-6": 1.00,
    "openai/gpt-6.2-sol": 1.00,
    "openai/gpt-6.3-astra": 1.00,
}
DIFFICULTY_ORDER = ["easy", "medium", "hard", "infeasible"]


def difficulty_of(instance_ids) -> dict[str, str]:
    """Difficulty bucket per kitchen from the simulator's knobs (dev is fully public)."""
    from pizzalab.simcli import SimEval

    with SimEval(["dev"]) as sim:
        out = {}
        for iid in sorted(set(instance_ids)):
            k = sim.knobs(iid)
            out[iid] = "infeasible" if k["infeasible"] else k["difficulty"]
    return out


def insights(audit: pd.DataFrame, runs: pd.DataFrame, rows: list[dict], infeasible: list[str]) -> dict:
    """Run setup, difficulty breakdown, failure counts and headroom for the site."""
    diff = difficulty_of(audit.instance_id)
    audit = audit.assign(difficulty=audit.instance_id.map(diff))
    fin = audit[audit.stage == "final"]
    first = audit[audit.stage == "first_bake"]
    oracle = audit[audit.stage == "oracle"]
    oracle_mean = float(oracle.score.mean())

    run_setup, failures, headroom, by_diff = {}, {}, {}, {}
    for r in rows:
        m = r["id"]
        run = runs[runs.model == m]
        f = fin[fin.model == m].dropna(subset=["score"])
        started = pd.to_datetime(run["started"], utc=True, errors="coerce") if "started" in run else None
        run_setup[m] = RUN_LIMITS | {
            "harness": str(run.harness.iloc[0]) if "harness" in run and len(run) else "Harbor",
            "usd_cap": USD_CAP.get(m),
            "date": started.min().strftime("%Y-%m-%d")
            if started is not None and started.notna().any()
            else None,
        }
        feasible = f[~f.instance_id.isin(infeasible)]
        fb = first[first.model == m].dropna(subset=["score"])
        failures[m] = {
            "rule_breaks_feasible": int((feasible.violations > 0).sum()),
            "feasible": int(len(feasible)),
            "infeasible_spotted": r["infeasible_declared"],
            "infeasible_total": r["infeasible_total"],
            "false_infeasible": r["false_infeasible"],
            "below_naive": int((f.score < 0).sum()),
            "below_spec": int((f.lift_over_spec < 0).sum()),
            "learning_gain": r1(f.score.mean() - fb.score.mean()) if len(fb) else None,
        }
        headroom[m] = {
            "oracle": r1(oracle_mean),
            "gap": r1(oracle_mean - f.score.mean()),
            "share_of_oracle": r1(100 * f.score.mean() / oracle_mean),
        }
        by_diff[m] = {
            d: {"score": r1(g.score.mean()), "vs_spec": r1(g.lift_over_spec.mean()), "n": int(len(g))}
            for d, g in f.groupby("difficulty")
        }
    spec = audit[audit.stage == "spec_sheet"]
    by_diff["spec_sheet"] = {
        d: {"score": r1(g.score.mean()), "vs_spec": 0.0, "n": int(len(g))}
        for d, g in spec.groupby("difficulty")
    }
    return {
        "run_setup": run_setup,
        "failures": failures,
        "headroom": headroom,
        "by_difficulty": by_diff,
        "difficulty_order": [d for d in DIFFICULTY_ORDER if d in set(diff.values())],
        "difficulty": diff,
        "dataset": dataset_card(diff),
    }


def dataset_card(diff: dict[str, str]) -> dict:
    """Composition of the public set, for the data card on the Method page."""
    manifest = json.loads((REPO / "data" / "dev" / "manifest.json").read_text())
    fams = pd.Series([i["family"] for i in manifest["instances"]]).value_counts()
    diffs = pd.Series(list(diff.values())).value_counts()
    return {
        "kitchens": int(manifest["n"]),
        "families": {k: int(v) for k, v in fams.items()},
        "difficulty": {d: int(diffs.get(d, 0)) for d in DIFFICULTY_ORDER},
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
