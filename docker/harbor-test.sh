#!/bin/sh
# Harbor verifier: grade the episode the kitchen recorded. Runs in its own
# container; the only input from the trial is /state/episode.json.
set -eu
umask 077
split="${PIZZALAB_INSTANCE%-*}"
spec="$split=/data/$split/manifest.json"
refs="/data/$split/oracle.jsonl"
if [ "$split" != dev ]; then
  : "${PIZZALAB_SPLIT_KEY:?the split secret is not set on the runner}"
  key="$(mktemp)"
  trap 'rm -f "$key"' EXIT
  printf '%s' "$PIZZALAB_SPLIT_KEY" > "$key"
  spec="$spec:$key"
  refs="/data/$split/oracle.sealed.jsonl"
fi
out=/logs/verifier
pizzalab-sim grade-episode --split "$spec" --oracle "$refs" \
  --episode /state/episode.json --instance "$PIZZALAB_INSTANCE" > "$out/grade.json"
# Harbor rewards must be plain numbers. `reward` is the raw Bake Score (0-100 scale).
score="$(sed -n 's/.*"bake_score":\([-0-9.eE+]*\).*/\1/p' "$out/grade.json")"
[ -n "$score" ]
printf '{"reward": %s}\n' "$score" > "$out/reward.json"
chmod 644 "$out/grade.json" "$out/reward.json"
