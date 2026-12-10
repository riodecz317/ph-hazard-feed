"""Turn a Report Outage issue into a rawHazard row in data/inbox.csv.

One outage = one GitHub issue (label "outage", from .github/ISSUE_TEMPLATE/outage.yml):
  opened -> an Active row, Event ID PO-/IO-/SO-<issue number>
  closed -> a Cleared row for the same Event ID
feed.py then adds the row to rawHazard.csv and emails it.

Reads the issue from the Actions event file (GITHUB_EVENT_PATH), never from the shell,
so nothing typed in the issue can run as a command. Only issues by the repo owner or
collaborators reach this script (checked in the workflow, and again here).
Writes the Event ID to GITHUB_OUTPUT as event_id for the workflow's issue comment.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed  # noqa: E402

TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
PREFIX = {"Power outage": "PO", "Internet outage": "IO", "System outage": "SO"}
# Issue-form headings (the labels in outage.yml) -> rawHazard columns
FIELDS = {
    "Outage type": "Hazard Type", "What is out": "Name", "Area": "Area",
    "Provider": "Provider", "Started (Philippine time)": "Issued",
    "Expected restoration (Philippine time)": "Expected Restoration",
    "Account": "Account", "Office site": "Office Site", "System": "System", "Link": "Link",
}


def parse_form(body: str) -> dict[str, str]:
    """Issue forms render as '### Label\\n\\nvalue' blocks; empty answers read '_No response_'."""
    out = {}
    for block in re.split(r"^###\s+", body or "", flags=re.M)[1:]:
        label, _, value = block.partition("\n")
        value = value.strip()
        out[label.strip()] = "" if value == "_No response_" else re.sub(r"\s+", " ", value)[:300]
    return out


def to_sheet_time(s: str) -> str:
    """Accept '12/11/2026 08:30', '2026-12-11 08:30' or '08:30' (today, PH time)."""
    s = (s or "").strip()
    if not s:
        return ""
    if feed.parse_pht(s):
        return feed.pht(feed.parse_pht(s))
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return feed.pht(datetime.strptime(s, fmt).replace(tzinfo=feed.PHT))
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", s)
    if m:
        h, mi = int(m.group(1)) % 12 if m.group(3) else int(m.group(1)), int(m.group(2))
        if m.group(3) and m.group(3).lower() == "pm":
            h += 12
        d = feed.NOW.astimezone(feed.PHT).replace(hour=h, minute=mi, second=0, microsecond=0)
        return feed.pht(d)
    return s  # keep what the person typed rather than lose it


def latest_row(event_id: str) -> dict | None:
    rows = feed.read_csv()
    if feed.INBOX_PATH.exists():
        with feed.INBOX_PATH.open(newline="", encoding="utf-8-sig") as f:
            rows += list(csv.DictReader(f))
    found = [r for r in rows if r.get("Event ID") == event_id]
    return found[-1] if found else None


def append_inbox(r: dict) -> None:
    if not feed.INBOX_PATH.exists():
        feed.atomic_write(feed.INBOX_PATH, ",".join(feed.COLUMNS) + "\n")
    buf = io.StringIO()
    csv.DictWriter(buf, fieldnames=feed.COLUMNS, extrasaction="ignore", lineterminator="\n").writerow(r)
    with feed.INBOX_PATH.open("a", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def main() -> int:
    ev = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    issue, action = ev["issue"], ev["action"]
    if issue.get("author_association") not in TRUSTED:
        print("Ignored: only the owner and collaborators can report outages.")
        return 0
    form = parse_form(issue.get("body") or "")
    htype = form.get("Outage type", "")
    if htype not in PREFIX:
        print(f"Ignored: not an outage report (type {htype!r}).")
        return 0
    eid = f"{PREFIX[htype]}-{issue['number']}"

    if action == "closed":
        prev = latest_row(eid)
        if prev is None:
            print(f"{eid}: no open row to clear.")
            return 0
        r = feed.row(**{c: prev.get(c, "") for c in feed.COLUMNS})
        r.update({"Status": "Cleared", "Issued": feed.pht(feed.NOW)})
    else:  # opened or reopened
        r = feed.row(**{col: form.get(label, "") for label, col in FIELDS.items()})
        r.update({
            "Event ID": eid, "Hazard Type": htype, "Status": "Active",
            "Bulletin No.": str(issue["number"]),
            # a reopened outage starts again now (and must not repeat the first row)
            "Issued": (feed.pht(feed.NOW) if action == "reopened" else to_sheet_time(r["Issued"]) or feed.pht(feed.NOW)),
            "Expected Restoration": to_sheet_time(r["Expected Restoration"]),
            "Name": r["Name"] or issue.get("title", "")[:120],
            "Source": "Outage report", "Link": r["Link"] or issue.get("html_url", ""),
        })
    append_inbox(r)
    print(f"{eid}: {r['Status']} row added to the inbox.")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"event_id={eid}\nstatus={r['Status']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
