#!/usr/bin/env bash
# Give ~/Applications/Delilah.app and ~/Applications/Delilah Hub.app the Delilah icon.
# Builds a macOS .icns from assets/delilah.png with the built-in `sips` and `iconutil`,
# then refreshes Finder / Launchpad so the new icon shows straight away.
#
#   bash tools/mac_icons.sh [path-to-delilah-app-folder]     (default: ~/.delilah/app)
set -euo pipefail

APP_DIR="${1:-$HOME/.delilah/app}"
SRC="$APP_DIR/assets/delilah.png"
LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

if [[ ! -f "$SRC" ]]; then
    TMP_PNG="$(mktemp /tmp/delilah-icon-src.XXXXXX.png)"
    curl -fsSL "https://raw.githubusercontent.com/DaWei8/Delilah/main/assets/delilah.png" -o "$TMP_PNG"
    SRC="$TMP_PNG"
fi

WORK="$(mktemp -d /tmp/delilah-icon.XXXXXX)"
SET="$WORK/Delilah.iconset"
mkdir -p "$SET"
for s in 16 32 128 256 512; do
    sips -z "$s" "$s" "$SRC" --out "$SET/icon_${s}x${s}.png" >/dev/null
    d=$((s * 2))
    sips -z "$d" "$d" "$SRC" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$SET" -o "$WORK/Delilah.icns"

for app in "Delilah" "Delilah Hub"; do
    bundle="$HOME/Applications/${app}.app"
    [[ -d "$bundle" ]] || continue
    mkdir -p "$bundle/Contents/Resources"
    cp "$WORK/Delilah.icns" "$bundle/Contents/Resources/Delilah.icns"
    /usr/libexec/PlistBuddy -c "Delete :CFBundleIconFile" "$bundle/Contents/Info.plist" >/dev/null 2>&1 || true
    /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string Delilah" "$bundle/Contents/Info.plist"
    touch "$bundle"
    [[ -x "$LSREG" ]] && "$LSREG" -f "$bundle" >/dev/null 2>&1 || true
    echo "    Icon set: $bundle"
done

rm -rf "$WORK" "${TMP_PNG:-}"
killall Dock >/dev/null 2>&1 || true     # Launchpad / Applications caches icons; this refreshes it
