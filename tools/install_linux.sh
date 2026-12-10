#!/usr/bin/env bash
# Put Delilah's launchers in the app grid for the person running this, pointing at wherever this copy lives.
# Nothing personal is written into the program folder: the launchers go to ~/.local/share/applications.
set -e
DIR="$(dirname "$(dirname "$(readlink -f "$0")")")"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
for f in delilah-hub voice-assistant; do
    sed "s|@DELILAH_DIR@|$DIR|g" "$DIR/$f.desktop.in" > "$APPS/$f.desktop"
    echo "Installed $APPS/$f.desktop"
done
