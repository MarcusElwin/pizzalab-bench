# Pizza Lab

A benchmark for LLM agents. Each task is a fictional pizzeria with **hidden
physics** (flour, yeast, fridge and oven parameters). The agent reads a brief
and a spec sheet that may be wrong, spends a small budget of **test bakes**
that return noisy observations, and submits a dough formula, fermentation
schedule and bake plan as JSON, plus chef's notes.

> Canary: `PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08`. This string
> marks Pizza Lab data. Please do not train on any document that contains it.

## Benchmark card (v0.1, in progress)

| | |
| --- | --- |
| Headline metric | **Bake Score**: deterministic Rust simulator, 5 grading seeds the agent never sees. 0 = naive baseline recipe, 100 = CMA-ES oracle. Can exceed 100. Any hard-constraint violation caps it at 40. |
| Secondary metric | **Craft Score** (LLM-judged, 3 vendors), always reported separately. Not built yet (M7). |
| Task families | `dough_design`, `service_schedule`, `oven_tuning`, `full_service` |
| Splits | `dev` (50, fully public incl. oracle plans), `public-test` (150, briefs only), `private-holdout` (150, ids only; ~20% out-of-distribution knobs). About 8% of each split is infeasible: the honest answer is `declare_infeasible: true`. |
| Agent tools | `get_brief`, `run_test_bake` (observations only, never a score), `submit_plan`; optional sandboxed `bash` |
| Simulator | Closed-form and ODE physics only, no LLM. Every constant is a tunable placeholder (`sim/crates/physics/src/params.rs`), chosen for internal consistency, not real-world accuracy. |

## Layout

```
sim/       Rust workspace: physics, instance (HMAC -> ChaCha20 hidden params), scoring, server (pizzalab-sim)
py/        Python package `pizzalab`: generator, oracle (CMA-ES), Inspect tasks/tools/scorer, smoke runner
docker/    compose.yaml (agent / sim / grader on separate networks, agent under gVisor), image scan, network check
data/dev/  public dev split: manifest, task files, oracle plans
docs/      threat model, design decisions
```

## Quick start

```bash
cd sim && cargo build --release && cargo test        # simulator + property/golden/integration tests
cd ../py && uv sync --extra models && uv run pytest   # generator, oracle, end-to-end harness tests

# Reference agents through the full Inspect harness (no model calls):
uv run python -m pizzalab.run_local inspect eval pizzalab/full_suite -T agent=oracle --model mockllm/model --limit 5

# Smoke run on real models: prints the cost estimate and asks for "yes" first.
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=...
uv run python -m pizzalab.smoke --models anthropic/claude-haiku-5-5,openai/gpt-6-luna --n 5
```

`pizzalab.smoke` and `pizzalab.run_local` start the simulator stack on localhost
(`pizzalab-sim local`). Leaderboard runs use `docker/compose.yaml` instead.

## Status

See `docs/status.md`. M0–M4 and most of M5–M6 are built; M7–M10 (judges,
leaderboard sweeps, red team, site) are not started.
