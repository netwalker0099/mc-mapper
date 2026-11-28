#!/bin/sh
# Render schedule for the mcmap container.
#   RUN_AT=03:15     (default) render once a night at that local time (TZ of the container)
#   RUN_AT=interval  render every INTERVAL seconds instead (old behaviour)
# On start it renders straight away only if the maps are missing or older than 26 hours, so a
# redeploy doesn't trigger a run in the middle of the day. Only changed region files are drawn.
# Manual run:  docker compose exec mcmap sh -c 'python -m mcmap /out $WORLDS'   (add --force to redraw all)
RUN_AT="${RUN_AT:-03:15}"
INTERVAL="${INTERVAL:-1800}"

render() {
    echo "$(date '+%F %T') render start"
    # shellcheck disable=SC2086
    nice -n 15 python -m mcmap /out $WORLDS || echo "$(date '+%F %T') render failed"
    echo "$(date '+%F %T') render done"
}

if [ ! -f /out/index.json ] || [ -n "$(find /out/index.json -mmin +1560 2>/dev/null)" ]; then
    render
fi
while true; do
    if [ "$RUN_AT" = "interval" ]; then
        echo "next render in ${INTERVAL}s"
        sleep "$INTERVAL"
    else
        now=$(date +%s)
        next=$(date -d "today $RUN_AT" +%s)
        [ "$next" -le "$now" ] && next=$(date -d "tomorrow $RUN_AT" +%s)
        echo "next render $(date -d "@$next" '+%F %T %Z')"
        sleep $((next - now))
    fi
    render
done
