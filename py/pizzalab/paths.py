"""Repository paths and the simulator binary."""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
SECRETS = REPO / "secrets"
RESULTS = REPO / "results"
CANARY = "PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08"


def sim_bin() -> Path:
    """Path to the `pizzalab-sim` binary (env PIZZALAB_SIM_BIN overrides)."""
    env = os.environ.get("PIZZALAB_SIM_BIN")
    if env:
        return Path(env)
    for profile in ("release", "debug"):
        p = REPO / "sim" / "target" / profile / "pizzalab-sim"
        if p.exists():
            return p
    raise FileNotFoundError("pizzalab-sim not built: run `cargo build --release` in sim/")


def split_spec(split: str) -> str:
    """`NAME=MANIFEST[:SECRET]` for the simulator CLI. Only dev runs without a secret file."""
    manifest = DATA / split / "manifest.json"
    if split == "dev":
        return f"dev={manifest}"
    return f"{split}={manifest}:{SECRETS / f'{split}.key'}"
