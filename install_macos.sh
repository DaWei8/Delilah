#!/usr/bin/env bash
# =============================================================================
# Delilah macOS One-Line Installer (Apple Silicon M1-M4 & Intel)
#
# Run in Terminal:
#   curl -fsSL https://raw.githubusercontent.com/DaWei8/Delilah/main/install_macos.sh | bash
#
# Or from an existing cloned folder:
#   ./install_macos.sh [--repo DaWei8/Delilah]
#
# Personal data lives strictly in ~/Library/Application Support/Delilah (0700).
# =============================================================================
set -euo pipefail

REPO="${DELILAH_REPO:-DaWei8/Delilah}"
BRANCH="${DELILAH_BRANCH:-main}"
INSTALL_DIR="${DELILAH_DIR:-$HOME/Library/Application Support/Delilah/app}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo)   REPO="$2"; shift 2 ;;
        --branch) BRANCH="$2"; shift 2 ;;
        --dir)    INSTALL_DIR="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

echo "==> Delilah macOS Installer ($(uname -m))"

# 1. Ensure Homebrew + Python 3.11 + PortAudio + FFmpeg
if ! command -v brew >/dev/null 2>&1; then
    if [[ -x /opt/homebrew/bin/brew ]]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [[ -x /usr/local/bin/brew ]]; then
        eval "$(/usr/local/bin/brew shellenv)"
    else
        echo "==> Installing Homebrew..."
        /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
        [[ -x /opt/homebrew/bin/brew ]] && eval "$(/opt/homebrew/bin/brew shellenv)"
        [[ -x /usr/local/bin/brew ]] && eval "$(/usr/local/bin/brew shellenv)"
    fi
fi

echo "==> Checking system dependencies (python@3.11, portaudio, ffmpeg)..."
brew list python@3.11 >/dev/null 2>&1 || brew install python@3.11
brew list portaudio   >/dev/null 2>&1 || brew install portaudio
brew list ffmpeg      >/dev/null 2>&1 || brew install ffmpeg

PY_BIN="$(brew --prefix python@3.11)/bin/python3.11"
[[ -x "$PY_BIN" ]] || PY_BIN="$(command -v python3)"
echo "    Python: $PY_BIN"

# 2. Acquire Delilah source (local checkout or GitHub archive)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/assistant.py" ]]; then
    INSTALL_DIR="$SCRIPT_DIR"
    echo "==> Using existing folder: $INSTALL_DIR"
else
    mkdir -p "$(dirname "$INSTALL_DIR")"
    TMP_ZIP="$(mktemp /tmp/delilah-mac.XXXXXX.zip)"
    TMP_DIR="$(mktemp -d /tmp/delilah-mac.XXXXXX)"
    ZIP_URL="https://github.com/${REPO}/archive/refs/heads/${BRANCH}.zip"
    echo "==> Downloading Delilah from ${ZIP_URL}..."
    curl -fL "$ZIP_URL" -o "$TMP_ZIP"
    unzip -q "$TMP_ZIP" -d "$TMP_DIR"
    INNER="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    mkdir -p "$INSTALL_DIR"
    cp -R "$INNER"/. "$INSTALL_DIR"/
    rm -rf "$TMP_ZIP" "$TMP_DIR"
    echo "    Installed to: $INSTALL_DIR"
fi

# 3. Create .venv & install Python packages (with Apple Silicon Metal GPU acceleration!)
VENV_DIR="$INSTALL_DIR/.venv"
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    echo "==> Creating virtual environment..."
    "$PY_BIN" -m venv "$VENV_DIR"
fi

echo "==> Installing Python packages..."
"$VENV_DIR/bin/pip" install --upgrade pip setuptools wheel --quiet
if [[ -f "$INSTALL_DIR/requirements.txt" ]]; then
    MAC_REQS="$(mktemp /tmp/delilah-mac-reqs.XXXXXX.txt)"
    grep -Ev '^\s*(pygobject|dbus-python|evdev|python-xlib|livekit)\b' "$INSTALL_DIR/requirements.txt" > "$MAC_REQS" || true
    if [[ "$(uname -m)" == "arm64" ]]; then
        CMAKE_ARGS="-DGGML_METAL=on" "$VENV_DIR/bin/pip" install --prefer-binary \
            --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/metal -r "$MAC_REQS"
    else
        "$VENV_DIR/bin/pip" install --prefer-binary \
            --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r "$MAC_REQS"
    fi
    rm -f "$MAC_REQS"
fi
"$VENV_DIR/bin/pip" install --prefer-binary psutil --quiet

# 4. Seed local config with GitHub repo (0700 privacy)
CFG_DIR="$HOME/Library/Application Support/Delilah"
mkdir -p "$CFG_DIR"
chmod 700 "$CFG_DIR"
if [[ ! -f "$CFG_DIR/config.toml" ]]; then
    cat > "$CFG_DIR/config.toml" <<EOF
github_repo = "$REPO"
update_channel = "latest"
EOF
    chmod 600 "$CFG_DIR/config.toml"
fi

# 5. Create clickable ~/Applications/Delilah.app & ~/Applications/Delilah Hub.app bundles
make_app() {
    local app_name="$1"
    local script_file="$2"
    local bundle="$HOME/Applications/${app_name}.app"
    mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
    cat > "$bundle/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>${app_name}</string>
  <key>CFBundleExecutable</key><string>launch</string>
  <key>CFBundleIdentifier</key><string>com.delilah.$(echo "$app_name" | tr '[:upper:] ' '[:lower:]-')</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>NSMicrophoneUsageDescription</key><string>Delilah listens locally for your wake word and voice commands.</string>
</dict></plist>
PLIST
    cat > "$bundle/Contents/MacOS/launch" <<SH
#!/usr/bin/env bash
cd "$INSTALL_DIR"
exec "$VENV_DIR/bin/python" "$INSTALL_DIR/$script_file" "\$@"
SH
    chmod +x "$bundle/Contents/MacOS/launch"
}

make_app "Delilah" "assistant.py"
make_app "Delilah Hub" "hub.py"

# 6. Install launchd LaunchAgent for automatic startup on login
AGENT_DIR="$HOME/Library/LaunchAgents"
mkdir -p "$AGENT_DIR"
PLIST_PATH="$AGENT_DIR/com.delilah.assistant.plist"
cat > "$PLIST_PATH" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.delilah.assistant</string>
  <key>ProgramArguments</key><array>
    <string>$VENV_DIR/bin/python</string>
    <string>$INSTALL_DIR/assistant.py</string>
  </array>
  <key>WorkingDirectory</key><string>$INSTALL_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
</dict></plist>
PLIST

echo ""
echo "Delilah is installed on macOS!"
echo "  - Open ~/Applications/Delilah.app (or Delilah Hub.app) from Finder or Spotlight."
echo "  - On first launch, macOS will ask for Microphone permission (100% local)."
echo "  - Optional: install BlackHole 2ch (brew install blackhole-2ch) to capture remote audio in online meetings."
echo "  - Personal data stays 100% local in: $CFG_DIR"
