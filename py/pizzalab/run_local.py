"""Run any command against a local simulator stack.

    uv run python -m pizzalab.run_local inspect eval pizzalab/full_suite -T agent=oracle --model mockllm/model

Starts `pizzalab-sim local` for the dev split on free ports, exports
PIZZALAB_*_URL for the child process, and stops the stack afterwards.
"""

from __future__ import annotations

import os
import subprocess
import sys

from pizzalab.stack import LocalStack


def main() -> int:
    cmd = sys.argv[1:]
    if not cmd:
        print(__doc__)
        return 2
    splits = os.environ.get("PIZZALAB_SPLITS", "dev").split(",")
    with LocalStack(splits) as stack:
        print(f"stack: {stack.endpoints}; access logs: {stack.log_dir}", file=sys.stderr)
        return subprocess.call(cmd, env=os.environ.copy())


if __name__ == "__main__":
    raise SystemExit(main())
