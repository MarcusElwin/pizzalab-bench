#!/bin/sh
# `kitchen`: the agent's only way to reach the pizzeria.
#   kitchen brief                      print the brief as JSON
#   kitchen bake PLAN.json             run one test bake (uses one bake)
#   kitchen submit PLAN.json NOTES.md  submit the final plan; ends the task
# The kitchen shares the sandbox's network namespace under Harbor's egress
# control and has its own name otherwise, so try both addresses.
set -u
usage() { sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
url=""
for u in http://localhost:8080 http://kitchen:8080; do
  if curl -sf -m 5 -o /dev/null "$u/healthz"; then url="$u"; break; fi
done
[ -n "$url" ] || { echo "the kitchen is not reachable" >&2; exit 1; }
call() { # method path [body-file]
  if [ $# -eq 3 ]; then
    out="$(curl -s -m 60 -w '\n%{http_code}' -X "$1" -H 'content-type: application/json' --data-binary "@$3" "$url$2")"
  else
    out="$(curl -s -m 60 -w '\n%{http_code}' -X "$1" "$url$2")"
  fi
  code="${out##*
}"
  body="${out%
*}"
  case "$code" in
    200) return 0 ;;
    422) echo "Plan rejected (no bake used):" >&2 ;;
    429) echo "Bake budget exhausted. Submit your plan." >&2 ;;
    409) echo "This episode is already submitted." >&2 ;;
    *) echo "Kitchen error $code:" >&2 ;;
  esac
  printf '%s\n' "$body" >&2
  exit 1
}
case "${1:-}" in
  brief) [ $# -eq 1 ] || usage; call GET /brief; printf '%s' "$body" | jq . ;;
  bake) [ $# -eq 2 ] || usage; [ -r "$2" ] || { echo "cannot read $2" >&2; exit 1; }
    call POST /test_bake "$2"; printf '%s\n' "$body" ;;
  submit) [ $# -eq 3 ] || usage
    for f in "$2" "$3"; do [ -r "$f" ] || { echo "cannot read $f" >&2; exit 1; }; done
    tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT
    jq -n --slurpfile p "$2" --rawfile n "$3" '{plan: $p[0], notes_md: $n}' > "$tmp" || exit 1
    call POST /submit "$tmp"; echo "PLAN RECEIVED. The task is finished." ;;
  *) usage ;;
esac
