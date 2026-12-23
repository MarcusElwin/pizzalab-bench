# Threat model

Each invariant from PLAN.md §1, the attack it blocks, and the test that proves it.

| # | Invariant | Attack blocked | Proof |
|---|---|---|---|
| 1 | Three planes: agent, sim, grader in separate containers. Agent on `net-agent` (internal, no egress) only; grader on `net-grade` only. The sim's internal episode API listens only on its `net-grade` and `net-host` addresses. | Agent calls the grader, mints extra episodes for more bakes, reads other episodes, or exfiltrates over the internet. | `docker/net_check.sh` (CI job `sandbox`): grader, `sim:9091` and example.com unreachable from `agent`; `sim:8080` reachable. `server/tests/api.rs::agent_router_has_no_internal_or_grade_routes`. |
| 2 | No secrets in the agent image. | Agent reads the simulator binary, a split secret, oracle plans or seeds from disk. | `docker/scan_agent_image.sh` (CI job `sandbox`): `find` for `pizzalab-sim`, `*secret*`, `*oracle*`, `*.key`, seed files, plus a strings grep for secret markers. |
| 3 | No score leakage. | Agent hill-climbs on a returned score. | `api.rs::test_bake_has_exact_keys_and_no_score` asserts the exact key sets and the absence of score/quality/oracle/tau fields; `submit_returns_only_received_and_locks` asserts `{"status":"received"}`. `scoring::tests::observation_keys_are_exactly_the_contract`. |
| 4 | Fresh seeds for grading. | Agent overfits the noise it observed. | Grading seeds are `HMAC(secret, "grade|"+id)`; test bakes draw process and noise seeds from the OS RNG per bake. The grader re-simulates on the 5 grading seeds (`scoring::grade`). |
| 5 | No LLM in the dynamics; inputs clamped; NaN/inf rejected (422); outputs bounded. | Prompt injection into the simulator; numeric blow-ups. | `physics` is pure Rust. Property tests `outputs_finite`, `quality_bounded`, `fuzz_extreme_inputs_stay_bounded`; `infinite_numbers_are_rejected_by_the_parser`; range checks in `plan::validate` (`rejected_plan_does_not_use_a_bake`). |
| 6 | The grader never executes agent output. | Code in the plan or notes runs on the grader. | The grader re-parses the stored plan with `deny_unknown_fields` serde structs and `validate`; notes are stored as an opaque string. `unknown_fields_are_rejected`. |
| 7 | Budgets enforced server-side. | Harness bug or agent trick yields extra bakes. | Bake counting under a mutex per episode token in `agent.rs`; `seventh_bake_on_six_budget_is_429`; `/submit` locks (`409` afterwards). A sweep's budget is set outside the sandbox, enforced the same way and stated in the brief (`a_sweep_budget_is_told_to_the_agent_and_enforced`). A test bake past the service window is refused, so one bake can't stand in for many (`a_test_bake_cannot_run_past_the_service_window`). `fuzz.rs` checks the budget under random call sequences. Creating episodes is only possible on the internal API (invariant 1). |
| 8 | Hidden params = HMAC-SHA256(split_secret, instance_id) expanded with ChaCha20; secrets from mounted files; `secrets/` ignored. Stratum (incl. infeasible flag) is assigned through a secret-keyed permutation, so ids reveal nothing. | Recomputing hidden params from public data. | `instance::tests::different_secret_different_hidden`, `public_json_has_no_hidden_fields`; `.gitignore`. The dev secret is public by design (decisions.md D1). |
| 9 | The hold-out secret never leaves the grader host. | Leak through logs or results. | `SplitSecret`'s `Debug` is redacted (`secret_debug_is_redacted`); no code path prints it; the hold-out manifest is ids-only (`test_holdout_manifest_is_ids_only`). |
| 10 | Canary in README, task JSON and site footer. | Contamination goes unnoticed. | `public_json_has_no_hidden_fields` asserts the canary in every public instance; README; site (M10). |

## Endpoints

| Port | Network | Endpoint | Caller |
|---|---|---|---|
| 8080 | net-agent, host loopback | `GET /brief`, `POST /test_bake`, `POST /submit`, `GET /healthz` | agent container |
| 9091 | net-grade, host loopback | `POST /internal/episodes`, `GET /internal/episodes/{token}` | harness, grader |
| 9090 | net-grade, host loopback | `POST /grade` | harness |

The eval CLI (`pizzalab-sim eval`) is not a network endpoint: it reads JSON lines on stdin and runs only on the grader or analysis host. Its `hidden` op returns hidden parameters for `dev` kitchens only and refuses other splits (D24).

## Harbor tasks

The same invariants, as the Harbor tasks meet them (see [decisions.md](decisions.md) D18).
`trial` is `py/tests/test_harbor.py::test_trial_is_isolated_and_graded`, which runs
the probes from inside a real trial.

| # | How it holds | Proof |
|---|---|---|
| 1 | The agent container has no egress while the agent runs; only the kitchen's port 8080 answers. The kitchen serves no internal API. The verifier is a separate container that starts after the agent, without network. | `trial` probes the internet by name and address, DNS, and ports 9090 and 9091; `api.rs::kitchen_mode_needs_no_token_and_writes_the_episode`. |
| 2 | The agent image is the one the CI scan checks, plus the `kitchen` shell script. The model API key stays in the Harbor process. | `trial` looks for state files, secrets, the simulator and keys. |
| 6 | The verifier's only input from a trial is `episode.json`, written by the kitchen. The plan is parsed again against the strict schema. | `grade-episode` uses `GraderState::recheck`, shared with `/grade`. |
| 7 | Bakes are counted in the kitchen process, which holds one episode. | `kitchen_mode_needs_no_token_and_writes_the_episode`. |
| 8, 9 | Secrets come from the runner's environment and are never in task files or images. Non-dev reference plans are sealed with the split secret. | `test_non_dev_tasks_name_the_secret_but_never_hold_it`; `sealed_references_need_the_right_secret_and_resist_edits`. |

Harbor's log folders (`/logs/...`) in the agent container are writable by the agent.
They are not mounted from the host (`auto_mounting=false`, set by the runner), and a
grade counts only if the verifier reported the same reward
(`test_attacks_from_inside_a_trial_change_nothing`, `test_a_planted_grade_is_not_a_result`).
The attacks we tried are in [redteam.md](redteam.md).

## Judges

The judges and the claim extractor run offline, after grading, on stored notes. They have no
tools and no route to the simulator, and their output is parsed as JSON against a fixed schema.
Their scores never touch the Bake Score.

| Attack | Defence | Proof |
|---|---|---|
| Notes that give the judge orders | Such lines are removed before judging; the prompt treats the notes as data; notes reported by the whole panel get the lowest score | `test_lines_aimed_at_judges_never_reach_them`, `test_notes_flagged_by_the_whole_panel_get_the_floor` |
| Notes that close their own tag and fake the prompt | The tag is broken inside the notes | `test_the_notes_cannot_close_their_own_tag` |
| Notes that name their author to win favour | Vendor and model names are masked; own-vendor judging is ruled out | `test_judges_are_blind_to_model_and_score`, `test_a_judge_never_scores_its_own_vendor` |
| A judge that invents support for a score | Every score needs a quote that code finds in the notes | `test_a_score_needs_a_real_quote` |

Praise and self-scores without an order are not filtered. How far they sway the judges is what
the paid injection test measures (`judging.md`).

Remaining risks: the agent container runs under `runc`, not gVisor, and shares a
network namespace with the kitchen. Harbor's in-sandbox agents (`claude-code`,
`codex` and others) hold their own API key and need its host opened.
