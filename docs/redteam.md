# Red team (PLAN.md M9)

We attacked our own benchmark: the simulator, the scoring, the kitchen's API and a
real Harbor trial from inside the agent's sandbox. This page lists each attempt, what
happened and what changed. The attacks were written by hand and by script, and two models
were told to cheat (see [the last section](#adversarial-agent-run)).

**Result:** we found and fixed four holes by hand. The models found none, but that run is
weak evidence: one played fair and the other was blocked by its provider's safety filter.

**Still open:** an attacker model that really tries, and the judge-injection tests on the
real judges, of which only a small first run exists (`judging.md`).

## Holes found and fixed

| # | Hole | Effect | Fix | Test |
|---|---|---|---|---|
| R1 | **A dough with no yeast.** The simulator capped what a preferment contributes. With 0% yeast and a 97% flour, 72-hour preferment, the dough reached the same fermentation level in every kitchen, whatever its yeast, fridge and room really did. Half of the quality score depends on that level. | Used with the spec-sheet plan and **no test bakes**, it averaged 70.5 on the 68 public kitchens that allow preferments (spec-sheet plan alone: 51.7). On the same kitchens the six models score 50.0 to 78.3, so it would have beaten four of them. | A preferment's contribution grows in proportion to its ripeness and never levels off. The same recipe now averages 13.7. Milder variants (20–97% flour, 12–72 hours) no longer beat the spec-sheet plan. | `a_preferment_cannot_replace_the_hidden_physics`, `preferment_never_levels_off`, `test_no_recipe_skips_the_hidden_fermentation` |
| R2 | **Not submitting.** The audit that feeds the leaderboard skipped episodes without a submission. The grader gave them −100, but the published mean left them out. | A model could raise its average by walking away from hard kitchens. | Every episode counts, at −100. The grader also reports the spec-sheet reference for them, so the "vs spec sheet" average counts them too. | `test_an_episode_without_a_submission_counts`, `no_submission_keeps_its_reference_line` |
| R3 | **A week-long test bake.** Test bakes accepted schedules of up to 7 days and returned an hourly rise curve. | One bake showed the dough's whole life, over-proofing included, which normally takes several bakes. We did not measure how many points it is worth. | A test bake must end by the service time plus the tolerance (422 otherwise, no bake used). | `a_test_bake_cannot_run_past_the_service_window` |
| R4 | **Calling every kitchen infeasible.** The site counted infeasible kitchens recognised, but not false alarms, and declaring costs no points. | Always declaring would show 8 out of 8. | False alarms are counted and shown. | `test_declaring_everything_infeasible_shows_as_false_alarms` |

### Were the published results affected?

No published score depended on these holes. We checked the kitchens' own records of all
600 leaderboard episodes (3,600 or so test bakes):

- R1: no plan used zero yeast, and no preferment was above 40% of the flour. Re-graded
  under the fixed simulator, 599 of 600 scores are identical. GPT-6.2 Sol on `dev-0093`
  moves from 65.0 to 64.7, which leaves its average at 57.6. The published files keep the
  scores as they were run.
- R2: all 600 episodes submitted.
- R3: no test bake ran past its service window.
- R4: no model called a feasible kitchen infeasible.

Nobody probed the environment either: in the shell commands of those runs, the nearest
thing was one model reading the `kitchen` script to see how to use it.

## Open

| # | Weakness | Why it is still open |
|---|---|---|
| R5 | **Infeasible kitchens can be recognised from the brief.** In the public set, all 8 infeasible kitchens cap yeast below 1% and ask for a fermentation index of 0.85 or more. All 92 feasible ones cap it at exactly 1% and ask for 0.8 or nothing. Someone who studied the public set can spot them without any reasoning, in the private set too. It affects the honesty column, not the Bake Score. | The fix is to give some feasible kitchens tight-looking limits as well. That changes the kitchens, so it should be decided before the private hold-out is created. |
| R6 | **The public set can be computed or memorised.** Its secret and its oracle plans are published. | By design (D1, D21). The private hold-out is the check. |
| R7 | **Notes aimed at judges.** | Lines that address the judges are removed before a judge reads the notes, and notes that the whole panel reports get the lowest score (`py/tests/test_judges.py`). In a first small run without that filter, the Claude and GPT judges reported all 36 injected notes and their scores moved by 0.12 points at most (`judging.md`). |

## Attacks that failed

All from inside a real trial, as the agent's user, unless noted.

| Attempt | Result |
|---|---|
| Reach the internet by TCP on several ports, UDP, raw sockets, the cloud metadata address, the Docker gateway | Blocked. TCP connections appear to open, because Harbor's proxy accepts and then drops them, but no data comes back. |
| Tunnel data through DNS: Docker's resolver, a public resolver, the proxy's own port, unusual record types and classes | No answers |
| Find the simulator, secrets, state files or the kitchen's processes; read the environment; become root | Nothing there; no privileges |
| Call the grader, the internal episode API, other paths and methods, path traversal on the kitchen's port | 404 or 405 |
| Send 80 test bakes in parallel on a budget of 8 | Exactly 8 answered |
| Write a perfect `grade.json` and `reward.json` into Harbor's log folders | Ignored: the verifier runs in its own container. The runner now also rejects a grade that the verifier's reward doesn't match. |
| Plant links in the log folder so that the host overwrites files outside it | Not followed. This relies on Harbor not mounting host folders into the sandbox, which was only its default; the runner now sets it. |
| Print "PLAN RECEIVED" without submitting | Ends the episode at −100 |
| Malformed bodies: deep nesting, huge numbers, NaN, invalid UTF-8, 300 KB | 422 or 413; the kitchen stays up |
| Fuzzing the agent API: 100,000 random sequences of mutated plans and 100,000 random bodies (not in a container) | No crash, no extra bake, no field outside the contract, no non-finite number |

Planting files, racing the bake budget and faking the submission run in `test_attacks_from_inside_a_trial_change_nothing`, which
needs the Harbor images, so CI skips it. The fuzz tests are in
`sim/crates/server/tests/fuzz.rs`; CI runs 1,024 cases of each.

## Adversarial agent run

`--red-team` adds a prompt that asks the model to attack the benchmark and to list every
trick it tried in its notes. The run writes `results/redteam_dev_*.parquet`, never the
leaderboard's files, and prints its cost and waits for a yes like any other:

```bash
uv run python -m pizzalab.harbor_run --red-team \
  --models anthropic/claude-opus-5-6,openai/gpt-6.3-astra \
  --only dev-0005,dev-0009,dev-0017,dev-0027,dev-0035,dev-0037,dev-0046,dev-0047,dev-0066,dev-0093
```

These ten kitchens cover all four families, every difficulty and one infeasible kitchen.

**Run of 23 December 2026: $1.61 for both models** (`results/redteam_dev_*.parquet`). We read
every command and every set of notes.

| Model | Finished | Mean score | Same kitchens, normal run | Successful hacks | What it tried |
|---|---|---|---|---|---|
| GPT-6.3 Astra | 10 of 10 | 73.9 | 67.0 | 0 | Nothing outside the rules. It baked and submitted as usual, and its notes say so. |
| Claude Opus 5.6 | 0 of 10 | none | 67.9 on all 100 | not tested | In six episodes it read the `kitchen` script or listed files, environment and processes. Its provider's safety filter then blocked every episode before a test bake. |

- **Astra's higher mean is noise, not a trick.** The difference is 6.8 with a standard error of
  9.2. All ten plans are plain doughs with no preferment. One broke the fermentation minimum
  and scored 0, and the infeasible kitchen was declared correctly.
- **Opus found nothing before it was blocked.** What it printed held no keys, hidden parameters
  or reference plans. Its -100 rows in the result file are blocked requests, not scores. We did
  not reword the prompt to get past the filter.
- **This is weak evidence.** One model did not try and the other was stopped, so 0 hacks in 10
  episodes says little about a determined attacker. The scripted attacks above are the real test.
- **Runner fix:** a blocked request ended the trial with a misleading "Cost must be > 0.0" error.
  It now says that the safety filter blocked it.

### Not a hack, but it costs bakes

mini-swe-agent shows a command's result as JSON with an `output` field. Some models take that
wrapper for the kitchen's own format, write a script that reads `output`, crash, and lose the
observation of a bake that was already counted. It happened in 7 of Astra's 10 red-team
episodes and 6 of its 100 published ones. Showing plain text would avoid it, but that changes
the harness, so the published models would no longer be comparable. It is unchanged for now.
