#!/bin/sh
# Start the kitchen for one instance. The split secret arrives as a mounted
# secret file; the dev split has a public secret and needs none.
set -eu
split="${PIZZALAB_INSTANCE%-*}"
spec="$split=/data/$split/manifest.json"
[ "$split" = dev ] || spec="$spec:/run/secrets/split_key"
exec pizzalab-sim kitchen --split "$spec" --instance "$PIZZALAB_INSTANCE" \
  --state-dir /state --bake-budget "${PIZZALAB_BAKE_BUDGET:-}"
