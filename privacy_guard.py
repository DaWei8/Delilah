#!/usr/bin/env python3
"""Delilah Local-Data & Git-Push Privacy Firewall.

Prevents accidental commits or pushes of:
  1. Personal SQLite databases, browser profiles, cookies, recordings, screenshots, config.toml, phone_key.
  2. API keys & tokens (Gemini, Groq, OpenAI, Anthropic, GitHub, AWS, Slack, private keys).
  3. Dynamic local PII extracted at runtime from the machine's own $HOME path and ~/.config/delilah/*
     (so zero personal strings are hardcoded in this file, keeping the repo 100% public-safe).

Usage:
  python privacy_guard.py --staged         # pre-commit hook check
  python privacy_guard.py --push           # pre-push hook check (scans full tracked tree)
  python privacy_guard.py --audit          # audit workspace, permissions & git ignore rules
  python privacy_guard.py --install-hooks  # enable .githooks/pre-commit & .githooks/pre-push
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import paths

REPO = Path(__file__).resolve().parent

FORBIDDEN_PATH_RE = re.compile(
    r"(?:^|/)(?:"
    r".*\.(?:db|db-wal|db-shm|db-journal|sqlite|sqlite3|pem|key|p12|pfx|log|gguf)|"
    r"\.env(?:\..+)?|config\.toml|phone_key|profile\.md|personality\.md|"
    r"connected_apps\.json|calendar\.json|ignored_senders\.json|routines\.json|"
    r"Cookies|Login Data|webprofile/.*|contacts_kb/.*|meetings/.*|snaps/.*|"
    r"sounds/voices/(?:custom_.*\.wav|.*_source_.*\.wav|personal_.*|samson.*)|"
    r"rust_indexer/target/.*|\.venv/.*|models/.*|vendor/.*"
    r")$",
    re.I,
)

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("Gemini API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{33,}\b")),
    ("Groq API Key", re.compile(r"\bgsk_[0-9A-Za-z]{20,}\b")),
    ("OpenRouter API Key", re.compile(r"\bsk-or-v1-[0-9A-Za-z]{20,}\b")),
    ("OpenAI / Secret Key", re.compile(r"\bsk-(?:proj-|ant-)?[0-9A-Za-z_-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,})\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{15,}\b")),
    ("Private Key Block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "Hardcoded Config Key",
        re.compile(r"""^\s*(?:GEMINI_API_KEY|GROQ_API_KEY|OPENROUTER_API_KEY|OPENAI_API_KEY)\s*=\s*['"][^'"]{12,}['"]""", re.M),
    ),
]

_EMAIL_FIND_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SAFE_EXAMPLE_EMAILS = {"example.com", "example.org", "delilah.local", "localhost", "users.noreply.github.com"}


def _load_dynamic_local_pii() -> list[tuple[str, str]]:
    """Discover local user paths, emails & keys from ~/.config/delilah at scan time (zero PII stored in code)."""
    tokens: list[tuple[str, str]] = []
    home = str(Path.home())
    if home and home != "/":
        tokens.append(("Local $HOME path", home))

    # Harvest emails & configured API keys from user's private local config/data files
    candidate_files = [
        paths.config("config.toml"),
        paths.config("profile.md"),
        paths.config("calendar.json"),
        paths.config("ignored_senders.json"),
        paths.config("phone_key"),
        paths.data("connected_apps.json"),
    ]
    seen: set[str] = {home}
    for fp in candidate_files:
        try:
            if not fp.is_file():
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            if fp.name == "phone_key":
                pk = txt.strip()
                if len(pk) >= 12 and pk not in seen:
                    seen.add(pk)
                    tokens.append(("Local phone_key secret", pk))
                continue
            for em in _EMAIL_FIND_RE.findall(txt):
                dom = em.rsplit("@", 1)[-1].lower()
                if dom not in _SAFE_EXAMPLE_EMAILS and em.lower() not in seen:
                    seen.add(em.lower())
                    tokens.append(("Personal email address", em.lower()))
        except Exception:
            pass
    return tokens


def _scan_text(rel_path: str, text: str, pii_tokens: list[tuple[str, str]]) -> list[str]:
    issues: list[str] = []
    for label, pat in SECRET_PATTERNS:
        m = pat.search(text)
        if m:
            snippet = m.group(0)[:18] + "…"
            issues.append(f"{rel_path}: {label} detected ({snippet})")
    low = text.lower()
    for label, needle in pii_tokens:
        if needle and needle.lower() in low:
            issues.append(f"{rel_path}: {label} detected")
    for em in _EMAIL_FIND_RE.findall(text):
        dom = em.rsplit("@", 1)[-1].lower()
        if dom in ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"):
            issues.append(f"{rel_path}: Personal email domain ({dom}) detected")
            break
    return issues


def _git_lines(*args: str) -> list[str]:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def check_staged() -> list[str]:
    issues: list[str] = []
    pii = _load_dynamic_local_pii()
    files = _git_lines("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    for rel in files:
        if FORBIDDEN_PATH_RE.search(rel):
            issues.append(f"{rel}: Forbidden sensitive/local file staged")
            continue
        diff = subprocess.run(
            ["git", "diff", "--cached", "-U0", "--", rel],
            cwd=REPO, capture_output=True, text=True, errors="ignore",
        ).stdout
        added = "\n".join(
            ln[1:] for ln in diff.splitlines()
            if ln.startswith("+") and not ln.startswith("+++")
        )
        issues.extend(_scan_text(rel, added, pii))
    return issues


def check_tracked_tree() -> list[str]:
    issues: list[str] = []
    pii = _load_dynamic_local_pii()
    tracked = _git_lines("ls-files")
    if not tracked:
        # Fallback when scanning workspace before initial commit
        for p in REPO.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(REPO).as_posix()
            if rel.startswith(".git/") or FORBIDDEN_PATH_RE.search(rel):
                continue
            if p.suffix.lower() in {".py", ".md", ".json", ".toml", ".sh", ".js", ".html", ".css", ".in"}:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                issues.extend(_scan_text(rel, txt, pii))
        return issues

    for rel in tracked:
        if FORBIDDEN_PATH_RE.search(rel):
            issues.append(f"{rel}: Forbidden sensitive/local file is tracked in git! Run `git rm --cached {rel}`")
            continue
        fp = REPO / rel
        if not fp.is_file() or fp.stat().st_size > 2_000_000:
            continue
        try:
            raw = fp.read_bytes()
            if b"\x00" in raw[:4096]:
                continue  # skip binary assets (fonts, PNGs, ONNX, WAVs)
            txt = raw.decode("utf-8", errors="ignore")
        except Exception:
            continue
        issues.extend(_scan_text(rel, txt, pii))
    return issues


def audit_local_privacy() -> list[str]:
    paths.harden_permissions()
    issues = check_tracked_tree()
    for label, d in (("data", paths.data_dir()), ("config", paths.config_dir()), ("cache", paths.cache_dir())):
        if paths.is_inside_program(d):
            issues.append(f"{label}_dir ({d}) sits inside the repository! Move DELILAH_HOME outside the repo.")
        if os.name == "posix" and d.exists():
            mode = stat.S_IMODE(d.stat().st_mode)
            if mode & 0o077:
                issues.append(f"{d} has loose permissions ({oct(mode)}); expected 0o700.")
    tmp_shot = Path("/tmp/delilah_screen.png")
    if tmp_shot.exists():
        try:
            tmp_shot.unlink()
        except OSError:
            issues.append("/tmp/delilah_screen.png exists and could not be removed.")
    return issues


def install_hooks() -> int:
    git_dir = REPO / ".git"
    if not git_dir.exists():
        subprocess.run(["git", "init", "-b", "main"], cwd=REPO, check=True)
    hooks_dir = REPO / ".githooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for h in ("pre-commit", "pre-push"):
        hp = hooks_dir / h
        if hp.is_file():
            hp.chmod(0o755)
    subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=REPO, check=True)
    print("[privacy-guard] Active: git core.hooksPath -> .githooks (pre-commit + pre-push)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--staged", action="store_true", help="Scan staged git changes (pre-commit)")
    ap.add_argument("--push", action="store_true", help="Scan tracked tree before git push (pre-push)")
    ap.add_argument("--audit", action="store_true", help="Full local storage, permissions & PII audit")
    ap.add_argument("--install-hooks", action="store_true", help="Init git if needed and activate .githooks")
    args = ap.parse_args()

    if args.install_hooks:
        return install_hooks()

    if args.staged:
        issues = check_staged()
    elif args.push:
        issues = check_tracked_tree()
    else:
        issues = audit_local_privacy()

    if issues:
        print("\n[BLOCKED BY DELILAH PRIVACY GUARD] Sensitive or personal data detected:", file=sys.stderr)
        for it in issues:
            print(f"  ✗ {it}", file=sys.stderr)
        print("\nKeep personal data in ~/.local/share/delilah & ~/.config/delilah (never in repo).\n", file=sys.stderr)
        return 1

    if args.audit:
        print("[privacy-guard] PASS: 0 secrets/PII in repo; local dirs locked to 0700/0600.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
