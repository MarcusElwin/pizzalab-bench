# Status (v0.1-pre)

| Milestone | State | Notes |
|---|---|---|
| M0 Skeleton | done | Layout, Cargo workspace, uv project, README with canary, threat model. CI workflow is `.github/workflows/ci.yml` (Rust, Python and sandbox jobs). |
| M1 Physics | done | Fermentation (Arrhenius, first-order dough temperature), Gompertz rise, over-proof, gluten. Property tests + 5 insta golden schedules. |
| M2 Bake, noise, scoring | done | Two-sided bake, char, observation noise, quality, hard constraints. Property tests (char monotone, q in [0,1]) and extreme-input fuzz. |
| M3 Instances + server | done | HMAC → ChaCha20 hidden params, secret-keyed stratification, brief renderer, axum agent API + internal episode API + grader, `gen` CLI. Integration tests: exact key sets, 429 on the 7th bake of 6, `/submit` locks. KS check passes with throwaway secrets. |
| M4 Oracle | done for the public set (100 kitchens) | CMA-ES, 10⁵ evaluations per instance. Every dev instance has oracle − naive > 0.15 and, if feasible, oracle − spec-sheet plan > 0.10 (six regenerated). `oracle.jsonl` also holds the spec-sheet reference plan (D14). The hold-out oracle needs the maintainer's secret. |
| M5 Sandboxes | mostly done | compose file with three networks, agent under runsc, image scan and network check scripts, CI job. Network isolation verified locally with stand-in images; the real Dockerfiles are built in CI only. gVisor not exercised in CI. |
| M6 Harness | mostly done | Inspect tasks (4 families + full_suite), harness-side tools, scorer, reference agents (oracle = 100, naive = 0; the spec-sheet plan has zero lift over its reference line), smoke runner with cost gate, offline trace audit. Harbor tasks, agent and runner built and checked on dev with the reference agents (see `harbor/README.md`); Haiku 5.5, Sonnet 5.6, GPT-6 Luna and GPT-6.2 Sol have run all 100 public kitchens on it. Earlier Inspect runs (smoke, and the first 50 kitchens) done on Haiku 5.5 and GPT-6 Luna. |
| M7–M9 | not started | Judges, leaderboard and sweeps, red team. |
| M10 Site | started | `site/` (Astro + Observable Plot) builds statically from `results/*.parquet` via `python -m pizzalab.analysis.site_export`: home with the dev leaderboard (raw Bake Score, spec-sheet plan as reference row and line, 95% bootstrap CIs), a raw 0–100 / vs-spec-sheet scale switch, a score-vs-cost Pareto chart, per-family and per-kitchen charts, method page; a leaderboard tab per split (the hold-out shows an empty state until run) and a Runs page with every run and the dev episodes (D17); the site footer and header show the version and link `CHANGELOG.md` (D22); result notes, limitations, data card and citation live on the Method page; the home page leads with the leaderboard (fewer columns by default, run details behind "More columns"), then headroom and where models fail (by difficulty, rule breaks, infeasible kitchens); the bench version is shown from `py/pyproject.toml`. Not yet: run-replay pages, test-time compute charts, deploy. |
| M11 Hugging Face dataset | not started | Planned: the 100 public kitchens under CC BY 4.0, never the hold-out. |

## Open items

- **Create the hold-out secret.** `PIZZALAB_PRIVATE_HOLDOUT_KEY` does not exist yet, so the private hold-out (100 kitchens) cannot be generated or run. Marcus deferred this on 22 Dec 2026. It is a random string of 64 letters and digits. Keep a permanent copy (for example in a password manager), because losing it loses the split, and set it as an environment variable where the runs happen. Do not generate it in a throwaway container without a lasting copy. The steps after that are in `harbor/README.md`.
- **CI does not build the Harbor images yet.** `py/tests/test_harbor.py` includes a full trial with isolation checks, which is skipped when the images are missing.
- **Retire Inspect** once the Harbor runs are accepted. The website already shows them.
- **Publish the public kitchens on Hugging Face** (M11). Needs Marcus's Hugging Face username, a write token in `HF_TOKEN`, a decision on making the GitHub repo public first, and a yes before the dataset goes public.
