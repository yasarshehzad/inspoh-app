#!/usr/bin/env python3
"""Refuse to commit or push anything that identifies a maintainer.

Patterns live OUTSIDE the repo (one case-insensitive regex per line) so the list
itself is never published:  $INSPOH_DENYLIST  or  ~/.config/inspoh-public/denylist.txt

Checks: every tracked and staged file, every blob in history, and commit
author/committer names and emails. Also blocks absolute home-folder paths and
any email that is not an allowed placeholder.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_EMAILS = re.compile(r"(noreply@anthropic\.com|@example\.(com|org)|@users\.noreply\.github\.com|\.invalid)$", re.I)
# Built from parts so this file does not match its own patterns.
GENERIC = ["/" + d + r"/[A-Za-z0-9._-]+/" for d in ("Users", "home")]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True).stdout


def patterns():
    path = Path(os.getenv("INSPOH_DENYLIST") or Path.home() / ".config/inspoh-public/denylist.txt")
    lines = []
    if path.is_file():
        lines = [l.strip() for l in path.read_text().splitlines() if l.strip() and not l.startswith("#")]
    return [re.compile(p.encode(), re.I) for p in lines + GENERIC]


def main():
    pats = patterns()
    problems = []
    blobs = set(git("rev-list", "--objects", "--all").decode().split())
    names = git("ls-files", "-s").decode() + git("diff", "--cached", "--raw", "--abbrev=40").decode()
    blobs |= set(re.findall(r"\b[0-9a-f]{40}\b", names))
    for sha in blobs:
        if git("cat-file", "-t", sha).strip() != b"blob":
            continue
        data = git("cat-file", "-p", sha)
        for p in pats:
            if p.search(data):
                problems.append(f"content {sha[:10]} matches /{p.pattern.decode()}/")
    paths = git("log", "--all", "--name-only", "--format=").decode() + git("ls-files").decode()
    for p in pats:
        if p.search(paths.encode()):
            problems.append(f"a file path matches /{p.pattern.decode()}/")
    meta = git("log", "--all", "--format=%an%n%ae%n%cn%n%ce%n%B").decode()
    meta += "\n" + git("config", "user.name").decode() + git("config", "user.email").decode()
    for p in pats:
        if p.search(meta.encode()):
            problems.append(f"commit metadata or git identity matches /{p.pattern.decode()}/")
    for email in set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", meta)):
        if not ALLOWED_EMAILS.search(email):
            problems.append(f"email in commit metadata is not a placeholder: {email}")
    if problems:
        print("privacy check FAILED:\n  " + "\n  ".join(sorted(set(problems))))
        sys.exit(1)
    print(f"privacy check passed ({len(blobs)} objects scanned)")


if __name__ == "__main__":
    main()
