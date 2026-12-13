"""PH Hazard Feed: one scheduled screening run.

Fetch -> normalize -> dedupe/append -> plan check -> email -> run log.
Python 3.12 standard library only (no pip install), so a run costs nothing but
a minute of GitHub Actions time.

Environment (all optional; set as GitHub Actions secrets / variables):
  RUN_MODE        "scheduled" (default; hourly), "manual" (workflow_dispatch), or
                  "report" (an outage report issue was opened or closed; emails like
                  scheduled, never counts against the plan)
  SMTP_USER       mailbox that sends the email (e.g. a Gmail address)
  SMTP_PASS       its app password (Gmail: Google Account > Security > App passwords)
  SMTP_HOST/PORT  default smtp.gmail.com / 465
  ALERT_TO        comma-separated recipients (kept as a secret: this repo is public)
  PAGES_URL       link put in the email; default https://<owner>.github.io/<repo>/
  GITHUB_TOKEN, GITHUB_REPOSITORY   provided by Actions; used to count this week's runs
  FEED_BREAK      comma list of source names to force-fail (testing), e.g. "pagasa"
  FEED_NO_NET     "1" = skip all fetches (offline test of append/plan/email logic)
"""
from __future__ import annotations

import csv
import gzip
import html
import json
import math
import os
import re
import smtplib
import ssl
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "data" / "rawHazard.csv"
RUNS_PATH = ROOT / "data" / "runs.json"
PLAN_PATH = ROOT / "config" / "plan.json"

# The rawHazard worksheet's 23 columns, in its own order (CPL_Masterfile_WeeklyConsolidated.xlsx).
COLUMNS = [
    "Event ID", "Hazard Type", "Name", "Bulletin No.", "Issued", "Point Order", "Latitude",
    "Longitude", "Forecast Time", "Impact Radius km", "Magnitude", "Depth km",
    "Surge / Tsunami km", "Signal / Alert Level", "Status", "Source", "Link", "Area",
    "Provider", "Expected Restoration", "Account", "Office Site", "System",
]
# A row is new when this combination has not been written before (status or signal
# changes therefore add a row; an unchanged event adds nothing).
KEY_COLS = ["Event ID", "Bulletin No.", "Point Order", "Area", "Status", "Signal / Alert Level"]

PH_BBOX = dict(minlat=4.0, maxlat=22.0, minlon=114.0, maxlon=128.0)
PHT = timezone(timedelta(hours=8))  # Philippine time; Issued is written in it
MIN_MAG = float(os.environ.get("FEED_MIN_MAG", "5.0"))
EQ_OPEN_HOURS = 72  # an earthquake row is closed (Cleared) this long after the quake
TIMEOUT = 20
UA = "ph-hazard-feed/1.0 (+https://github.com/; scheduled public-data reader)"
NOW = datetime.now(timezone.utc)


class SourceError(Exception):
    """A source could not be read or parsed; logged as a warning, never fatal."""


# --------------------------------------------------------------------------- helpers
# Some government sites send only their own certificate, not the intermediate that
# links it to a trusted root (PHIVOLCS, 2026-12). Browsers and Windows fetch the
# intermediate themselves; Linux runners don't. On that error we load the issuer's
# published intermediate (its "CA Issuers" URL) and retry. Verification stays fully
# on: the chain must still end at a root the system already trusts.
INTERMEDIATES = [
    "http://secure.globalsign.com/cacert/gsgccr46ovtlsca2025.crt",  # *.phivolcs.dost.gov.ph
]
_ctx_cache: list = []


def _ctx_with_intermediates() -> ssl.SSLContext:
    if not _ctx_cache:
        ctx = ssl.create_default_context()
        for u in INTERMEDIATES:
            with urllib.request.urlopen(u, timeout=TIMEOUT) as r:
                ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(r.read()))
        _ctx_cache.append(ctx)
    return _ctx_cache[0]


def http_get(url: str) -> str:
    try:
        return _http_get(url, None)
    except SourceError as e:
        if "CERTIFICATE_VERIFY_FAILED" not in str(e):
            raise
        try:
            ctx = _ctx_with_intermediates()
        except Exception as e2:
            raise SourceError(f"{e} (intermediate download failed: {e2})") from e2
        return _http_get(url, ctx)


def _http_get(url: str, ctx) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode(r.headers.get_content_charset() or "utf-8", errors="replace")
    except Exception as e:  # network, TLS, HTTP status, decode
        raise SourceError(f"{type(e).__name__}: {e}") from e


def pht(dt: datetime) -> str:
    """The worksheet's date format: m/d/yyyy hh:mm in Philippine time."""
    d = dt.astimezone(PHT)
    return f"{d.month}/{d.day}/{d.year} {d.hour:02d}:{d.minute:02d}"


def parse_pht(s: str) -> datetime | None:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", s or "")
    if not m:
        return None
    mo, d, y, h, mi = (int(x) if x else 0 for x in m.groups())
    return datetime(y, mo, d, h, mi, tzinfo=PHT)


def in_ph(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return PH_BBOX["minlat"] <= lat <= PH_BBOX["maxlat"] and PH_BBOX["minlon"] <= lon <= PH_BBOX["maxlon"]


def km(lat1, lon1, lat2, lon2) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def row(**kw) -> dict:
    r = {c: "" for c in COLUMNS}
    r["Point Order"] = "1"
    for k, v in kw.items():
        r[k] = "" if v is None else str(v)
    return r


def text_of(fragment: str) -> str:
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", fragment, flags=re.S | re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- sources
# Each source returns (rows, seen) where `seen` is the set of Event IDs it currently
# reports as ongoing; an open event of that source missing from `seen` gets a Cleared row.

def usgs() -> tuple[list[dict], set[str] | None]:
    """USGS FDSN event API (keyless JSON). Earthquakes M>=MIN_MAG in the PH box, last 7 days."""
    start = (NOW - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
    url = ("https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson"
           f"&minlatitude={PH_BBOX['minlat']}&maxlatitude={PH_BBOX['maxlat']}"
           f"&minlongitude={PH_BBOX['minlon']}&maxlongitude={PH_BBOX['maxlon']}"
           f"&minmagnitude={MIN_MAG}&starttime={start}&orderby=time")
    try:
        data = json.loads(http_get(url))
    except json.JSONDecodeError as e:
        raise SourceError(f"bad JSON: {e}") from e
    rows = []
    for f in data.get("features", []):
        p, (lon, lat, depth) = f["properties"], f["geometry"]["coordinates"][:3]
        t = datetime.fromtimestamp(p["time"] / 1000, timezone.utc)
        sig = []
        if p.get("alert"):
            sig.append(f"PAGER {p['alert'].title()}")
        if p.get("tsunami"):
            sig.append("Tsunami flag: check PHIVOLCS")
        rows.append(row(**{
            "Event ID": f"EQ-{f['id']}", "Hazard Type": "Earthquake",
            "Name": f"M{p.get('mag')} {p.get('place') or 'Philippines'}",
            "Issued": pht(t), "Latitude": round(lat, 3), "Longitude": round(lon, 3),
            "Magnitude": p.get("mag"), "Depth km": round(depth or 0),
            "Signal / Alert Level": " · ".join(sig), "Status": "Reported",
            "Source": "USGS", "Link": p.get("url"), "Area": p.get("place") or "",
            "_t": t.isoformat(),
        }))
    return rows, None  # earthquakes close by age, not by disappearing


GDACS_NS = {"gdacs": "http://www.gdacs.org", "georss": "http://www.georss.org/georss"}


def gdacs() -> tuple[list[dict], set[str] | None]:
    """GDACS RSS (keyless XML). Tropical cyclones and volcanoes affecting the Philippines.
    Earthquakes are skipped here: USGS already covers them with better detail."""
    try:
        root = ET.fromstring(http_get("https://www.gdacs.org/xml/rss.xml"))
    except ET.ParseError as e:
        raise SourceError(f"bad XML: {e}") from e
    rows, seen = [], set()
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(f"gdacs:{tag}", "", GDACS_NS) or "").strip()  # noqa: E731
        etype = g("eventtype")
        if etype not in ("TC", "VO"):
            continue
        pt = (it.findtext("georss:point", "", GDACS_NS) or "").split()
        lat, lon = (pt + ["", ""])[:2]
        if "philippines" not in g("country").lower() and not in_ph(lat, lon):
            continue
        eid = f"{etype}-GDACS-{g('eventid')}"
        current = g("iscurrent").lower() == "true"
        if current:
            seen.add(eid)
        try:
            mod = datetime.strptime(g("datemodified"), "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc)
        except ValueError:
            mod = NOW
        name = g("eventname") or (it.findtext("title") or "").strip()
        rows.append(row(**{
            "Event ID": eid, "Hazard Type": "Storm" if etype == "TC" else "Volcano",
            "Name": name, "Bulletin No.": g("episodeid"), "Issued": pht(mod),
            "Latitude": lat, "Longitude": lon,
            "Signal / Alert Level": f"GDACS {g('alertlevel')}".strip(),
            "Status": "Active" if current else "Cleared", "Source": "GDACS",
            "Link": (it.findtext("link") or "").strip(), "Area": g("country"),
        }))
    return rows, seen


# --- PAGASA (HTML scrape, FRAGILE) --------------------------------------------------
# PAGASA has no public API. These selectors match the page as of 2026-12; when PAGASA
# redesigns the page they will need maintenance. A failure only logs a warning.
PAGASA_URL = "https://bagong.pagasa.dost.gov.ph/tropical-cyclone/severe-weather-bulletin"
PAGASA_SELECTORS = {
    "no_storm": r"No Active Tropical Cyclone",
    "heading": r"<h3[^>]*>(.*?)</h3>",                          # storm name headings
    "name": r"(Super Typhoon|Typhoon|Severe Tropical Storm|Tropical Storm|Tropical Depression)\s+[\"“']?([A-Z][A-Za-z-]+)",
    "bulletin": r"Bulletin\s+No\.?\s*(\d+[A-Z]?)",
    "issued": r"Issued at\s+([0-9:]+\s*[AP]M),?\s+(\d{1,2}\s+\w+\s+\d{4})",
    "signal": r"(?:Wind\s+)?Signal\s+No\.?\s*(\d)",
    "center": r"([0-9]+\.[0-9]+)\s*°?\s*N\s*,?\s*([0-9]+\.[0-9]+)\s*°?\s*E",
}


def pagasa() -> tuple[list[dict], set[str] | None]:
    S = PAGASA_SELECTORS
    page = http_get(PAGASA_URL)
    if re.search(S["no_storm"], page, re.I):
        return [], set()  # no storm: every open PAGASA storm is cleared
    txt = text_of(page)
    heads = [text_of(h) for h in re.findall(S["heading"], page, re.S | re.I)]
    names = [m for h in heads for m in [re.search(S["name"], h)] if m] or \
        [m for m in [re.search(S["name"], txt)] if m]
    if not names:
        raise SourceError("page changed: no storm name and no 'No Active' notice (update PAGASA_SELECTORS)")
    m = names[0]
    category, name = m.group(1), m.group(2).upper()
    bn = (re.search(S["bulletin"], txt, re.I) or [None, ""])[1]
    iss = re.search(S["issued"], txt, re.I)
    issued = ""
    if iss:
        try:
            issued = pht(datetime.strptime(f"{iss.group(2)} {iss.group(1).replace(' ', '')}",
                                           "%d %B %Y %I:%M%p").replace(tzinfo=PHT))
        except ValueError:
            pass
    signals = sorted({int(x) for x in re.findall(S["signal"], txt, re.I)})
    c = re.search(S["center"], txt)
    eid = f"TC-PAGASA-{NOW.astimezone(PHT).year}-{name}"
    r = row(**{
        "Event ID": eid, "Hazard Type": "Storm", "Name": f"{category} {name.title()}",
        "Bulletin No.": bn, "Issued": issued or pht(NOW),
        "Latitude": c.group(1) if c else "", "Longitude": c.group(2) if c else "",
        "Signal / Alert Level": f"Signal No. {signals[-1]}" if signals else "No wind signal",
        "Status": "Active", "Source": "PAGASA", "Link": PAGASA_URL, "Area": "Philippine Area of Responsibility",
    })
    return [r], {eid}


# --- PHIVOLCS (HTML scrape, FRAGILE) ------------------------------------------------
# Selectors match the PHIVOLCS pages as of 2026-12 and may need maintenance.
PHIVOLCS_EQ_URL = "https://earthquake.phivolcs.dost.gov.ph/"
PHIVOLCS_VOLCANO_URL = "https://wovodat.phivolcs.dost.gov.ph/"
PHIVOLCS_SELECTORS = {
    "eq_row": r"<tr[^>]*>(.*?)</tr>",
    "eq_link": r'href="([^"]+\.html)"',
    "eq_cells": (r"(\d{1,2} \w+ \d{4} - \d{1,2}:\d{2} [AP]M)\s+([0-9.]+)\s+([0-9.]+)\s+(\d+)\s+([0-9.]+)\s+(.+)"),
    "volcano_item": r'class="[^"]*scroll-item[^"]*"[^>]*>\s*([A-Za-z -]+?)\s*-\s*(\d)\s*<',
}
VOLCANO_COORDS = {  # summit coordinates, for the heatmap
    "Taal": (14.002, 120.993), "Kanlaon": (10.412, 123.132), "Mayon": (13.257, 123.685),
    "Bulusan": (12.770, 124.056), "Pinatubo": (15.130, 120.350), "Hibok-Hibok": (9.203, 124.671),
}
VOLCANO_OPEN_LEVEL = 2  # Alert Level 2+ is an open event (same rule as the agent spec)


def phivolcs() -> tuple[list[dict], set[str] | None]:
    """Volcano alert levels (ticker on the WOVOdat home page) + PHIVOLCS earthquake list.
    Volcano and earthquake parts fail separately; both failing raises one warning."""
    S, rows, seen, errors = PHIVOLCS_SELECTORS, [], set(), []
    try:
        page = http_get(PHIVOLCS_VOLCANO_URL)
        items = re.findall(S["volcano_item"], page)
        if not items:
            raise SourceError("volcano ticker not found (update PHIVOLCS_SELECTORS['volcano_item'])")
        for name, level in items:
            name, level = name.strip(), int(level)
            if level < VOLCANO_OPEN_LEVEL:
                continue  # below 2: not an event; an open one gets cleared below
            eid = f"VO-{name.upper()}"
            seen.add(eid)
            lat, lon = VOLCANO_COORDS.get(name, ("", ""))
            rows.append(row(**{
                "Event ID": eid, "Hazard Type": "Volcano", "Name": f"{name} Volcano",
                "Issued": pht(NOW), "Latitude": lat, "Longitude": lon,
                "Signal / Alert Level": f"Alert Level {level}", "Status": "Active",
                "Source": "PHIVOLCS", "Link": PHIVOLCS_VOLCANO_URL, "Area": name,
            }))
    except SourceError as e:
        errors.append(f"volcano: {e}")
        seen = None  # unknown: do not clear anything
    try:
        page = http_get(PHIVOLCS_EQ_URL)
        n = 0
        for tr in re.findall(S["eq_row"], page, re.S | re.I):
            m = re.search(S["eq_cells"], text_of(tr))
            if not m:
                continue
            n += 1
            when, lat, lon, depth, mag, place = m.groups()
            if float(mag) < MIN_MAG:
                continue
            t = datetime.strptime(when, "%d %B %Y - %I:%M %p").replace(tzinfo=PHT)
            if t < NOW - timedelta(days=7):
                continue
            link = re.search(S["eq_link"], tr)
            href = PHIVOLCS_EQ_URL + link.group(1).replace("\\", "/") if link else PHIVOLCS_EQ_URL
            rows.append(row(**{
                "Event ID": f"EQ-PHIVOLCS-{t:%Y%m%d-%H%M}", "Hazard Type": "Earthquake",
                "Name": f"M{mag} {place}", "Issued": pht(t), "Latitude": lat, "Longitude": lon,
                "Magnitude": mag, "Depth km": int(depth), "Status": "Reported",
                "Source": "PHIVOLCS", "Link": href, "Area": place, "_t": t.isoformat(),
            }))
        if n == 0:
            raise SourceError("earthquake table not found (update PHIVOLCS_SELECTORS['eq_cells'])")
    except SourceError as e:
        errors.append(f"earthquakes: {e}")
    if len(errors) == 2:
        raise SourceError("; ".join(errors))
    if errors:
        rows.append({"_warning": "; ".join(errors)})
    return rows, seen


INBOX_PATH = ROOT / "data" / "inbox.csv"


def inbox() -> tuple[list[dict], set[str] | None]:
    """Outage rows reported by people (power, internet and system outages have no keyless
    source). scripts/outage.py appends one row per Report Outage issue (Active when opened,
    Cleared when closed); a hand edit of data/inbox.csv works too. Rows already in
    rawHazard.csv are skipped by the row key, so the inbox is never rewritten. Its events
    close only by an explicit Cleared row."""
    if not INBOX_PATH.exists():
        return [], None
    with INBOX_PATH.open(newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        missing = [c for c in ("Event ID", "Hazard Type", "Status") if c not in (rd.fieldnames or [])]
        if missing:
            raise SourceError(f"inbox.csv header is missing {missing}")
        return [dict(row(**{c: (r.get(c) or "").strip() for c in COLUMNS}), _inbox=True)
                for r in rd if (r.get("Event ID") or "").strip()], None


SOURCES = {"usgs": usgs, "gdacs": gdacs, "pagasa": pagasa, "phivolcs": phivolcs, "inbox": inbox}


# --------------------------------------------------------------------------- normalize
def drop_duplicate_quakes(rows: list[dict]) -> list[dict]:
    """PHIVOLCS and USGS report the same quake under different IDs: keep USGS's row
    when both are within 15 minutes and 150 km of each other."""
    usgs_q = [r for r in rows if r.get("Source") == "USGS"]
    out = []
    for r in rows:
        if r.get("Source") == "PHIVOLCS" and r.get("Hazard Type") == "Earthquake":
            t = datetime.fromisoformat(r["_t"])
            if any(abs((datetime.fromisoformat(u["_t"]) - t).total_seconds()) <= 900
                   and km(float(u["Latitude"]), float(u["Longitude"]), float(r["Latitude"]), float(r["Longitude"])) <= 150
                   for u in usgs_q):
                continue
        out.append(r)
    return out


def key(r: dict) -> tuple:
    return tuple(r.get(c, "") for c in KEY_COLS)


def latest_by_event(existing: list[dict]) -> dict[str, dict]:
    last = {}
    for r in existing:
        last[r["Event ID"]] = r
    return last


def closing_rows(existing: list[dict], seen_by_source: dict[str, set | None]) -> list[dict]:
    """Cleared rows for open events that ended: gone from a source that was read
    successfully, or an earthquake older than EQ_OPEN_HOURS."""
    out = []
    for eid, r in latest_by_event(existing).items():
        if r["Status"] == "Cleared":
            continue
        src = r["Source"].lower()
        ended = False
        if r["Hazard Type"] == "Earthquake":
            t = parse_pht(r["Issued"])
            ended = bool(t and NOW - t > timedelta(hours=EQ_OPEN_HOURS))
        elif src in seen_by_source and seen_by_source[src] is not None:
            ended = eid not in seen_by_source[src]
        if ended:
            c = dict(r)
            c.update({"Status": "Cleared", "Issued": pht(NOW)})
            if r["Hazard Type"] == "Volcano":
                c["Signal / Alert Level"] = f"Below Alert Level {VOLCANO_OPEN_LEVEL}"
            out.append(c)
    return out


# --------------------------------------------------------------------------- storage
def read_csv() -> list[dict]:
    if not CSV_PATH.exists():
        return []
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as f:
        return [dict(r) for r in csv.DictReader(f)]


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def append_rows(existing: list[dict], new: list[dict]) -> None:
    """Append only: the file is rewritten from the existing rows unchanged plus the new ones."""
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(existing)
    w.writerows(new)
    atomic_write(CSV_PATH, buf.getvalue())


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


# --------------------------------------------------------------------------- plan limit
def week_start(d: datetime) -> datetime:
    d = d.astimezone(timezone.utc)
    return (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


TIMER_TITLE = "Timer run"  # run-name the workflow gives to runs started by the external timer


def scheduled_runs_this_week() -> int | None:
    """Count this week's automatic runs (this one included) from the GitHub API, so the
    counter needs no file and no commit: GitHub's own schedule runs plus the external
    timer's runs (workflow_dispatch with mode=scheduled, titled TIMER_TITLE).
    None when it can't be read."""
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo:
        return None
    since = f"created=%3E%3D{week_start(NOW):%Y-%m-%dT%H:%M:%SZ}"
    base = f"https://api.github.com/repos/{repo}/actions/workflows/screen.yml/runs?{since}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": UA,
               **({"Authorization": f"Bearer {token}"} if token else {})}

    def get(url):
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as r:
            return json.load(r)
    try:
        n = int(get(base + "&event=schedule&per_page=1").get("total_count", 0))
        for page in range(1, 5):  # at most 400 manual/timer runs a week
            runs = get(base + f"&event=workflow_dispatch&per_page=100&page={page}").get("workflow_runs", [])
            n += sum(r.get("display_title") == TIMER_TITLE for r in runs)
            if len(runs) < 100:
                break
        return n
    except Exception as e:
        print(f"warning: could not count runs: {e}")
        return None


# --------------------------------------------------------------------------- email
def tsv(rows: list[dict]) -> str:
    clean = lambda v: re.sub(r"[\t\r\n]+", " ", str(v or ""))  # noqa: E731
    return "\n".join(["\t".join(COLUMNS)] + ["\t".join(clean(r.get(c)) for c in COLUMNS) for r in rows])


def recipients() -> list[str]:
    return [a.strip() for a in re.split(r"[,;\s]+", os.environ.get("ALERT_TO", "")) if "@" in a]


def pages_url() -> str:
    if os.environ.get("PAGES_URL"):
        return os.environ["PAGES_URL"]
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/ph-hazard-feed")
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/"


def send_email(rows: list[dict], what: str) -> tuple[bool, str]:
    to, user, pw = recipients(), (os.environ.get("SMTP_USER") or "").strip(), os.environ.get("SMTP_PASS") or ""
    if not to:
        return False, "No recipients (set the ALERT_TO secret)"
    if not (user and pw):
        return False, "No SMTP credentials (set SMTP_USER and SMTP_PASS secrets)"
    import emailfmt  # scripts/emailfmt.py (same folder)
    n, local = len(rows), NOW.astimezone(PHT)
    if what.startswith("active"):
        title = f"{n} active hazard{'s' if n != 1 else ''}"
        intro = f"Sent on demand, {local:%b %d, %Y %I:%M %p} PHT: the latest row of every open event."
    elif what.startswith("morning"):
        title = f"{n} active hazard{'s' if n != 1 else ''}" if n else "No active hazards"
        intro = (f"Daily morning summary, {local:%b %d, %Y %I:%M %p} PHT: the latest row of every open event"
                 + (f" ({what.split('|', 1)[1]})." if "|" in what else ".")
                 + ("" if n else " Nothing is open in the feed right now; the hourly checks go on."))
    else:
        opened = sum(r.get("Status") != "Cleared" for r in rows)
        title = f"{n} new or changed row{'s' if n != 1 else ''}"
        intro = (f"Found by the check at {local:%b %d, %Y %I:%M %p} PHT: "
                 f"{opened} open, {n - opened} cleared.")
    intro = intro.replace(" 0", " ")
    attach = f"rawHazard_{local:%Y%m%d_%H%M}.xlsx"
    text, html_body = emailfmt.build(rows, title, intro, pages_url(), attach)
    msg = EmailMessage()
    msg["Subject"] = (f"PH Hazard morning summary — {n} active ({local:%Y-%m-%d})" if what.startswith("morning")
                      else f"PH Hazard update — {n} {what} ({local:%Y-%m-%d})")
    msg["From"], msg["To"] = user, ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    msg.add_attachment(emailfmt.xlsx_bytes(rows, COLUMNS), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=attach)
    host = (os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    user, pw = user.strip(), pw.replace(" ", "").strip()  # app passwords are shown with spaces
    errors = []
    # Format checks only (no values): the usual causes of a refused or dropped login.
    print(f"email: SMTP_USER looks like a plain address: {bool(re.fullmatch(r'[^@\s<>]+@[^@\s<>]+\.[a-z]{2,}', user, re.I))}; "
          f"SMTP_PASS is 16 letters (app-password format): {bool(re.fullmatch(r'[a-z]{16}', pw, re.I))}; recipients: {len(to)}")
    # Gmail: SSL on 465 first, then STARTTLS on 587 (some networks drop one of them).
    for port, mode in ((int(os.environ.get("SMTP_PORT") or 465), "ssl"), (587, "starttls")):
        stage = "connect"
        try:
            if mode == "ssl":
                s = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30)
            else:
                s = smtplib.SMTP(host, port, timeout=30)
                stage = "ehlo"
                s.ehlo()
                stage = "starttls"
                s.starttls(context=ssl.create_default_context())
                s.ehlo()
            with s:
                stage = "login"
                s.login(user, pw)
                stage = "send"
                s.send_message(msg)
            return True, f"Sent to {len(to)} address(es)"
        except smtplib.SMTPAuthenticationError as e:
            # Gmail's answer, never the password: usually "Application-specific password required"
            # or "Username and Password not accepted"
            detail = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
            print(f"email: login refused on {host}:{port}: {e.smtp_code} {detail}")
            return False, f"Email failed: Gmail refused the login ({e.smtp_code}); check SMTP_USER and the app password"
        except Exception as e:
            errors.append(f"{port}/{mode} at {stage}: {type(e).__name__}")
            print(f"email: {host}:{port} ({mode}) failed at {stage}: {type(e).__name__}: {e}")
    return False, "Email failed: " + "; ".join(errors)[:200]


# --------------------------------------------------------------------------- schedule
def us_eastern(dt: datetime) -> datetime:
    """US Eastern time without tzdata: DST from the 2nd Sunday of March 2:00 to the
    1st Sunday of November 2:00 (local)."""
    u = dt.astimezone(timezone.utc)
    y = u.year
    mar = datetime(y, 3, 8 + (6 - datetime(y, 3, 8).weekday()) % 7, 7, tzinfo=timezone.utc)   # 2:00 EST
    nov = datetime(y, 11, 1 + (6 - datetime(y, 11, 1).weekday()) % 7, 6, tzinfo=timezone.utc)  # 2:00 EDT
    return u.astimezone(timezone(timedelta(hours=-4 if mar <= u < nov else -5)))


SWEEPS = {6: "morning", 11: "midday"}  # ET hours of the daily sweeps (6:40 AM, 11:41 AM)


def sweep_name() -> str | None:
    """The workflow fires hourly at minute 40. A run counts as the morning or midday sweep
    when it fired in the 6 or 11 o'clock ET slot; subtracting 40 minutes keeps a run that
    GitHub started up to an hour late in its own slot."""
    return SWEEPS.get(us_eastern(NOW - timedelta(minutes=40)).hour)


# --------------------------------------------------------------------------- run
def main() -> int:
    mode = os.environ.get("RUN_MODE", "scheduled")
    plan = load_json(PLAN_PATH, {"weekly_limit": 168})
    limit = int(plan.get("weekly_limit", 168))
    runs = load_json(RUNS_PATH, [])
    sweep = sweep_name() if mode == "scheduled" else None
    entry = {"at": NOW.isoformat(timespec="seconds"), "mode": sweep or mode, "newCount": 0,
             "warnings": [], "emailed": False, "emailNote": ""}

    used = scheduled_runs_this_week() if mode == "scheduled" else None
    entry["plan"] = {"used": used, "limit": limit, "weekStart": f"{week_start(NOW):%Y-%m-%d}"}
    print(f"plan: {used if used is not None else '?'}/{limit} scheduled runs this week ({mode})")
    if mode == "scheduled" and used is not None and used > limit:
        print("plan limit reached: this scheduled run stops here (manual runs still work)")
        # log the first refusal of the week only, so a full week doesn't commit every run
        if not any(r.get("summary", "").startswith("Plan limit reached") and r.get("plan", {}).get("weekStart") == entry["plan"]["weekStart"] for r in runs):
            entry["summary"] = f"Plan limit reached ({limit} scheduled run{'s' if limit != 1 else ''} this week); scheduled runs paused until Monday UTC."
            write_runs(runs, entry)
        return 0

    # fetch: a failing source is a warning, never a failed run
    broken = {s.strip() for s in os.environ.get("FEED_BREAK", "").split(",") if s.strip()}
    fetched, seen = [], {}
    for name, fn in SOURCES.items():
        if os.environ.get("FEED_NO_NET") == "1" and name != "inbox":
            continue
        try:
            if name in broken:
                raise SourceError("forced failure (FEED_BREAK)")
            rows, s = fn()
            for r in rows:
                if "_warning" in r:
                    entry["warnings"].append({"source": name, "warning": r["_warning"]})
                else:
                    fetched.append(r)
            seen[name] = s
            print(f"{name}: {sum('_warning' not in r for r in rows)} rows")
        except Exception as e:  # SourceError or a parser bug: same treatment
            seen[name] = None
            entry["warnings"].append({"source": name, "warning": str(e)[:300]})
            print(f"warning: {name} failed: {e}")

    existing = read_csv()
    fetched = [r for r in drop_duplicate_quakes(fetched)
               if r["Hazard Type"] != "Earthquake" or in_ph(r["Latitude"], r["Longitude"])]
    have = {key(r) for r in existing}
    have_exact = {key(r) + (r["Issued"],) for r in existing}
    last = latest_by_event(existing)
    new = []
    for r in fetched:
        prev = last.get(r["Event ID"])
        if r.get("_inbox"):
            # Inbox lines are read on every run: add each line exactly once (its key and
            # Issued time), in file order, so a reopened outage can be Active again.
            if key(r) + (r["Issued"],) not in have_exact:
                have.add(key(r))
                have_exact.add(key(r) + (r["Issued"],))
                new.append(r)
                last[r["Event ID"]] = r
            continue
        if r["Hazard Type"] == "Earthquake":
            if prev is not None:
                continue  # a quake is written once; it closes by age (closing_rows)
            t = parse_pht(r["Issued"])
            if t and NOW - t > timedelta(hours=EQ_OPEN_HOURS):
                r["Status"] = "Cleared"  # an old quake first seen now: record it closed
        elif r["Status"] == "Cleared" and (prev is None or prev["Status"] == "Cleared"):
            continue  # don't open a history with a Cleared row
        # New key, or back to a status seen before (e.g. a volcano cleared, then raised again)
        if key(r) not in have or (prev is not None and prev["Status"] != r["Status"]):
            have.add(key(r))
            new.append(r)
            last[r["Event ID"]] = r
    new += [c for c in closing_rows(existing + new, seen) if key(c) not in have]

    if new:
        entry["rows_from"] = len(existing)  # 0-based data-row index in the CSV
        entry["rows_to"] = len(existing) + len(new)
        append_rows(existing, new)
    entry["newCount"] = len(new)
    opened = sum(r["Status"] != "Cleared" for r in new)
    cleared = len(new) - opened
    entry["summary"] = (f"{len(new)} new or changed rows ({opened} open, {cleared} cleared)." if new
                        else "No new or changed rows.")
    print(entry["summary"])

    # email: manual -> always, with the open hazards; the first scheduled run of the US Eastern
    # morning (the 6:40 AM sweep, or a later one before noon if that slot was skipped) -> a daily
    # summary of the open hazards, even when nothing changed; other scheduled runs -> only when
    # something changed. The summary includes any rows this run added, so it replaces that email.
    et_day = f"{us_eastern(NOW):%Y-%m-%d}"
    digest_due = (mode == "scheduled" and 6 <= us_eastern(NOW - timedelta(minutes=40)).hour < 12
                  and not any(r.get("digest") and f"{us_eastern(datetime.fromisoformat(r['at'])):%Y-%m-%d}" == et_day for r in runs))
    if digest_due:
        rows = [r for r in latest_by_event(existing + new).values() if r["Status"] != "Cleared"]
        ok, note = send_email(rows, "morning summary" + (f"|{len(new)} new or changed since the last check" if new else ""))
        entry["digest"] = ok
    elif mode == "manual":
        rows = [r for r in latest_by_event(existing + new).values() if r["Status"] != "Cleared"]
        ok, note = send_email(rows, "active hazards (on demand)")
    elif new:
        ok, note = send_email(new, "new/changed")
    else:
        ok, note = False, "Nothing new"
    entry["emailed"], entry["emailNote"] = ok, note
    print(f"email: {note}")

    # Log the run when it changed something, and always for the morning and midday sweeps
    # (a twice-daily heartbeat, which also keeps GitHub from disabling the schedule).
    # A source that stays broken is logged when it starts failing, not on every run.
    prev_at = datetime.fromisoformat(runs[0]["at"]) if runs else None
    warned = {w["source"] for w in entry["warnings"]}
    warned_before = {w["source"] for w in runs[0].get("warnings", [])} if runs else set()
    # A sweep is logged once per slot, even if the timer and GitHub's own schedule both ran it.
    sweep_logged = sweep and any(r.get("mode") == sweep and f"{us_eastern(datetime.fromisoformat(r['at'])):%Y-%m-%d}" == et_day for r in runs)
    if (new or entry.get("digest") or (sweep and not sweep_logged) or warned != warned_before or mode == "manual" or prev_at is None
            or NOW - prev_at > timedelta(days=6)):
        write_runs(runs, entry)
    return 0


def write_runs(runs: list, entry: dict) -> None:
    atomic_write(RUNS_PATH, json.dumps(([entry] + runs)[:200], indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    sys.exit(main())
