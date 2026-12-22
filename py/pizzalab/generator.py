"""Build split manifests (via the simulator CLI) and check stratification.

    uv run python -m pizzalab.generator --split dev --n 100 --batch 50   # 50 kitchens, then 50 more
    uv run python -m pizzalab.generator --split private-holdout --n 100  # needs its secret; ids-only manifest
    uv run python -m pizzalab.generator --ks-check                      # dev (the public set) vs private-holdout

A secret comes from the split's environment variable (see paths.SPLIT_KEY_ENV)
or from secrets/<split>.key. `--new-secret` creates one, only under secrets/.
"""

from __future__ import annotations

import argparse
import json
import secrets as pysecrets
import subprocess
import sys
from pathlib import Path

from scipy.stats import ks_2samp

from pizzalab.paths import DATA, SECRETS, secret_file, sim_bin, split_spec
from pizzalab.simcli import SimEval

KS_KNOBS = ("noise_sigma", "spec_error", "fridge_drift_c", "bake_budget", "n_hidden")
KS_MIN_P = 0.2


def new_secret(path: Path) -> None:
    if path.exists():
        raise SystemExit(f"{path} exists; refusing to overwrite a split secret")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pysecrets.token_hex(32) + "\n")
    path.chmod(0o600)


def generate(
    split: str, n: int, out: Path, secret: Path | None, bump: str = "", batch: int | None = None
) -> None:
    args = [str(sim_bin()), "gen", "--split", split, "--n", str(n), "--out", str(out)]
    if secret is not None:
        args += ["--secret-file", str(secret)]
    if batch:
        args += ["--batch", str(batch)]
    if bump:
        args += ["--bump", bump]
    if split == "private-holdout":
        args.append("--ids-only")
    subprocess.run(args, check=True)


def knob_table(spec: str, manifest: Path) -> list[dict]:
    ids = [e["instance_id"] for e in json.loads(manifest.read_text())["instances"]]
    with SimEval([], specs=[spec]) as sim:
        return [sim.knobs(i) for i in ids]


def ks_check(a: list[dict], b: list[dict]) -> dict[str, float]:
    """KS p-value per knob, excluding the OOD slice. Both splits must also
    have the same family x difficulty x infeasible proportions."""
    a = [k for k in a if not k["ood"]]
    b = [k for k in b if not k["ood"]]
    out = {}
    for knob in KS_KNOBS:
        out[knob] = float(ks_2samp([k[knob] for k in a], [k[knob] for k in b]).pvalue)
    return out


def strata_counts(rows: list[dict]) -> dict[str, int]:
    c: dict[str, int] = {}
    for k in rows:
        key = f"{k['family']}/{k['difficulty']}/{'inf' if k['infeasible'] else 'ok'}"
        c[key] = c.get(key, 0) + 1
    return c


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split")
    ap.add_argument("--n", type=int)
    ap.add_argument(
        "--batch", type=int, help="stratify in batches of this size (default: keep the manifest's)"
    )
    ap.add_argument("--new-secret", action="store_true")
    ap.add_argument("--bump", default="")
    ap.add_argument("--ks-check", action="store_true")
    args = ap.parse_args(argv)
    if args.split:
        if args.split != "dev" and args.new_secret:
            new_secret(SECRETS / f"{args.split}.key")
        secret = None if args.split == "dev" else secret_file(args.split)
        generate(args.split, args.n, DATA / args.split, secret, args.bump, args.batch)
    if args.ks_check:
        a = knob_table(split_spec("dev"), DATA / "dev/manifest.json")
        b = knob_table(split_spec("private-holdout"), DATA / "private-holdout/manifest.json")
        ps = ks_check(a, b)
        print(json.dumps(ps, indent=1))
        bad = [k for k, p in ps.items() if p <= KS_MIN_P]
        if bad:
            print(f"KS check FAILED for {bad}", file=sys.stderr)
            return 1
        print("KS check passed (p > 0.2 for every knob, OOD excluded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
