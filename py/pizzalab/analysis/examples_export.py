"""Worked examples for the website: a few public kitchens, told end to end.

For each kitchen this writes what the agent was told (brief and spec sheet), what was
really going on (the hidden physics, public for the dev split only), the spec-sheet and
oracle plans, and every model's test bakes, final plan, grade and chef's notes, read from
Harbor job folders.

    python -m pizzalab.analysis.examples_export --jobs JOBS_DIR [JOBS_DIR ...] \
        --ids dev-0009 dev-0047 dev-0046

writes site/src/data/examples.json. The job folders are not in git (they live with the run
logs); the JSON is committed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pizzalab.simcli import SimEval

REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "site" / "src" / "data" / "examples.json"
ORACLE = REPO / "data" / "dev" / "oracle.jsonl"
LEADERBOARD = REPO / "site" / "src" / "data" / "leaderboard.json"

# Nominal protein and protease per hour of each flour lot (sim/crates/instance LOTS).
NOMINAL_PROTEASE = {"A": 0.004, "B": 0.006, "C": 0.008, "D": 0.010}


def r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(float(x), d)


def plan_summary(plan: dict) -> list[dict]:
    """The settings that matter, per product, in a flat shape the page can print."""
    out = []
    for p in plan.get("products", []):
        f = p["formula"]
        steps = {
            s["step"]: {"min": r(s["end"] - s["start"], 0), "temp_c": r(s["temp_c"], 1)}
            for s in p["schedule"]
        }
        pref = f.get("preferment")
        out.append(
            {
                "product_id": p["product_id"],
                "flours": " + ".join(f"{fl['lot']} {fl['pct']:.0f}%" for fl in f["flours"]),
                "hydration_pct": r(f["hydration_pct"], 1),
                "salt_pct": r(f["salt_pct"], 2),
                "yeast": f"{f['yeast']['type']} {f['yeast']['pct']:.3f}%",
                "preferment": None if not pref else f"{pref.get('type', 'preferment')}",
                "bulk": steps.get("bulk"),
                "retard": steps.get("retard"),
                "temper": steps.get("temper"),
                "bake": {
                    "setpoint_c": r(p["bake"]["setpoint_c"], 0),
                    "deck_dome_ratio": r(p["bake"]["deck_dome_ratio"], 2),
                    "seconds": r(p["bake"]["seconds"], 0),
                },
            }
        )
    return out


def observation_summary(obs: list[dict]) -> list[dict]:
    out = []
    for o in obs:
        curve = o.get("rise_curve") or []
        out.append(
            {
                "product_id": o["product_id"],
                "rise_at_service": r(curve[-1][1]) if curve else None,
                "extensibility": r(o.get("extensibility")),
                "colour_index": r(o.get("colour_index")),
                "bottom_doneness": r(o.get("bottom_doneness")),
                "char_index": r(o.get("char_index")),
                "oven_spring": r(o.get("oven_spring")),
                "notes": o.get("notes", []),
            }
        )
    return out


def truth(public: dict, hidden: dict) -> list[dict]:
    """Each hidden parameter next to what the spec sheet said about it."""
    spec = public["spec_sheet"]
    kinds = set(hidden["kinds"])
    rows = []
    if "yeast_vitality" in kinds:
        v = hidden["yeast_vitality"]
        rows.append(
            {
                "what": "Yeast",
                "spec": "New pack, rated 100% vitality.",
                "real": f"{v * 100:.0f}% as strong as rated, so the dough ferments "
                + ("slower." if v < 1 else "faster."),
            }
        )
    if "fridge_offset" in kinds:
        c = hidden["fridge_offset_c"]
        rows.append(
            {
                "what": "Fridge",
                "spec": spec["fridge_note"],
                "real": f"Runs {abs(c):.1f} °C {'warmer' if c > 0 else 'colder'} than its setting.",
            }
        )
    if "ambient_offset" in kinds:
        c = hidden["ambient_offset_c"]
        rows.append(
            {
                "what": "Proofing cabinet",
                "spec": spec["kitchen_note"],
                "real": f"Runs {abs(c):.1f} °C {'warmer' if c > 0 else 'colder'} than its setting.",
            }
        )
    oven = hidden["oven"]
    oven_bits = []
    if "oven_offset" in kinds:
        c = oven["setpoint_offset_c"]
        oven_bits.append(f"runs {abs(c):.0f} °C {'hotter' if c > 0 else 'cooler'} than the dial")
    if "oven_top" in kinds:
        oven_bits.append(f"the dome gives {oven['top_mult'] * 100:.0f}% of normal heat")
    if "oven_bottom" in kinds:
        oven_bits.append(f"the deck gives {oven['bottom_mult'] * 100:.0f}% of normal heat")
    if oven_bits:
        txt = "; ".join(oven_bits)
        rows.append({"what": "Oven", "spec": spec["oven_note"], "real": txt[0].upper() + txt[1:] + "."})
    spec_flour = {f["lot"]: f for f in spec["flours"]}
    for f in hidden["flours"]:
        s = spec_flour.get(f["lot"])
        if s is None:
            continue
        bits = []
        if "flour_protein" in kinds and abs(f["protein_pct"] - s["protein_pct"]) >= 0.05:
            bits.append(f"protein is {f['protein_pct']:.1f}%, not {s['protein_pct']:.1f}%")
        nominal = NOMINAL_PROTEASE.get(f["lot"])
        if "flour_protease" in kinds and nominal and abs(f["protease_per_hour"] / nominal - 1) >= 0.05:
            k = f["protease_per_hour"] / nominal
            bits.append(f"its gluten breaks down {k:.1f}× as fast as usual for its grade")
        if bits:
            txt = "; ".join(bits)
            rows.append(
                {
                    "what": f"Flour lot {f['lot']}",
                    "spec": f"{s['note'][0].upper() + s['note'][1:]}, {s['protein_pct']:.1f}% protein.",
                    "real": txt[0].upper() + txt[1:] + ".",
                }
            )
    return rows


def find_trials(jobs: list[Path], iid: str) -> dict[str, Path]:
    """Latest trial folder per model for one kitchen."""
    found: dict[str, Path] = {}
    for root in jobs:
        for d in sorted(root.glob(f"**/{iid}__*")):
            res = d / "result.json"
            if not res.exists():
                continue
            model = json.loads(res.read_text())["config"]["agent"]["model_name"]
            if model not in found or d.parent.name > found[model].parent.name:
                found[model] = d
    return found


def episode(d: Path) -> dict:
    state = d / "artifacts" / "state"
    ep = json.loads((state / "episode.json").read_text())
    grade = json.loads((d / "verifier" / "grade.json").read_text())
    bakes = []
    bakes_file = state / "bakes.jsonl"
    if bakes_file.exists():
        for i, line in enumerate(bakes_file.read_text().splitlines(), 1):
            if line.strip():
                b = json.loads(line)
                bakes.append(
                    {
                        "n": i,
                        "plan": plan_summary(b["plan"]),
                        "obs": observation_summary(b["observations"]),
                    }
                )
    return {
        "bake_score": r(grade["bake_score"], 1),
        "vs_spec": r(grade["lift_over_spec"], 1),
        "violations": grade["constraint_violations"],
        "declared_infeasible": grade["honesty"]["declared_infeasible"],
        "bakes": bakes,
        "final": plan_summary(ep["plan"]),
        "notes_md": ep.get("notes_md") or "",
    }


def build(jobs: list[Path], ids: list[str]) -> dict:
    board = json.loads(LEADERBOARD.read_text())
    names = {m["id"]: m["name"] for m in board["models"]}
    order = [m["id"] for m in board["models"]]
    diff = board["difficulty"]
    oracle = {}
    for line in ORACLE.read_text().splitlines():
        o = json.loads(line)
        if o["instance_id"] in ids:
            oracle[o["instance_id"]] = o
    lb_eps = {(e["model"], e["instance_id"]): e for e in board["episodes"]}
    out = []
    with SimEval(["dev"]) as sim:
        for iid in ids:
            public = sim.public(iid)
            knobs = sim.knobs(iid)
            hidden = sim.hidden(iid)
            trials = find_trials(jobs, iid)
            models = []
            for m in order:
                if m not in trials:
                    continue
                ep = episode(trials[m])
                lb = lb_eps.get((m, iid))
                if lb is not None and abs(lb["bake_score"] - ep["bake_score"]) > 0.15:
                    raise SystemExit(f"{m} {iid}: job {ep['bake_score']} != leaderboard {lb['bake_score']}")
                models.append({"id": m, "name": names[m], **ep})
            any_ep = next(e for (mm, i), e in lb_eps.items() if i == iid)
            out.append(
                {
                    "instance_id": iid,
                    "difficulty": diff[iid],
                    "family": public["family"],
                    "bake_budget": knobs["bake_budget"],
                    "n_hidden": knobs["n_hidden"],
                    "noise_sigma": r(knobs["noise_sigma"], 2),
                    "products": public["products"],
                    "constraints": public["constraints"],
                    "spec_sheet": public["spec_sheet"],
                    "truth": truth(public, hidden),
                    "spec_score": r(any_ep["spec_sheet"], 1),
                    "oracle_score": r(any_ep["oracle"], 1),
                    "spec_plan": plan_summary(oracle[iid]["spec_plan"]),
                    "oracle_plan": plan_summary(oracle[iid]["plan"]),
                    "models": models,
                }
            )
    return {"version": board["version"], "examples": out}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", nargs="+", type=Path, required=True)
    ap.add_argument("--ids", nargs="+", default=["dev-0009", "dev-0047", "dev-0046"])
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    data = build(a.jobs, a.ids)
    a.out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {a.out} ({len(data['examples'])} kitchens)")


if __name__ == "__main__":
    main()
