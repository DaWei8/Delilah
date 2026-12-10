#!/usr/bin/env bash
# =============================================================================
# Delilah Linux Bootstrap Downloader & Installer (Ubuntu/Debian, Fedora, Arch)
#
# One-liner from GitHub:
#   DELILAH_REPO="owner/repo" bash -c "$(curl -fsSL https://raw.githubusercontent.com/owner/repo/main/install.sh)"
#
# Or run from an existing downloaded folder:
#   ./install.sh [--repo owner/repo]
#
# Personal data lives strictly in ~/.local/share/delilah & ~/.config/delilah (0700).
# =============================================================================
set -euo pipefail

REPO="${DELILAH_REPO:-}"
INSTALL_DIR="${DELILAH_DIR:-$HOME/.local/opt/delilah}"
BRANCH="${DELILAH_BRANCH:-main}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo) REPO="$2"; shift 2 ;;
        --dir)  INSTALL_DIR="$2"; shift 2 ;;
        --branch) BRANCH="$2"; shift 2 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

echo "==> Delilah Linux Installer"

# 1. Install OS packages (Debian/Ubuntu, Fedora, Arch)
install_sys_deps() {
    if command -v apt-get >/dev/null 2>&1; then
        echo "==> Checking system packages (apt)…"
        sudo apt-get update -qq
        sudo apt-get install -y -qq \
            python3 python3-venv python3-pip python3-gi gir1.2-glib-2.0 \
            libportaudio2 pulseaudio-utils xdotool x11-utils espeak-ng curl unzip git
    elif command -v dnf >/dev/null 2>&1; then
        echo "==> Checking system packages (dnf)…"
        sudo dnf install -y \
            python3 python3-pip python3-gobject portaudio pulseaudio-utils \
            xdotool xorg-x11-utils espeak-ng curl unzip git
    elif command -v pacman >/dev/null 2>&1; then
        echo "==> Checking system packages (pacman)…"
        sudo pacman -Sy --noconfirm --needed \
            python python-pip python-gobject portaudio libpulse \
            xdotool xorg-xprop espeak-ng curl unzip git
    else
        echo "Warning: Unsupported package manager; ensure Python 3.10+, PortAudio, PulseAudio/PipeWire, and xdotool are installed."
    fi
}

if [[ "${DELILAH_SKIP_SYS_DEPS:-0}" != "1" ]]; then
    install_sys_deps
fi

# 2. Obtain or update Delilah program files
SCRIPT_SRC="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"
if [[ -f "${SCRIPT_SRC}/assistant.py" && -f "${SCRIPT_SRC}/hub.py" && -z "$REPO" ]]; then
    INSTALL_DIR="$SCRIPT_SRC"
    echo "==> Installing in-place at ${INSTALL_DIR}"
else
    if [[ -z "$REPO" ]]; then
        echo "Error: Set DELILAH_REPO='owner/repo' (or pass --repo owner/repo) when bootstrapping remotely." >&2
        exit 1
    fi
    mkdir -p "$(dirname "$INSTALL_DIR")"
    if command -v git >/dev/null 2>&1; then
        if [[ -d "${INSTALL_DIR}/.git" ]]; then
            echo "==> Pulling latest from github.com/${REPO} (${BRANCH})…"
            git -C "$INSTALL_DIR" fetch --depth=1 origin "$BRANCH"
            git -C "$INSTALL_DIR" reset --hard "origin/${BRANCH}"
        else
            echo "==> Cloning github.com/${REPO} into ${INSTALL_DIR}…"
            rm -rf "$INSTALL_DIR"
            git clone --depth=1 --branch "$BRANCH" "https://github.com/${REPO}.git" "$INSTALL_DIR"
        fi
    else
        echo "==> Downloading archive from github.com/${REPO}…"
        TMP_ZIP="$(mktemp --suffix=.zip)"
        TMP_DIR="$(mktemp -d)"
        curl -fsSL "https://api.github.com/repos/${REPO}/zipball/${BRANCH}" -o "$TMP_ZIP"
        unzip -q "$TMP_ZIP" -d "$TMP_DIR"
        SUB="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
        mkdir -p "$INSTALL_DIR"
        cp -a "${SUB}/." "$INSTALL_DIR/"
        rm -rf "$TMP_ZIP" "$TMP_DIR"
    fi
fi

# 3. Python virtual environment & dependencies
echo "==> Setting up Python virtual environment (.venv)…"
if [[ ! -x "${INSTALL_DIR}/.venv/bin/python" ]]; then
    python3 -m venv --system-site-packages "${INSTALL_DIR}/.venv"
fi
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade -q pip
"${INSTALL_DIR}/.venv/bin/pip" install -q -r "${INSTALL_DIR}/requirements.txt"

# 4. Configure GitHub repo for 1-click Hub updates & lock local data permissions
"${INSTALL_DIR}/.venv/bin/python" - <<PYEOF
import sys
sys.path.insert(0, ${INSTALL_DIR@Q})
import paths, updater
paths.harden_permissions()
repo = ${REPO@Q}
if repo:
    updater.set_github_repo(repo)
PYEOF

# 5. Desktop launchers (.desktop)
if [[ -f "${INSTALL_DIR}/tools/install_linux.sh" ]]; then
    bash "${INSTALL_DIR}/tools/install_linux.sh"
fi

# 6. User systemd service (~/.config/systemd/user/delilah.service)
if command -v systemctl >/dev/null 2>&1; then
    UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    mkdir -p "$UNIT_DIR"
    cat > "${UNIT_DIR}/delilah.service" <<EOF
[Unit]
Description=Delilah Local Voice Assistant
After=graphical-session.target pipewire.service pulseaudio.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart=${INSTALL_DIR}/.venv/bin/python -u ${INSTALL_DIR}/assistant.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload || true
    systemctl --user enable --now delilah.service || true
    echo "==> systemd user service 'delilah.service' enabled and started."
fi

echo ""
echo "Delilah is installed on Linux!"
echo "  • Program folder : ${INSTALL_DIR}"
echo "  • Private data   : ~/.local/share/delilah (0700, local-only)"
echo "  • Open Hub       : ${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/hub.py"
echo "  • 1-Click Updates: Delilah Hub -> Settings -> Updates & bug fixes"
