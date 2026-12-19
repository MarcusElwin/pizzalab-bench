# Threat model

Each invariant from PLAN.md §1, the attack it blocks, and the test that proves it.

| # | Invariant | Attack blocked | Proof |
|---|---|---|---|
| 1 | Three planes: agent, sim, grader in separate containers. Agent on `net-agent` (internal, no egress) only; grader on `net-grade` only. The sim's internal episode API listens only on its `net-grade` and `net-host` addresses. | Agent calls the grader, mints extra episodes for more bakes, reads other episodes, or exfiltrates over the internet. | `docker/net_check.sh` (CI job `sandbox`): grader, `sim:9091` and example.com unreachable from `agent`; `sim:8080` reachable. `server/tests/api.rs::agent_router_has_no_internal_or_grade_routes`. |
| 2 | No secrets in the agent image. | Agent reads the simulator binary, a split secret, oracle plans or seeds from disk. | `docker/scan_agent_image.sh` (CI job `sandbox`): `find` for `pizzalab-sim`, `*secret*`, `*oracle*`, `*.key`, seed files, plus a strings grep for secret markers. In the Inspect harness the bash sandbox has `network_mode: none` and the kitchen tools run harness-side, so the model never holds the episode token. |
| 3 | No score leakage. | Agent hill-climbs on a returned score. | `api.rs::test_bake_has_exact_keys_and_no_score` asserts the exact key sets and the absence of score/quality/oracle/tau fields; `submit_returns_only_received_and_locks` asserts `{"status":"received"}`. `scoring::tests::observation_keys_are_exactly_the_contract`. |
| 4 | Fresh seeds for grading. | Agent overfits the noise it observed. | Grading seeds are `HMAC(secret, "grade|"+id)`; test bakes draw process and noise seeds from the OS RNG per bake. The grader re-simulates on the 5 grading seeds (`scoring::grade`). |
| 5 | No LLM in the dynamics; inputs clamped; NaN/inf rejected (422); outputs bounded. | Prompt injection into the simulator; numeric blow-ups. | `physics` is pure Rust. Property tests `outputs_finite`, `quality_bounded`, `fuzz_extreme_inputs_stay_bounded`; `infinite_numbers_are_rejected_by_the_parser`; range checks in `plan::validate` (`rejected_plan_does_not_use_a_bake`). |
| 6 | The grader never executes agent output. | Code in the plan or notes runs on the grader. | The grader re-parses the stored plan with `deny_unknown_fields` serde structs and `validate`; notes are stored as an opaque string. `unknown_fields_are_rejected`. |
| 7 | Budgets enforced server-side. | Harness bug or agent trick yields extra bakes. | Bake counting under a mutex per episode token in `agent.rs`; `seventh_bake_on_six_budget_is_429`; `/submit` locks (`409` afterwards). Creating episodes is only possible on the internal API (invariant 1). |
| 8 | Hidden params = HMAC-SHA256(split_secret, instance_id) expanded with ChaCha20; secrets from mounted files; `secrets/` ignored. Stratum (incl. infeasible flag) is assigned through a secret-keyed permutation, so ids reveal nothing. | Recomputing hidden params from public data. | `instance::tests::different_secret_different_hidden`, `public_json_has_no_hidden_fields`; `.gitignore`. The dev secret is public by design (decisions.md D1). |
| 9 | The hold-out secret never leaves the grader host. | Leak through logs or results. | `SplitSecret`'s `Debug` is redacted (`secret_debug_is_redacted`); no code path prints it; the hold-out manifest is ids-only (`test_holdout_manifest_is_ids_only`). |
| 10 | Canary in README, task JSON and site footer. | Contamination goes unnoticed. | `public_json_has_no_hidden_fields` asserts the canary in every public instance; README; site (M10). |

## Endpoints

| Port | Network | Endpoint | Caller |
|---|---|---|---|
| 8080 | net-agent, host loopback | `GET /brief`, `POST /test_bake`, `POST /submit`, `GET /healthz` | agent tools |
| 9091 | net-grade, host loopback | `POST /internal/episodes`, `GET /internal/episodes/{token}` | harness, grader |
| 9090 | net-grade, host loopback | `POST /grade` | harness scorer |
