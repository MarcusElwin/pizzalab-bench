#!/usr/bin/env bash
# Fails if the agent image contains the simulator, secrets, oracle files or seed files.
set -euo pipefail
IMAGE="${1:-pizzalab-agent:dev}"
found=$(docker run --rm --network none --entrypoint sh "$IMAGE" -c \
  'find / -xdev \( -iname "*pizzalab-sim*" -o -iname "*secret*" -o -iname "*oracle*" -o -iname "*.key" -o -path "*seeds*.jsonl" \) \
     -not -path "/proc/*" -not -path "/sys/*" -not -path "/usr/lib/python3*/*" -not -path "/usr/local/lib/python3*/*" 2>/dev/null || true')
if [ -n "$found" ]; then echo "forbidden files in agent image:"; echo "$found"; exit 1; fi
# strings grep over the image filesystem for the canary-adjacent secrets and the dev secret marker
tmp=$(mktemp -d); cid=$(docker create "$IMAGE"); docker export "$cid" | tar -x -C "$tmp" 2>/dev/null || true; docker rm "$cid" >/dev/null
if grep -rIl --exclude-dir=proc -e "pizzalab-dev-split" -e "q_oracle" -e "tau_peak" "$tmp" 2>/dev/null | head -5 | grep .; then
  echo "secret markers found in agent image"; rm -rf "$tmp"; exit 1
fi
rm -rf "$tmp"
echo "agent image clean"
