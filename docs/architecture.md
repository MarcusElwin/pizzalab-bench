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
  subgraph host["Harbor process on the host"]
    model["Model + mini-swe-agent loop<br/>holds the API key"]
  end
  subgraph an["Agent container (no egress)"]
    box["shell, Python and<br/>the kitchen command"]
  end
  subgraph simp["Kitchen container"]
    agentapi["simulator, one episode<br/>agent API :8080"]
  end
  subgraph gr["Verifier container (starts after the agent)"]
    grader["grader<br/>oracle + spec-sheet plans"]
  end
  model -->|shell commands| box --> agentapi
  agentapi -->|episode.json| grader
```

The kitchen and the verifier run the same Rust binary, `pizzalab-sim`. It can
also serve the three planes over HTTP:

| Service | Port | Endpoints | Who calls it |
|---|---|---|---|
| Agent API | 8080 | `GET /brief`, `POST /test_bake`, `POST /submit` | the agent container |
| Internal episode API | 9091 | `POST /internal/episodes`, `GET /internal/episodes/{token}` | harness setup, grader |
| Grade API | 9090 | `POST /grade` | harness |

All three also serve `GET /healthz`. There are three ways to run it:

- **Harbor** (`pizzalab.harbor_run`), for every model run. The kitchen serves only
  the agent API, for one episode that is already open, so there is no token.
- **Compose stack** (`docker/compose.yaml`). Long-running containers on `net-agent`
  and `net-grade`, both without egress, plus `net-host`, which publishes the ports
  on the host's loopback only. The agent container runs under gVisor. CI uses it to
  check the network isolation.
- **Local stack** (`pizzalab-sim local`, `stack.py`). One process on localhost with
  no isolation, for the end-to-end tests.

## One episode

```mermaid
sequenceDiagram
  participant M as Model
  participant H as Harbor process
  participant A as Agent container
  participant K as Kitchen
  participant V as Verifier
  H->>K: start with one open episode
  M->>H: shell command
  H->>A: run it
  A->>K: kitchen brief
  K-->>M: brief, spec sheet, constraints, bake budget
  loop until the budget is spent or the model stops
    M->>A: kitchen bake plan.json
    A->>K: POST /test_bake
    K-->>M: noisy observations, bakes_left (never a score)
  end
  M->>A: kitchen submit plan.json notes.md
  A->>K: POST /submit
  K-->>M: received (episode locks)
  K->>V: episode.json, once the agent is gone
  V-->>H: bake_score, CI, violations, honesty, spec_reference
```

- The model loop runs outside the containers, so the API key never enters them.
- The simulator counts bakes per episode. A plan that fails validation returns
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
| `harbor_tasks.py`, `harbor_agent.py`, `harbor_run.py` | The Harbor tasks, agents and runner; see [harbor/README.md](../harbor/README.md). |
| `cost.py` | List prices and the estimate shown before a paid run. |
| `stack.py`, `client.py` | The local stack, for tests. |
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

The first runs, on 19 December, used Inspect. That code is gone (D26), and their
results now appear only in the site's run list.

## Not built yet

LLM judges and the probing monitor (M7), leaderboard runs on the private hold-out
(M8), the rest of the [red team](redteam.md) (M9), and run-replay pages on the site. See
[status.md](status.md).
