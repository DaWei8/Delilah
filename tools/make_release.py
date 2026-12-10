#!/usr/bin/env python3
"""Cut a release of Delilah that installed copies can update to.

    python tools/make_release.py --keygen                 once: make your release key
    python tools/make_release.py 1.1.0 --notes "Budget planner" --notes "Stop button on the pill"

It writes two files into dist/:
    delilah-1.1.0.zip    Delilah's code (no models, no personal data, nothing from your own folders)
    latest.json          what installed copies read to learn there is a new version

Upload both to the same folder on any web host (a GitHub release, a bucket, your own site) and put the
address of latest.json in version.UPDATE_URL before you ship. Installed copies check that address.

The private key stays in your settings folder and never goes in the zip. Keep a copy of it somewhere
safe: without it you cannot publish updates that existing installs will accept.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import paths  # noqa: E402

KEY_FILE = paths.config("release_key")

# Never shipped: models, environments, build leftovers, and source recordings the voice was made from.
SKIP_DIRS = {"models", ".venv", "__pycache__", "dist", ".git", "target", "node_modules", ".claude", ".idea", ".vscode"}
SKIP_FILES = re.compile(r"(\.pyc|\.pyo|\.db|\.db-shm|\.db-wal|\.log|\.part|\.incomplete)$|"
                        r"^sounds/voices/.*\.wav$|^sounds/wake_.*\.wav$")   # the voice ships as .safetensors, never as recordings
PERSONAL = re.compile(r"/home/[a-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/")


def files() -> list[Path]:
    out = []
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts) or not p.is_file() or p.is_symlink():
            continue
        if rel.parts[:2] == ("vendor", "kev"):          # a separate optional install with its own environment
            continue
        if SKIP_FILES.search(rel.as_posix()):
            continue
        out.append(p)
    return out


def keygen():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if KEY_FILE.exists():
        sys.exit(f"A release key already exists at {KEY_FILE}. Delete it yourself if you really want a new one "
                 "(installed copies will then refuse your updates).")
    key = Ed25519PrivateKey.generate()
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_bytes(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                           serialization.NoEncryption()))
    KEY_FILE.chmod(0o600)
    pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                         serialization.PublicFormat.Raw)).decode()
    print(f"Private key saved to {KEY_FILE} (keep a backup; never share it).")
    print(f'Put this in version.py:\n    UPDATE_PUBLIC_KEY = "{pub}"')


def sign(digest: str) -> str:
    if not KEY_FILE.exists():
        return ""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(KEY_FILE.read_bytes())
    return base64.b64encode(key.sign(digest.encode())).decode()


def main():
    ap = argparse.ArgumentParser(description="Cut a Delilah release.")
    ap.add_argument("version", nargs="?", help="the new version, e.g. 1.1.0")
    ap.add_argument("--notes", action="append", default=[], help="one line of what's new (repeat for more)")
    ap.add_argument("--remove", action="append", default=[], help="a file this version deletes from installs")
    ap.add_argument("--keygen", action="store_true", help="make the release key and stop")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    a = ap.parse_args()
    if a.keygen:
        return keygen()
    if not a.version or not re.fullmatch(r"\d+\.\d+(\.\d+)?", a.version):
        sys.exit("Give a version like 1.1 or 1.1.0")
    ver = a.version if a.version.count(".") == 2 else a.version + ".0"

    vfile = ROOT / "version.py"
    src = vfile.read_text()
    old = re.search(r'^VERSION = "([^"]+)"', src, re.M).group(1)
    import version as _v
    if not _v.newer(ver, old) and ver != old:
        sys.exit(f"{ver} is not newer than the current {old}")
    vfile.write_text(re.sub(r'^VERSION = "[^"]+"', f'VERSION = "{ver}"', src, count=1, flags=re.M))

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    zpath = out / f"delilah-{ver}.zip"
    leaks = []
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files():
            rel = p.relative_to(ROOT).as_posix()
            if p.suffix in (".py", ".sh", ".json", ".toml", ".md", ".in", ".js", ".desktop"):
                if PERSONAL.search(p.read_text(errors="ignore")):
                    leaks.append(rel)
            z.write(p, rel)
    if leaks:
        zpath.unlink()
        vfile.write_text(src)
        sys.exit("Stopped: these files contain a personal folder path and must be cleaned first:\n  " + "\n  ".join(leaks))
    digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
    info = {"version": ver, "released": time.strftime("%Y-%m-%d"), "notes": a.notes,
            "url": zpath.name, "size": zpath.stat().st_size, "sha256": digest, "signature": sign(digest),
            "remove": a.remove}
    (out / "latest.json").write_text(json.dumps(info, indent=2) + "\n")
    print(f"Delilah {ver}: {zpath} ({zpath.stat().st_size / 1e6:.1f} MB, {len(files())} files)")
    print(f"           {out / 'latest.json'}" + ("" if info["signature"] else "   (unsigned: run --keygen first to sign releases)"))
    print("Upload both files to the same folder; installed copies read latest.json from version.UPDATE_URL.")


if __name__ == "__main__":
    main()
