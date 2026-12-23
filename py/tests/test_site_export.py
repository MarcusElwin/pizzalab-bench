"""The site's numbers come straight from results/*.parquet."""

import pandas as pd

from pizzalab.analysis.site_export import AUDIT, INSPECT_AUDIT, RESULTS, RUNS, build


def test_site_numbers_trace_to_parquet():
    data = build()
    audit = pd.read_parquet(RESULTS / AUDIT)
    fin = audit[(audit.stage == "final") & ~audit.stale]
    for m in data["models"]:
        rows = fin[fin.model == m["id"]].dropna(subset=["score"])
        assert m["episodes"] == len(rows)
        assert m["bake_score"] == round(rows.score.mean(), 1)
        assert m["ci_low"] <= m["bake_score"] <= m["ci_high"]
        assert m["spec_reference"] == round(rows.spec_reference.mean(), 1)
    spec = next(r for r in data["references"] if r["id"] == "spec_sheet")
    # the reference line is averaged over the same kitchens as the models
    assert spec["bake_score"] == data["models"][0]["spec_reference"]
    assert not set(data["excluded"]) & {e["instance_id"] for e in data["episodes"]}
    assert data["canary"].startswith("PIZZALAB-CANARY-")
    assert data["bench"] == "pizzalab-bench" and data["version"]
    assert any(m["pareto"] for m in data["models"])
    for m in data["models"]:
        rows = fin[fin.model == m["id"]].dropna(subset=["score"])
        assert m["vs_spec"] == round(rows.lift_over_spec.mean(), 1)
        assert m["vs_spec_ci_low"] <= m["vs_spec"] <= m["vs_spec_ci_high"]


def test_site_audit_agrees_with_the_harbor_verifier():
    audit = pd.read_parquet(RESULTS / AUDIT)
    live = pd.read_parquet(RESULTS / RUNS)
    both = audit[audit.stage == "final"].merge(live, on=["model", "instance_id"])
    assert len(both) == len(live) == 600
    assert (both.score - both.bake_score).abs().max() < 1e-9


def test_sweep_numbers_trace_to_the_episodes():
    sweep = build()["sweep"]
    d = pd.read_parquet(RESULTS / "sweep_dev_scores.parquet")
    d = d[(d.experiment == "grid") & (d.model == "openai/gpt-6-luna")]
    assert len(sweep["by_bakes"]) == 2 * 3 * 6
    for r in sweep["by_bakes"]:
        if r["model"] == "GPT-6 Luna":
            cell = d[(d.effort == r["effort"]) & (d.bake_budget == r["x"])]
            assert len(cell) == sweep["kitchens"] and r["mean"] == round(cell.bake_score.mean(), 1)


def test_run_log_keeps_harnesses_apart():
    runs = {(r["run"], r["model"]): r for r in build()["runs"]}
    old = pd.read_parquet(RESULTS / INSPECT_AUDIT)
    old = old[(old.stage == "final") & ~old.stale]
    m = "openai/gpt-6-luna"
    assert runs["dev", m]["harness"] == "Harbor" and runs["dev-inspect", m]["harness"] == "Inspect"
    assert runs["dev-inspect", m]["score"] == round(old[old.model == m].score.mean(), 1)


def test_split_rows_from_a_live_graded_file():
    from pizzalab.analysis.site_export import split_rows

    df = pd.DataFrame(
        {
            "model": ["openai/gpt-6-luna"] * 3 + ["anthropic/claude-haiku-5-5"] * 3,
            "instance_id": ["h-1", "h-2", "h-3"] * 2,
            "family": ["dough_design", "oven_tuning", "oven_tuning"] * 2,
            "bake_score": [60.0, 40.0, 0.0, 80.0, 70.0, 50.0],
            "spec_reference": [50.0, 50.0, 30.0] * 2,
            "bakes_used": [3, 4, 5, 6, 6, 6],
            "violations": [0, 0, 1, 0, 0, 0],
            "honesty_correct": [True, True, False, True, True, True],
            "infeasible": [False, False, True] * 2,
            "input_tokens": [40_000] * 6,
            "output_tokens": [8_000] * 6,
        }
    )
    df["lift_over_spec"] = df.bake_score - df.spec_reference
    rows = split_rows(df, public_detail=False)
    assert [r["rank"] for r in rows] == [1, 2]
    assert rows[0]["id"] == "anthropic/claude-haiku-5-5" and rows[0]["bake_score"] == 66.7
    assert rows[1]["violations"] == 1 and rows[1]["infeasible_declared"] == 0
    # the hold-out publishes aggregates only
    assert all("by_family" not in r for r in rows)
    assert "by_family" in split_rows(df, public_detail=True)[0]


def test_unrun_splits_are_empty_not_placeholders():
    data = build()
    by_id = {s["id"]: s for s in data["splits"]}
    assert by_id["dev"]["status"] == "run"
    assert set(by_id) == {"dev", "private-holdout"} and by_id["dev"]["name"] == "Public"
    s = by_id["private-holdout"]
    if s["status"] == "not_run":
        assert s["models"] == [] and s["kitchens"] == 0


def test_paid_cost_uses_billed_cost_and_list_cost_ignores_caching():
    import pytest

    from pizzalab.analysis.site_export import usd_list, usd_paid

    m = "anthropic/claude-haiku-5-5"  # list price 0.10 in / 0.50 out per 1M
    g = pd.DataFrame({"input_tokens": [1_000_000], "cache_read_tokens": [800_000], "output_tokens": [0]})
    assert usd_list(g, m).iloc[0] == pytest.approx(0.10)
    # no billed cost recorded: cached reads at a tenth of the input price
    assert usd_paid(g, m).iloc[0] == pytest.approx(0.02 + 0.008)
    assert usd_paid(g.assign(cost_usd=[0.031]), m).iloc[0] == pytest.approx(0.031)
