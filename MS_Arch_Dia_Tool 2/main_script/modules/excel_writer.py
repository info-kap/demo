"""Writes the journey workbook (and the empty input template). Text is always stored as text."""
import os

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .util import set_cell

MAIN_SHEET = "Mule Journey - Main"
# (header, default show-in-diagram T/F, width).  First 15 keep the names/order the diagram script reads.
HEADERS = [
    ("JourneyID", "F", 20), ("Function + Pattern", "T", 26), ("Business/User", "T", 20),
    ("Source Sys", "T", 18), ("Connection type", "T", 26), ("Mule API 1", "T", 24),
    ("Connection Type API1-API2", "T", 28), ("Mule API 2", "T", 24),
    ("Connection Type API2-API3", "T", 28), ("Mule Notification (If any)", "T", 24),
    ("NOTIFICATION Connection From (API1, API2, API3)", "T", 22), ("Mule API 3", "T", 24),
    ("Connection Type (before Destination)", "T", 30), ("Destination System", "T", 20),
    ("Status", "F", 12),
    ("Client ID Name", "T", 24), ("Consumer Confidence", "F", 14),
    ("Core Functionality API 1", "T", 46), ("Function Summary API 1", "T", 26),
    ("Core Functionality API 2", "T", 46), ("Function Summary API 2", "T", 26),
    ("Core Functionality API 3", "T", 46), ("Function Summary API 3", "T", 26),
    ("Environment", "F", 12), ("Source Repos", "F", 36), ("Review Flags", "F", 50),
    ("Animate", "F", 10), ("Focus", "F", 10),
    ("Journey Type", "F", 14), ("Trigger", "T", 22),
]
KEYS = ["jid", "func", "business", "source", "conn_src", "api1", "conn12", "api2", "conn23", "notif",
        "notif_from", "api3", "conn_dest", "dest", "status", "client", "confidence",
        "core1", "sum1", "core2", "sum2", "core3", "sum3", "env", "repos", "flags", "animate", "focus",
        "journey_type", "trigger"]

_HDR = PatternFill("solid", fgColor="1F3864")
_TF = PatternFill("solid", fgColor="D9D9D9")
_REQ = PatternFill("solid", fgColor="C00000")
_WHITE = Font(color="FFFFFF", bold=True)
_WRAP = Alignment(wrap_text=True, vertical="top")


def _table(ws, headers, rows, widths=None, row_cap=105):
    for j, h in enumerate(headers, 1):
        c = ws.cell(1, j, h)
        c.fill, c.font = _HDR, _WHITE
        ws.column_dimensions[get_column_letter(j)].width = (widths or {}).get(j - 1, 28)
    for i, r in enumerate(rows, 2):
        lines = 1
        for j, v in enumerate(r, 1):
            c = set_cell(ws.cell(i, j), v)
            c.alignment = _WRAP
            lines = max(lines, str(v or "").count("\n") + 1)
        ws.row_dimensions[i].height = min(15 * lines, row_cap)
    ws.freeze_panes = "A2"


def write_workbook(path, data, cfg):
    wb = Workbook()
    ws = wb.active
    ws.title = MAIN_SHEET
    tf_above = str(cfg.get("excel.tf_row", "above")).lower() == "above"
    hdr_row = 2 if tf_above else 1
    if tf_above:
        for j, (h, tf, w) in enumerate(HEADERS, 1):
            c = ws.cell(1, j, tf)
            c.fill, c.alignment = _TF, Alignment(horizontal="center")
        dv = DataValidation(type="list", formula1='"T,F"', allow_blank=False)
        ws.add_data_validation(dv)
        dv.add("A1:%s1" % get_column_letter(len(HEADERS)))
    for j, (h, tf, w) in enumerate(HEADERS, 1):
        c = ws.cell(hdr_row, j, h)
        c.fill, c.font, c.alignment = _HDR, _WHITE, Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = w
    for i, row in enumerate(data["rows"], hdr_row + 1):
        lines = 1
        for j, k in enumerate(KEYS, 1):
            v = row.get(k, "")
            if v in ("", None) and 2 <= j <= 14 and k != "notif_from":
                v = "NA"
            c = set_cell(ws.cell(i, j), v)
            c.alignment = _WRAP
            lines = max(lines, str(v).count("\n") + 1)
        ws.row_dimensions[i].height = min(15 * lines, 105)
    last = hdr_row + max(len(data["rows"]), 1) + 200
    dv2 = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=True)
    ws.add_data_validation(dv2)
    for col in (KEYS.index("animate") + 1, KEYS.index("focus") + 1):
        L = get_column_letter(col)
        dv2.add("%s%d:%s%d" % (L, hdr_row + 1, L, last))
    ws.freeze_panes = ws.cell(hdr_row + 1, 2)

    _table(wb.create_sheet("Functionality Details"),
           ["API", "Function", "Flow", "Status", "Description", "Outbound calls", "Evidence file"],
           data["details"], {0: 26, 1: 30, 2: 34, 3: 16, 4: 60, 5: 60, 6: 36})
    _table(wb.create_sheet("Client Apps"),
           ["Entry API", "Application name", "In contracts", "In analytics", "Matched source in code",
            "Source Sys", "Business/User", "Confidence"], data["apps"])
    _table(wb.create_sheet("Batch Jobs"),
           ["API name", "Batch job", "Step / Aggregator", "Kind", "Running flow",
            "Plain schedule", "Raw cron / freq", "Time zone", "Source", "Destination", "Main row link"],
           data["batch"], {2: 30, 4: 28, 5: 26, 8: 26, 9: 26, 10: 34})
    _table(wb.create_sheet("Unknown Patterns"),
           ["API", "Prefix", "Element", "File", "Flow", "Snippet", "What to do"], data["unknown"], {5: 60})
    _table(wb.create_sheet("Auto-Selection Log"),
           ["From API", "Call", "Host / connector", "Chosen repository", "Reason", "How"], data["autosel"])
    _table(wb.create_sheet("Run Summary"), ["Item", "Value"], data["summary"], {0: 40, 1: 90})
    wb.save(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_clean_workbook(path, rows, cfg):
    """Write a manager-friendly 1-tab workbook (15 core columns + Animate, Focus)."""
    clean_hdrs = HEADERS[:15] + HEADERS[-4:]
    clean_keys = KEYS[:15] + KEYS[-4:]
    wb = Workbook()
    ws = wb.active
    ws.title = MAIN_SHEET
    tf_above = str(cfg.get("excel.tf_row", "above")).lower() == "above"
    hdr_row = 2 if tf_above else 1
    if tf_above:
        for j, (h, tf, w) in enumerate(clean_hdrs, 1):
            c = ws.cell(1, j, tf)
            c.fill, c.alignment = _TF, Alignment(horizontal="center")
        dv = DataValidation(type="list", formula1='"T,F"', allow_blank=False)
        ws.add_data_validation(dv)
        dv.add("A1:%s1" % get_column_letter(len(clean_hdrs)))
    for j, (h, tf, w) in enumerate(clean_hdrs, 1):
        c = ws.cell(hdr_row, j, h)
        c.fill, c.font, c.alignment = _HDR, _WHITE, Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = w
    for i, row in enumerate(rows, hdr_row + 1):
        lines = 1
        for j, k in enumerate(clean_keys, 1):
            v = row.get(k, "")
            if v in ("", None) and 2 <= j <= 14 and k != "notif_from":
                v = "NA"
            c = set_cell(ws.cell(i, j), v)
            c.alignment = _WRAP
            lines = max(lines, str(v).count("\n") + 1)
        ws.row_dimensions[i].height = min(15 * lines, 105)
    last = hdr_row + max(len(rows), 1) + 200
    dv2 = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=True)
    ws.add_data_validation(dv2)
    for col in (clean_keys.index("animate") + 1, clean_keys.index("focus") + 1):
        L = get_column_letter(col)
        dv2.add("%s%d:%s%d" % (L, hdr_row + 1, L, last))
    ws.freeze_panes = ws.cell(hdr_row + 1, 2)
    wb.save(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def read_existing_workbook(path):
    """Read an existing Phase 1 workbook into the same dict structure used by write_workbook."""
    wb = load_workbook(path, read_only=True, data_only=True)
    out = {"rows": [], "details": [], "apps": [], "batch": [], "unknown": [], "autosel": []}
    try:
        if MAIN_SHEET in wb.sheetnames:
            ws = wb[MAIN_SHEET]
            all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            hdr_map = {h: k for (h, _, _), k in zip(HEADERS, KEYS)}
            hdr_idx, col_to_key = None, {}
            for idx, raw in enumerate(all_rows[:5]):
                m = {}
                for c_idx, cell in enumerate(raw):
                    s = str(cell or "").strip()
                    if s in hdr_map:
                        m[c_idx] = hdr_map[s]
                if len(m) >= 10:
                    hdr_idx, col_to_key = idx, m
                    break
            if hdr_idx is not None:
                for raw in all_rows[hdr_idx + 1:]:
                    if not any(c is not None and str(c).strip() != "" for c in raw):
                        continue
                    rec = {}
                    for c_idx, k in col_to_key.items():
                        v = raw[c_idx] if c_idx < len(raw) else ""
                        rec[k] = "" if v is None else str(v)
                    if rec.get("jid"):
                        out["rows"].append(rec)
        sheet_map = {
            "Functionality Details": "details",
            "Client Apps": "apps",
            "Batch Jobs": "batch",
            "Unknown Patterns": "unknown",
            "Auto-Selection Log": "autosel",
        }
        for sname, key in sheet_map.items():
            if sname in wb.sheetnames:
                rows = [list(r) for r in wb[sname].iter_rows(values_only=True)]
                for raw in rows[1:]:
                    if any(c is not None and str(c).strip() != "" for c in raw):
                        out[key].append(["" if c is None else str(c) for c in raw])
    finally:
        wb.close()
    return out


def write_input_template(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Input"
    cols = [("Run*", 10), ("First API (repository name)*", 36), ("Branch", 14),
            ("Environment", 14), ("Repo Override (optional)", 30)]
    for j, (h, w) in enumerate(cols, 1):
        c = ws.cell(1, j, h)
        c.font = _WHITE
        c.fill = _REQ if h.endswith("*") else _HDR
        ws.column_dimensions[get_column_letter(j)].width = w
    for i, row in enumerate([(True, "azure-b2b-xapi", "main", "prod", "")], 2):
        for j, v in enumerate(row, 1):
            ws.cell(i, j, v)
    d1 = DataValidation(type="list", formula1='"TRUE,FALSE"')
    d2 = DataValidation(type="list", formula1='"prod,qa,dev"', allow_blank=True)
    ws.add_data_validation(d1)
    ws.add_data_validation(d2)
    d1.add("A2:A500")
    d2.add("D2:D500")
    ins = wb.create_sheet("Instructions")
    text = [
        "HOW TO FILL THIS SHEET",
        "Red headers marked * are mandatory. Everything else is optional.",
        "Run: TRUE = analyse this row, FALSE = skip. One or many rows can be TRUE.",
        "First API: the repository name in Bitbucket where the journey starts (usually an Experience API, xapi).",
        "Branch: leave empty for the default branch from main_config.yml.",
        "Environment: prod (default), qa or dev. Decides which config file values are used.",
        "Repo Override: only fill this when the script picked the wrong repository for this API; "
        "type the correct repository name and run the row again.",
        "Do NOT type tokens or passwords in this file. They belong in credentials.yml / environment variables.",
    ]
    for i, t in enumerate(text, 1):
        ins.cell(i, 1, t)
    ins.column_dimensions["A"].width = 130
    ins["A1"].font = Font(bold=True)
    wb.save(path)


def read_input(path, max_rows=3000, max_mb=5):
    if os.path.getsize(path) > max_mb * 1024 * 1024:
        raise ValueError("input file is larger than %d MB" % max_mb)
    wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True, max_row=max_rows + 2))
    wb.close()
    if not rows:
        return []
    names = [str(h or "").replace("*", "").strip().lower() for h in rows[0]]

    def col(*keys):
        for i, n in enumerate(names):
            if any(n.startswith(k) for k in keys):
                return i
        return None
    ci = {"run": col("run"), "api": col("first api"), "branch": col("branch"),
          "env": col("environment"), "override": col("repo override")}
    if ci["run"] is None or ci["api"] is None:
        raise ValueError("input sheet needs the columns 'Run' and 'First API'")
    out = []
    for n, r in enumerate(rows[1:], 2):
        def g(k):
            i = ci[k]
            return str(r[i]).strip() if i is not None and i < len(r) and r[i] is not None else ""
        run = g("run").lower() in ("true", "t", "yes", "y", "1")
        if g("api") or run:
            out.append({"row": n, "run": run, "api": g("api"), "branch": g("branch"),
                        "env": (g("env") or "").lower(), "override": g("override")})
    return out
