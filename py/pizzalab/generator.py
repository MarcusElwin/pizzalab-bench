"""Build split manifests (via the simulator CLI) and check stratification.

    uv run python -m pizzalab.generator --split dev --n 50
    uv run python -m pizzalab.generator --split public-test --n 150      # needs secrets/public-test.key
    uv run python -m pizzalab.generator --split private-holdout --n 150  # ids-only manifest
    uv run python -m pizzalab.generator --ks-check                      # public-test vs private-holdout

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

from pizzalab.paths import DATA, SECRETS, secret_file, sim_bin
from pizzalab.simcli import SimEval

KS_KNOBS = ("noise_sigma", "spec_error", "fridge_drift_c", "bake_budget", "n_hidden")
KS_MIN_P = 0.2


def new_secret(path: Path) -> None:
    if path.exists():
        raise SystemExit(f"{path} exists; refusing to overwrite a split secret")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pysecrets.token_hex(32) + "\n")
    path.chmod(0o600)


def generate(split: str, n: int, out: Path, secret: Path | None, bump: str = "") -> None:
    args = [str(sim_bin()), "gen", "--split", split, "--n", str(n), "--out", str(out)]
    if secret is not None:
        args += ["--secret-file", str(secret)]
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
    have identical family x difficulty x infeasible counts."""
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
    ap.add_argument("--new-secret", action="store_true")
    ap.add_argument("--bump", default="")
    ap.add_argument("--ks-check", action="store_true")
    args = ap.parse_args(argv)
    if args.split:
        if args.split != "dev" and args.new_secret:
            new_secret(SECRETS / f"{args.split}.key")
        secret = None if args.split == "dev" else secret_file(args.split)
        generate(args.split, args.n, DATA / args.split, secret, args.bump)
    if args.ks_check:
        a = knob_table(
            f"public-test={DATA / 'public-test/manifest.json'}:{secret_file('public-test')}",
            DATA / "public-test/manifest.json",
        )
        b = knob_table(
            f"private-holdout={DATA / 'private-holdout/manifest.json'}:{secret_file('private-holdout')}",
            DATA / "private-holdout/manifest.json",
        )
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
