"""Start the whole simulator stack on localhost for development and smoke runs.

For leaderboard runs use docker/compose.yaml, which puts the agent sandbox,
the simulator and the grader in separate containers and networks.
"""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from pizzalab.client import Endpoints
from pizzalab.oracle import oracle_path
from pizzalab.paths import sim_bin, split_spec


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalStack:
    def __init__(self, splits: list[str], log_dir: Path | None = None):
        self.splits = splits
        self.log_dir = log_dir or Path(tempfile.mkdtemp(prefix="pizzalab-access-"))
        ports = [_free_port() for _ in range(3)]
        self.endpoints = Endpoints(*(f"http://127.0.0.1:{p}" for p in ports))
        self._ports = ports
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> LocalStack:
        args = [str(sim_bin()), "local"]
        for s in self.splits:
            args += ["--split", split_spec(s), "--oracle", str(oracle_path(s))]
        a, i, g = self._ports
        args += [
            "--agent-addr",
            f"127.0.0.1:{a}",
            "--internal-addr",
            f"127.0.0.1:{i}",
            "--grade-addr",
            f"127.0.0.1:{g}",
            "--log-dir",
            str(self.log_dir),
        ]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 20
        for url in (self.endpoints.agent, self.endpoints.internal, self.endpoints.grade):
            while True:
                try:
                    if httpx.get(f"{url}/healthz", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.time() > deadline:
                    self.__exit__()
                    raise RuntimeError("simulator stack did not start")
                time.sleep(0.1)
        os.environ["PIZZALAB_AGENT_URL"] = self.endpoints.agent
        os.environ["PIZZALAB_INTERNAL_URL"] = self.endpoints.internal
        os.environ["PIZZALAB_GRADE_URL"] = self.endpoints.grade
        return self

    def __exit__(self, *exc: object) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
