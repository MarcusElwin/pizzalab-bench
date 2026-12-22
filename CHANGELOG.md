# Changelog

One entry per pull request. Every PR raises the version in `py/pyproject.toml`
(patch for fixes and site changes, minor for new models, results, splits or
scoring) and adds its entry here; CI fails otherwise (`py/tests/test_version.py`).
The website shows this version.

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
