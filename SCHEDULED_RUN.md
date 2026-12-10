# PH Hazard Feed: scheduled run book

> **Paused since 2026-12-11.** The feed now runs entirely on GitHub Actions at no cost (see `README.md`); outages come from the Report Outage form. The three Claude tasks below are paused, not deleted. If one is turned back on, it follows this file as before, and step 6 hands its outage rows to GitHub through `data/inbox.csv`.

Each scheduled run follows this file. The runs come back into the Claude Code session that set them up (its scheduled tasks are bound to it), because that session holds the Gmail connector and the app's database; scheduled tasks in this organization cannot carry connectors into a fresh session.

| | |
|---|---|
| App (iPhone / browser) | https://claude.ai/artifact/Muq4N97fqgGFVkNAZ3dBeB (private to the owner) |
| App page source | `app/ph-hazard-feed.html` in riodecz317/ph-hazard-feed (republish this file to the same URL after any change) |
| Row rules | `.claude/agents/ph-hazard-feed.md` in riodecz317/claude-agents (the agent fleet repo; it defines the `ph-hazard-feed` subagent type) |
| Morning task | `trig_01QNi43oyoXvgcDMeVD9eyeC`, 6:40 AM US Eastern daily |
| Midday task | `trig_016GYUaE1tnfPg44q9CVxtV8`, 11:41 AM US Eastern daily |
| Hourly task | `trig_018bFDeAD74n9ma31RCys5AC`, every hour at :48, **enabled only while a calamity is ongoing** (step 5) |
| Email | Sent by GitHub Actions to the repo's `ALERT_TO` secret (step 6). The app's **Email Alerts** addresses are used only by its manual **Send Email Now** button and by step 6's fallback. |

Modes: `morning` and `midday` are full sweeps. `hourly` is a focused check that only runs while hourly screening is on.

## 1. Read what the app already holds

Load `ArtifactData` (ToolSearch `select:ArtifactData`) if it isn't loaded.
- `get` `state/current`. Keep its `version` for the write in step 5.
- `list` collection `runs` with `out_dir` in the scratchpad (page with `query.cursor` until no `next_cursor`).
- Build the existing-row keys: `id|bn|pt|area` for every row in every run. These are the "existing rawHazard rows" for the row rules: only add rows whose key is new.
- Open events: Event IDs with no row whose `status` is `Cleared`.

**Hourly gate:** if MODE is `hourly` and `state/current.hourly.on` is not `true`, call `update_trigger` on the hourly task with `enabled: false` and stop. Write nothing, send nothing.

## 2. Fetch

Delegate the fetch to the `ph-hazard-feed` subagent (Agent tool, `subagent_type: "ph-hazard-feed"`, in the foreground) so the bulletins stay out of this conversation. Give it:
- the mode, today's date and time in Philippine time;
- the list of open events with their last Bulletin No. and Issued (from step 1), and the time of the last run (the newest `runs` doc's `at`), so it only returns what is new or changed;
- the scope for the mode:
  - **morning / midday:** a full sweep per its spec (storms, earthquakes M5.0+ in the last 7 days, volcanoes at Alert Level 2+, power and internet outages since the last run plus the next 48 hours). Close out every open event that has ended (its `Final` / `Cleared` rows).
  - **hourly:** only what drives the calamity (the active storm's newest PAGASA bulletin, tsunami / earthquake follow-ups, eruption bulletins, the grid alert in force), plus a quick check for a new storm in or near the PAR or a new M6.0+ earthquake. No outage history and no scheduled-maintenance lists.
- these output rules: write the CSV (23 columns, the rawHazard header) only to the session scratchpad, never to the repo; respect each site's robots.txt crawl delay (The Manila Times asks for 600 s, so fetch at most one article from it per run and only when nothing else covers it); return the new rows as the CSV path plus its report, including the hosts it could not reach.

## 3. Check the rows

Read the CSV. Drop any row whose key `id|bn|pt|area` already exists (step 1). Every row must have Event ID, Hazard Type, Name, Issued and Source, and Bulletin No. on every hazard type except Earthquake (where it may be blank); storm, earthquake and volcano rows also need Latitude / Longitude. Drop a row that fails and mention it in the run summary.

## 4. Save the run

Write one document in collection `runs`, id `<yyyymmdd>-<hhmm>-<mode>` in US Eastern time (e.g. `20261210-0640-morning`), with:
- `at`: now, ISO 8601 UTC;
- `mode`: `morning`, `midday` or `hourly`;
- `newCount`: number of new rows;
- `rows`: the new rows, each an object with these short keys (omit blank values; every value a string): `id` Event ID, `type` Hazard Type, `name` Name, `bn` Bulletin No., `issued` Issued, `pt` Point Order, `lat` Latitude, `lon` Longitude, `ft` Forecast Time, `rad` Impact Radius km, `mag` Magnitude, `dep` Depth km, `surge` Surge / Tsunami km, `sig` Signal / Alert Level, `status` Status, `src` Source, `link` Link, `area` Area, `prov` Provider, `rest` Expected Restoration, `acct` Account, `site` Office Site, `sys` System;
- `summary`: one or two plain sentences on what changed;
- `sources`: the URLs read; `blocked`: the hosts not reached;
- `emailed`: set after step 6 with an `update` (true / false, plus `emailNote` when false).

Use a `file_path` JSON file for the write. Keep each document under 200 KB; if the rows are larger, split them over `-a`, `-b` … documents with the same `at` and `mode` (put `newCount` and `summary` on `-a` only, `0` and `""` on the rest).

**Hourly runs with no new rows write no `runs` document** (it would fill the log); they still update `state/current` in step 5.

## 5. Decide the screening mode and save state

Hourly screening is **on** when any of these hold, otherwise **off**:
- a tropical cyclone is inside the PAR, or PAGASA forecasts one to enter within 48 hours;
- a tsunami warning or advisory is in effect for the Philippines;
- an earthquake of magnitude 6.0 or more struck in or near the Philippines in the last 24 hours, or PHIVOLCS reports one as damaging;
- a volcano is at Alert Level 4 or 5, or was raised to Alert Level 3 or erupted in the last 72 hours (a volcano that has sat at Alert Level 3 for longer than that, like Mayon since 30 Oct 2026, does not by itself keep hourly on: PHIVOLCS bulletins are daily);
- an NGCP red alert is in force today, or an unscheduled power or internet outage is affecting a delivery-centre city (Quezon City, Muntinlupa, Iloilo City) or a whole province.

`set` `state/current` (pin `if_version` from step 1) with `updatedAt` (now, UTC), `hourly` `{on, reason, since}` (`reason` names the hazard in one line, e.g. "Typhoon Ada inside the PAR, Signal No. 2 over Catanduanes"; keep `since` when `on` is unchanged), `active` (one entry per open event: `eventId`, `type`, `name`, `signal`, `lastBulletin`, `issued`), `blocked` (hosts not reached this run) and `lastRunId`.

Then call `update_trigger` on the hourly task with `enabled` matching `on` (ToolSearch `select:mcp__claude-code-remote__update_trigger` if it isn't loaded). Do this every run, so a missed toggle corrects itself.

## 6. Hand new outage rows to GitHub (GitHub sends the email)

**This run sends no email of its own.** All automated email comes from the free GitHub Actions pipeline in this repo (`scripts/feed.py`), which already covers storms, earthquakes and volcanoes. This run hands it only the rows GitHub can't fetch: **Power outage, Internet outage and System outage** rows that are new this run (including their `Cleared` rows).

If there are none, skip this step.

Otherwise, in `/home/user/ph-hazard-feed`:
1. `git pull --rebase` (the GitHub bot commits to `data/` between runs).
2. Append those rows to `data/inbox.csv`, below its header: the 23 rawHazard columns in the header's order, written with a CSV writer (quote fields that hold commas or quotes), same values as the `runs` doc. Never edit or remove existing lines; GitHub skips rows it already has.
3. Commit only that file: `git add data/inbox.csv && git commit -m "inbox: <n> outage rows (<run id>)"`, then `git push`. If the push is rejected, `git pull --rebase` and push again, at most 3 times.

The next hourly GitHub run (within an hour) adds the rows to `data/rawHazard.csv` and emails them to the repo's `ALERT_TO` secret. Set the run's `emailed: true` with `emailNote: "Handed to GitHub (inbox push)"`.

**Fallback, only if the push still fails** (no write access, network): email the outage rows yourself so no outage alert is lost. Get `settings/email` from the app; with `enabled: false` send nothing; otherwise use `mcp__Gmail__send_message` to its `recipients` (or, with none saved, the user's own Claude account address), subject `PH Hazard Feed: <n> outage rows · <headline>`, a short list of the rows, and the rows attached as a rawHazard CSV. Set `emailed: true`, `emailNote: "GitHub push failed: emailed from Gmail"`, and name the push error in the run summary.
- **Attachment:** the new rows as `rawHazard_update_<yyyymmdd_hhmm>.csv` (23 columns, header, UTF-8), as a file reference `sha256:<64 lowercase hex>:<absolute path>` (compute the hash with `sha256sum`). No attachment when there are no new rows.

In the fallback, mark `emailed: true` only once the Gmail tool returns a message id; if it fails or the Gmail tools are missing, set `emailed: false` with `emailNote` and say so in the reply. Never say an email was sent without that.

## 6b. Log usage (every run that fetched)

After step 2, every run that reached the fetch (including hourly runs with no new rows) writes one `usage` document so the app's Usage Simulator can measure real cost:
- `set` collection `usage`, doc id `<yyyymmdd-hhmm-mode>` (the run id; same id as the runs document when there is one), data `{at: <ISO UTC now>, mode, tokens: <total_tokens the ph-hazard-feed subagent reported in its usage>, runId}`. Omit `tokens` if the Agent result gave no usage figure; never guess one.
- Once a week (morning run on Monday ET), `list` collection `usage` and `delete` documents whose `at` is older than 90 days, in one `batch`.
- Hourly runs stopped by the gate in step 1 write nothing here.

## 7. Reply

End the turn with three short lines: rows added (and by event), screening mode, outage rows handed to GitHub (or emailed by the fallback) or none. Nothing else; the user reads the app and the email.

## If something breaks

- `ArtifactData` refuses a write because the version changed: re-read that document and redo the write once.
- The app URL no longer opens, or the database is gone: still fetch and hand the outage rows to GitHub (step 6), and say in the reply that the app was not updated.
- A source host is blocked: record it in `blocked`; don't widen the network from a scheduled run.
