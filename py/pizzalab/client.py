"""HTTP endpoints of a running stack. The harness (not the agent) holds them."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoints:
    agent: str
    internal: str
    grade: str

    @classmethod
    def from_env(cls) -> Endpoints:
        return cls(
            agent=os.environ.get("PIZZALAB_AGENT_URL", "http://127.0.0.1:8080"),
            internal=os.environ.get("PIZZALAB_INTERNAL_URL", "http://127.0.0.1:9091"),
            grade=os.environ.get("PIZZALAB_GRADE_URL", "http://127.0.0.1:9090"),
        )
