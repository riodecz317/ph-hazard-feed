# Claude outage update (on request only)

A Claude cloud task follows this file when the repo owner opens a **Request Claude Outage Update** issue (label `outage-request`). It never runs on a schedule. Its only job: find Philippine **power, internet and system outages** that are new, or have ended, and hand them to the free GitHub pipeline, which adds them to the feed and emails them. Keep the run short; it uses the owner's Claude usage.

## 1. Find the request

List the open requests (public API, no auth needed):

```
curl -s "https://api.github.com/repos/riodecz317/ph-hazard-feed/issues?labels=outage-request&state=open"
```

Handle every open request whose `user.login` is `riodecz317`, together in one run (ignore any others). Read the optional **Focus** answer in each body (the text under `### Focus (optional)`; `_No response_` means none). If there are no open requests (for example a scheduled test fire), stop without committing.

## 2. What the feed already has

Start from the latest `main` (the session's own branch has no upstream, so `git pull` fails):

```
git fetch origin main && git reset --hard origin/main
```

Then read `data/rawHazard.csv` and `data/inbox.csv`. Each has the 23 rawHazard columns:

```
Event ID,Hazard Type,Name,Bulletin No.,Issued,Point Order,Latitude,Longitude,Forecast Time,Impact Radius km,Magnitude,Depth km,Surge / Tsunami km,Signal / Alert Level,Status,Source,Link,Area,Provider,Expected Restoration,Account,Office Site,System
```

Open outages are Event IDs with Hazard Type `Power outage`, `Internet outage` or `System outage` whose latest row (last in file order, across both files) is not `Cleared`.

## 3. Search (outages only)

Look only for outages in the Philippines from the last 48 hours plus announced ones for the next 48 hours, and check whether each open outage has ended. Sources, in this order; stop once covered:
- **Grid:** NGCP grid alerts (yellow / red alert) and DOE power situation advisories.
- **Distribution:** Meralco advisories and maintenance schedules; VECO, Davao Light, MORE Power (Iloilo), and electric cooperatives in the news.
- **Internet:** PLDT / Smart, Globe, Converge, DITO advisories and major outage reports.
- **Delivery-centre cities first:** Quezon City, Muntinlupa, Iloilo City.

If the `ph-hazard-feed` agent spec exists at `/home/user/claude-agents/.claude/agents/ph-hazard-feed.md`, follow its outage rules (sources, Event ID format, Cleared rules); otherwise use the rules here. Respect robots.txt crawl delays. Do not fetch storms, earthquakes or volcanoes: GitHub already does.

## 4. Write the rows

For each outage that is new, changed (new expected restoration, wider area) or ended, one row:
- **Event ID:** `PO-` power, `IO-` internet, `SO-` system, then provider and area and start date, e.g. `PO-MERALCO-QUEZONCITY-20261211`. Reuse the existing Event ID for an outage the feed already has.
- **Issued / Expected Restoration:** `m/d/yyyy hh:mm` in Philippine time (e.g. `12/11/2026 08:30`).
- **Status:** `Active` (or `Scheduled` for announced maintenance), `Cleared` when it has ended (copy the open row and change Status and Issued).
- **Source:** the publisher (e.g. `Meralco advisory`); **Link:** the advisory URL; **Area**, **Provider**; leave columns you don't know blank. Point Order `1`.

Append the rows to `data/inbox.csv` with a CSV writer (quote fields with commas or quotes). Never edit or remove existing lines.

## 5. Hand over and close the request

Append one entry to `data/outage_requests.json` (a JSON list, newest first; create it as `[]` if missing): `{"at": "<UTC ISO>", "issues": [<numbers>], "newRows": <n>, "summary": "<one sentence>", "sources": [<urls read>], "blocked": [<hosts not reached>]}`.

Commit both files in **one** commit and push it to **this session's own branch** (cloud sessions can't push to `main`; that is expected):

```
git add data/inbox.csv data/outage_requests.json
git commit -m "Claude outage update: <n> rows" -m "Requests #12"
git push -u origin HEAD
```

Retry the push up to 3 times. Always push, even with no new outages (the log entry alone is what closes the request). The push starts the GitHub workflow, which merges the rows into `main`, adds them to the feed, emails them, closes the requests listed in your log entry's `issues`, and deletes the branch. Do not send email, close issues or open a pull request yourself.

If the push still fails, say so plainly in your final message with the error.

End with one line: rows added (by Event ID) or "no new outages", and the requests closed.
