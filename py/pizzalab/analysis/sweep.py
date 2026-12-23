"""Curves from the test-time compute sweep. No model calls.

    uv run python -m pizzalab.analysis.sweep     # -> results/sweep_dev_curves.parquet

One row per point: `curve` names the question, `x` the budget, and mean/lo/hi the Bake
Score with a 95% interval from resampling kitchens. Differences are paired by kitchen.
"""

from __future__ import annotations

from math import comb

import numpy as np
import pandas as pd

from pizzalab.paths import RESULTS

FLOOR = -100.0  # no submission (D7)
TOKEN_CAPS = (10_000, 20_000, 30_000, 50_000, 100_000, 300_000, 1_000_000, 3_000_000)
N_BOOT = 10_000


def interval(per_kitchen: np.ndarray, seed: int = 0) -> tuple[float, float, float]:
    """Mean over kitchens (rows) with a 95% bootstrap interval."""
    v = np.asarray(per_kitchen, float)
    idx = np.random.default_rng(seed).integers(0, len(v), (N_BOOT, len(v)))
    lo, hi = np.percentile(v[idx].mean(axis=1), [2.5, 97.5])
    return float(v.mean()), float(lo), float(hi)


def best_of_k(scores: np.ndarray, k: int) -> float:
    """Expected best of k runs drawn from these runs, without replacement.

    The true score picks the best, so this is a ceiling for any real way of choosing.
    """
    s = np.sort(np.asarray(scores, float))
    n = len(s)
    return float(sum(s[i] * comb(i, k - 1) for i in range(k - 1, n)) / comb(n, k))


def area(bakes: list[int], scores: np.ndarray) -> np.ndarray:
    """Mean height of each row's score curve over log2(1 + bakes)."""
    x = np.log2(1 + np.asarray(bakes, float))
    return np.trapezoid(scores, x, axis=1) / (x[-1] - x[0])


def curves(df: pd.DataFrame) -> pd.DataFrame:
    out = []

    def add(model, curve, effort, x, values):
        mean, lo, hi = interval(values)
        row = {"model": model, "curve": curve, "effort": effort, "x": x}
        out.append({**row, "mean": mean, "lo": lo, "hi": hi, "kitchens": len(values)})

    for model, d in df.groupby("model"):
        g = d[d.experiment == "grid"]
        if len(g):
            t = g.pivot_table(index="instance_id", columns=["effort", "bake_budget"], values="bake_score")
            # Only kitchens with every cell, so that all points compare the same kitchens.
            t = t.dropna()
            bakes = sorted(g.bake_budget.unique())
            efforts = [e for e in ("low", "medium", "high") if e in t.columns.levels[0]]
            for e in efforts:
                for b in bakes:
                    add(model, "score by bakes", e, b, t[e][b])
                add(model, "area over log bakes", e, None, area(bakes, t[e][bakes].to_numpy()))
            for lo_e, hi_e in zip(efforts, efforts[1:], strict=False):
                diff = (t[hi_e][bakes] - t[lo_e][bakes]).mean(axis=1)
                add(model, "gain from effort", f"{lo_e} to {hi_e}", None, diff)
            pooled = sum(t[e][bakes] for e in efforts) / len(efforts)
            for b0, b1 in zip(bakes, bakes[1:], strict=False):
                add(model, "gain from bakes", f"{b0} to {b1}", b1, pooled[b1] - pooled[b0])
            # Does thinking help more when there are more results to think about? The split
            # into few and many bakes was made after seeing the data (docs/results.md).
            few, many = [b for b in bakes if b <= 2], [b for b in bakes if b >= 8]
            if {"low", "high"} <= set(efforts) and few and many:
                diff = t["high"][bakes] - t["low"][bakes]
                at_few, at_many = diff[few].mean(axis=1), diff[many].mean(axis=1)
                add(model, "low to high effort", "0 to 2 bakes", None, at_few)
                add(model, "low to high effort", "8 or 16 bakes", None, at_many)
                add(model, "low to high effort", "difference", None, at_many - at_few)
            if {1, 16} <= set(bakes):
                for e in efforts:
                    add(model, "gain from 1 to 16 bakes", e, None, t[e][16] - t[e][1])
            for e in efforts:
                ge = g[(g.effort == e) & g.instance_id.isin(t.index)]
                for cap in TOKEN_CAPS:
                    s = ge.bake_score.where(ge.tokens_before_last_call < cap, FLOOR)
                    add(model, "score by token cap", e, cap, s.groupby(ge.instance_id).mean())
        b = d[d.experiment == "best-of-k"]
        if len(b):
            runs = [x.to_numpy() for _, x in b.groupby("instance_id").bake_score]
            for k in (1, 2, 4, 8):
                if k <= min(map(len, runs)):
                    add(model, "best of k", "medium", k, np.array([best_of_k(r, k) for r in runs]))
    return pd.DataFrame(out)


def main() -> int:
    c = curves(pd.read_parquet(RESULTS / "sweep_dev_scores.parquet"))
    c.to_parquet(RESULTS / "sweep_dev_curves.parquet")
    print(c.round(1).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
