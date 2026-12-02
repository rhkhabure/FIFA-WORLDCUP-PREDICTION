"""Fail if a secret is about to be committed (plan Phase 8, S1).

Checks the files git tracks (CI) or the staged files (pre-commit, --staged):
  * no file named .env (only .env.example may be committed);
  * no real-looking value assigned to the app's secret variables;
  * no common token formats (GitHub, AWS, Slack, private keys).

Placeholders such as ``your_key_here`` are allowed. Install as a hook with:
    python v4_web/scripts/check_secrets.py --install-hook
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET_VARS = ("FOOTBALLDATA_ORG_KEY", "API_FOOTBALL_KEY", "PARSE_BOT_KEY", "BBS_API_KEY",
               "ADMIN_API_TOKEN", "SOFASCORE_RAPIDAPI_KEY", "BACKUP_PASSPHRASE")
ASSIGNMENT = re.compile(r"\b(" + "|".join(SECRET_VARS) + r")\s*[=:]\s*['\"]?([A-Za-z0-9_\-]{16,})")
TOKENS = re.compile(r"ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|AKIA[0-9A-Z]{16}"
                    r"|xox[abprs]-[A-Za-z0-9-]{10,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
PLACEHOLDER = re.compile(r"your|example|placeholder|xxx|changeme|dummy|test", re.I)
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".eot",
                 ".pth", ".pkl", ".parquet", ".sqlite", ".db", ".pdf", ".zip", ".csv"}


def tracked_files(staged: bool) -> list[str]:
    args = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"] if staged \
        else ["git", "ls-files"]
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def scan(files: list[str], read=lambda p: (ROOT / p).read_text(encoding="utf-8", errors="ignore")) -> list[str]:
    problems = []
    for rel in files:
        name = Path(rel).name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            problems.append(f"{rel}: environment file must not be committed")
            continue
        if Path(rel).suffix.lower() in SKIP_SUFFIXES or rel.endswith("check_secrets.py"):
            continue
        try:
            text = read(rel)
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            m = ASSIGNMENT.search(line)
            if m and not PLACEHOLDER.search(m.group(2)):
                problems.append(f"{rel}:{n}: value assigned to {m.group(1)}")
            if TOKENS.search(line):
                problems.append(f"{rel}:{n}: looks like an access token or private key")
    return problems


HOOK = "#!/bin/sh\npython v4_web/scripts/check_secrets.py --staged || exit 1\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--staged", action="store_true", help="scan staged files (pre-commit)")
    ap.add_argument("--install-hook", action="store_true")
    args = ap.parse_args()
    if args.install_hook:
        hook = ROOT / ".git" / "hooks" / "pre-commit"
        hook.write_text(HOOK, encoding="utf-8")
        print(f"installed {hook}")
        return 0
    problems = scan(tracked_files(args.staged))
    for p in problems:
        print(f"SECRET CHECK: {p}")
    if problems:
        print("Commit blocked: remove the secret (keep secrets in .env, which git ignores).")
        return 1
    print("secret check: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
