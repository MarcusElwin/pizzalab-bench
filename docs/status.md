# Status (v0.1-pre)

| Milestone | State | Notes |
|---|---|---|
| M0 Skeleton | done | Layout, Cargo workspace, uv project, README with canary, threat model. CI workflow is `.github/workflows/ci.yml` (Rust, Python and sandbox jobs). |
| M1 Physics | done | Fermentation (Arrhenius, first-order dough temperature), Gompertz rise, over-proof, gluten. Property tests + 5 insta golden schedules. |
| M2 Bake, noise, scoring | done | Two-sided bake, char, observation noise, quality, hard constraints. Property tests (char monotone, q in [0,1]) and extreme-input fuzz. |
| M3 Instances + server | done | HMAC → ChaCha20 hidden params, secret-keyed stratification, brief renderer, axum agent API + internal episode API + grader, `gen` CLI. Integration tests: exact key sets, 429 on the 7th bake of 6, `/submit` locks. KS check passes with throwaway secrets. |
| M4 Oracle | done for dev | CMA-ES, 10⁵ evaluations per instance. Every dev instance has oracle − naive > 0.15 and, if feasible, oracle − spec-sheet plan > 0.10 (six regenerated). `oracle.jsonl` also holds the spec-sheet reference plan (D14). public-test / hold-out oracles need the maintainer's secrets. |
| M5 Sandboxes | mostly done | compose file with three networks, agent under runsc, image scan and network check scripts, CI job. Network isolation verified locally with stand-in images; the real Dockerfiles are built in CI only. gVisor not exercised in CI. |
| M6 Harness | mostly done | Inspect tasks (4 families + full_suite), harness-side tools, scorer, reference agents (oracle = 100, naive = 0; the spec-sheet plan has zero lift over its reference line), smoke runner with cost gate, offline trace audit. Harbor export not built. Smoke and 50-episode dev runs done on Haiku 5.5 and GPT-6 Luna. |
| M7–M9 | not started | Judges, leaderboard and sweeps, red team. |
| M10 Site | started | `site/` (Astro + Observable Plot) builds statically from `results/*.parquet` via `python -m pizzalab.analysis.site_export`: home with the dev leaderboard (raw Bake Score, spec-sheet plan as reference row and line, 95% bootstrap CIs), a raw 0–100 / vs-spec-sheet scale switch, a score-vs-cost Pareto chart, per-family and per-kitchen charts, method page; a leaderboard tab per split (public test and hold-out show an empty state until run) and a Runs page with every run and the dev episodes (D17); the bench version is shown from `py/pyproject.toml`. Not yet: run-replay pages, test-time compute charts, deploy. |
