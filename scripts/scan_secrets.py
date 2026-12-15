"""Looks for things that must not be published: keys, tokens, personal e-mail addresses, personal paths, PDFs and .env files.

  python scripts/scan_secrets.py            checks every file that git tracks
  python scripts/scan_secrets.py --new      also files that are not committed yet (but not ignored ones)

A line that contains "scan: fake" is skipped. Use that for invented keys in tests.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD_NAMES = ["*.pdf", ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*", "*.db", "*.sqlite*", "credentials*.json", "settings.local.json"]
BAD_FOLDERS = {".claude", ".autorobot", "node_modules", "__pycache__"}
PATTERNS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{16,}",
    "OpenAI or OpenRouter key": r"\bsk-(?!ant-)(?:proj-|or-v1-|svcacct-)?[A-Za-z0-9_-]{24,}",
    "Google key": r"\bAIza[A-Za-z0-9_-]{35}|\bGOCSPX-[A-Za-z0-9_-]{20,}",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}",
    "AWS key": r"\bAKIA[A-Z0-9]{16}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{12,}",
    "Hugging Face token": r"\bhf_[A-Za-z0-9]{30,}",
    "signed token": r"\beyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{16,}\.",
    "password or key in the text": r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d)[\"']?\s*[:=]\s*[\"'](?=[^\"']*\d)[A-Za-z0-9+/_-]{24,}[\"']",
    "personal path": r"(?i)\b[A-Z]:[\\/]{1,4}Users[\\/]{1,4}(?!you\b|name\b|user\b|me\b|public\b|runneradmin\b|[<%{$.*])[\w.-]+",
}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
FINE_EMAIL = re.compile(r"@users\.noreply\.github\.com$|^noreply@|^git@github\.com$|@(?:.+\.)?example\.(?:com|org|net)$|\.(?:test|invalid|example)$", re.I)
# Licence texts and lock files of other people's software name their authors
THIRD_PARTY = ("app/renderer/vendor/", "app/package-lock.json", "requirements.lock", "requirements-dev.lock")


def scan(name: str, data: bytes) -> list[str]:
    """Problems in one file, as "line: what"."""
    parts = name.split("/")
    out = [f"{name}: this kind of file does not belong here" for _ in [0] if any(fnmatch.fnmatch(parts[-1].lower(), p) for p in BAD_NAMES) or BAD_FOLDERS & set(parts)]
    if b"\0" in data[:8000]:
        return out
    for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        if "scan: fake" in line:
            continue
        found = [what for what, p in PATTERNS.items() if re.search(p, line)]
        if not name.startswith(THIRD_PARTY):
            found += [f"e-mail address {m}" for m in EMAIL.findall(line) if not FINE_EMAIL.search(m)]
        out += [f"{name}:{n}: {what}" for what in found]          # never prints the key itself
    return out


def files(new: bool = False) -> list[str]:
    cmd = ["git", "ls-files", "-z", "--cached", *(["--others", "--exclude-standard"] if new else [])]
    return sorted({f for f in subprocess.run(cmd, cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0") if f and (ROOT / f).is_file()})


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    names = files("--new" in sys.argv)
    found = [x for f in names for x in scan(f, (ROOT / f).read_bytes())]
    print("\n".join(found) or f"{len(names)} files, nothing found")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
