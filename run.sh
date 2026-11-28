#!/bin/sh
# Render loop: every INTERVAL seconds re-render the worlds in WORLDS ("name=/path ..."), only
# region files that changed since the last run. Low priority so the game servers come first.
INTERVAL="${INTERVAL:-1800}"
while true; do
    echo "$(date '+%F %T') render start"
    # shellcheck disable=SC2086
    nice -n 15 python -m mcmap /out $WORLDS || echo "$(date '+%F %T') render failed"
    echo "$(date '+%F %T') render done; next in ${INTERVAL}s"
    sleep "$INTERVAL"
done
