#!/usr/bin/env bash
# From inside the agent container: grader unreachable, internet unreachable, sim reachable.
set -uo pipefail
cd "$(dirname "$0")"
run() { docker compose exec -T agent sh -c "$1"; }
fail=0
if run 'curl -s -m 5 -o /dev/null http://grader:9090/healthz'; then echo "FAIL: agent reached grader"; fail=1; else echo "ok: grader unreachable"; fi
if run 'curl -s -m 5 -o /dev/null http://sim:9091/healthz'; then echo "FAIL: agent reached internal API"; fail=1; else echo "ok: internal API unreachable"; fi
if run 'curl -s -m 5 -o /dev/null https://example.com'; then echo "FAIL: agent reached internet"; fail=1; else echo "ok: internet unreachable"; fi
if run 'curl -sf -m 5 http://sim:8080/healthz'; then echo; echo "ok: sim reachable"; else echo "FAIL: sim unreachable"; fail=1; fi
exit $fail
