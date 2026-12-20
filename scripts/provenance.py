#!/usr/bin/env python3
"""Show where this copy of the project comes from. Offline, read-only, standard library only.

    python scripts/provenance.py           # human-readable
    python scripts/provenance.py --json    # machine-readable

It reads provenance.json and, if this is a Git working copy, asks the local `git` for the
current commit, the remotes and whether files were changed. It never connects to the network,
never sends anything anywhere and never blocks the application.

What it can and cannot tell you: it reports facts about this copy, such as whether its history
starts at the same first commit as the official repository and whether there are local
changes. A fork, a modified copy or a copy without Git history is normal and is allowed by the
license in LICENSE. Nothing printed here means a copy is unauthorized. The license, the copyright
notice and NOTICE give legal and provenance information; they do not technically prevent copying.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str | None:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        return None
    try:
        done = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _norm(url: str) -> str:
    url = url.strip().removesuffix(".git").rstrip("/")
    if url.startswith("git@github.com:"):
        url = "https://github.com/" + url.removeprefix("git@github.com:")
    return url.lower()


def collect() -> dict[str, object]:
    meta = json.loads((ROOT / "provenance.json").read_text(encoding="utf-8"))
    info: dict[str, object] = {"project": meta, "working_copy": {"git": False}}
    head = _git("rev-parse", "HEAD")
    if head is None:
        return info
    roots = (_git("rev-list", "--max-parents=0", "HEAD") or "").split()
    status = _git("status", "--porcelain") or ""
    remotes = sorted(
        {line.split()[1] for line in (_git("remote", "-v") or "").splitlines() if line.split()}
    )
    official = _norm(str(meta["official_repository"]))
    info["working_copy"] = {
        "git": True,
        "commit": head,
        "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "shares_first_commit_with_official": meta["first_commit"] in roots,
        "remotes": remotes,
        "has_official_remote": any(_norm(r) == official for r in remotes),
        "locally_changed_files": len([line for line in status.splitlines() if line.strip()]),
    }
    return info


def main() -> int:
    info = collect()
    if "--json" in sys.argv[1:]:
        print(json.dumps(info, indent=2))
        return 0
    p = info["project"]
    w = info["working_copy"]
    assert isinstance(p, dict) and isinstance(w, dict)
    print(f"Project:      {p['name']} ({p['project_id']})")
    print(f"Created by:   {p['creator']}")
    print(f"Official:     {p['official_repository']}")
    print(f"Version:      {p['version']} (first published {p['first_published']})")
    print(f"License:      {p['license']} (see LICENSE and NOTICE)")
    if not w["git"]:
        print("Working copy: no Git history available (for example a downloaded archive)")
        return 0
    print(f"Commit:       {w['commit']} on {w['branch']}")
    same = "yes" if w["shares_first_commit_with_official"] else "no"
    print(f"Same first commit as the official repository: {same}")
    remote = "yes" if w["has_official_remote"] else "no"
    print(f"Official repository configured as a remote: {remote}")
    changed = w["locally_changed_files"]
    print(f"Local changes: {changed} file(s)" if changed else "Local changes: none")
    print("Forks and modified copies are permitted by the license.")
    print("This is information about the copy, not a licence check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
