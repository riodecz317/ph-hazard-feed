# PH Hazard Feed

Philippine hazard data (storms, earthquakes, volcano alert levels, power and internet outages) turned into new rows for the **rawHazard** sheet of `CPL_Masterfile_WeeklyConsolidated.xlsx`, which feeds the Clinical Heatmap BCP forecast card.

It runs entirely on GitHub, free: GitHub Actions fetches and emails, GitHub Pages shows the page, and outages come from a Report Outage form. It uses no Claude usage. The earlier Claude scheduled tasks are paused (see `SCHEDULED_RUN.md`).

| | |
|---|---|
| Storms, earthquakes, volcanoes | Fetched automatically every hour from GDACS, PAGASA, USGS and PHIVOLCS |
| Power, internet, system outages | Reported with the **Report Outage** form (a GitHub issue): opening it adds an Active row, closing it adds the Cleared row. There is no free automatic source: NGCP blocks automated readers and Meralco's advisories need JavaScript. |
| Schedule | Hourly at minute 40, started by a free external timer (cron-job.org, set up below) because GitHub's own schedule skipped most runs (3 of about 54 in the first two days). GitHub's schedule stays on as a backup. The 6:40 AM and 11:40 AM US Eastern runs are the daily sweeps, logged once each. Hourly costs nothing on a public repo, so every hour is a full check (no separate calamity mode). |
| Claude outage update | **On request only.** The page's **Request Claude Outage Update** opens a short GitHub issue (label `outage-request`); when the owner opens one, a Claude cloud task ([PH Hazard Feed Outage Update](https://claude.ai/code/routines/trig_011mmcoZ5Schj3f5nYj25Zkd)) searches utility and ISP advisories, follows `OUTAGE_REQUEST.md`, appends rows to `data/inbox.csv` and pushes its own `claude/...` branch (cloud sessions can't push to `main`). That push makes GitHub merge the rows into `main` (`scripts/merge_claude.py`), add and email them, close the request and delete the branch. It uses Claude usage only when requested (Sonnet model) and has no schedule. |
| Email | Only when rows are added; plus **Email Update Now** on demand |
| Cost | $0 |

## Files

| Path | What it is |
|---|---|
| `scripts/feed.py` | One screening run: fetch → normalize → append → plan check → email → run log. Python 3.12 standard library only (no `pip install`). |
| `scripts/outage.py` | Turns a Report Outage issue into a row in `data/inbox.csv`. |
| `.github/workflows/screen.yml` | Runs hourly, from the **Run workflow** button, and when an outage report is opened, reopened or closed; commits `data/` only when it changed. |
| `.github/ISSUE_TEMPLATE/outage.yml` | The Report Outage form. |
| `data/rawHazard.csv` | The rows, in the worksheet's 23 columns and its date format (`m/d/yyyy hh:mm`, Philippine time). Append-only. |
| `data/inbox.csv` | Outage rows from reports (append-only; each line is added to the feed once). |
| `data/runs.json` | Run log (last 200): new rows, sources not reached, email result, plan count. |
| `config/plan.json` | `{"weekly_limit": 168}`: how many scheduled runs may run per week (Monday 00:00 UTC to Monday). 168 = every hour all week. |
| `index.html` | The page, laid out like the Clinical Heatmap's BCP map (same slate and sage colours, Sora and Heebo fonts embedded): a sidebar of views and tools on desktop and a bottom tab bar on phones. **Overview**: the shared filter pills, a map of the hazards with call-outs, impact rings and the Quezon City, Muntinlupa and Iloilo City sites (zoom, fit, drag), a rail of Act Now / Prepare / Monitor / Near Our Sites tiles that filter the page, and the Hazards to Check list. **Alerts** (latest row per event or all rows, event detail, Copy, Download CSV), **Outages**, **Run Log** (with the weekly plan and Email Update Now), **More**. Reads the files above; keeps the last copy for offline use. |
| `app/` | The earlier claude.ai version of the page and its icons (no longer updated). |
| `OUTAGE_REQUEST.md` | What the on-request Claude outage task does. Edit it to change the search; the task reads it every run. |
| `data/outage_requests.json` | Log of Claude outage requests (rows added, sources read). |
| `SCHEDULED_RUN.md` | Run book of the paused Claude tasks, kept in case they are turned back on. |

## Setup (once)

1. **Make the repo public** (Settings → General → Danger Zone → Change visibility). Actions minutes are then free and unlimited. The hazard data becomes public; the recipients and the mailbox password do not, because they are secrets.
2. **Turn on Pages:** Settings → Pages → Source: *Deploy from a branch*, Branch: `main`, folder `/ (root)`. The page appears at `https://<owner>.github.io/ph-hazard-feed/`.
3. **Add secrets** (Settings → Secrets and variables → Actions → New repository secret):
   - `SMTP_USER`: the sending mailbox, e.g. a Gmail address.
   - `SMTP_PASS`: its app password (Google Account → Security → 2-Step Verification on → App passwords). Never the normal password.
   - `ALERT_TO`: the recipients, comma-separated (`a@example.com, b@example.com`). Kept as a secret so addresses are not public.
   - Optional variable `PAGES_URL` if the page lives somewhere else. Other mail providers: also set `SMTP_HOST` / `SMTP_PORT` in the workflow (SSL, port 465).
4. **If the first run can't push:** Settings → Actions → General → Workflow permissions → *Read and write permissions* (the workflow already asks for write access; an organization policy can block it).
5. **First run:** Actions → *screen* → **Run workflow**. It fills `data/` and emails the active hazards.
6. **Hourly timer** (free, about 5 minutes):
   1. GitHub → your picture → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token. Name `ph-hazard-feed timer`; expiration 1 year (put a reminder in your calendar to renew it); Repository access: *Only select repositories* → `ph-hazard-feed`; Permissions → Repository → **Actions: Read and write**. Copy the token. It can only start or cancel this repo's workflows.
   2. Sign up free at **cron-job.org** → Create cronjob:
      - URL: `https://api.github.com/repos/riodecz317/ph-hazard-feed/actions/workflows/screen.yml/dispatches`
      - Schedule: *Custom*, every hour at minute **40**
      - Advanced → Request method **POST**; Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`; Request body: `{"ref":"main","inputs":{"mode":"scheduled"}}`
      - Turn on *Notify me when the job fails*.
   3. Press **Test run**: the answer should be `204`, and Actions shows a run named **Timer run**.
7. **People who report outages** must be the owner or a collaborator (Settings → Collaborators → Add people). Reports from anyone else are ignored, because the repo is public.

## Everyday use

- **Email an update now:** open the page's *Email Update Now* button (or Actions → *screen* → **Run workflow**, mode **email** → **Run workflow**). It emails the latest row of every open event, then does a normal screening. Manual runs never count against the plan and still run when the limit is reached.
- **Daily morning summary:** the first check after 6:40 AM US Eastern (7:40 PM Manila, or 6:40 PM in US summer time) emails the latest row of every open hazard, even when nothing changed, with the rows attached. If that slot is skipped, the next check before noon ET sends it. It is sent once a day.
- **Other scheduled emails:** only when a run added rows (a new event, a status or signal change, or an event cleared). Subject `PH Hazard update — <n> new/changed (<date>)`; the body has one card per hazard with a **View in the feed** link that opens that event on the page (`#/alerts?event=<Event ID>`), and the rows are attached as an .xlsx file.
- **Change recipients:** edit the `ALERT_TO` secret.
- **Change the weekly plan limit:** edit `config/plan.json` (the page's *Change Limit* button opens it). Scheduled runs past the limit stop at the plan check, and only the first refusal of the week is logged, so a full week adds no commits. The count is read from the GitHub API, so there is no counter file to commit.
- **Copy rows to Excel:** filter, then **Copy Filtered Rows**. You get all 23 columns, ready to paste under the last row of rawHazard.

## On an iPhone

- **Open the feed:** in Safari, then Share → **Add to Home Screen**; it opens like an app with its own icon.
- **Report an outage:** the page's **Report Outage** button opens the form; close the issue when the outage ends (the **GitHub** iPhone app works well for this).
- **Email an update now:** the page's *Open Run Workflow on GitHub* → **Run workflow** twice. If GitHub's mobile view hides the button, tap **aA → Request Desktop Website**.
- **Settings and secrets:** github.com in Safari with Request Desktop Website.

**One-tap Shortcut (optional).** Email an update from the home screen or by asking Siri:
1. On github.com: Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate. Repository access: *Only select repositories* → `ph-hazard-feed`. Permissions: **Actions: Read and write**. Copy the token.
2. Shortcuts app → **+** → add action **Get Contents of URL**:
   - URL: `https://api.github.com/repos/riodecz317/ph-hazard-feed/actions/workflows/screen.yml/dispatches`
   - Method: **POST**
   - Headers: `Authorization` = `Bearer <your token>`, `Accept` = `application/vnd.github+json`
   - Request Body: **JSON**, one field `ref` (Text) = `main`
3. Add action **Show Notification**: "PH Hazard update requested". Name the shortcut *Email Hazard Update*, then Share → Add to Home Screen.

GitHub answers with an empty 204 when it works. The token can only start this repo's workflows. Revoke it on GitHub if the phone is lost.

## Row rules

- A row is added when its `Event ID | Bulletin No. | Point Order | Area | Status | Signal / Alert Level` has not been written before. An unchanged event adds nothing, however many runs see it.
- Events close with a **Cleared** row: storms and volcanoes when a source that was read successfully no longer reports them (a source that failed never clears anything), and earthquakes 72 hours after the quake.
- Earthquakes: magnitude 5.0+ in the Philippine box (lat 4–22, lon 114–128) in the last 7 days. The same quake from PHIVOLCS and USGS (within 15 minutes and 150 km) is kept once, as the USGS row. Change the magnitude with `FEED_MIN_MAG`.
- Volcanoes: Alert Level 2 and above are open events.
- Outages come only from Report Outage issues (no keyless source exists). Event ID `PO-`, `IO-` or `SO-` plus the issue number; Bulletin No. is the issue number.

## When a source breaks

Each source is a separate function in `scripts/feed.py` with a 20-second timeout. A failure is written to the run log (the More tab's run log, and an amber note on Home) and the run still succeeds with the other sources. A source that stays broken is logged when it starts failing, not on every run.

**PAGASA and PHIVOLCS are HTML scrapes and will break when those sites change.** Their patterns are kept in `PAGASA_SELECTORS` and `PHIVOLCS_SELECTORS` at the top of their functions. To fix one: open the page, find the new text around the storm name / alert level / earthquake table, and update the pattern. Test locally with:

```
python scripts/feed.py                    # real run, writes data/
FEED_BREAK=pagasa python scripts/feed.py  # pretend PAGASA is down
FEED_NO_NET=1 python scripts/feed.py      # no fetching: tests append, plan and email
```

The PAGASA storm parser could not be tested against a live storm when it was written (December 2026, no active cyclone); check it on the first storm.

## Adding a source

1. Write a function `def mysource() -> tuple[list[dict], set[str] | None]` that returns rows made with `row(**{...})` using the 23 column names, and the set of Event IDs the source currently reports as ongoing (or `None` if the source shouldn't clear events).
2. Raise `SourceError` on any failure.
3. Add it to `SOURCES`. Rows are filtered, deduplicated and logged automatically.

## Housekeeping

- GitHub turns off schedules in public repos after 60 days without activity. The run log writes a heartbeat entry at least once a week, which keeps the schedule alive.
- The CSV grows only when something changes, typically a few hundred rows a year.

## Warning levels on the page

The page's own guide, not an official warning. Change the rules in `severity()` in `index.html`.

| Level | When |
|---|---|
| **Act Now** | Storm Signal No. 3 to 5; volcano Alert Level 3 to 5; earthquake M6+, or M5+ at 70 km depth or less, or M4+ within 100 km of a site; tsunami; GDACS Red; an outage at a site with no restoration time or more than 4 hours away |
| **Prepare** | Signal No. 2; Alert Level 2; earthquake M5 to 5.9; GDACS Orange; a shorter outage at a site, or an outage elsewhere |
| **Monitor** | Everything else that is still open |
