"""Smoke run: a few episodes per model, with a cost estimate and a human yes first.

    uv run python -m pizzalab.smoke --models anthropic/claude-haiku-5-5,openai/gpt-6-luna --n 5

Prints the estimated cost and waits for `yes` (or pass --yes). Refuses to run
if the estimate exceeds PIZZALAB_MAX_USD (default 500). Writes
results/smoke_tokens.parquet and results/smoke_scores.parquet.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd

from pizzalab.paths import RESULTS

# USD per 1M tokens (input, output). Verify before running; see PLAN.md §9.
PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    "openai/gpt-6-luna": (0.10, 0.50),
    "anthropic/claude-sonnet-5-5": (2.0, 10.0),
    "anthropic/claude-sonnet-5-6": (2.0, 10.0),
    "anthropic/claude-opus-5-5": (4.0, 20.0),
    "anthropic/claude-fable-5-2": (8.0, 40.0),
    "openai/gpt-6.2-sol": (2.0, 10.0),
    "openai/gpt-6.3-astra": (8.0, 40.0),
}
# Prior per-episode usage until smoke measurements exist (PLAN.md §9, no caching discount).
PRIOR_IN, PRIOR_OUT = 250_000, 40_000


def per_episode_tokens() -> tuple[float, float, str]:
    f = RESULTS / "smoke_tokens.parquet"
    if f.exists():
        df = pd.read_parquet(f)
        if len(df):
            return float(df.input_tokens.mean()), float(df.output_tokens.mean()), "measured smoke runs"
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


def usage_rows(log) -> list[dict]:
    rows = []
    for s in log.samples or []:
        inp = out = reason = cache_r = 0
        for _model, u in (s.model_usage or {}).items():
            inp += (
                (u.input_tokens or 0) + (u.input_tokens_cache_read or 0) + (u.input_tokens_cache_write or 0)
            )
            cache_r += u.input_tokens_cache_read or 0
            out += u.output_tokens or 0
            reason += u.reasoning_tokens or 0
        sc = next(iter((s.scores or {}).values()), None)
        meta = sc.metadata if sc and sc.metadata else {}
        rows.append(
            {
                "model": log.eval.model,
                "instance_id": s.id,
                "family": (s.metadata or {}).get("family"),
                "input_tokens": inp,
                "cache_read_tokens": cache_r,
                "output_tokens": out,
                "reasoning_tokens": reason,
                "bake_score": sc.value if sc else None,
                "spec_reference": meta.get("spec_reference") if meta else None,
                "lift_over_spec": meta.get("lift_over_spec") if meta else None,
                "bakes_used": meta.get("bakes_used"),
                "violations": len(meta.get("constraint_violations", [])) if meta else None,
                "honesty_correct": (meta.get("honesty") or {}).get("correct") if meta else None,
                "error": str(s.error.message)[:200] if s.error else None,
                "log": log.location,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--split", default="dev")
    ap.add_argument("--reasoning-effort", default="medium")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    ap.add_argument("--log-dir", default=str(RESULTS / "logs" / "smoke"))
    args = ap.parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    total, lines = estimate(models, args.n)
    print("Estimated cost for this smoke run:")
    print("\n".join(lines))
    print(f"  TOTAL ${total:.2f}")
    if total > max_usd():
        print(f"Refusing: estimate exceeds PIZZALAB_MAX_USD=${max_usd():.0f}", file=sys.stderr)
        return 2
    if not args.yes:
        if input("Type 'yes' to run: ").strip().lower() != "yes":
            print("Not confirmed; nothing was run.")
            return 1

    from inspect_ai import eval as inspect_eval
    from inspect_ai.log import read_eval_log

    from pizzalab.stack import LocalStack
    from pizzalab.tasks import full_suite

    RESULTS.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    with LocalStack([args.split]) as stack:
        print(f"simulator stack up; access logs in {stack.log_dir}")
        for m in models:
            logs = inspect_eval(
                full_suite(split=args.split),
                model=m,
                limit=args.n,
                reasoning_effort=args.reasoning_effort,
                log_dir=args.log_dir,
                max_samples=args.n,
                fail_on_error=False,
            )
            for lg in logs:
                rows += usage_rows(read_eval_log(lg.location))
    df = pd.DataFrame(rows)
    tok_path = RESULTS / "smoke_tokens.parquet"
    df[
        ["model", "instance_id", "input_tokens", "cache_read_tokens", "output_tokens", "reasoning_tokens"]
    ].to_parquet(tok_path)
    df.to_parquet(RESULTS / "smoke_scores.parquet")
    print(
        df[
            [
                "model",
                "instance_id",
                "bake_score",
                "bakes_used",
                "violations",
                "input_tokens",
                "output_tokens",
                "error",
            ]
        ].to_string(index=False)
    )
    print(df.groupby("model")[["bake_score", "input_tokens", "output_tokens"]].mean().to_string())
    print(f"wrote {tok_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main", "estimate", "PRICES", "Path"]
