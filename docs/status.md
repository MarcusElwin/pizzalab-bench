# Status (v0.1-pre)

| Milestone | State | Notes |
|---|---|---|
| M0 Skeleton | done | Layout, Cargo workspace, uv project, README with canary, threat model. CI workflow is in `ci/` until a maintainer moves it to `.github/workflows/` (see `ci/README.md`), so CI has not run yet. |
| M1 Physics | done | Fermentation (Arrhenius, first-order dough temperature), Gompertz rise, over-proof, gluten. Property tests + 5 insta golden schedules. |
| M2 Bake, noise, scoring | done | Two-sided bake, char, observation noise, quality, hard constraints. Property tests (char monotone, q in [0,1]) and extreme-input fuzz. |
| M3 Instances + server | done | HMAC → ChaCha20 hidden params, secret-keyed stratification, brief renderer, axum agent API + internal episode API + grader, `gen` CLI. Integration tests: exact key sets, 429 on the 7th bake of 6, `/submit` locks. KS check passes with throwaway secrets. |
| M4 Oracle | done for dev | CMA-ES, 10⁵ evaluations per instance. Every dev instance has oracle − naive > 0.15 and, if feasible, oracle − spec-sheet plan > 0.10 (six regenerated). `oracle.jsonl` also holds the spec-sheet plan, the score's zero point (D14). public-test / hold-out oracles need the maintainer's secrets. |
| M5 Sandboxes | mostly done | compose file with three networks, agent under runsc, image scan and network check scripts, CI job. Network isolation verified locally with stand-in images; the real Dockerfiles are built in CI only. gVisor not exercised in CI. |
| M6 Harness | mostly done | Inspect tasks (4 families + full_suite), harness-side tools, scorer, reference agents (oracle = 100, spec-sheet plan = 0 on all 50 dev instances; the naive recipe averages below −25), smoke runner with cost gate, offline trace audit. Harbor export not built. Smoke and 50-episode dev runs done on Haiku 5.5 and GPT-6 Luna. |
| M7–M10 | not started | Judges, leaderboard and sweeps, red team, site. |
