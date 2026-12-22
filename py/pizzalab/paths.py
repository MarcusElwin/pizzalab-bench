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


# Environment variables that may hold the split secrets. Dev's secret is public.
SPLIT_KEY_ENV = {
    "public-test": "PIZZALAB_PUBLIC_TEST_KEY",
    "private-holdout": "PIZZALAB_PRIVATE_HOLDOUT_KEY",
}


def secret_file(split: str) -> Path:
    """Path of a split's secret file. If the file is missing and the split's
    environment variable is set, the file is created from it (mode 0600)."""
    f = SECRETS / f"{split}.key"
    value = os.environ.get(SPLIT_KEY_ENV.get(split, ""), "").strip()
    if value and not f.exists():
        SECRETS.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as h:
            h.write(value + "\n")
    return f


def split_spec(split: str) -> str:
    """`NAME=MANIFEST[:SECRET]` for the simulator CLI. Only dev runs without a secret file."""
    manifest = DATA / split / "manifest.json"
    if split == "dev":
        return f"dev={manifest}"
    return f"{split}={manifest}:{secret_file(split)}"
