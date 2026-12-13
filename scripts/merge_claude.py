"""Bring a Claude outage update into main.

The Claude cloud task can push only to its own claude/... branch. That push starts the
workflow, which checks out main and runs this script with the branch name. It:
  - appends the branch's new data/inbox.csv lines that main doesn't have yet (append-only,
    exact line match, so running it twice changes nothing),
  - adds the branch's new data/outage_requests.json entries,
  - writes the request issue numbers to GITHUB_OUTPUT (issues=12 13) for closing.
feed.py then adds the inbox rows to rawHazard.csv and emails them as usual.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def show(branch: str, path: str) -> str:
    r = subprocess.run(["git", "show", f"origin/{branch}:{path}"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8")
    return r.stdout if r.returncode == 0 else ""


def main() -> int:
    branch = sys.argv[1]
    # inbox.csv: keep main's file and add the branch's lines it lacks, in the branch's order
    inbox = ROOT / "data" / "inbox.csv"
    mine = inbox.read_text(encoding="utf-8") if inbox.exists() else ""
    have = set(mine.splitlines())
    theirs = show(branch, "data/inbox.csv").splitlines()
    add = [ln for ln in theirs[1:] if ln.strip() and ln not in have]  # skip the header
    if add:
        if mine and not mine.endswith("\n"):
            mine += "\n"
        inbox.write_text(mine + "\n".join(add) + "\n", encoding="utf-8", newline="")
    print(f"inbox: {len(add)} new line(s) from {branch}")

    # outage_requests.json: newest first; add entries main doesn't have (by "at")
    log = ROOT / "data" / "outage_requests.json"
    try:
        main_log = json.loads(log.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        main_log = []
    try:
        branch_log = json.loads(show(branch, "data/outage_requests.json") or "[]")
    except json.JSONDecodeError:
        branch_log = []
    seen = {e.get("at") for e in main_log}
    new_entries = [e for e in branch_log if e.get("at") not in seen]
    if new_entries:
        log.write_text(json.dumps((new_entries + main_log)[:200], indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8", newline="")
    issues = sorted({int(n) for e in new_entries for n in e.get("issues", []) if str(n).isdigit()})
    print(f"requests: {len(new_entries)} new log entr(ies); issues to close: {issues}")

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"issues={' '.join(map(str, issues))}\n")
            f.write(f"summary={(new_entries[0].get('summary', '') if new_entries else '').replace(chr(10), ' ')[:300]}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
