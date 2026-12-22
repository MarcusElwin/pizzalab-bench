"""The site's numbers come straight from results/*.parquet."""

import pandas as pd

from pizzalab.analysis.site_export import RESULTS, build


def test_site_numbers_trace_to_parquet():
    data = build()
    audit = pd.read_parquet(RESULTS / "trace_audit.parquet")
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
