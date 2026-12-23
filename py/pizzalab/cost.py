"""List prices and the cost estimate shown before every paid run (PLAN.md §9)."""

from __future__ import annotations

import os

import pandas as pd

from pizzalab.paths import RESULTS

# USD per 1M tokens (input, output). Verify before running; see PLAN.md §9.
PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    "openai/gpt-6-luna": (0.10, 0.50),
    "anthropic/claude-sonnet-5-5": (2.0, 10.0),
    "anthropic/claude-sonnet-5-6": (2.0, 10.0),
    "anthropic/claude-opus-5-5": (4.0, 20.0),
    "anthropic/claude-opus-5-6": (4.0, 20.0),
    "anthropic/claude-fable-5-2": (8.0, 40.0),
    "openai/gpt-6.2-sol": (2.0, 10.0),
    "openai/gpt-6.3-astra": (8.0, 40.0),
    "google/gemini-4-neon": (3.0, 15.0),
}
# Per-episode usage when there is no measured run (PLAN.md §9, no caching discount).
PRIOR_IN, PRIOR_OUT = 250_000, 40_000


def per_episode_tokens() -> tuple[float, float, str]:
    f = RESULTS / "harbor_dev_tokens.parquet"
    if f.exists():
        df = pd.read_parquet(f)
        if len(df):
            return float(df.input_tokens.mean()), float(df.output_tokens.mean()), "measured public runs"
    return PRIOR_IN, PRIOR_OUT, "PLAN.md prior"


def estimate(models: list[str], episodes: int) -> tuple[float, list[str]]:
    tin, tout, src = per_episode_tokens()
    lines, total = [], 0.0
    for m in models:
        if m not in PRICES:
            raise SystemExit(f"no price for {m}; add it to PRICES first")
        pin, pout = PRICES[m]
        usd = episodes * (tin * pin + tout * pout) / 1e6
        total += usd
        lines.append(f"  {m:32s} {episodes} episodes x ({tin:,.0f} in, {tout:,.0f} out) = ${usd:.2f}")
    lines.append(f"  token source: {src}; ceiling PIZZALAB_MAX_USD=${max_usd():.0f}")
    return total, lines


def max_usd() -> float:
    return float(os.environ.get("PIZZALAB_MAX_USD", "500"))
