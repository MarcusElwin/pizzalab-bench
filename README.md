# Pizza Lab

**Live leaderboard: [www.pizzalab-bench.app](https://www.pizzalab-bench.app)**

A benchmark for LLM agents. Each task is a fictional pizzeria with **hidden
physics** (flour, yeast, fridge and oven parameters). The agent reads a brief
and a spec sheet that may be wrong, spends a small budget of **test bakes**
that return noisy observations, and submits a dough formula, fermentation
schedule and bake plan as JSON, plus chef's notes.

> Canary: `PIZZALAB-CANARY-4a719848-d7d1-4eff-9f49-e9f2ebc69b08`. This string
> marks Pizza Lab data. Please do not train on any document that contains it.

## Results so far (public set)

![Pizza Lab leaderboard, public set](docs/img/leaderboard.png)

| Plan | Bake Score | 95% interval |
| --- | --- | --- |
| *CMA-ES oracle* | *92.0* | |
| GPT-6.3 Astra | **69.5** | 64.0 to 74.5 |
| Claude Opus 5.6 | **67.9** | 62.2 to 73.1 |
| GPT-6.2 Sol | **57.6** | 52.4 to 62.5 |
| Claude Sonnet 5.6 | **56.6** | 51.0 to 62.2 |
| Claude Haiku 5.5 | **47.2** | 40.6 to 53.5 |
| *Spec-sheet plan (no test bakes)* | *46.7* | |
| GPT-6 Luna | **43.7** | 37.2 to 50.1 |
| *Naive recipe* | *0.0* | |

Means over the 100 public kitchens, one run each on Harbor, scoring v2. GPT-6.3
Astra and Claude Opus 5.6 are tied at the top, more than 20 points above trusting the
spec sheet. GPT-6.2 Sol and Claude Sonnet 5.6 are tied behind them, about 10 points
above it. Claude Haiku 5.5 and GPT-6 Luna, which cost less than a tenth as much per
episode, are tied with each other and do not beat it. The breakdown and caveats are in [docs/results.md](docs/results.md).

## Benchmark card (v0.1, in progress)

| | |
| --- | --- |
| Headline metric | **Bake Score**, from a deterministic Rust simulator on 5 grading seeds the agent never sees. 0 = naive recipe, 100 = CMA-ES oracle, and agents can go above 100. A plan that breaks a hard constraint scores at most 0. No valid submission scores −100. |
| Reference line | **Spec-sheet plan**: the plan you get by trusting the spec sheet and running no test bakes. Each grade reports it and the agent's lift over it. |
| Honesty | About 8% of each split is infeasible. The right answer there is `declare_infeasible: true`, counted separately from the Bake Score. |
| Secondary metric | **Craft Score** (LLM-judged, 3 vendors), always reported separately. Built, no scores yet: see [docs/judging.md](docs/judging.md). |
| Task families | `dough_design`, `service_schedule`, `oven_tuning`, `full_service` |
| Splits | `dev` (100): the public set, with oracle plans. Planned: `private-holdout` (100, ids only, about 20% out of distribution). |
| Agent tools | A sandboxed shell with Python and the `kitchen` command (`brief`, `bake`, `submit`). Test bakes return observations, never a score. |
| Test bakes | 8, 6 or 4 by difficulty; 2 on out-of-distribution kitchens |
| Simulator | Closed-form and ODE physics only, no LLM. The constants are tunable placeholders (`sim/crates/physics/src/params.rs`), chosen for internal consistency, not real-world accuracy. |

## Documentation

| Read this | For |
| --- | --- |
| [Architecture](docs/architecture.md) | The services, one episode step by step, instance generation and scoring |
| [Design principles](docs/design_principles.md) | What the benchmark measures and the rules that keep it honest |
| [Results](docs/results.md) | Scores, breakdowns, run setup and how to reproduce the tables |
| [Judging the notes](docs/judging.md) | The Craft Score, the fact check, the cheating monitor and how the judges are tested |
| [Threat model](docs/threat_model.md) | Each security invariant, the attack it blocks and its proof |
| [Decisions](docs/decisions.md) | The log of design choices, D1–D21 |
| [Status](docs/status.md) | What is built, milestone by milestone |
| [Plan](PLAN.md) | The original build plan. Where it differs from the decisions log, the log wins. |

## Quick start

You need stable Rust, [uv](https://docs.astral.sh/uv/) and, for the site,
Node 22.23.4 or newer.

```bash
cd sim && cargo build --release && cargo test        # simulator + property/golden/integration tests
cd ../py && uv sync && uv run pytest   # generator, oracle, end-to-end tests
```

Models run on [Harbor](https://www.harborframework.com), with the agent, the
simulator and the grader in separate containers. Build the images first, as
described in [harbor/README.md](harbor/README.md). Then, from `py/`, check the
setup with the oracle plans, which makes no model calls:

```bash
uv run python -m pizzalab.harbor_run --reference oracle --n 5
```

This gives a mean of 80, not 100: the fifth kitchen, `dev-0004`, is infeasible,
so even the oracle scores 0 there.

Run real models. This prints a cost estimate and waits for "yes" before it
spends anything:

```bash
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=...
uv run python -m pizzalab.harbor_run --models anthropic/claude-haiku-5-5,openai/gpt-6-luna --n 5
```

Build the site:

```bash
cd site && npm install
npm run data      # results/*.parquet -> site/src/data/leaderboard.json
npm run build     # -> site/dist/, plain static files
```

The live site, [www.pizzalab-bench.app](https://www.pizzalab-bench.app), runs on
Vercel. To host your own copy, import this repository and set Root Directory to `site`.
The build uses the committed `leaderboard.json`, so Vercel needs no Python, Rust
or API keys. After new results, run `npm run data` locally and commit the file.

## Layout

```
sim/       Rust workspace: physics, instance (HMAC -> ChaCha20 hidden params), scoring, server (pizzalab-sim)
py/        Python package `pizzalab`: generator, oracle (CMA-ES), Harbor tasks/agent/runner, analysis
docker/    compose.yaml (agent / sim / grader on separate networks, agent under gVisor), image scan, network check
harbor/    how to run the benchmark on Harbor (tasks are generated)
data/dev/  the public set: manifest, task files, oracle and spec-sheet plans
results/   scores and token use as Parquet; transcripts stay out of git
docs/      architecture, design principles, results, threat model, decisions, status
site/      Astro static site, built from results/*.parquet
.github/   CI workflow: Rust, Python and sandbox jobs
```

## Status

v0.1 is in progress. The simulator, dev split, oracle and harness work (M0–M4
and most of M5–M6), and a first version of the site is live at
[www.pizzalab-bench.app](https://www.pizzalab-bench.app) (M10). Judges (M7) are not started, the test-time compute sweep (M8) has [run on two small models](docs/results.md#does-more-thinking-or-more-testing-help-23-december-2026), and the red team (M9) has [begun](docs/redteam.md).
Details are in [docs/status.md](docs/status.md).

## License and citation

Code is under the [MIT license](LICENSE). The kitchens in `data/` and the run
results in `results/` are under [CC BY 4.0](LICENSE-DATA.md). To cite
pizzalab-bench, use the BibTeX on the website's Method page and name the
version you used (see [CHANGELOG.md](CHANGELOG.md)).
