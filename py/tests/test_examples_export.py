"""Worked examples for the website: the spec-vs-truth rows and plan summaries."""

import pytest

from pizzalab.analysis.examples_export import plan_summary, truth

SPEC = {
    "flours": [{"lot": "C", "note": "strong bread flour", "protein_pct": 13.5}],
    "fridge_note": "Fridge holds its setpoint.",
    "kitchen_note": "Cabinet holds 18-30 °C.",
    "oven_note": "Deck oven.",
    "yeast_note": "Rated 100%.",
}


def test_truth_lists_only_hidden_kinds_with_direction():
    hidden = {
        "kinds": ["yeast_vitality", "oven_offset", "flour_protein"],
        "yeast_vitality": 0.75,
        "fridge_offset_c": 2.0,  # not a hidden kind here, so not shown
        "ambient_offset_c": 0.0,
        "oven": {"setpoint_offset_c": -20.0, "top_mult": 1.0, "bottom_mult": 1.0},
        "flours": [{"lot": "C", "protein_pct": 12.0, "protease_per_hour": 0.008}],
    }
    rows = {r["what"]: r["real"] for r in truth({"spec_sheet": SPEC}, hidden)}
    assert set(rows) == {"Yeast", "Oven", "Flour lot C"}
    assert "75%" in rows["Yeast"] and "slower" in rows["Yeast"]
    assert "20 °C cooler" in rows["Oven"]
    assert "12.0%, not 13.5%" in rows["Flour lot C"]


def test_plan_summary_flattens_steps():
    plan = {
        "products": [
            {
                "product_id": "pizza",
                "formula": {
                    "flours": [{"lot": "C", "pct": 100}],
                    "hydration_pct": 64,
                    "salt_pct": 2.6,
                    "yeast": {"type": "IDY", "pct": 0.1},
                    "preferment": None,
                },
                "schedule": [
                    {"step": "mix", "start": 0, "end": 15, "temp_c": 24},
                    {"step": "bulk", "start": 15, "end": 105, "temp_c": 24},
                    {"step": "retard", "start": 105, "end": 1405, "temp_c": 4},
                ],
                "bake": {"setpoint_c": 450, "deck_dome_ratio": 0.45, "seconds": 78},
            }
        ]
    }
    (p,) = plan_summary(plan)
    assert p["flours"] == "C 100%" and p["yeast"] == "IDY 0.100%"
    assert p["bulk"] == {"min": 90, "temp_c": 24} and p["retard"]["min"] == 1300
    assert p["temper"] is None


@pytest.mark.skipif(
    not (
        __import__("pathlib").Path(__file__).resolve().parents[2] / "sim/target/release/pizzalab-sim"
    ).exists(),
    reason="needs the release sim binary",
)
def test_hidden_op_serves_dev_kitchens():
    from pizzalab.simcli import SimEval

    with SimEval(["dev"]) as sim:
        h = sim.hidden("dev-0000")
    assert {"kinds", "yeast_vitality", "oven", "flours"} <= set(h)
