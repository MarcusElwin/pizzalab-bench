Follow PLAN.md. Work one milestone at a time.

- Rust workspace in `sim/` (`cargo test`), Python package in `py/` (`uv run pytest`). Build `sim` in release before Python tests: they drive the `pizzalab-sim` binary.
- Never read, print, log or commit anything under `secrets/`.
- Never run a paid model API without printing the cost estimate and getting a yes (`python -m pizzalab.harbor_run` does this).
- Record design choices in `docs/decisions.md`; update `docs/threat_model.md` when an endpoint changes.
- Every PR raises the version in `py/pyproject.toml` and adds a `CHANGELOG.md` entry (D22); CI checks it.
