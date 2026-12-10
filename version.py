"""Which Delilah this is. tools/make_release.py rewrites VERSION when a release is cut."""
VERSION = "1.0.0"

# Where this copy looks for updates: either a GitHub repo ("owner/repo") or a latest.json URL.
# Empty means not configured yet (can be connected live in Hub -> Settings -> Updates).
GITHUB_REPO = ""
UPDATE_URL = ""

# The public half of the release key (tools/make_release.py --keygen prints it). When set, an update is
# installed only if it was signed with the matching private key, so nobody else can push code to users.
UPDATE_PUBLIC_KEY = ""


def as_tuple(v: str) -> tuple:
    out = []
    for part in str(v).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out + [0] * (3 - len(out)))


def newer(a: str, b: str) -> bool:
    """Is version a newer than version b?"""
    return as_tuple(a) > as_tuple(b)
