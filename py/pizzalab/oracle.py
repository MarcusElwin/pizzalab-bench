"""Oracle search: CMA-ES with direct simulator access, per instance.

Writes `oracle.jsonl` (one line per instance: the oracle plan, the spec-sheet
reference plan, and q_oracle, q_baseline (naive recipe) and q_spec on the
grading seeds). For `dev` the file is public (data/dev/oracle.jsonl); for every
other split it is written only under `secrets/`.

Usage:
    uv run python -m pizzalab.oracle --split dev --evals 20000 --workers 4
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from cmaes import CMA

from pizzalab.paths import DATA, SECRETS, secret_file, sim_bin
from pizzalab.simcli import SimEval

MIN_GAP = 0.15  # oracle - naive recipe
MIN_SPEC_GAP = 0.10  # oracle - spec-sheet plan, feasible instances (D14)
SPEC_EVALS_DIVISOR = 5
DIMS_PER_PRODUCT = 12  # + one weight per flour lot


def _lerp(lo: float, hi: float, u: float) -> float:
    return lo + (hi - lo) * float(np.clip(u, 0.0, 1.0))


def decode(x: np.ndarray, pub: dict) -> dict:
    """Map a vector in [0,1]^d to a plan that satisfies the structural rules
    and, by construction, the range constraints."""
    c = pub["constraints"]
    lots = c["allowed_flour_lots"]
    per = DIMS_PER_PRODUCT + len(lots)
    products = []
    for k, prod in enumerate(pub["products"]):
        v = x[k * per : (k + 1) * per]
        w = np.exp(4.0 * v[DIMS_PER_PRODUCT:])
        w = w / w.sum()
        pcts = [round(float(p) * 100, 1) for p in w]
        pcts[0] = round(100.0 - sum(pcts[1:]), 1)
        flours = [{"lot": lot, "pct": p} for lot, p in zip(lots, pcts, strict=True) if p > 0]
        if not flours or abs(sum(f["pct"] for f in flours) - 100) > 0.5:
            flours = [{"lot": lots[0], "pct": 100.0}]
        room_lo, room_hi = c["room_temp_c"]
        ret_lo, ret_hi = c["retard_temp_c"]
        max_y = c["max_yeast_pct"]
        yeast = math.exp(_lerp(math.log(0.005), math.log(max_y), v[2]))
        total = prod["service_time"]
        mix = 15
        ball = 30
        avail = total - mix - ball
        max_ret = c.get("max_retard_minutes")
        ret_cap = avail - 2 if max_ret is None else min(avail - 2, max_ret)
        retard = int(round(_lerp(0, max(ret_cap, 0), v[3]))) if avail > 60 else 0
        rest = avail - retard
        bulk = max(1, int(round(rest * _lerp(0.02, 0.98, v[4]))))
        temper = rest - bulk
        t_room = _lerp(room_lo, room_hi, v[5])
        t_ret = _lerp(ret_lo, ret_hi, v[6])
        t_temp = _lerp(room_lo, room_hi, v[7])
        steps = [("mix", mix, t_room), ("bulk", bulk, t_room), ("ball", ball, t_room)]
        if retard > 0:
            steps.append(("retard", retard, t_ret))
        if temper > 0:
            steps.append(("temper", temper, t_temp))
        sched, t = [], 0
        for name, dur, temp in steps:
            sched.append({"step": name, "start": t, "end": t + dur, "temp_c": round(temp, 2)})
            t += dur
        products.append(
            {
                "product_id": prod["product_id"],
                "formula": {
                    "flours": flours,
                    "hydration_pct": round(_lerp(55, 80, v[0]), 2),
                    "salt_pct": round(_lerp(c["salt_pct"][0], c["salt_pct"][1], v[1]), 3),
                    "yeast": {"type": "IDY", "pct": round(min(yeast, max_y), 4)},
                    "preferment": None,
                },
                "schedule": sched,
                "bake": {
                    "setpoint_c": round(_lerp(250, c["max_setpoint_c"], v[8]), 1),
                    "deck_dome_ratio": round(_lerp(0.1, 0.9, v[9]), 3),
                    "seconds": round(math.exp(_lerp(math.log(30), math.log(900), v[10])), 1),
                },
            }
        )
    return {
        "schema_version": "1",
        "products": products,
        "declare_infeasible": False,
        "best_compromise_note": None,
    }


def dims(pub: dict) -> int:
    return len(pub["products"]) * (DIMS_PER_PRODUCT + len(pub["constraints"]["allowed_flour_lots"]))


def search(instance_id: str, split: str, evals: int, seed: int = 0, world: str = "true") -> dict:
    """Run CMA-ES with restarts for one instance. Returns an oracle record.

    `world="nominal"` searches the world the spec sheet describes instead of the
    true one (the spec-sheet reference plan)."""
    with SimEval([split]) as sim:
        pub = sim.public(instance_id)
        d = dims(pub)
        best_x, best_f = None, -1e9
        used = 0
        restart = 0
        rng = np.random.default_rng(seed)
        while used < evals:
            pop = 8 + 4 * restart
            opt = CMA(
                mean=rng.uniform(0.2, 0.8, d),
                sigma=0.3,
                bounds=np.tile([0.0, 1.0], (d, 1)),
                population_size=pop,
                seed=int(rng.integers(1 << 30)),
            )
            stall, last = 0, -1e9
            while used < evals and not opt.should_stop() and stall < 60:
                xs = [opt.ask() for _ in range(opt.population_size)]
                plans = [decode(x, pub) for x in xs]
                qs, viol = sim.eval(instance_id, plans, n_seeds=4, world=world)
                used += len(xs)
                sols = []
                for x, q, v in zip(xs, qs, viol, strict=True):
                    f = (q if q is not None else 0.0) - (0.5 * v if isinstance(v, int) else 1.0)
                    sols.append((x, -f))
                    if f > best_f:
                        best_f, best_x = f, x
                opt.tell(sols)
                gen_best = -min(s[1] for s in sols)
                stall = 0 if gen_best > last + 1e-5 else stall + 1
                last = max(last, gen_best)
            restart += 1
        plan = decode(best_x, pub)
        # The naive plan is a candidate too: the oracle must never lose to it.
        naive = sim.naive(instance_id)
        qn, vn = sim.eval(instance_id, [naive], n_seeds=4, world=world)
        fn = (qn[0] or 0.0) - 0.5 * (vn[0] if isinstance(vn[0], int) else 2)
        if fn > best_f:
            plan, best_f = naive, fn
        a = sim.anchors(instance_id, plan)
        if a["oracle_violations"]:
            plan["declare_infeasible"] = True
            plan["best_compromise_note"] = "Oracle: no plan found that satisfies every hard constraint."
            a = sim.anchors(instance_id, plan)
        return {
            "instance_id": instance_id,
            "plan": plan,
            "q_oracle": a["q_oracle"],
            "q_baseline": a["q_baseline"],
            "oracle_violations": a["oracle_violations"],
            "evals": used,
            "restarts": restart,
        }


def references(instance_id: str, split: str, evals: int) -> dict:
    """Oracle plan (100) plus the spec-sheet reference plan for one instance (D14)."""
    rec = search(instance_id, split, evals)
    spec = search(instance_id, split, max(evals // SPEC_EVALS_DIVISOR, 1000), world="nominal")["plan"]
    spec["declare_infeasible"] = False
    spec["best_compromise_note"] = None
    with SimEval([split]) as sim:
        a = sim.call({"op": "anchors", "instance_id": instance_id, "plan": rec["plan"], "baseline": spec})
    rec["q_spec"] = a["q_baseline"]
    rec["spec_plan"] = spec
    return rec


def _job(args: tuple[str, str, int]) -> dict:
    iid, split, evals = args
    return references(iid, split, evals)


def oracle_path(split: str) -> Path:
    return DATA / "dev" / "oracle.jsonl" if split == "dev" else SECRETS / f"{split}.oracle.jsonl"


def sealed_oracle_path(split: str) -> Path:
    return DATA / split / "oracle.sealed.jsonl"


def degenerate(rec: dict, infeasible: bool) -> bool:
    """Too little room between the zero point and the oracle. Infeasible
    instances are exempt: both reference plans break the same rule there."""
    gap_naive = rec["q_oracle"] - rec["q_baseline"]
    gap_spec = rec["q_oracle"] - rec.get("q_spec", rec["q_baseline"])
    return gap_naive <= MIN_GAP or (not infeasible and gap_spec <= MIN_SPEC_GAP)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--evals", type=int, default=100_000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--only", default="", help="comma-separated instance ids")
    args = ap.parse_args(argv)

    manifest = json.loads((DATA / args.split / "manifest.json").read_text())
    ids = [e["instance_id"] for e in manifest["instances"]]
    if args.only:
        keep = set(args.only.split(","))
        ids = [i for i in ids if i in keep]
    out = oracle_path(args.split)
    out.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if out.exists():
        for line in out.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                existing[r["instance_id"]] = r
    with SimEval([args.split]) as sim:
        infeasible = {
            i: sim.knobs(i)["infeasible"] for i in [e["instance_id"] for e in manifest["instances"]]
        }
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for rec in ex.map(_job, [(i, args.split, args.evals) for i in ids]):
            existing[rec["instance_id"]] = rec
            flag = "  DEGENERATE" if degenerate(rec, infeasible[rec["instance_id"]]) else ""
            print(
                f"{rec['instance_id']}: q_oracle={rec['q_oracle']:.3f} q_naive={rec['q_baseline']:.3f} "
                f"q_spec={rec['q_spec']:.3f}{flag}",
                file=sys.stderr,
                flush=True,
            )
    order = [e["instance_id"] for e in manifest["instances"]]
    with out.open("w") as f:
        for iid in order:
            if iid in existing:
                f.write(json.dumps(existing[iid], sort_keys=True) + "\n")
    if args.split != "dev":
        # The sealed copy is encrypted with the split secret, so it can be committed
        # and shipped in the grader image. The plain file stays under secrets/.
        sealed = sealed_oracle_path(args.split)
        cmd = [sim_bin(), "seal", "--secret-file", secret_file(args.split), "--input", out, "--out", sealed]
        subprocess.run([str(c) for c in cmd], check=True)
    bad = [i for i in order if i in existing and degenerate(existing[i], infeasible[i])]
    print(json.dumps({"written": str(out), "degenerate": bad}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
