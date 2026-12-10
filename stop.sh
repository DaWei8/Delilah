#!/usr/bin/env bash
# Stop the running voice assistant
LOCK="${XDG_RUNTIME_DIR:-/tmp}/voice-assistant.lock"
if [ -s "$LOCK" ] && kill "$(cat "$LOCK")" 2>/dev/null; then
    echo "Stopped."
elif pkill -f "assistant\.py" 2>/dev/null; then
    echo "Stopped."
else
    echo "Not running."
fi
