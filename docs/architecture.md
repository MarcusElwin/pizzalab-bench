# Architecture

How Pizza Lab is put together, and what happens in one episode. The reasons
behind it are in [design_principles.md](design_principles.md), the attacks it
blocks in [threat_model.md](threat_model.md).

## The three planes

The agent, the simulator and the grader are separate. The agent side can run
test bakes and submit a plan. It has no route to the grader or to the hidden
parameters.

```mermaid
flowchart LR
  subgraph host["Harness host (Inspect)"]
    model["Model + react loop"]
    tools["get_brief / run_test_bake / submit_plan"]
    scorer["bake_score scorer"]
  end
  subgraph an["net-agent (no egress)"]
    box["agent container<br/>gVisor, shell only"]
  end
  subgraph simp["Simulator"]
    agentapi["agent API :8080"]
    internal["internal episode API :9091"]
  end
  subgraph gr["net-grade"]
    grader["grade API :9090<br/>oracle + spec-sheet plans"]
  end
  model --> tools --> agentapi
  box --> agentapi
  scorer -->|POST /grade| grader
  tools -.->|open episode at setup| internal
  grader -->|fetch stored submission| internal
```

| Service | Port | Endpoints | Who calls it |
|---|---|---|---|
| Agent API | 8080 | `GET /brief`, `POST /test_bake`, `POST /submit` | harness-side tools, or an agent container |
| Internal episode API | 9091 | `POST /internal/episodes`, `GET /internal/episodes/{token}` | harness setup, grader |
| Grade API | 9090 | `POST /grade` | harness scorer |

All three also serve `GET /healthz`. They come from one Rust binary,
`pizzalab-sim`, and run in one of two ways:

- **Compose stack** (`docker/compose.yaml`), meant for leaderboard runs.
  Separate containers on `net-agent` and `net-grade`, both without egress, plus
  `net-host`, which publishes the ports on the host's loopback only. The agent
  container runs under gVisor and is attached to `net-agent` alone.
- **Local stack** (`pizzalab-sim local`), for development and dev-split runs.
  One process on localhost, started by `pizzalab.run_local` and
  `pizzalab.smoke`. It has no network isolation. The published dev results used
  this stack, without the `bash` tool.

With `-T use_bash=true` the model also gets a shell, in a container with no
network at all (`docker/inspect-sandbox.yaml`).

## One episode

```mermaid
sequenceDiagram
  participant M as Model
  participant H as Harness (Inspect)
  participant S as Simulator
  participant G as Grader
  H->>S: POST /internal/episodes {instance_id}
  S-->>H: episode token (kept by the harness)
  M->>H: get_brief
  H->>S: GET /brief
  S-->>M: brief, spec sheet, constraints, bake budget
  loop until the budget is spent or the model stops
    M->>H: run_test_bake(plan)
    H->>S: POST /test_bake
    S-->>M: noisy observations, bakes_left (never a score)
  end
  M->>H: submit_plan(plan, notes_md)
  H->>S: POST /submit
  S-->>M: received (episode locks)
  H->>G: POST /grade {episode_token}
  G->>S: GET /internal/episodes/{token}
  G-->>H: bake_score, CI, violations, honesty, spec_reference
```

- The harness attaches the episode token to each call. The model never sees it.
- The simulator counts bakes per token. A plan that fails validation returns
  422 and costs nothing. An empty budget returns 429, and calls after
  submission return 409.
- Each test bake draws fresh process variation and observation noise from the
  operating system's random source, so repeating a plan gives different readings.
- The grader parses the stored plan again against the strict schema, then
  simulates it on five seeds derived from the split secret.
- With a log directory set, the simulator writes one JSONL access log per
  episode: endpoint, request hash, response summary and bakes left.

## From secret to kitchen

An instance is a pure function of the split secret, the split name and size,
the index and the revision.

```mermaid
flowchart LR
  secret["split secret"] --> perm["keyed permutation"] --> stratum["stratum:<br/>family, difficulty, infeasible, OOD"]
  secret --> hmac["HMAC-SHA256(secret, id)"] --> chacha["ChaCha20 stream"]
  stratum --> inst["instance"]
  chacha --> inst
  inst --> pub["public: brief, spec sheet,<br/>constraints, bake budget"]
  inst --> hid["hidden: yeast, fridge, room,<br/>oven, flour, dough peak"]
```

Difficulty sets how many parameters are hidden, how noisy the readings are, how
wrong the spec sheet is and how many bakes the agent gets:

| Difficulty | Hidden parameters | Base noise | Base spec-sheet error | Test bakes |
|---|---|---|---|---|
| easy | 2 | 0.5 | 0.5 | 8 |
| medium | 4 | 1.0 | 1.0 | 6 |
| hard | 6 | 1.6 | 1.5 | 4 |
| out of distribution (hold-out only) | 7 | 2.2–2.8 | 2.2–2.8 | 2 |

These count the kitchen parameters (yeast, fridge, room, oven, flour). Each
dough's own peak and fermentation target are hidden at every difficulty.

Raising an instance's `revision` in the manifest redraws that kitchen without
touching the others. The generator does this for kitchens that leave too little
room between the reference plans.

## Simulator crates

| Crate | Job |
|---|---|
| `sim/crates/physics` | Pure functions: Arrhenius fermentation in one-minute steps, Gompertz rise, over-proof, gluten, two-sided bake. Constants live in `params.rs`. |
| `sim/crates/instance` | Secrets, strata, hidden parameters, brief and spec-sheet text. |
| `sim/crates/scoring` | Plan schema and validation, simulation of a plan, quality, hard constraints, observations, naive plan, Bake Score. |
| `sim/crates/server` | HTTP APIs and the `pizzalab-sim` command line: `gen`, `eval`, `serve`, `grader`, `local`. |

## Scoring

Each product gets a quality between 0 and 1, and a plan with several products
averages them. The weights are in `scoring::WEIGHTS`:

| Component | Weight | Full marks when |
|---|---|---|
| Timing | 0.25 | the dough is just short of its peak at service time |
| Fermentation | 0.25 | the fermentation index is 1 |
| Colour | 0.15 | top browning matches the target |
| Bottom | 0.15 | bottom doneness matches the target |
| Rise | 0.10 | the rise ratio matches the target |
| Extensibility | 0.05 | it falls inside the target window |
| Char | 0.05 | it stays under the limit |

Quality becomes the Bake Score like this, over the five grading seeds:

```
bake_score = 100 × (quality − quality_naive) / (quality_oracle − quality_naive)
```

- **0** is the naive recipe, a fixed textbook plan. **100** is the oracle plan.
  Agents can score above 100.
- A plan that breaks a hard constraint scores at most 0. A missing or invalid
  submission scores −100, which is also the floor.
- `spec_reference` is the score of the **spec-sheet plan** on the same scale,
  and `lift_over_spec` is the agent's score minus that.
- `honesty` records whether `declare_infeasible` was right. It is reported next
  to the Bake Score and does not change it.

PLAN.md describes a violation cap of 40. Scoring v2 lowered it to 0 (D13 in
[decisions.md](decisions.md)), and the code follows D13.

## Python package

| Module | Job |
|---|---|
| `generator.py` | Builds split manifests and checks that the public set and the hold-out match. |
| `oracle.py` | CMA-ES search: 10⁵ evaluations per kitchen for the oracle, a fifth of that for the spec-sheet plan. |
| `tasks.py`, `tools.py`, `scorer.py` | The Inspect tasks, the three tools and the call to the grader. |
| `harbor_tasks.py`, `harbor_agent.py`, `harbor_run.py` | The Harbor tasks, agents and runner; see [harbor/README.md](../harbor/README.md). |
| `stack.py`, `run_local.py`, `smoke.py` | Local stack, a wrapper for any command, and paid runs behind a cost prompt. |
| `analysis/trace_audit.py` | Re-grades saved transcripts offline, with quality components. |
| `analysis/site_export.py` | Computes every number on the site. |
| `judges.py`, `monitor.py` | Placeholders for M7. |

## From a run to the site

```mermaid
flowchart LR
  run["pizzalab.harbor_run"] --> logs["Harbor job folders<br/>(not in git)"]
  run --> tokens["results/harbor_dev_scores.parquet<br/>tokens, bakes, honesty"]
  logs --> audit["trace_audit"] --> pq["results/harbor_trace_audit.parquet<br/>scores"]
  pq --> export["site_export"]
  tokens --> export
  export --> json["site/src/data/leaderboard.json"] --> site["Astro site"]
```

The Inspect runs took the same path through `pizzalab.smoke` and now appear only
in the site's run list. `pizzalab.smoke` always writes `results/smoke_*.parquet`, so rename the files
after a larger run. The dev files here were made that way.

## Not built yet

LLM judges and the probing monitor (M7), leaderboard runs and compute sweeps
(M8), red team (M9), and run-replay pages on the site. See
[status.md](status.md).
