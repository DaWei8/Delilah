"""Cross-platform 'Send to Phone or Other Device' engine for Delilah's Drop Shelf & Hub.

Discovers and dispatches files or text snippets across:
  1. Delilah Wi-Fi Phone Link (`phone_link.py` — instant local Wi-Fi outbox for iPhone & Android on all 3 OSes)
  2. LocalSend (cross-platform Wi-Fi AirDrop to iPhone, Android, macOS, Windows, and Linux)
  3. KDE Connect (`kdeconnect-cli`) for paired Android phones & desktops
  4. Android USB / Wireless ADB (`adb push` to `/sdcard/Download/` + MediaScanner refresh for instant Gallery visibility)
  5. Bluetooth & native OS device transfer (`bluetooth-sendto` / `blueman-sendto` on Linux,
     AirDrop / `Bluetooth File Exchange.app` on macOS, `fsquirt.exe` on Windows)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import paths


def _stage_items_as_files(items: list[dict]) -> tuple[list[Path], list[str]]:
    """Convert Drop Shelf items into concrete local file paths (staging text snippets or non-$HOME files
    under `~/Downloads/.delilah-share` so Snap-confined apps like LocalSend can read them)."""
    files: list[Path] = []
    texts: list[str] = []
    home = str(Path.home())
    share_dir = Path.home() / "Downloads" / ".delilah-share"

    for it in items:
        p_str = (it.get("path") or "").strip()
        txt = (it.get("text") or "").strip()
        if p_str:
            p = Path(p_str).expanduser()
            if p.exists():
                files.append(p)
                continue
        if txt:
            texts.append(txt)

    if texts and not files:
        share_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                share_dir.chmod(0o700)
            except OSError:
                pass
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fp = share_dir / f"delilah-note-{stamp}.txt"
        fp.write_text("\n\n".join(texts), encoding="utf-8")
        files.append(fp)

    return files, texts


def _ensure_home_accessible(files: list[Path]) -> list[Path]:
    """Ensure paths sit under $HOME when invoking Snap-confined apps (e.g. /snap/bin/localsend)."""
    home = str(Path.home())
    share_dir = Path.home() / "Downloads" / ".delilah-share"
    out: list[Path] = []
    for f in files:
        if str(f.resolve()).startswith(home):
            out.append(f)
        else:
            share_dir.mkdir(parents=True, exist_ok=True)
            dst = share_dir / f.name
            try:
                shutil.copy2(f, dst)
                out.append(dst)
            except Exception:
                out.append(f)
    return out


def _find_localsend() -> str:
    for name in ("localsend", "localsend_app"):
        w = shutil.which(name)
        if w:
            return w
    if sys.platform == "darwin":
        for p in (Path("/Applications/LocalSend.app"), Path.home() / "Applications" / "LocalSend.app"):
            if p.exists():
                return str(p)
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            exe = Path(local_app) / "Programs" / "LocalSend" / "localsend_app.exe"
            if exe.is_file():
                return str(exe)
    return ""


def _kde_devices() -> list[tuple[str, str]]:
    """Return `[(device_id, device_name)]` of currently reachable KDE Connect devices."""
    if not shutil.which("kdeconnect-cli"):
        return []
    try:
        out = subprocess.run(
            ["kdeconnect-cli", "--list-available", "--id-name-only"],
            capture_output=True, text=True, timeout=1.5,
        ).stdout or ""
    except Exception:
        return []
    devs: list[tuple[str, str]] = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split(" ", 1)
        if len(parts) == 2:
            devs.append((parts[0].strip(), parts[1].strip()))
    return devs


def _adb_devices() -> list[tuple[str, str]]:
    """Return `[(serial, model_name)]` of connected USB / Wireless ADB Android devices."""
    if not shutil.which("adb"):
        return []
    try:
        lines = (subprocess.run(
            ["adb", "devices", "-l"], capture_output=True, text=True, timeout=1.2
        ).stdout or "").splitlines()[1:]
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    for ln in lines:
        if "\tdevice" not in ln and " device " not in ln:
            continue
        parts = ln.split()
        if not parts:
            continue
        serial = parts[0]
        model = "Android Phone"
        for p in parts[1:]:
            if p.startswith("model:"):
                model = p.split(":", 1)[1].replace("_", " ") or model
        out.append((serial, model))
    return out


def _connected_bt_file_devices() -> list[tuple[str, str]]:
    """Return `[(mac, name)]` of connected Bluetooth phones/computers on Linux when bluetooth-sendto exists."""
    if not sys.platform.startswith("linux"):
        return []
    if not (shutil.which("bluetooth-sendto") or shutil.which("blueman-sendto")):
        return []
    if not shutil.which("bluetoothctl"):
        return []
    try:
        out = subprocess.run(
            ["bluetoothctl", "devices", "Connected"], capture_output=True, text=True, timeout=1.2
        ).stdout or ""
    except Exception:
        return []
    devs: list[tuple[str, str]] = []
    for ln in out.splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", ln.strip())
        if not m:
            continue
        mac, name = m.groups()
        try:
            info = subprocess.run(
                ["bluetoothctl", "info", mac], capture_output=True, text=True, timeout=0.8
            ).stdout or ""
        except Exception:
            info = ""
        # Exclude pure audio headsets/speakers that do not accept OBEX file push
        if re.search(r"Icon:\s*(?:audio-|input-)", info):
            continue
        devs.append((mac, name.strip()))
    return devs


def list_targets() -> list[dict]:
    """Return available 'Send to Phone or Device' targets in priority order:
    `[{'id': str, 'label': str, 'icon': str, 'section': str}]`."""
    targets: list[dict] = []

    # 1. Delilah Wi-Fi Phone Link (works with both iPhone & Android on all 3 OSes)
    try:
        import phone_link
        paired = phone_link.devices()
    except Exception:
        paired = []
    if paired:
        for p in paired[:3]:
            nm = (p.get("name") or "Phone").strip()
            targets.append({
                "id": f"wifi:{p['id']}",
                "label": f"Send to {nm} (Delilah Wi-Fi)",
                "icon": "phone",
                "section": "direct",
            })
    else:
        targets.append({
            "id": "wifi:outbox",
            "label": "Send to Phone (Delilah Wi-Fi)",
            "icon": "phone",
            "section": "direct",
        })

    # 2. Direct connected Android / KDE Connect devices
    for dev_id, dev_name in _kde_devices():
        targets.append({
            "id": f"kde:{dev_id}",
            "label": f"Send to {dev_name} (KDE Connect)",
            "icon": "phone",
            "section": "direct",
        })

    for serial, model in _adb_devices():
        targets.append({
            "id": f"adb:{serial}",
            "label": f"Push to {model} (USB / ADB)",
            "icon": "phone",
            "section": "direct",
        })

    for mac, bt_name in _connected_bt_file_devices():
        targets.append({
            "id": f"bt_dev:{mac}",
            "label": f"Send to {bt_name} (Bluetooth)",
            "icon": "bluetooth",
            "section": "direct",
        })

    # 3. Nearby / Other Devices (LocalSend, AirDrop, Bluetooth picker)
    ls_bin = _find_localsend()
    if ls_bin:
        targets.append({
            "id": "localsend",
            "label": "Send via LocalSend (Phone or PC)…",
            "icon": "send",
            "section": "nearby",
        })

    if sys.platform == "darwin":
        targets.append({
            "id": "mac:bt",
            "label": "Send via Bluetooth File Exchange…",
            "icon": "bluetooth",
            "section": "nearby",
        })
        targets.append({
            "id": "mac:reveal",
            "label": "Reveal in Finder (AirDrop)…",
            "icon": "open",
            "section": "nearby",
        })
    elif sys.platform == "win32":
        targets.append({
            "id": "win:bt",
            "label": "Send via Bluetooth…",
            "icon": "bluetooth",
            "section": "nearby",
        })
    else:
        if shutil.which("bluetooth-sendto") or shutil.which("blueman-sendto"):
            targets.append({
                "id": "linux:bt",
                "label": "Send to Bluetooth Device…",
                "icon": "bluetooth",
                "section": "nearby",
            })

    return targets


def send_items(target_id: str, items: list[dict]) -> tuple[bool, str, bool]:
    """Dispatch Drop Shelf `items` to `target_id`.
    Returns `(ok, status_message, should_open_hub_devices)`."""
    if not items:
        return False, "Nothing on the Drop Shelf to send.", False

    files, texts = _stage_items_as_files(items)

    # 1. Delilah Wi-Fi Phone Link
    if target_id.startswith("wifi:"):
        import phone_link
        sent_n = 0
        real_files = [Path(it["path"]) for it in items if it.get("path") and Path(it["path"]).is_file()]
        raw_texts = [it["text"] for it in items if it.get("text") and not it.get("path")]
        if real_files:
            sent_n += phone_link.send_files(real_files)
        for t in raw_texts:
            if phone_link.send_text(t):
                sent_n += 1
        if sent_n <= 0 and files:
            sent_n += phone_link.send_files(files)
        if sent_n <= 0:
            return False, "Couldn't queue item for Phone Link.", False
        paired = phone_link.devices()
        if paired:
            who = paired[0].get("name") or "your phone"
            return True, f"Sent to {who} — open Delilah → Files on your phone.", False
        return True, "Ready for your phone — scan the QR code in Hub → Devices to download.", True

    # 2. KDE Connect
    if target_id.startswith("kde:"):
        dev_id = target_id.split(":", 1)[1]
        if not files:
            return False, "No file to send via KDE Connect.", False
        ok_count = 0
        for f in files:
            r = subprocess.run(
                ["kdeconnect-cli", "-d", dev_id, "--share", str(f)],
                capture_output=True, text=True, timeout=15,
            )
            if r.returncode == 0:
                ok_count += 1
        if ok_count:
            return True, f"Sent {ok_count} item{'s' if ok_count != 1 else ''} via KDE Connect.", False
        return False, "KDE Connect couldn't reach that device.", False

    # 3. Android ADB Push (/sdcard/Download + MediaScanner refresh)
    if target_id.startswith("adb:"):
        serial = target_id.split(":", 1)[1]
        if not files:
            return False, "No file to push over ADB.", False
        pushed = 0
        for f in files:
            remote = f"/sdcard/Download/{f.name}"
            r = subprocess.run(
                ["adb", "-s", serial, "push", str(f), remote],
                capture_output=True, text=True, timeout=120,
            )
            if r.returncode == 0:
                pushed += 1
                subprocess.run(
                    ["adb", "-s", serial, "shell", "am", "broadcast", "-a",
                     "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", f"file://{remote}"],
                    capture_output=True, timeout=5,
                )
        if pushed:
            return True, f"Sent to phone's Download folder ({files[0].name if pushed == 1 else f'{pushed} files'}).", False
        return False, "ADB transfer failed — check that your phone is unlocked.", False

    # 4. LocalSend
    if target_id == "localsend":
        ls_bin = _find_localsend()
        if not ls_bin:
            return False, "LocalSend is not installed.", False
        safe_files = _ensure_home_accessible(files) if "/snap/" in ls_bin else files
        args = [str(f) for f in safe_files]
        try:
            if sys.platform == "darwin" and ls_bin.endswith(".app"):
                subprocess.Popen(
                    ["open", "-a", ls_bin, *args],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                )
            else:
                subprocess.Popen(
                    [ls_bin, *args],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                )
            return True, "Opened LocalSend — tap your phone or other device to send.", False
        except Exception as e:
            return False, f"Couldn't launch LocalSend: {e}", False

    # 5. Bluetooth & Native OS Transfer
    if target_id.startswith("bt_dev:") or target_id == "linux:bt":
        mac = target_id.split(":", 1)[1] if target_id.startswith("bt_dev:") else ""
        if shutil.which("bluetooth-sendto"):
            cmd = ["bluetooth-sendto"] + ([f"--device={mac}"] if mac else []) + [str(f) for f in files]
        elif shutil.which("blueman-sendto"):
            cmd = ["blueman-sendto"] + ([f"--device={mac}"] if mac else []) + [str(f) for f in files]
        else:
            return False, "Bluetooth file sender is not installed.", False
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return True, "Sending over Bluetooth — accept the transfer on your device.", False
        except Exception as e:
            return False, f"Bluetooth send failed: {e}", False

    if target_id == "mac:bt":
        try:
            subprocess.Popen(
                ["open", "-a", "/System/Applications/Utilities/Bluetooth File Exchange.app", *[str(f) for f in files]],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            return True, "Opened Bluetooth File Exchange — select your device.", False
        except Exception as e:
            return False, f"Couldn't open Bluetooth File Exchange: {e}", False

    if target_id == "mac:reveal":
        if files:
            subprocess.Popen(
                ["open", "-R", str(files[0])],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            return True, "Revealed in Finder — right-click → Share → AirDrop.", False
        return False, "No file to reveal.", False

    if target_id == "win:bt":
        try:
            subprocess.Popen(["fsquirt.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, "Opened Windows Bluetooth File Transfer — choose Send files.", False
        except Exception as e:
            return False, f"Couldn't open Bluetooth File Transfer: {e}", False

    return False, "Unknown target device.", False
