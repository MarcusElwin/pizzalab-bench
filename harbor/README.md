# Harbor tasks

Each kitchen is one [Harbor](https://docs.harborframework.com) task with three
containers:

| Container | Holds | Can reach |
|---|---|---|
| `main` | the agent's shell and the `kitchen` command | the kitchen only |
| `kitchen` | the simulator, one pre-opened episode | nothing |
| verifier | the grader and the reference plans | nothing, and starts after the agent is gone |

The kitchen, not the agent, writes the episode record (`/state/episode.json`).
Harbor copies it to the verifier, which grades it with the same code as `/grade`.
The reward is the raw Bake Score (0 = naive recipe, 100 = oracle).

## Set up

From the repository root, with Docker running:

```bash
docker build -f docker/agent.Dockerfile -t pizzalab-agent:dev .
docker build -f docker/harbor.Dockerfile --target kitchen -t pizzalab-kitchen:dev .
docker build -f docker/harbor.Dockerfile --target grader -t pizzalab-harbor-grader:dev .
cd sim && cargo build --release      # the host tools use the binary too
cd ../py && uv sync --extra harbor
```

## Run

From `py/`:

```bash
uv run python -m pizzalab.harbor_run --reference oracle --n 5   # no model calls
uv run python -m pizzalab.harbor_run --n 5 --models anthropic/claude-haiku-5-5,openai/gpt-6-luna
```

The second command prints a cost estimate and waits for "yes". Results go to
`results/harbor_<split>_scores.parquet`, transcripts to `harbor/jobs/` (not in git).

The test-time compute sweep (thinking effort × test bakes, then best-of-k) has its own
command, with the same price and "yes" step. Add `--estimate` to see only the price:

```bash
uv run python -m pizzalab.sweep --models anthropic/claude-sonnet-5-6,openai/gpt-6.2-sol
uv run python -m pizzalab.analysis.sweep     # the curves, no model calls
```

It sets `PIZZALAB_BAKE_BUDGET`, which the kitchen enforces and states in the brief.

Our runs use `pizzalab.harbor_agent:KitchenMiniSweAgent`: mini-swe-agent's loop,
run outside the sandbox so the model API key never enters it, with caps on steps,
tokens and cost per episode.

To run another Harbor agent, export the tasks and call Harbor yourself. Agents
that call their model from inside the sandbox need its API host opened:

```bash
uv run python -m pizzalab.harbor_tasks --split dev
uv run harbor run -p ../harbor/tasks/dev -a claude-code -m anthropic/claude-haiku-5-5 \
  --allow-agent-host api.anthropic.com
```

Such an agent can see its own API key and reach that host, so its scores are not
comparable with ours. This route has not been tested yet.

## The private hold-out

The private hold-out needs `PIZZALAB_PRIVATE_HOLDOUT_KEY` in the environment of the
machine that runs Harbor. Generate it once:

```bash
uv run python -m pizzalab.generator --split private-holdout --n 100
uv run python -m pizzalab.oracle --split private-holdout    # also writes the sealed copy
```

Commit `manifest.json` and `oracle.sealed.jsonl` from `data/private-holdout/`; the
sealed file is encrypted with the split secret. Then rebuild the kitchen and
grader images. Task files name the variable and never contain its value.
