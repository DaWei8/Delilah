#!/usr/bin/env bash
# Start the voice assistant with a crash-recovery watchdog
cd "$(dirname "$(readlink -f "$0")")"
LOG="${XDG_CACHE_HOME:-$HOME/.cache}/delilah/delilah.log"
mkdir -p "$(dirname "$LOG")"

# If invoked with --text (one-shot test), run directly without watchdog
for arg in "$@"; do
    if [ "$arg" = "--text" ]; then
        exec .venv/bin/python assistant.py "$@"
    fi
done

trap 'exit 0' TERM INT
while true; do
    .venv/bin/python assistant.py "$@" >>"$LOG" 2>&1
    rc=$?
    # Clean exit (0), SIGINT (130), or SIGTERM from stop.sh (143) -> stay stopped
    if [ "$rc" -eq 0 ] || [ "$rc" -eq 130 ] || [ "$rc" -eq 143 ]; then
        exit 0
    fi
    echo "[watchdog] Exited with code $rc, restarting in 2s…" >>"$LOG"
    sleep 2
done
