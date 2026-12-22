"""Direct, private access to the simulator through `pizzalab-sim eval` (JSON lines).

Used by the oracle and the generator checks. Never used by the agent harness.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from pizzalab.paths import sim_bin, split_spec


class SimEval:
    def __init__(self, splits: list[str], specs: list[str] | None = None):
        """`splits` are resolved from the repo layout; `specs` are raw NAME=MANIFEST[:SECRET] strings."""
        args = [str(sim_bin()), "eval"]
        for s in [split_spec(x) for x in splits] + list(specs or []):
            args += ["--split", s]
        self.proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )

    def call(self, req: dict[str, Any]) -> Any:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        out = json.loads(line)
        if isinstance(out, dict) and "error" in out:
            raise RuntimeError(out["error"])
        return out

    def public(self, instance_id: str) -> dict:
        return self.call({"op": "public", "instance_id": instance_id})

    def knobs(self, instance_id: str) -> dict:
        return self.call({"op": "knobs", "instance_id": instance_id})

    def hidden(self, instance_id: str) -> dict:
        """Hidden physics of a public (dev) kitchen; the simulator refuses other splits."""
        return self.call({"op": "hidden", "instance_id": instance_id})

    def naive(self, instance_id: str) -> dict:
        return self.call({"op": "naive", "instance_id": instance_id})

    def eval(
        self, instance_id: str, plans: list[dict], n_seeds: int = 4, world: str = "true"
    ) -> tuple[list, list]:
        r = self.call(
            {
                "op": "eval",
                "instance_id": instance_id,
                "plans": plans,
                "seed_set": "train",
                "n_seeds": n_seeds,
                "world": world,
            }
        )
        return r["q"], r["violations"]

    def anchors(self, instance_id: str, plan: dict) -> dict:
        return self.call({"op": "anchors", "instance_id": instance_id, "plan": plan})

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)

    def __enter__(self) -> SimEval:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
