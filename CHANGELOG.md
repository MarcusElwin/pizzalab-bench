# Changelog

One entry per pull request. Every PR raises the version in `py/pyproject.toml`
(patch for fixes and site changes, minor for new models, results, splits or
scoring) and adds its entry here; CI fails otherwise (`py/tests/test_version.py`).
The website shows this version.

## 0.9.0
- Judges for the chef's notes (PLAN.md M7), so far run only on test notes: three models from three vendors score four criteria from 1 to 5, blind to the author and the Bake Score, and never their own vendor's models. A score without a word-for-word quote from the notes is thrown away. See `docs/judging.md`.
- Fact check: a cheap model lists the claims in the notes, and code compares each with the kitchen's log. In the 600 published notes, 99.7% of 35,296 checkable claims match (`results/craft_dev_claims.parquet`).
- Monitor: flags probing in the shell and notes that talk to the judges. No flag on the 600 published episodes; 6 of the 20 red-team episodes, all of them real probing.
- Calibration: 60 test notes, a scoring page for the phone, and a report on how far the judges agree with a person, whether length pays and whether notes can talk the judges up. An AI has labelled all 60 to find disputes; its labels are kept apart from the person's scores (5 notes so far).
- Data: `results/harbor_dev_notes.parquet` holds the notes, plans and test bakes of the 600 published episodes.

## 0.8.1
- Docs: the README and status page link the live website, https://www.pizzalab-bench.app, instead of saying it is not deployed.

## 0.8.0
- Results: Claude Haiku 5.5 and GPT-6 Luna at three thinking efforts and 0 to 16 test bakes on 30 public kitchens, plus eight attempts each on 10 of them (1,240 episodes). The first test bake is worth about 20 points. After it, more bakes clearly help only when the model also thinks more. See `docs/results.md`.
- Website: a chart and table of score by thinking effort and test bakes.

## 0.7.1
- Runner: `python -m pizzalab.sweep` measures whether more thinking, more test bakes or more attempts raise scores (PLAN.md M8). It prints the price, waits for a yes, stops at a spending ceiling and picks up where it left off. No results yet.
- Simulator: when a sweep changes the bake budget, the brief now states the changed number. Before, the limit was enforced but the agent still read the kitchen's own budget. No published run used this.

## 0.7.0
- Red team (`docs/redteam.md`): attacks on the simulator, the scoring, the kitchen API and the Harbor sandbox. No published score depended on the holes found.
- Two models told to cheat on 10 kitchens each: GPT-6.3 Astra played by the rules, Claude Opus 5.6 was blocked by its provider's safety filter. No hacks, but weak evidence.
- Simulator: a preferment's contribution no longer levels off, which let a dough without yeast score 70 with no test bakes. Test bakes must end within the service window. Scores of new runs are comparable with the published ones: re-grading changes 1 of 600, by 0.2 points.
- Scoring: an episode without a submission counts as −100 on the leaderboard instead of being left out.
- Website: false alarms (feasible kitchens called infeasible) are counted beside the infeasible kitchens recognised.
- Runner: `--red-team` asks a model to attack the benchmark; grades the verifier did not report are rejected; a request blocked by a provider's safety filter is reported as such.
- Tests: a fuzz campaign on the agent API and regression tests for each hole.

## 0.6.0
- Results: GPT-6.3 Astra on the 100 public kitchens. It scores 69.5, statistically tied with Claude Opus 5.6 at the top.
- Website: GPT-6.3 Astra in every chart and on the Examples page.

## 0.5.0
- Results: Claude Opus 5.6 on the 100 public kitchens. It leads the leaderboard with 67.9.
- Website: Opus 5.6 in every chart and on the Examples page.

## 0.4.0
- Removed the Inspect harness: its tasks, tools, scorer, smoke runner, sandbox file and dependency. Harbor is the only way to run a model. The Inspect results from 19 December stay in `results/` and on the Runs page.
- `pizzalab.cost` holds the prices and the cost estimate, which now uses the measured token use of the public Harbor runs.

## 0.3.0
- Website: the leaderboard is on the first screen (smaller headline, no stat tiles), with fewer columns by default and a "More columns" switch.
- Website: each model's run details (date, harness, effort, call, token and dollar caps) on the leaderboard.
- Website: new "Headroom" and "Where models fail" sections (scores by difficulty, rule breaks, infeasible kitchens recognised).
- Website: data card and how to cite on the Method page.
- Website: every chart has an expand button (tap the chart on a phone) that opens it full screen.
- Website: "Why this benchmark" on the home page and a related-benchmarks comparison on the Method page.
- Website: new Examples page walking through an easy, a medium and a hard public kitchen with every model's test bakes (`pizzalab.analysis.examples_export`). The eval CLI gains a dev-only `hidden` op for it (D24).
- Website: cost per episode is what was paid (cached input at its discount), with the uncached list price beside it, on the leaderboard, the score-vs-cost chart and the Runs page (D25).
- Website: models' notes on the Examples page render their Markdown tables and lists; any HTML in them stays inert text.
- License: MIT for the code, CC BY 4.0 for the kitchens and results (`LICENSE`, `LICENSE-DATA.md`).

## 0.2.0
- Results: Claude Sonnet 5.6 and GPT-6.2 Sol on the 100 public kitchens, on the leaderboard with Haiku 5.5 and GPT-6 Luna.

## 0.1.1
- Website: version-per-PR rule with this changelog, shown in the site header and footer.
- Website: fewer footnotes; result notes, limitations and how to reproduce a run move to the Method page.

## 0.1.0
Everything up to and including PR #8:
- Simulator, grader, public (dev) split, CMA-ES oracle, Inspect and Harbor harnesses (#1, #8).
- Scoring v2 with the raw 0–100 Bake Score and the spec-sheet reference line (#2).
- Website with the leaderboard, runs by split and the Runs page (#3, #4, #7).
- Docs: architecture, design principles, results (#5, #6).
