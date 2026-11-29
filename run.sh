#!/bin/sh
# Render schedule for the mcmap container.
#   RUN_AT=03:15     (default) render once a night at that local time (TZ of the container)
#   RUN_AT=interval  render every INTERVAL seconds instead
# Manual refresh: write "changed" or "all" to /out/refresh.request (gameadmin's Refresh button
# does this through the Docker API); the loop picks it up within 10 seconds. Runs never overlap:
# everything goes through this one loop. On start it renders at once only if the maps are missing
# or older than 26 hours. Progress: /out/status.json; past runs: /out/history.json.
RUN_AT="${RUN_AT:-03:15}"
INTERVAL="${INTERVAL:-1800}"
REQ=/out/refresh.request

render() {   # $1 = trigger, $2 = "all" to redraw everything
    force=""
    [ "$2" = "all" ] && force="--force"
    echo "$(date '+%F %T') render start ($1${force:+, everything})"
    # shellcheck disable=SC2086
    nice -n 15 python -m mcmap /out $WORLDS --trigger="$1" $force || echo "$(date '+%F %T') render failed"
    echo "$(date '+%F %T') render done"
}

next_run() {
    now=$(date +%s)
    if [ "$RUN_AT" = "interval" ]; then
        echo $((now + INTERVAL))
    else
        n=$(date -d "today $RUN_AT" +%s)
        [ "$n" -le "$now" ] && n=$(date -d "tomorrow $RUN_AT" +%s)
        echo "$n"
    fi
}

rm -f "$REQ"
if [ ! -f /out/index.json ] || [ -n "$(find /out/index.json -mmin +1560 2>/dev/null)" ]; then
    render startup
fi
next=$(next_run)
echo "next render $(date -d "@$next" '+%F %T %Z')"
while true; do
    if [ -f "$REQ" ]; then
        mode=$(head -c 16 "$REQ" | tr -cd 'a-z')
        rm -f "$REQ"
        render manual "$mode"
        echo "next render $(date -d "@$next" '+%F %T %Z')"
    elif [ "$(date +%s)" -ge "$next" ]; then
        # optional hook before the scheduled render, e.g. archive the current tiles
        # (PRE_RENDER_HOOK in compose.yaml; a failing hook never stops the render)
        if [ -n "${PRE_RENDER_HOOK:-}" ]; then
            echo "$(date '+%F %T') pre-render hook: $(sh -c "$PRE_RENDER_HOOK" 2>&1 | tail -1)"
        fi
        render "$([ "$RUN_AT" = interval ] && echo scheduled || echo nightly)"
        next=$(next_run)
        echo "next render $(date -d "@$next" '+%F %T %Z')"
    fi
    sleep 10
done
