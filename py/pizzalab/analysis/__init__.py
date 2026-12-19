"""Analysis: Inspect logs -> Parquet, bootstrap CIs. Curves and AUC come in M8."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def logs_to_frame(log_dir: Path) -> pd.DataFrame:
    """One row per sample across every .eval log in a directory."""
    from inspect_ai.log import list_eval_logs, read_eval_log

    from pizzalab.smoke import usage_rows

    rows: list[dict] = []
    for info in list_eval_logs(str(log_dir)):
        rows += usage_rows(read_eval_log(info))
    return pd.DataFrame(rows)


def bootstrap_ci(x: np.ndarray, n: int = 10_000, alpha: float = 0.05, seed: int = 0) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean."""
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(n, len(x)), replace=True).mean(axis=1)
    return float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))
