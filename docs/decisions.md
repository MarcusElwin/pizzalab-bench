# Design decisions

Choices made where PLAN.md left room. Safer option for §1.2–§1.7 chosen when unsure.

- **D1. Dev secret is public.** The dev split is "everything public", so its secret is a fixed constant in the code (`instance::DEV_SECRET`). Every other split needs a secret file under `secrets/`, which is git-ignored. No public-test or hold-out data was generated in this repo yet: their secrets must be created and kept by the maintainer (`python -m pizzalab.generator --split public-test --n 150 --new-secret`).
- **D2. Harness-side tools.** `get_brief`, `run_test_bake` and `submit_plan` run in the Inspect harness and attach the episode token themselves. The model never sees the token, and the optional bash sandbox runs with `network_mode: none`. This is stricter than PLAN.md's "agent reaches sim:8080", which the compose stack still supports for other harnesses (e.g. Harbor).
- **D3. Internal episode API.** Episodes are created on a separate internal port (9091) bound to the grade and host networks only. The grader fetches the stored submission from it and holds the oracle plans and secrets itself.
- **D4. Grading seeds are process variation.** Observation noise only affects what the agent sees. Grading seeds perturb the kitchen (yeast vitality ±3%, room ±0.5 °C, fridge ±0.4 °C, oven ±5 °C, heat transfer ±2%), so the Bake Score rewards robust plans and has a real CI.
- **D5. Observations for multi-product instances** are a list, one entry per product (`product_id` added), instead of the single object in PLAN.md §4.2. Each entry has exactly the §4.2 keys. A dough-temperature probe is reported as a kitchen note, not a new key.
- **D6. Infeasibility** is built by a short service window, a low yeast cap and no preferment against a required fermentation index the warmest legal schedule cannot reach (with margin for process variation). Checked by `infeasible_instances_cannot_meet_min_fi`.
- **D7. No submission** scores the floor, −100, instead of 0, so failing to submit is worse than the naive baseline. Scores are clamped at −100.
- **D8. Oracle search space** uses a fixed mix 15 min / ball 30 min skeleton, IDY only and no preferment. Agents can beat it (scores above 100), which PLAN.md allows. Oracle budget: 10⁵ evaluations per instance on 4 training seeds (separate from grading seeds), CMA-ES with restarts, naive plan as a fallback candidate.
- **D9. OOD in v0.1** is extreme knob values (noise ×2.5, spec error ×2.5, fridge drift 4.5–6 °C, 2 bakes, 7 hidden params), not sourdough, which is not modelled yet.
- **D10. Stratified quantiles.** Continuous knobs are drawn on a low-discrepancy grid per stratum, identical for public-test and hold-out, so the KS check measures construction, not sampling luck.
- **D11. Fridge capacity** is per product (max retard minutes), not shared across products, in v0.1.
- **D12. gVisor in CI.** Hosted runners lack `runsc`; CI sets `AGENT_RUNTIME=runc`. Production runs keep the default `runsc`.
