"""HTTP endpoints of a running stack. The harness (not the agent) holds them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoints:
    agent: str
    internal: str
    grade: str
