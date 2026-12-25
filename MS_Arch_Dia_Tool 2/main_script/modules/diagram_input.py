"""Reads and validates the Phase 1 Excel workbook for Phase 2 diagram generation."""
import csv
import os
import re
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook

from .util import norm

MAX_XLSX_BYTES = 5 * 1024 * 1024
MAX_DATA_ROWS = 3000

# (key, exact Phase 1 header, default T/F, required, mandatory_T)
COLUMNS = [
    ("jid", "JourneyID", False, True, False),
    ("func", "Function + Pattern", True, True, False),
    ("business", "Business/User", True, True, False),
    ("source", "Source Sys", True, True, True),
    ("conn_src", "Connection type", True, True, False),
    ("api1", "Mule API 1", True, True, True),
    ("conn12", "Connection Type API1-API2", True, True, False),
    ("api2", "Mule API 2", True, True, True),
    ("conn23", "Connection Type API2-API3", True, True, False),
    ("notif", "Mule Notification (If any)", True, True, False),
    ("notif_from", "NOTIFICATION Connection From (API1, API2, API3)", True, True, False),
    ("api3", "Mule API 3", True, True, True),
    ("conn_dest", "Connection Type (before Destination)", True, True, False),
    ("dest", "Destination System", True, True, True),
    ("status", "Status", False, True, False),
    ("client", "Client ID Name", True, False, False),
    ("confidence", "Consumer Confidence", False, False, False),
    ("core1", "Core Functionality API 1", True, False, False),
    ("sum1", "Function Summary API 1", True, False, False),
    ("core2", "Core Functionality API 2", True, False, False),
    ("sum2", "Function Summary API 2", True, False, False),
    ("core3", "Core Functionality API 3", True, False, False),
    ("sum3", "Function Summary API 3", True, False, False),
    ("env", "Environment", False, False, False),
    ("repos", "Source Repos", False, False, False),
    ("flags", "Review Flags", False, False, False),
    ("animate", "Animate", False, False, False),
    ("focus", "Focus", False, False, False),
    ("journey_type", "Journey Type", False, False, False),
    ("trigger", "Trigger", True, False, False),
]

_HEADER_ALIASES = {
    "notification connection from": "notif_from",
    "mule notification api (if any)": "notif",
}
_NORM_TO_KEY = {norm(hdr): key for key, hdr, _, _, _ in COLUMNS}
_NORM_TO_KEY.update(_HEADER_ALIASES)

_DEFAULTS = {key: dflt for key, _, dflt, _, _ in COLUMNS}
_MANDATORY_T = {key for key, _, _, _, m in COLUMNS if m}
_HDR_NAME = {key: hdr for key, hdr, _, _, _ in COLUMNS}
_FIRST14_KEYS = [key for key, _, _, _, _ in COLUMNS[:14]]

_NA_VALS = {"", "na", "n/a"}
_TRUE_VALS = {"true", "t", "yes", "y", "1"}


class DiagramInputError(Exception):
    def __init__(self, message, exit_code=2):
        super().__init__(message)
        self.exit_code = exit_code


@dataclass
class WorkbookData:
    rows: list
    skipped: list
    switches: dict
    env: str
    total_read: int


def clean_cell(val):
    if val is None:
        return "NA"
    s = str(val).strip()
    return "NA" if s.lower() in _NA_VALS else s


def parse_bool(val):
    if val is None:
        return False
    return str(val).strip().lower() in _TRUE_VALS


def _find_header_row(all_rows):
    best_idx, best_hits, best_map = None, 0, {}
    for idx, row in enumerate(all_rows[:10]):
        col_map = {}
        for c_idx, cell in enumerate(row):
            n = norm(cell)
            if n in _NORM_TO_KEY and _NORM_TO_KEY[n] not in col_map:
                col_map[_NORM_TO_KEY[n]] = c_idx
        if len(col_map) >= 12 and len(col_map) > best_hits:
            best_idx, best_hits, best_map = idx, len(col_map), col_map
    return best_idx, best_map


def _parse_tf_row(all_rows, hdr_idx, col_map, log):
    switches = dict(_DEFAULTS)
    if hdr_idx == 0:
        log.warning("No T/F switch row above header; using default switches.")
        return switches
    tf_row = all_rows[hdr_idx - 1]
    non_empty = [str(c).strip() for c in tf_row if c is not None and str(c).strip() != ""]
    if not non_empty:
        log.warning("T/F switch row is empty; using default switches.")
        return switches
    # Valid T/F row when every non-empty cell is T or F, or at least has T/F cells in mapped cols
    invalid_cells = [v for v in non_empty if v.upper() not in ("T", "F")]
    if len(invalid_cells) == len(non_empty):
        log.warning("No valid T/F row above header; using default switches.")
        return switches

    for key, c_idx in col_map.items():
        if c_idx >= len(tf_row):
            continue
        raw = tf_row[c_idx]
        if raw is None or str(raw).strip() == "":
            continue
        v = str(raw).strip().upper()
        if v in ("T", "F"):
            switches[key] = (v == "T")
        else:
            log.warning("Invalid T/F value '%s' for column '%s'; using default (%s).",
                        raw, _HDR_NAME[key], "T" if _DEFAULTS[key] else "F")

    for key in _MANDATORY_T:
        if not switches.get(key, True):
            log.warning("Mandatory column '%s' had switch F; forcing to T.", _HDR_NAME[key])
            switches[key] = True
    return switches


def _load_scope_ids(scope_arg, cfg, log):
    if not scope_arg:
        cfg_scope = cfg.get("diagram.scope_journey_ids", []) or []
        if not cfg_scope:
            return None
        return [str(x).strip() for x in cfg_scope if str(x).strip()]
    s = str(scope_arg).strip()
    if s.upper() == "ALL":
        return None
    if s.startswith("@"):
        p = Path(s[1:].strip())
        if not p.is_file():
            raise DiagramInputError("Scope file not found: %s" % p, exit_code=2)
        ids = [ln.strip() for ln in p.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
        return ids or None
    ids = [x.strip() for x in s.split(",") if x.strip()]
    return ids or None


def read_workbook(xlsx_path, cfg, log, env_arg=None, scope_arg=None, include_blank_status=False, allow_single_api=False):
    p = Path(xlsx_path)
    if p.suffix.lower() != ".xlsx":
        raise DiagramInputError("Input file must be .xlsx: %s" % p, exit_code=2)
    if not p.is_file():
        raise DiagramInputError("Input workbook not found: %s" % p, exit_code=2)
    if p.stat().st_size > MAX_XLSX_BYTES:
        raise DiagramInputError("Input workbook exceeds 5 MB limit: %s" % p, exit_code=2)

    sheet_name = str(cfg.get("diagram.sheet_name", "Mule Journey - Main"))
    try:
        wb = load_workbook(p, read_only=True, data_only=True)
    except Exception as e:
        raise DiagramInputError("Cannot open workbook %s: %s" % (p, e), exit_code=2)

    try:
        if sheet_name not in wb.sheetnames:
            raise DiagramInputError("Sheet '%s' not found in %s" % (sheet_name, p), exit_code=2)
        ws = wb[sheet_name]
        all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    hdr_idx, col_map = _find_header_row(all_rows)
    if hdr_idx is None:
        raise DiagramInputError("Header row with expected columns not found in rows 1-10 of '%s'." % sheet_name, exit_code=2)

    missing_req = [_HDR_NAME[k] for k, _, _, req, _ in COLUMNS if req and k not in col_map]
    if missing_req:
        raise DiagramInputError("Missing required header(s): %s" % ", ".join(missing_req), exit_code=2)

    missing_opt = [_HDR_NAME[k] for k, _, _, req, _ in COLUMNS if not req and k not in col_map]
    if missing_opt:
        log.warning("Optional header(s) absent (features off): %s", ", ".join(missing_opt))

    switches = _parse_tf_row(all_rows, hdr_idx, col_map, log)
    for k in missing_opt:
        switches[k] = False

    data_rows = all_rows[hdr_idx + 1:]
    if len(data_rows) > MAX_DATA_ROWS:
        raise DiagramInputError("Workbook has %d data rows (max %d)." % (len(data_rows), MAX_DATA_ROWS), exit_code=2)

    parsed_rows = []
    for offset, raw in enumerate(data_rows):
        excel_row = hdr_idx + 2 + offset
        rec = {"excel_row": excel_row}
        for key, _, _, _, _ in COLUMNS:
            c_idx = col_map.get(key)
            val = raw[c_idx] if c_idx is not None and c_idx < len(raw) else None
            if key in ("animate", "focus"):
                rec[key] = parse_bool(val)
                rec[key + "_raw"] = clean_cell(val)
            else:
                rec[key] = clean_cell(val)
        if rec.get("journey_type", "NA") == "NA":
            rec["journey_type"] = "push"
        else:
            rec["journey_type"] = rec["journey_type"].lower()
        if rec.get("trigger", "NA") == "NA":
            rec["trigger"] = "inbound"
        parsed_rows.append(rec)

    # Identify non-empty rows & last occurrence of each JourneyID
    non_empty = []
    last_jid_row = {}
    for rec in parsed_rows:
        is_empty = all(rec[k] == "NA" for k in _FIRST14_KEYS)
        rec["_empty"] = is_empty
        if not is_empty:
            non_empty.append(rec)
            if rec["jid"] != "NA":
                last_jid_row[rec["jid"].lower()] = rec["excel_row"]

    # Determine environment
    envs_found = sorted({rec["env"].lower() for rec in non_empty if rec["env"] != "NA"})
    chosen_env = (env_arg or "").strip().lower()
    if not chosen_env:
        if len(envs_found) > 1:
            raise DiagramInputError(
                "Multiple environments found (%s) and --env was not provided." % ", ".join(envs_found),
                exit_code=2,
            )
        chosen_env = envs_found[0] if envs_found else ""

    allowed_statuses = {str(s).strip().lower() for s in (cfg.get("diagram.status_allowed", ["Ready", "Approved"]) or [])}
    allow_blank = bool(include_blank_status or cfg.get("diagram.include_blank_status", False))
    scope_ids = _load_scope_ids(scope_arg, cfg, log)
    scope_set = {x.lower() for x in scope_ids} if scope_ids is not None else None

    eligible, skipped = [], []

    def skip(rec, code, text):
        skipped.append({
            "ExcelRow": rec["excel_row"],
            "JourneyID": rec["jid"],
            "Status": rec["status"],
            "Reason code": code,
            "Reason text": text,
        })

    for rec in parsed_rows:
        if rec["_empty"]:
            skip(rec, "EMPTY_ROW", "All of columns 1 to 14 are NA")
            continue
        if rec["jid"] != "NA" and last_jid_row.get(rec["jid"].lower()) != rec["excel_row"]:
            log.warning("Duplicate JourneyID '%s' at Excel row %d (superseded by later row).", rec["jid"], rec["excel_row"])
            skip(rec, "DUPLICATE_JOURNEY_ID", "Superseded by a later row with the same JourneyID")
            continue
        if chosen_env and rec["env"] != "NA" and rec["env"].lower() != chosen_env:
            skip(rec, "WRONG_ENV", "Environment '%s' does not match '%s'" % (rec["env"], chosen_env))
            continue
        if rec["status"] == "NA":
            if not allow_blank:
                skip(rec, "STATUS_BLANK", "Status is blank and --include-blank-status is off")
                continue
        elif rec["status"].lower() not in allowed_statuses:
            skip(rec, "STATUS_NOT_ALLOWED", "Status '%s' is not in allowed list" % rec["status"])
            continue
        min_apis = 1 if allow_single_api else 2
        api_count = sum(1 for k in ("api1", "api2", "api3") if rec[k] != "NA")
        if api_count < min_apis:
            skip(rec, "TOO_FEW_APIS", "Fewer than %d of Mule API 1, 2, 3 are non-NA" % min_apis)
            continue
        if scope_set is not None and rec["jid"].lower() not in scope_set:
            skip(rec, "NOT_IN_SCOPE", "JourneyID is not in --scope list")
            continue
        eligible.append(rec)

    if scope_set is not None:
        all_jids = {r["jid"].lower() for r in non_empty if r["jid"] != "NA"}
        eligible_jids = {r["jid"].lower() for r in eligible}
        for sid in scope_ids:
            sl = sid.lower()
            if sl not in eligible_jids:
                why = "skipped by earlier filter" if sl in all_jids else "does not exist in workbook"
                log.warning("Scope JourneyID '%s' not drawn (%s).", sid, why)
        if not eligible:
            raise DiagramInputError("No journeys matched --scope (%s)." % ", ".join(scope_ids), exit_code=4)

    return WorkbookData(
        rows=eligible,
        skipped=skipped,
        switches=switches,
        env=chosen_env,
        total_read=len(parsed_rows),
    )


def write_skipped_csv(skipped_rows, out_path):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["ExcelRow", "JourneyID", "Status", "Reason code", "Reason text"])
        w.writeheader()
        w.writerows(skipped_rows)
    if os.name == "posix":
        os.chmod(out_path, 0o600)
