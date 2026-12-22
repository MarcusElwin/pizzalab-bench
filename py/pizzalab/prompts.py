"""The plan format, as shown to the agent in every task."""

PLAN_FORMAT = """Plan JSON (all fields required unless marked optional; no extra fields allowed):
{
  "schema_version": "1",
  "products": [{
    "product_id": "<from the brief>",
    "formula": {
      "flours": [{"lot": "B", "pct": 100}],          // pct sums to 100
      "hydration_pct": 62.0,                          // 50-85
      "salt_pct": 2.8,                                // 0-4
      "yeast": {"type": "IDY", "pct": 0.08},          // IDY | ADY | fresh; 0-3
      "preferment": null                              // optional: {"type": "poolish"|"biga", "flour_pct": 30, "hours": 12, "temp_c": 20}
    },
    "schedule": [                                     // contiguous whole minutes from t0 = 0, first step is mix
      {"step": "mix",    "start": 0,    "end": 15,   "temp_c": 24},
      {"step": "bulk",   "start": 15,   "end": 135,  "temp_c": 24},
      {"step": "ball",   "start": 135,  "end": 165,  "temp_c": 24},
      {"step": "retard", "start": 165,  "end": 1605, "temp_c": 4},
      {"step": "temper", "start": 1605, "end": 1785, "temp_c": 22}
    ],                                                // last step ends at the product's service time
    "bake": {"setpoint_c": 450, "deck_dome_ratio": 0.45, "seconds": 75}
  }],
  "declare_infeasible": false,
  "best_compromise_note": null
}
A preferment ripens before t0 and is not part of the schedule. Plans that break
the schema or physical ranges are rejected without using a bake.
"""
