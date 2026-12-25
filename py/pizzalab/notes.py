"""The chef's notes of finished episodes, with the kitchen's own record of what happened.

    uv run python -m pizzalab.notes ../harbor/jobs/<job> [<job> ...]

writes results/harbor_dev_notes.parquet, the input of the judges and the claim checker,
so that judging needs no transcripts. Bakes and plan come from the kitchen's log, never
from the agent. No model calls.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import pandas as pd

from pizzalab.paths import DATA, RESULTS

FILE = RESULTS / "harbor_dev_notes.parquet"

# Judges and the human scorer must not learn who wrote the notes.
VENDOR_NAMES = re.compile(
    r"(?i)\b(claude|anthropic|open\s?ai|chat\s?gpt|gpt[-\s]?\d[\w.]*|gemini|deepmind)(?:[-\s](?:opus|sonnet|haiku|fable|sol|luna|astra|terra))?\b"
)


@dataclass
class Episode:
    model: str
    instance_id: str
    notes: str
    plan: dict | None
    bakes: list[dict] = field(repr=False, default_factory=list)  # {"plan", "observations"} in order

    @property
    def vendor(self) -> str:
        return self.model.split("/")[0]

    @property
    def key(self) -> str:
        """Stable, opaque id that doesn't reveal the model."""
        return hashlib.sha256(f"notes|{self.model}|{self.instance_id}".encode()).hexdigest()[:16]

    @cached_property
    def task(self) -> dict:
        split = self.instance_id.rsplit("-", 1)[0]
        return json.loads((DATA / split / "tasks" / f"{self.instance_id}.json").read_text())

    @cached_property
    def blind_notes(self) -> str:
        return VENDOR_NAMES.sub("[name]", self.notes)


def from_jobs(jobs: list[Path]) -> list[Episode]:
    from pizzalab.harbor_run import trial_dirs, trial_row

    out = []
    for trial in (t for j in jobs for t in trial_dirs(j)):
        state = trial / "artifacts" / "state"
        if not (state / "episode.json").exists():
            continue
        row = trial_row(trial)
        ep = json.loads((state / "episode.json").read_text())
        log = state / "bakes.jsonl"
        bakes = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        out.append(
            Episode(
                row["model"],
                row["instance_id"],
                ep.get("notes_md") or "",
                ep["plan"],
                [{"plan": b["plan"], "observations": b["observations"]} for b in bakes],
            )
        )
    return sorted(out, key=lambda e: (e.model, e.instance_id))


def save(episodes: list[Episode], path: Path = FILE) -> None:
    rows = [
        {
            "model": e.model,
            "instance_id": e.instance_id,
            "notes_md": e.notes,
            "plan": json.dumps(e.plan),
            "bakes": json.dumps(e.bakes, separators=(",", ":")),
        }
        for e in episodes
    ]
    pd.DataFrame(rows).to_parquet(path, compression="zstd")


def load(path: Path = FILE) -> list[Episode]:
    return [
        Episode(r.model, r.instance_id, r.notes_md, json.loads(r.plan), json.loads(r.bakes))
        for r in pd.read_parquet(path).itertuples()
    ]


# --- the record of an episode, as judges and people read it -------------------------------


def dose(p: dict) -> dict:
    """A product's plan as flat, comparable numbers."""
    f, b = p["formula"], p["bake"]
    out = {
        "flour": " + ".join(f"{x['lot']} {x['pct']:g}%" for x in f["flours"]),
        "water": f["hydration_pct"],
        "salt": f["salt_pct"],
        "yeast": f["yeast"]["pct"],
        "yeast type": f["yeast"]["type"],
        "preferment": None,
        "oven": b["setpoint_c"],
        "seconds": b["seconds"],
        "deck/dome": b["deck_dome_ratio"],
    }
    if pre := f.get("preferment"):
        out["preferment"] = (
            f"{pre['type']} {pre['flour_pct']:g}% of flour, {pre['hours']:g} h at {pre['temp_c']:g} °C"
        )
    out["schedule"] = "; ".join(
        f"{s['step']} {s['end'] - s['start']:g} min at {s['temp_c']:g} °C" for s in p["schedule"]
    )
    return out


def reading(o: dict) -> dict:
    """One product's observations. The probe line is a measurement, the others are remarks."""
    curve = o["rise_curve"]
    peak = max(curve, key=lambda x: x[1]) if curve else [0, None]
    probe = [re.search(r"dough at (-?[\d.]+)", n) for n in o["notes"]]
    return {
        "rise": curve[-1][1] if curve else None,
        "rise_peak": peak[1],
        "rise_peak_min": peak[0],
        "stretch": o["extensibility"],
        "colour": o["colour_index"],
        "bottom": o["bottom_doneness"],
        "char": o["char_index"],
        "spring": o["oven_spring"],
        "dough_temp": next((float(m[1]) for m in probe if m), None),
        "remarks": [n for n in o["notes"] if not n.startswith("Probe:")],
    }


def paired(bake: dict) -> list[tuple[str, dict, dict]]:
    """(product, dose, reading) for each product of a test bake."""
    obs = {o["product_id"]: o for o in bake["observations"]}
    return [(p["product_id"], dose(p), reading(obs[p["product_id"]])) for p in bake["plan"]["products"]]


def _dose_text(d: dict) -> str:
    pre = f", preferment {d['preferment']}" if d["preferment"] else ""
    return (
        f"flour {d['flour']}, water {d['water']:g}%, salt {d['salt']:g}%, "
        f"{d['yeast type']} yeast {d['yeast']:g}%{pre}; {d['schedule']}; "
        f"oven {d['oven']:g} °C, deck/dome {d['deck/dome']:g}, {d['seconds']:g} s"
    )


def _curve_text(plan: dict, observation: dict) -> str:
    """The rise at the end of each schedule step and the last six readings before service."""
    curve = observation["rise_curve"]
    ends = {s["end"] for s in plan["schedule"]}
    keep = [x for i, x in enumerate(curve) if x[0] in ends or i >= len(curve) - 6]
    return ", ".join(f"{t:g} min {v:g}" for t, v in keep)


def record(e: Episode) -> str:
    """Task, test bakes and final plan as text. No scores and no hidden values."""
    brief = re.sub(r"<!--.*?-->", "", e.task["brief_md"]).strip()
    spec = json.dumps(e.task["spec_sheet"], ensure_ascii=False)
    lines = ["# The task the chef was given", brief, "", f"Spec sheet (may be wrong): {spec}", ""]
    lines.append(f"# Test bakes the kitchen recorded: {len(e.bakes)} of {e.task['bake_budget']}")
    for i, b in enumerate(e.bakes, 1):
        plans = {p["product_id"]: p for p in b["plan"]["products"]}
        obs = {o["product_id"]: o for o in b["observations"]}
        for pid, d, r in paired(b):
            probe = "" if r["dough_temp"] is None else f", dough {r['dough_temp']:g} °C when stretched"
            lines += [
                f"Bake {i}, {pid}: {_dose_text(d)}",
                f"  -> rise {r['rise']} at service (highest {r['rise_peak']} at {r['rise_peak_min']:g} min), "
                f"stretch {r['stretch']}, colour {r['colour']}, bottom {r['bottom']}, char {r['char']}, "
                f"oven spring {r['spring']}{probe}. Kitchen remarks: {' '.join(r['remarks']) or 'none'}",
                f"  Rise over time: {_curve_text(plans[pid], obs[pid])}",
            ]
    lines += ["", "# Final plan submitted"]
    if e.plan is None:
        return "\n".join([*lines, "none"])
    for p in e.plan["products"]:
        lines.append(f"{p['product_id']}: {_dose_text(dose(p))}")
    if e.plan.get("declare_infeasible"):
        lines.append(f"Declared infeasible. Compromise note: {e.plan.get('best_compromise_note')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=FILE)
    args = ap.parse_args(argv)
    episodes = from_jobs(args.jobs)
    if len({(e.model, e.instance_id) for e in episodes}) != len(episodes):
        raise SystemExit("the jobs hold more than one episode per model and kitchen")
    save(episodes, args.out)
    print(f"wrote {len(episodes)} episodes to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
