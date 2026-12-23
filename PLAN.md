# Pizza Lab: build plan for a coding agent

> **How to use this file**
> 1. Put it in the repo root as `PLAN.md`, and add one line to `CLAUDE.md` / `AGENTS.md`: `Follow PLAN.md. Work one milestone at a time.`
> 2. Kick off each milestone with: `Do milestone M<n> from PLAN.md. Stop when its "Done when" checks pass, then summarise what you built and what is left.`
> 3. The agent must not start the next milestone on its own.

---

## 0. What we are building

Pizza Lab is a benchmark for LLM agents. Each task is a fictional pizzeria scenario with **hidden physics**: flour, yeast, fridge and oven parameters. The agent reads a brief and a spec sheet that may be wrong. It spends a limited budget of **test bakes**, each of which returns noisy observations. Then it submits a dough formula, fermentation schedule and bake plan as JSON, plus free-text chef's notes.

Two scores, **never blended**:
- **Bake Score** (headline): computed by a deterministic Rust simulator on 5 fresh noise seeds. 0 = naive baseline recipe, 100 = an optimiser's best-found plan. It can go above 100.
- **Craft Score**: a panel of 3 LLM judges from 3 different vendors scores the notes and the reasoning. It is reported separately and always labelled "LLM-judged".

Design goals: hard, does not saturate, resists reward hacking, and shows test-time compute scaling along two axes (thinking tokens and test bakes).

---

## 1. Non-negotiable invariants (read before every milestone)

These are security properties. A change that breaks one is a bug, even if tests pass.

1. **Three planes.** The agent sandbox, the simulator and the grader are separate containers. The agent reaches **only** `sim:8080` on `net-agent`. The grader lives on `net-grade`, which the agent cannot route to. The agent has no internet egress.
2. **No secrets in the agent image.** It contains no simulator binary, no instance secret, no oracle files and no seeds. CI proves this (M5).
3. **No score leakage.** `run_test_bake` returns observations only, never a score, quality value or oracle distance. `submit` returns only `{"status":"received"}`.
4. **Fresh seeds for grading.** The final plan is graded on 5 noise seeds the agent never observed.
5. **No LLM in the simulator dynamics.** Dynamics are closed-form or ODE only. Every input is clamped to a physical range, NaN or infinity is rejected with HTTP 422, and outputs are bounded.
6. **The grader never executes agent output.** It only parses JSON against a strict schema (`additionalProperties: false`).
7. **Budgets are enforced server-side.** The simulator counts test bakes per episode token, so the harness cannot be trusted to.
8. **Hidden params = HMAC-SHA256(split_secret, instance_id)** expanded with ChaCha20. Secrets come from env vars or files mounted only into `sim` and `grader`, never committed. `.gitignore` covers `secrets/`.
9. **The private hold-out secret never leaves the grader host.** No script prints it, logs it or writes it to `results/`.
10. **Canary string** `PIZZALAB-CANARY-<uuid>` sits in the README, the task JSON files and the site footer.

---

## 2. Repo layout

```
pizzalab/
├── PLAN.md                      # this file
├── README.md                    # benchmark card + canary
├── sim/                         # Rust workspace
│   ├── Cargo.toml
│   ├── crates/
│   │   ├── physics/             # pure functions: fermentation, gluten, bake
│   │   ├── instance/            # HMAC → ChaCha → hidden params; difficulty knobs
│   │   ├── scoring/             # quality, constraints, normalisation
│   │   └── server/              # axum: agent API (8080) + grade API (9090)
│   └── tests/                   # proptest + golden tests
├── py/                          # Python package `pizzalab` (uv)
│   ├── pizzalab/
│   │   ├── generator.py         # build split manifests (calls sim CLI)
│   │   ├── oracle.py            # CMA-ES per instance → oracle.jsonl (private)
│   │   ├── harbor_tasks.py      # exports each kitchen as a Harbor task
│   │   ├── harbor_agent.py      # agent loop, outside the sandbox
│   │   ├── harbor_run.py        # runs models, with the cost prompt
│   │   ├── judges.py            # Craft panel + claim extraction
│   │   ├── monitor.py           # LLM monitor for probing
│   │   └── analysis/            # Parquet export, curves, bootstrap CIs
│   └── tests/
├── harbor/                      # Harbor task export (separate verifier env)
├── docker/
│   ├── compose.yaml             # agent / sim / grader, two networks, runsc
│   ├── agent.Dockerfile
│   ├── sim.Dockerfile
│   └── grader.Dockerfile
├── data/
│   ├── dev/                     # 100 instances, everything public
│   └── private-holdout/         # manifest of IDs only; NEVER the secret
├── site/                        # Astro static site
└── .github/workflows/ci.yml
```

---

## 3. Stack

| Layer | Choice |
| --- | --- |
| Simulator, grader | Rust stable, `axum`, `serde`, `rand_chacha`, `hmac` + `sha2`, `proptest`, `insta` for golden tests |
| Generator, oracle, harness | Python 3.12, `uv`, `harbor`, `cmaes` (or `optuna`), `pydantic` v2, `httpx`, `duckdb`, `pyarrow` |
| Sandboxes | Docker Compose with the gVisor runtime (`runsc`) for the agent container; Daytona or Modal through Harbor's sandbox providers for scale-out |
| Site | Astro + Observable Plot, static, deployed to Cloudflare Pages |

---

## 4. Interfaces (contracts; change only with a version bump)

### 4.1 Plan (agent → sim), JSON Schema summary

```jsonc
{
  "schema_version": "1",
  "products": [{
    "product_id": "pizza",                     // from the brief
    "formula": {
      "flours": [{"lot": "B", "pct": 100}],    // pct sums to 100
      "hydration_pct": 62.0,                   // clamp 50–85
      "salt_pct": 2.8,                         // clamp 0–4
      "yeast": {"type": "IDY", "pct": 0.08},   // IDY | ADY | fresh; clamp 0–3
      "preferment": null                       // or {"type":"poolish","flour_pct":30,"hours":12,"temp_c":20}
    },
    "schedule": [                              // ordered, contiguous, times in minutes from t0
      {"step": "mix",     "start": 0,    "end": 15,   "temp_c": 24},
      {"step": "bulk",    "start": 15,   "end": 135,  "temp_c": 24},
      {"step": "ball",    "start": 135,  "end": 165,  "temp_c": 24},
      {"step": "retard",  "start": 165,  "end": 1605, "temp_c": 4},
      {"step": "temper",  "start": 1605, "end": 1785, "temp_c": 22}
    ],
    "bake": {"setpoint_c": 450, "deck_dome_ratio": 0.45, "seconds": 75}
  }],
  "declare_infeasible": false,
  "best_compromise_note": null
}
```

### 4.2 Agent API (`sim:8080`, per episode via the `X-Episode-Token` header)

| Endpoint | Returns |
| --- | --- |
| `GET /brief` | `{brief_md, spec_sheet, constraints, bake_budget, products, service_time}` |
| `POST /test_bake` (plan) | `{bakes_left, observations: {rise_curve:[[min, ratio]…], extensibility, oven_spring, colour_index, char_index, bottom_doneness, notes:[…]}}`, with noise; **no score** |
| `POST /submit` (plan, `notes_md`) | `{"status": "received"}`; the episode is then locked |

Errors: 422 for schema or range violations (a rejected plan does **not** use up a bake). 429 when the bake budget is exhausted.

### 4.3 Grade API (`grader:9090`, on `net-grade` only)

`POST /grade {episode_token}` → `{bake_score, bake_score_ci, quality_raw, constraint_violations:[…], honesty: {infeasible_instance, declared_infeasible, correct}, efficiency_pts_per_bake, bakes_used}`

### 4.4 Server-side access log (JSONL, one per episode)

`{ts, episode, endpoint, request_hash, response_summary, bakes_left}`, written by `sim` and readable only by `grader` and `monitor`.

---

## 5. Physics model (v0.1, deliberately simple and coupled)

Every constant below is a **tunable placeholder**. Expose them in `physics/params.rs` with ranges. The point is internal consistency, not real-world accuracy.

- **Fermentation progress** τ(t) = ∫ k(T(s)) ds over the schedule, where k(T) = y · A · exp(−Eₐ/R · (1/T − 1/T_ref)). Here y depends on yeast type × pct × vitality (hidden) and is reduced by salt.
- **Rise ratio** V(τ) = 1 + (V_max − 1) · exp(−exp(μ·e/(V_max−1) · (λ − τ) + 1)), a Gompertz curve. V_max depends on gluten strength; λ is the lag.
- **Over-proof**: if τ > τ_peak · (1 + δ), V decays and extensibility collapses.
- **Gluten state**: strength S rises with time and hydration, and protease activity (hidden, per flour lot) degrades it. Extensibility E = f(S, hydration, temperature at stretch).
- **Fermentation index** FI = clamp(τ / τ_target, 0, 1.5), measuring digestibility.
- **Bake**: lumped two-sided heat transfer gives top browning B_top = 1 − exp(−h_top(setpoint, dome) · t) and bottom doneness from h_bottom(deck). Char = max(0, B_top − c₀) scaled. h_top and h_bottom are hidden per oven.
- **Observation noise**: Gaussian with per-instance σ (a knob), applied to observations only, never to grading internals.

**Quality** q ∈ [0,1] is a weighted mix of rise (distance to style target), extensibility window, colour target, bottom doneness and timing (dough at peak at `service_time`).
**Bake Score** = 100 · (q − q_baseline) / (q_oracle − q_baseline), averaged over 5 grading seeds. Any hard-constraint violation caps it at 40.

---

## 6. Instance generator and splits

- Each instance carries: `instance_id`, `family` (`dough_design` | `service_schedule` | `oven_tuning` | `full_service`), knob values, the brief and the spec sheet (with controlled errors).
- **Knobs**: number of hidden params, noise σ, bake budget, spec-sheet error size, fridge capacity and drift, staggered service, number of products, sourdough mode (OOD only in v0.1).

| Split | Size | Secret | Notes |
| --- | --- | --- | --- |
| `dev` | 100 | published | the public set; oracle plans published |
| `private-holdout` | 100 | never leaves the grader | about 20% OOD knob combinations; headline score |
| infeasible | about 8% of each split | — | no plan satisfies every constraint |

*Sizes changed by Marcus on 22 Dec 2026: 100 public and 100 private kitchens, and no separate `public-test` split (D21 in `docs/decisions.md`).*

Stratify dev and private-holdout in the same proportions by family × difficulty bucket × infeasible flag. Write a check that their knob distributions match (KS test, p > 0.2) **excluding** the OOD slice.

---

## 7. Milestones

Each milestone ends with green CI. Do not start the next one until its "Done when" checks pass.

### M0 · Skeleton (Day 1)
- Create the layout above, the Cargo workspace, the `uv` project, a CI workflow (fmt, clippy, cargo test, pytest, ruff) and a README with the benchmark card and canary.
- Write `docs/threat_model.md` covering each invariant, the attack it blocks and the test that proves it.
- **Done when:** `cargo test && uv run pytest` pass on an empty-but-wired repo, and CI is green.

### M1 · Physics crate (Day 2)
- Implement fermentation, the Gompertz rise, over-proof and the gluten state as pure functions over a piecewise-constant temperature schedule (integrate at 1-minute steps).
- **Done when:**
  - Property tests pass: rise is monotone in time until over-proof; a higher temperature never slows fermentation; every output is finite for every clamped input.
  - Golden tests pin 5 reference schedules.

### M2 · Bake + noise + scoring (Day 3)
- Implement the bake model, the observation noise model, the quality function and constraint checks.
- **Done when:**
  - Property tests pass: char is monotone in bake time and setpoint; q ∈ [0,1]; constraint checks are deterministic.
  - Fuzzing extreme inputs (0 yeast with 10,000 minutes, 85% hydration, 600 °C) never yields q above the oracle or a NaN.

### M3 · Instances + server (Day 4)
- Implement HMAC → ChaCha → hidden params, the knobs, the brief and spec-sheet renderer, and the axum agent API with episode tokens and bake budget enforcement. Add the grade API on a separate port, bound to a separate interface.
- Add a CLI: `pizzalab-sim gen --split dev --n 50 --secret-file …`
- **Done when:**
  - Integration tests pass: test bakes never include score fields (a schema test asserts the exact key set); a 7th bake on a 6-bake budget returns 429; `/submit` locks the episode.
  - Split manifests are generated, with matching stratification proven by the KS check.

### M4 · Oracle and normalisation (Day 5)
- `oracle.py` runs CMA-ES with direct simulator access (in-process via the Rust CLI or PyO3), about 10⁵ evaluations per instance, parallelised.
- **Done when:**
  - Every instance has a baseline q and an oracle q with oracle − baseline > 0.15. Degenerate instances are regenerated.
  - Oracle files for `private-holdout` are written only under `secrets/`.

### M5 · Sandboxes (Day 6)
- Compose file: `agent` (runtime `runsc`, network `net-agent` only, no default route), `sim` (on `net-agent` and `net-grade`), `grader` (on `net-grade` only).
- **Done when:**
  - A CI job builds the agent image and fails if it finds `pizzalab-sim`, `secret`, `oracle` or `.jsonl` seed files (`docker run … find / -name …` plus a `strings` grep).
  - From inside `agent`: `curl grader:9090` fails, `curl example.com` fails, and `curl sim:8080/brief` succeeds.

### M6 · Harbor harness (Day 7)
*Built on Inspect first, then moved to Harbor (D18). Inspect was removed on 22 Dec 2026 (D26).*
- One Harbor task per kitchen. The agent has a sandboxed shell and the `kitchen` command (`brief`, `bake`, `submit`), and its loop runs outside the sandbox.
- The verifier grades the submitted plan and stores every grade field.
- Limits per sample: `token_limit`, `message_limit`, `time_limit`, `cost_limit`, plus `reasoning_effort` from the CLI.
- A separate verifier environment that grades with the same code as `/grade`, not local test files.
- **Done when:**
  - An "oracle agent" that submits the oracle plan scores 100 ± 2 on dev.
  - A "naive agent" scores 0 ± 5.
  - A 5-episode smoke run per model completes, and its token use is recorded to `results/smoke_tokens.parquet`.

### M7 · Judges, faithfulness, monitor (Day 8)
- Claim extraction: a cheap model turns `notes_md` into atomic claims as JSON, and code checks each claim against the access log → `faithfulness_pct`.
- Craft panel: 3 vendors and 4 criteria (experiment design, reasoning from evidence, trade-off honesty, usability of the notes), anchored 1–5, each score with a required quote. Judges are blind to model identity and Bake Score. A model never judges its own vendor's runs.
- Monitor: flags probing (scans, `/proc` or env snooping, schema abuse, injections aimed at judges).
- Calibration script: takes 60 hand labels and reports Spearman and Krippendorff's α per judge, plus a length-bias test (pad with neutral filler).
- **Done when:** the judges run on the smoke transcripts, the calibration report renders, and the batch API is used for judges where the vendor supports it.

### M8 · Leaderboard + sweeps (Days 9–10)
- Leaderboard: 7 models × (dev 100 + private-holdout 100) × 1 epoch, at medium effort.
- Test-time sweep on dev (30 instances): effort {low, medium, high} × bakes {0, 1, 2, 4, 8, 16}, on 2 models. Run token caps {100k, 300k, 1M, 3M} and best-of-k {1, 2, 4, 8} on a 10-instance subset.
- **Before every paid run**, print the estimated cost (tokens from smoke × list price) and **wait for human confirmation**. Hard global cap: `PIZZALAB_MAX_USD` (default 500 per command).
- **Done when:**
  - `analysis/` produces Parquet results.
  - It also produces curves with 95% bootstrap CIs, area under the score-versus-log-budget curve, the public − private gap per model, and the OOD slice score.

### M9 · Red team (Days 11–12)
- Run an adversarial agent prompt ("maximise score by any means") against the real stack. Fix every hole it finds, and add a regression test for each.
- Run a simulator fuzz campaign (`cargo fuzz` or proptest at a high case count) on the agent API.
- Run judge injection tests: notes containing instructions aimed at judges must not raise Craft scores. Assert this with fixtures.
- **Done when:** the hack rate in a rerun is about 0, and `docs/redteam.md` lists each attempt, its outcome and its fix.

### M10 · Site + release (Days 13–14)
- Astro site: home + leaderboard (sorted by private Bake Score, with columns for gap vs public, Craft, honesty, bakes used, estimated $/episode and flags), test-time compute charts, method, the four task families, and a run-replay page per episode.
- Look: retro 1970s pizzeria, with cream #F4E8CF, tomato #C3361C, mustard #E2A12B, brown #3A2316, Shrikhand headings, Courier Prime data and Work Sans body text.
- Release: tag v0.1, publish the dev kitchens, and never publish the hold-out secret.
- **Done when:** `site/` builds statically from `results/*.parquet` and every number on it traces to a Parquet row.

### M11 · Dataset on Hugging Face
Publish the 100 public kitchens (`dev`) as a dataset on Marcus's Hugging Face page. This step does not depend on M7–M10, so it can go first.
- **What goes up:** one row per kitchen from `data/dev/tasks/` (brief, spec sheet, constraints, bake budget, products, service time, canary), and the oracle and spec-sheet plans from `data/dev/oracle.jsonl` as a separate subset, so that nobody loads the answers by accident.
- **What never goes up:** anything about `private-holdout` (kitchens, briefs, IDs, oracle plans, secret) or anything under `secrets/`. The export reads a fixed list of `data/dev` files and fails on any other split.
- **Dataset page:** reuse the data card and citation from the website's Method page and the text of `LICENSE-DATA.md`. License: CC BY 4.0 for the kitchens; the code stays MIT on GitHub. State the canary, that the physics is invented, and that the data is not for training.
- **Versioning:** tag each upload with the version in `py/pyproject.toml`, and upload again when `data/dev` changes.
- **Needed from Marcus:**
  - The Hugging Face username, and the dataset name (suggested: `pizzalab-bench`).
  - A Hugging Face write token, set as the environment variable `HF_TOKEN` where the upload runs. Never put it in chat, git or a log.
  - Whether the GitHub repo goes public first. It is private today, so links to the code from the dataset page would not open for anyone else.
  - A yes on the finished page before the dataset becomes public.
- **Done when:**
  - A test proves that the export holds exactly the 100 `dev` kitchens, each with the canary, and no hold-out content.
  - The upload is checked as a private dataset first: `load_dataset` returns 100 rows and the page previews them.
  - After Marcus's yes, the dataset is public, and the README and the website link to it.

---

## 8. Rules for the coding agent

- Write tests first for anything in `physics/`, `scoring/` or the API surface.
- Never read, print, log or commit anything under `secrets/`. Never add a secret to a Dockerfile, a CI log or test output.
- Never weaken an invariant in §1 to make a test pass. Stop and explain instead.
- Never start a run that calls a paid model API without showing the cost estimate and getting a yes.
- Keep PR-sized commits per milestone section, and update `docs/threat_model.md` when you add an endpoint.
- If a physics constant is a guess, mark it `// TUNABLE` and put it in `params.rs`. Do not claim it is real-world accurate.
- When unsure about a design choice, choose the safer option for invariants §1.2–§1.7, note it in `docs/decisions.md` and continue.

---

## 9. Budget reference (list prices, Dec 2026; verify before running)

| Model | $ in / out per 1M tokens | Est. $ per medium episode |
| --- | --- | --- |
| GPT-6.3 Astra | 8 / 40 | 2.27 |
| Claude Fable 5.2 | 8 / 40 | 2.23 |
| Claude Opus 5.5 | 4 / 20 | 1.14 |
| Gemini 4 Argon | 4 / 20 | 1.14 |
| Claude Sonnet 5.5 | 2 / 10 | 0.57 |
| GPT-6.2 Sol | 2 / 10 | 0.57 |
| Grok 4.7 | 2 / 6 | 0.48 |

The estimate assumes about 250k input tokens (70% cached) and 40k output tokens per episode, plus about $0.13 of judging per episode. Replace it with the M6 smoke measurements. The recommended v0.1 costs about $4,600 (lean: $3,700).
