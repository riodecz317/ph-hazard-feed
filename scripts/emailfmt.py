"""Email body (HTML + plain text) and the Excel attachment for PH Hazard Feed alerts.

Standard library only. The .xlsx is a minimal Office Open XML workbook (one sheet named
rawHazard, all 23 columns, bold frozen header, filter) that Excel, Numbers and Google
Sheets open directly. The HTML uses inline styles and tables so Gmail, Outlook and phone
mail apps show it the same way, always in light colours.
"""
from __future__ import annotations

import html
import io
import urllib.parse
import re
import zipfile
from datetime import datetime

NUMERIC = {"Point Order", "Latitude", "Longitude", "Impact Radius km", "Magnitude", "Depth km", "Surge / Tsunami km"}
TYPE_COLOR = {"storm": "#1f5f9f", "earthquake": "#8a4b14", "volcano": "#c2410c",
              "power outage": "#a16207", "internet outage": "#6d28d9", "system outage": "#475569"}
TYPE_ORDER = ["Storm", "Volcano", "Earthquake", "Power outage", "Internet outage", "System outage"]
PLURAL = {"Storm": "storms", "Volcano": "volcanoes", "Earthquake": "earthquakes", "Power outage": "power outages",
          "Internet outage": "internet outages", "System outage": "system outages"}


# --------------------------------------------------------------------------- xlsx
def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _x(v: str) -> str:
    v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v))
    return html.escape(v, quote=False)


def xlsx_bytes(rows: list[dict], columns: list[str]) -> bytes:
    def cell(ref: str, col: str, v: str, style: int = 0) -> str:
        v = "" if v is None else str(v).strip()
        if not v:
            return ""
        s = f' s="{style}"' if style else ""
        if col in NUMERIC and re.fullmatch(r"-?\d+(\.\d+)?", v):
            return f'<c r="{ref}"{s}><v>{float(v):g}</v></c>'
        return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{_x(v)}</t></is></c>'

    widths = {"Event ID": 30, "Name": 44, "Link": 40, "Area": 30, "Issued": 16, "Expected Restoration": 18,
              "Signal / Alert Level": 18, "Hazard Type": 15, "Source": 14}
    cols = "".join(f'<col min="{i+1}" max="{i+1}" width="{widths.get(c, 12)}" customWidth="1"/>' for i, c in enumerate(columns))
    sheet_rows = ['<row r="1">' + "".join(cell(f"{_col(i)}1", "", c, 1) for i, c in enumerate(columns)) + "</row>"]
    for n, r in enumerate(rows, start=2):
        sheet_rows.append(f'<row r="{n}">' + "".join(cell(f"{_col(i)}{n}", c, r.get(c, "")) for i, c in enumerate(columns)) + "</row>")
    last = f"{_col(len(columns) - 1)}{max(1, len(rows) + 1)}"
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             f'<cols>{cols}</cols><sheetData>{"".join(sheet_rows)}</sheetData>'
             f'<autoFilter ref="A1:{last}"/></worksheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="rawHazard" sheetId="1" r:id="rId1"/></sheets>'
            f'<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">rawHazard!$A$1:${_col(len(columns) - 1)}${max(1, len(rows) + 1)}</definedName></definedNames>'
            '</workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>',
        "xl/styles.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '</styleSheet>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# --------------------------------------------------------------------------- body
def _when(s: str) -> str:
    """'12/12/2026 17:27' -> 'Dec 12, 2026, 5:27 PM PHT'; anything else unchanged."""
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", s or "")
    if not m:
        return s or ""
    mo, d, y, h, mi = (int(x) if x else 0 for x in m.groups())
    dt = datetime(y, mo, d, h, mi)
    t = dt.strftime("%b %d, %Y").replace(" 0", " ")
    if m.group(4) is not None:
        t += ", " + dt.strftime("%I:%M %p").lstrip("0") + " PHT"
    return t


def _details(r: dict) -> list[tuple[str, str]]:
    out = []
    if r.get("Signal / Alert Level"):
        out.append(("Signal / Alert Level", r["Signal / Alert Level"]))
    if r.get("Magnitude"):
        out.append(("Magnitude", f"M{r['Magnitude']}" + (f", {r['Depth km'].lstrip('0') or '0'} km deep" if r.get("Depth km") else "")))
    if r.get("Issued"):
        out.append(("Issued", _when(r["Issued"])))
    area = r.get("Area", "")
    if area and area.lower() not in r.get("Name", "").lower():
        out.append(("Area", area))
    if r.get("Provider"):
        out.append(("Provider", r["Provider"]))
    if r.get("Expected Restoration"):
        out.append(("Expected Restoration", _when(r["Expected Restoration"])))
    for c in ("Office Site", "Account", "System"):
        if r.get(c):
            out.append((c, r[c]))
    return out


def _sorted(rows: list[dict]) -> list[dict]:
    rank = {t.lower(): i for i, t in enumerate(TYPE_ORDER)}
    return sorted(rows, key=lambda r: (rank.get(r.get("Hazard Type", "").lower(), 9), r.get("Status") == "Cleared"))


def summary_line(rows: list[dict]) -> str:
    counts = {}
    for r in rows:
        counts[r.get("Hazard Type", "Other")] = counts.get(r.get("Hazard Type", "Other"), 0) + 1
    parts = []
    for t in TYPE_ORDER + [t for t in counts if t not in TYPE_ORDER]:
        n = counts.get(t)
        if n:
            parts.append(f"{n} {t.lower() if n == 1 else PLURAL.get(t, t.lower() + 's')}")
    return " · ".join(parts)


def event_url(feed_url: str, event_id) -> str:
    """Deep link that opens one event's detail on the feed page."""
    return f"{feed_url.split('#')[0]}#/alerts?event={urllib.parse.quote(str(event_id or ''), safe='')}"


def build(rows: list[dict], title: str, intro: str, feed_url: str, attachment_name: str) -> tuple[str, str]:
    """Returns (plain_text, html)."""
    rows = _sorted(rows)
    n = len(rows)
    rows_word = "row" if n == 1 else "rows"
    note = (f"The attached {attachment_name} holds {'this' if n == 1 else 'these'} {n} {rows_word} in all 23 rawHazard "
            f"columns. Open it, copy the {rows_word} under the header, and paste below the last row of the rawHazard sheet.")

    # plain text
    lines = [title, intro, summary_line(rows), ""]
    for r in rows:
        lines.append(f"- {r.get('Name') or r.get('Event ID')} [{r.get('Hazard Type')}] {r.get('Status')}")
        for k, v in _details(r):
            lines.append(f"    {k}: {v}")
        if r.get("Link"):
            lines.append(f"    Source: {r.get('Source') or 'link'} {r['Link']}")
        lines.append(f"    Event ID: {r.get('Event ID')}")
        lines.append(f"    In the feed: {event_url(feed_url, r.get('Event ID'))}")
    lines += ["", note, "", f"Open the feed: {feed_url}"]
    text = "\n".join(lines) + "\n"

    # html
    e = lambda v: html.escape(str(v or ""))  # noqa: E731
    cards = []
    for r in rows:
        color = TYPE_COLOR.get(r.get("Hazard Type", "").lower(), "#475569")
        cleared = r.get("Status") == "Cleared"
        pill_bg, pill_fg = ("#e6f4ec", "#17663a") if cleared else ("#fff4e0", "#9a5b00")
        det = "".join(
            f'<tr><td style="padding:2px 12px 2px 0;color:#5b6876;font-size:13px;white-space:nowrap;vertical-align:top">{e(k)}</td>'
            f'<td style="padding:2px 0;color:#13202e;font-size:13px">{e(v)}</td></tr>' for k, v in _details(r))
        link = (f'<a href="{e(r["Link"])}" style="color:#1f5f9f;font-size:13px;text-decoration:underline">'
                f'{e(r.get("Source") or "Source")} bulletin</a>' if r.get("Link") else e(r.get("Source")))
        cards.append(f'''
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:separate;border:1px solid #d9e0e8;border-left:4px solid {color};border-radius:10px;margin:0 0 12px;background:#ffffff">
<tr><td style="padding:12px 14px">
 <span style="display:inline-block;font-size:12px;font-weight:700;color:{color};letter-spacing:.02em">{e(r.get("Hazard Type", "").upper())}</span>
 <span style="display:inline-block;margin-left:8px;padding:1px 8px;border-radius:999px;background:{pill_bg};color:{pill_fg};font-size:12px;font-weight:700">{e(r.get("Status"))}</span>
 <div style="margin:6px 0 8px;font-size:16px;font-weight:700;color:#13202e;line-height:1.3">{e(r.get("Name") or r.get("Event ID"))}</div>
 <table role="presentation" cellspacing="0" cellpadding="0">{det}</table>
 <div style="margin-top:8px">{link} <span style="color:#8a96a3;font-size:12px">&nbsp;·&nbsp;</span><a href="{e(event_url(feed_url, r.get("Event ID")))}" style="color:#1f5f9f;font-size:13px;text-decoration:underline">View in the feed</a> <span style="color:#8a96a3;font-size:12px">({e(r.get("Event ID"))})</span></div>
</td></tr></table>''')
    html_doc = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"></head>
<body style="margin:0;padding:0;background:#f6f8fb;color:#13202e;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f6f8fb"><tr><td align="center" style="padding:16px 10px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px">
<tr><td style="padding:4px 4px 12px">
 <div style="font-size:12px;font-weight:700;color:#12375f;letter-spacing:.04em">PH HAZARD FEED</div>
 <div style="font-size:22px;font-weight:700;color:#13202e;margin:4px 0 2px;line-height:1.25">{e(title)}</div>
 <div style="font-size:14px;color:#5b6876">{e(intro)}</div>
 <div style="font-size:14px;color:#13202e;margin-top:6px;font-weight:600">{e(summary_line(rows))}</div>
</td></tr>
<tr><td>{"".join(cards)}</td></tr>
<tr><td style="padding:4px 4px 0;font-size:13px;color:#5b6876;line-height:1.5">
 <p style="margin:0 0 14px">📎 {e(note)}</p>
 <a href="{e(feed_url)}" style="display:inline-block;background:#12375f;color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:10px 18px;border-radius:8px">Open the Feed</a>
 <p style="margin:14px 0 0;font-size:12px;color:#8a96a3">Times are Philippine time (PHT, UTC+8). Sent automatically by PH Hazard Feed on GitHub.</p>
</td></tr></table></td></tr></table></body></html>'''
    return text, html_doc
