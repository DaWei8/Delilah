#!/usr/bin/env bash
# =============================================================================
# Delilah macOS Installer (Apple Silicon M1-M4 & Intel, Bash 3.2+ compatible)
#
# Run in Terminal:
#   curl -fsSL https://raw.githubusercontent.com/DaWei8/Delilah/main/install_macos.sh -o /tmp/install_delilah.sh && bash /tmp/install_delilah.sh
#
# Or one-line pipe (interactive sudo prompts auto-bind to /dev/tty):
#   curl -fsSL https://raw.githubusercontent.com/DaWei8/Delilah/main/install_macos.sh | bash
#
# App & venv live in ~/.delilah/app (no spaces in shebangs).
# Personal data lives strictly in ~/Library/Application Support/Delilah (0700).
# =============================================================================
set -euo pipefail

REPO="${DELILAH_REPO:-DaWei8/Delilah}"
BRANCH="${DELILAH_BRANCH:-main}"
# IMPORTANT: Keep .venv path free of spaces so macOS kernel shebangs (#!/.../python) never split on "Application Support"
INSTALL_DIR="${DELILAH_DIR:-$HOME/.delilah/app}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo)   REPO="$2"; shift 2 ;;
        --branch) BRANCH="$2"; shift 2 ;;
        --dir)    INSTALL_DIR="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

echo "==> Delilah macOS Installer ($(uname -m))"

# 0. Auto-detect macOS System Proxy (Clash Verge / Shadowsocks / V2Ray / Corporate Proxy)
#    macOS Terminal ignores System Settings proxies unless http_proxy / https_proxy are exported.
detect_macos_proxy() {
    if [[ -n "${https_proxy:-}${HTTPS_PROXY:-}${all_proxy:-}${ALL_PROXY:-}" ]]; then
        return 0
    fi
    if command -v scutil >/dev/null 2>&1; then
        local sc
        sc="$(scutil --proxy 2>/dev/null || true)"
        local https_on https_host https_port http_on http_host http_port socks_on socks_host socks_port
        https_on="$(printf '%s\n' "$sc" | awk '/HTTPSEnable/ {print $3; exit}')"
        https_host="$(printf '%s\n' "$sc" | awk '/HTTPSProxy/ {print $3; exit}')"
        https_port="$(printf '%s\n' "$sc" | awk '/HTTPSPort/ {print $3; exit}')"
        http_on="$(printf '%s\n' "$sc" | awk '/HTTPEnable/ {print $3; exit}')"
        http_host="$(printf '%s\n' "$sc" | awk '/HTTPProxy/ {print $3; exit}')"
        http_port="$(printf '%s\n' "$sc" | awk '/HTTPPort/ {print $3; exit}')"
        socks_on="$(printf '%s\n' "$sc" | awk '/SOCKSEnable/ {print $3; exit}')"
        socks_host="$(printf '%s\n' "$sc" | awk '/SOCKSProxy/ {print $3; exit}')"
        socks_port="$(printf '%s\n' "$sc" | awk '/SOCKSPort/ {print $3; exit}')"

        if [[ "$https_on" == "1" && -n "$https_host" && -n "$https_port" ]]; then
            export https_proxy="http://${https_host}:${https_port}"
            export HTTPS_PROXY="$https_proxy"
        fi
        if [[ "$http_on" == "1" && -n "$http_host" && -n "$http_port" ]]; then
            export http_proxy="http://${http_host}:${http_port}"
            export HTTP_PROXY="$http_proxy"
            [[ -z "${https_proxy:-}" ]] && export https_proxy="$http_proxy" HTTPS_PROXY="$http_proxy"
        elif [[ -n "${https_proxy:-}" ]]; then
            export http_proxy="$https_proxy" HTTP_PROXY="$https_proxy"
        fi
        if [[ -z "${https_proxy:-}" && "$socks_on" == "1" && -n "$socks_host" && -n "$socks_port" ]]; then
            export ALL_PROXY="socks5h://${socks_host}:${socks_port}"
            export all_proxy="$ALL_PROXY"
        fi
    fi
    # If an HTTP(S) proxy is active, clear SOCKS all_proxy so Python httpx/huggingface_hub never demands socksio
    if [[ -n "${https_proxy:-}${HTTPS_PROXY:-}" ]]; then
        unset all_proxy ALL_PROXY
    fi
    if [[ -n "${https_proxy:-}" ]]; then
        echo "    Using HTTP(S) proxy: ${https_proxy}"
    elif [[ -n "${ALL_PROXY:-}" ]]; then
        echo "    Detected macOS SOCKS proxy: ${ALL_PROXY}"
    fi
}
detect_macos_proxy
export HOMEBREW_NO_AUTO_UPDATE=1
export PIP_USE_DEPRECATED=legacy-certs

# 1. Ensure Xcode Command Line Tools + Homebrew + Python 3.11 + PortAudio + FFmpeg + CMake
if [[ -x /opt/homebrew/bin/brew ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
    eval "$(/usr/local/bin/brew shellenv)"
fi

if ! command -v brew >/dev/null 2>&1; then
    echo "==> Homebrew not found. Installing Homebrew (enter your Mac password if prompted)..."
    HB_SCRIPT="$(mktemp /tmp/homebrew-install.XXXXXX.sh)"
    curl -fsSL --connect-timeout 20 --retry 3 https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$HB_SCRIPT"
    if [[ -r /dev/tty ]]; then
        /bin/bash "$HB_SCRIPT" < /dev/tty
    else
        /bin/bash "$HB_SCRIPT"
    fi
    rm -f "$HB_SCRIPT"
    [[ -x /opt/homebrew/bin/brew ]] && eval "$(/opt/homebrew/bin/brew shellenv)"
    [[ -x /usr/local/bin/brew ]] && eval "$(/usr/local/bin/brew shellenv)"
fi

echo "==> Checking system dependencies (python@3.11, portaudio, ffmpeg, cmake)..."
# Note: On macOS Tahoe (26+), `brew install python@3.11` pours the bottle cleanly but its sandboxed
# `ensurepip` postinstall step can return exit code 1 due to `platform.mac_ver()` returning '' inside
# pip's vendored truststore. Tolerate non-zero postinstall when the bottle itself installed cleanly.
brew list python@3.11 >/dev/null 2>&1 || brew install python@3.11 || true
for pkg in portaudio ffmpeg cmake; do
    brew list "$pkg" >/dev/null 2>&1 || brew install "$pkg"
done

PY_BIN="$(brew --prefix python@3.11 2>/dev/null)/bin/python3.11"
[[ -x "$PY_BIN" ]] || PY_BIN="/opt/homebrew/opt/python@3.11/bin/python3.11"
[[ -x "$PY_BIN" ]] || PY_BIN="/usr/local/opt/python@3.11/bin/python3.11"
[[ -x "$PY_BIN" ]] || PY_BIN="$(command -v python3)"
echo "    Python: $PY_BIN ($("$PY_BIN" --version 2>&1))"

# 2. Acquire Delilah source (Bash 3.2-safe under `curl ... | bash` where BASH_SOURCE is unset)
SCRIPT_SRC="${BASH_SOURCE[0]-}"
SCRIPT_DIR=""
if [[ -n "$SCRIPT_SRC" && -f "$SCRIPT_SRC" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "$SCRIPT_SRC")" 2>/dev/null && pwd || true)"
fi

if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/assistant.py" && "$SCRIPT_DIR" != *" "* ]]; then
    INSTALL_DIR="$SCRIPT_DIR"
    echo "==> Using existing folder: $INSTALL_DIR"
else
    mkdir -p "$(dirname "$INSTALL_DIR")"
    TMP_ZIP="$(mktemp /tmp/delilah-mac.XXXXXX.zip)"
    TMP_DIR="$(mktemp -d /tmp/delilah-mac.XXXXXX)"
    ZIP_URL="https://github.com/${REPO}/archive/refs/heads/${BRANCH}.zip"
    echo "==> Downloading Delilah from ${ZIP_URL}..."
    curl -fL --connect-timeout 20 --retry 3 "$ZIP_URL" -o "$TMP_ZIP"
    unzip -q "$TMP_ZIP" -d "$TMP_DIR"
    INNER="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    mkdir -p "$INSTALL_DIR"
    cp -R "$INNER"/. "$INSTALL_DIR"/
    rm -rf "$TMP_ZIP" "$TMP_DIR"
    echo "    Installed to: $INSTALL_DIR"
fi

# 3. Create .venv (--without-pip first so we inject the macOS Tahoe `platform.mac_ver()` .pth fix
#    before `ensurepip` & `pip` load `pip._vendor.truststore` and `packaging.tags`)
VENV_DIR="$INSTALL_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
    echo "==> Creating virtual environment..."
    "$PY_BIN" -m venv --without-pip "$VENV_DIR"
fi

SITE_PKGS="$("$VENV_PY" -c 'import site; print([p for p in site.getsitepackages() if "site-packages" in p][0])')"
mkdir -p "$SITE_PKGS"
cat > "$SITE_PKGS/_delilah_macos_fix.py" <<'PYFIX'
import platform
import subprocess

if not platform.mac_ver()[0]:
    try:
        _v = subprocess.check_output(
            ["/usr/bin/sw_vers", "-productVersion"], text=True, stderr=subprocess.DEVNULL, timeout=2
        ).strip()
    except Exception:
        _v = ""
    _v = _v if (_v and _v[0].isdigit()) else "15.0"
    _m = platform.machine() or "arm64"
    platform.mac_ver = lambda release=_v, versioninfo=("", "", ""), machine=_m: (release, versioninfo, machine)
PYFIX
echo "import _delilah_macos_fix" > "$SITE_PKGS/_delilah_macos_fix.pth"

if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
    echo "==> Bootstrapping pip..."
    if ! "$VENV_PY" -m ensurepip --upgrade --default-pip >/dev/null 2>&1; then
        echo "    ensurepip hit Homebrew pip-26.2 bug; bootstrapping pip directly into venv..."
        "$VENV_PY" - "$SITE_PKGS" <<'PYBOOTSTRAP'
import ensurepip, glob, os, sys, urllib.request, zipfile, tempfile
sp = sys.argv[1]
bundled_dir = os.path.join(os.path.dirname(ensurepip.__file__), "_bundled")
whls = sorted(glob.glob(os.path.join(bundled_dir, "*.whl")))
# Prefer unpacking a clean pip 24.3.1 wheel if pip 26.x bundled wheel is broken, else unpack bundled wheels
try:
    with tempfile.NamedTemporaryFile(suffix=".whl") as tf:
        urllib.request.urlretrieve(
            "https://files.pythonhosted.org/packages/py3/p/pip/pip-24.3.1-py3-none-any.whl",
            tf.name,
        )
        with zipfile.ZipFile(tf.name) as zf:
            zf.extractall(sp)
except Exception:
    for w in whls:
        with zipfile.ZipFile(w) as zf:
            zf.extractall(sp)
PYBOOTSTRAP
    fi
fi

echo "==> Upgrading pip, setuptools, and wheel..."
"$VENV_PY" -m pip install --upgrade "pip>=24.3,<26" setuptools wheel --quiet || true

echo "==> Installing Delilah core macOS packages..."
"$VENV_PY" -m pip install --prefer-binary \
    PyQt6 PyQt6-WebEngine QtAwesome QtPy \
    pillow qrcode PyYAML psutil cryptography \
    requests beautifulsoup4 lxml trafilatura ddgs \
    numpy scipy sounddevice soundfile onnxruntime tokenizers \
    huggingface_hub tqdm rapidfuzz faster-whisper \
    torch pocket-tts "vosk==0.3.44" kokoro-onnx cmudict \
    google-api-python-client google-auth-httplib2 google-auth-oauthlib

echo "==> Installing local LLM runtime (llama-cpp-python)..."
if [[ "$(uname -m)" == "arm64" ]]; then
    CMAKE_ARGS="-DGGML_METAL=on" "$VENV_PY" -m pip install --prefer-binary \
        --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/metal \
        llama-cpp-python || \
    CMAKE_ARGS="-DGGML_METAL=on" "$VENV_PY" -m pip install llama-cpp-python
else
    "$VENV_PY" -m pip install --prefer-binary \
        --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
        llama-cpp-python || \
    "$VENV_PY" -m pip install llama-cpp-python
fi

echo "==> Installing optional OCR & media helpers..."
"$VENV_PY" -m pip install --prefer-binary opencv-python rapidocr-onnxruntime yt-dlp dateparser --quiet || true

# 4. Seed local config with GitHub repo (0700 privacy in ~/Library/Application Support/Delilah)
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
  <key>LSUIElement</key><false/>
  <key>NSMicrophoneUsageDescription</key><string>Delilah listens locally for your wake word and voice commands.</string>
</dict></plist>
PLIST
    cat > "$bundle/Contents/MacOS/launch" <<SH
#!/usr/bin/env bash
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
# Inherit macOS System Proxy (e.g. Clash Verge) when launched from Finder / Spotlight
if [[ -z "\${https_proxy:-}" ]] && command -v scutil >/dev/null 2>&1; then
    _sc="\$(scutil --proxy 2>/dev/null || true)"
    if [[ "\$(printf '%s\n' "\$_sc" | awk '/HTTPSEnable/ {print \$3; exit}')" == "1" ]]; then
        _h="\$(printf '%s\n' "\$_sc" | awk '/HTTPSProxy/ {print \$3; exit}')"
        _p="\$(printf '%s\n' "\$_sc" | awk '/HTTPSPort/ {print \$3; exit}')"
        [[ -n "\$_h" && -n "\$_p" ]] && export https_proxy="http://\${_h}:\${_p}" HTTPS_PROXY="http://\${_h}:\${_p}" http_proxy="http://\${_h}:\${_p}" HTTP_PROXY="http://\${_h}:\${_p}"
    fi
fi
cd "$INSTALL_DIR"
exec "$VENV_PY" "$INSTALL_DIR/$script_file" "\$@"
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
    <string>$HOME/Applications/Delilah.app/Contents/MacOS/launch</string>
  </array>
  <key>WorkingDirectory</key><string>$INSTALL_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
</dict></plist>
PLIST

echo ""
echo "Delilah is installed on macOS!"
echo "  - Open ~/Applications/Delilah Hub.app (or Delilah.app) from Finder or Spotlight."
echo "  - First launch opens Setup so you can pick your local speech & voice packs."
echo "  - Allow Microphone permission when macOS prompts (100% local)."
echo "  - Optional: install BlackHole 2ch (brew install blackhole-2ch) for online meeting audio."
echo "  - Personal data stays 100% local in: $CFG_DIR"
