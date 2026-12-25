"""Offline acceptance tests for Phase 2 (Excel -> draw.io). Builds small invented workbooks."""
import csv
import glob
import os
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "main_script"))

import openpyxl  # noqa: E402
from modules.excel_writer import HEADERS, MAIN_SHEET  # noqa: E402
from modules.util import set_cell  # noqa: E402
import step2_make_diagram as step2  # noqa: E402


def _make_wb(path, rows, tf_overrides=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MAIN_SHEET
    tf = [dflt for _, dflt, _ in HEADERS]
    if tf_overrides:
        hdr_names = [h for h, _, _ in HEADERS]
        for col_name, val in tf_overrides.items():
            tf[hdr_names.index(col_name)] = val
    for c, v in enumerate(tf, start=1):
        set_cell(ws.cell(1, c), v)
    for c, (h, _, _) in enumerate(HEADERS, start=1):
        set_cell(ws.cell(2, c), h)
    for r_idx, row_dict in enumerate(rows, start=3):
        for c_idx, (h, _, _) in enumerate(HEADERS, start=1):
            set_cell(ws.cell(r_idx, c_idx), row_dict.get(h, "NA"))
    wb.save(path)


def _base_row(jid, status="Approved", **kw):
    d = {
        "JourneyID": jid,
        "Function + Pattern": "post: /orders",
        "Business/User": "Orders",
        "Source Sys": "Portal",
        "Connection type": "HTTP-post: /orders",
        "Mule API 1": "example-xapi",
        "Connection Type API1-API2": "HTTP-post: /v1/orders",
        "Mule API 2": "example-papi",
        "Connection Type API2-API3": "HTTP-post: /sapi/orders",
        "Mule Notification (If any)": "NA",
        "NOTIFICATION Connection From (API1, API2, API3)": "NA",
        "Mule API 3": "example-sapi",
        "Connection Type (before Destination)": "RFC: Z_CREATE",
        "Destination System": "SAP",
        "Status": status,
        "Client ID Name": "portal-app",
        "Consumer Confidence": "HIGH",
        "Core Functionality API 1": "• post: /orders → HTTP-post: /v1/orders\n• get: /health → no outbound call",
        "Function Summary API 1": "LIVE 1 / NOT LIVE 0 / DISABLED 0 of 2",
        "Core Functionality API 2": "• post: /v1/orders → HTTP-post: /sapi/orders",
        "Function Summary API 2": "LIVE 1 / NOT LIVE 0 / DISABLED 0 of 1",
        "Core Functionality API 3": "• post: /sapi/orders → RFC: Z_CREATE",
        "Function Summary API 3": "LIVE 1 / NOT LIVE 0 / DISABLED 0 of 1",
        "Environment": "prod",
        "Source Repos": "example-xapi, example-papi, example-sapi",
        "Review Flags": "NA",
        "Animate": "F",
        "Focus": "F",
    }
    d.update(kw)
    return d


def run_tests():
    # Keep test outputs inside tool folder (per security rule) in a temp subdir
    tmp_dir = ROOT / "output" / "_selftest2_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    wb_path = tmp_dir / "test_input.xlsx"

    # Test 1, 2, 6, 7, 10, 11
    rows = [
        _base_row("J-01", "Ready", Animate="T", Focus="T",
                  **{"Function + Pattern": "post: /very/long/endpoint/path/exceeding/15"}),
        _base_row("J-02", "Approved",
                  **{"Mule API 3": "very-long-system-api-name-exceeding-box-capacity-over-ninety-characters-long-sapi-name",
                     "Destination System": "SAP & <Special> \"Quotes\"",
                     "Connection Type (before Destination)": "=cmd|'test'!A0"}),
        _base_row("J-03", "Pending"),
        _base_row("J-04", "UAT"),
        _base_row("J-05", "NA"),
        _base_row("J-06", "Cancelled"),
    ]
    _make_wb(wb_path, rows)

    rc = step2.main(["--input", str(wb_path), "--mode", "integrated", "--yes"])
    assert rc == 0, "Expected exit 0, got %s" % rc

    # Check skipped-rows CSV (Test 1)
    csvs = sorted((ROOT / "output" / "reports").glob("skipped-rows-*.csv"), key=lambda p: p.stat().st_mtime)
    assert csvs, "Missing skipped-rows CSV"
    with open(csvs[-1], encoding="utf-8") as f:
        skipped = {r["JourneyID"]: r["Reason code"] for r in csv.DictReader(f)}
    assert skipped == {
        "J-03": "STATUS_NOT_ALLOWED",
        "J-04": "STATUS_NOT_ALLOWED",
        "J-05": "STATUS_BLANK",
        "J-06": "STATUS_NOT_ALLOWED",
    }, skipped

    # Parse generated integrated drawio (Test 2, 6, 7, 10, 11)
    diags = sorted((ROOT / "output" / "integrated").glob("MuleSoft-Architecture-Diagram-*.drawio"),
                   key=lambda p: p.stat().st_mtime)
    assert diags, "Missing integrated drawio"
    tree = ET.parse(diags[-1])
    root_el = tree.getroot()
    objs = root_el.findall(".//object")
    api1_nodes = [o for o in objs if o.get("lane") == "api1"]
    assert len(api1_nodes) == 1, "Expected 1 shared api1 node"

    # Shared edge between Business->Source or Source->API1 has neutral color #7F7F7F and both IDs
    edges = [o for o in objs if o.get("edge_key")]
    shared = [e for e in edges if "J-01" in (e.get("journey_ids") or "") and "J-02" in (e.get("journey_ids") or "")]
    assert shared, "Expected shared edge with both J-01 and J-02"
    for se in shared:
        st = se.find("mxCell").get("style", "")
        assert "strokeColor=#7F7F7F" in st, st
        assert "flowAnimation=1" in st, "Shared edge with J-01 (Animate=T) must animate"

    # Non-J-01 edges (only J-02) must NOT animate and MUST be dimmed (Focus=T on J-01)
    j02_only = [e for e in edges if e.get("journey_ids") == "J-02"]
    assert j02_only, "Expected J-02 only edges"
    for je in j02_only:
        st = je.find("mxCell").get("style", "")
        assert "flowAnimation=1" not in st, st
        assert "opacity=20" in st, st

    # Test 10: truncation + tooltip
    long_edge = [e for e in edges if "exceeding/15" in (e.get("full_label") or "")]
    assert long_edge and long_edge[0].get("label").endswith("..."), long_edge[0].get("label")
    assert "exceeding/15" in (long_edge[0].get("tooltip") or "")

    long_box = [o for o in objs if "over-ninety-characters" in (o.get("full_name") or "")]
    assert long_box and "..." in long_box[0].get("label"), long_box[0].get("label")

    # Test 12: Running twice never overwrites earlier files
    time.sleep(1.1)
    rc2 = step2.main(["--input", str(wb_path), "--mode", "integrated", "--yes"])
    assert rc2 == 0
    diags2 = sorted((ROOT / "output" / "integrated").glob("MuleSoft-Architecture-Diagram-*.drawio"),
                    key=lambda p: p.stat().st_mtime)
    assert len(diags2) >= 2 and diags2[-1] != diags[-1]

    # Test 3, 4, 5: Skip lane (API2=NA), Business=F removes lane, Mule API 1=F forced with warning
    wb2_path = tmp_dir / "test_skip.xlsx"
    _make_wb(wb2_path, [
        _base_row("J-10", "Approved", **{"Mule API 2": "NA", "Connection Type API1-API2": "NA",
                                         "Connection Type API2-API3": "HTTP-get: /skip"}),
    ], tf_overrides={"Business/User": "F", "Mule API 1": "F"})
    rc3 = step2.main(["--input", str(wb2_path), "--mode", "integrated", "--yes"])
    assert rc3 == 0
    d3 = sorted((ROOT / "output" / "integrated").glob("MuleSoft-Architecture-Diagram-*.drawio"),
                key=lambda p: p.stat().st_mtime)[-1]
    t3 = ET.parse(d3).getroot()
    assert not [o for o in t3.findall(".//object") if o.get("lane") == "business"], "Business lane should be removed"
    assert [o for o in t3.findall(".//object") if o.get("lane") == "api1"], "API1 must be forced to T"
    skip_e = [o for o in t3.findall(".//object") if (o.get("edge_key") or "").startswith("api1:") and "->api3:" in (o.get("edge_key") or "")]
    assert skip_e and skip_e[0].find(".//Array[@as='points']") is not None, "Skipped lane edge must have waypoints"
    assert skip_e[0].get("label") == "/skip (HTTP-get)"

    # Test 8 & 9: Scope, exit 4 for process in integrated, independent + both pages
    assert step2.main(["--input", str(wb_path), "--mode", "integrated", "--type", "process", "--yes"]) == 4
    assert step2.main(["--input", str(wb_path), "--scope", "NO_SUCH_ID", "--yes"]) == 4
    assert step2.main(["--input", str(wb_path), "--scope", "J-01,J-02", "--mode", "independent", "--type", "both", "--yes"]) == 0

    ind_dirs = sorted((ROOT / "output" / "independent").iterdir(), key=lambda p: p.stat().st_mtime)
    latest_ind = [d for d in ind_dirs if d.is_dir()][-1]
    j01_xml = ET.parse(latest_ind / "J-01.drawio").getroot()
    pages = j01_xml.findall("diagram")
    assert [p.get("name") for p in pages] == ["Architecture Diagram", "Process Diagram"], [p.get("name") for p in pages]

    # Test 10: Pull journey separate edge, (pull) label, legend, and direct PAPI->SAPI reverse arrow
    wb3_path = tmp_dir / "pull_diag.xlsx"
    _make_wb(wb3_path, [
        _base_row("J-PUSH-1", "Approved", **{
            "Business/User": "OpsTeam", "Source Sys": "LegacyERP",
            "Mule API 1": "ea-alpha-xapi", "Connection Type API1-API2": "HTTP-post: /items",
            "Mule API 2": "pa-beta-papi", "Connection Type API2-API3": "HTTP-post: /items",
            "Mule API 3": "sa-gamma-sapi", "Destination System": "WarehouseDB",
            "Journey Type": "push", "Trigger": "inbound",
        }),
        _base_row("J-PULL-1", "Approved", **{
            "Business/User": "OpsTeam", "Source Sys": "LegacyERP",
            "Mule API 1": "ea-alpha-xapi", "Connection Type API1-API2": "HTTP-get: /items",
            "Mule API 2": "pa-beta-papi", "Connection Type API2-API3": "HTTP-post: /items",
            "Mule API 3": "sa-gamma-sapi", "Destination System": "WarehouseDB",
            "Journey Type": "pull", "Trigger": "cron 0 0/15 * * * ?",
        }),
        _base_row("J-PULL-DIR", "Approved", **{
            "Business/User": "NA", "Source Sys": "NA",
            "Mule API 1": "NA", "Connection Type API1-API2": "NA",
            "Mule API 2": "pa-beta-papi", "Connection Type API2-API3": "HTTP-get: /direct",
            "Mule API 3": "sa-delta-sapi", "Destination System": "NA",
            "Journey Type": "pull", "Trigger": "batch",
        }),
    ])
    assert step2.main(["--input", str(wb3_path), "--mode", "integrated", "--yes"]) == 0
    d4 = sorted((ROOT / "output" / "integrated").glob("MuleSoft-Architecture-Diagram-*.drawio"),
                key=lambda p: p.stat().st_mtime)[-1]
    t4 = ET.parse(d4).getroot()
    objs4 = t4.findall(".//object")
    pull_edges = [o for o in objs4 if "(pull)" in (o.get("label") or "")]
    push_edges = [o for o in objs4 if o.get("label") == "/items (HTTP-post)" and "(pull)" not in (o.get("label") or "")]
    assert pull_edges and push_edges, "Push and pull edges must stay separate"
    assert any(o.get("id") == "legend_pull" for o in t4.findall(".//mxCell")), "Pull legend missing"
    rev_cells = [c for o in objs4 if "/direct" in (o.get("label") or "") for c in o.findall(".//mxCell")]
    assert any("startArrow=classic" in (c.get("style") or "") and "endArrow=none" in (c.get("style") or "")
               for c in rev_cells), "Direct PAPI->SAPI pull must reverse arrow"
    assert any(o.get("label") == "CRON" for o in objs4), "CRON badge missing on scheduled PAPI box"

    # Test 12 (Part B.5): BATCH badge + tooltip from Trigger
    wb_b_path = tmp_dir / "batch_diag.xlsx"
    _make_wb(wb_b_path, [
        _base_row("J-BATCH", "Approved", **{
            "Business/User": "OpsTeam", "Source Sys": "LegacyERP",
            "Mule API 1": "NA", "Connection Type API1-API2": "NA",
            "Mule API 2": "pa-batch-papi", "Connection Type API2-API3": "HTTP-post: /orders",
            "Mule API 3": "sa-gamma-sapi", "Destination System": "WarehouseDB",
            "Journey Type": "pull", "Trigger": "batch: ordersync, daily 02:00",
        }),
    ])
    assert step2.main(["--input", str(wb_b_path), "--mode", "integrated", "--yes"]) == 0
    d_b = sorted((ROOT / "output" / "integrated").glob("MuleSoft-Architecture-Diagram-*.drawio"),
                 key=lambda p: p.stat().st_mtime)[-1]
    tb = ET.parse(d_b).getroot()
    objs_b = tb.findall(".//object")
    assert any(o.get("label") == "BATCH" and "ordersync" in (o.get("tooltip") or "") for o in objs_b), "BATCH badge/tooltip missing"

    # Test 11 (f): Legacy 28-column Excel (without Journey Type / Trigger) still reads with defaults
    wb_old_path = tmp_dir / "legacy28.xlsx"
    wb_old = openpyxl.Workbook()
    ws_old = wb_old.active
    ws_old.title = "Mule Journey - Main"
    old_hdrs = [h for h, _, _ in HEADERS[:28]]
    old_tfs = [tf for _, tf, _ in HEADERS[:28]]
    ws_old.append(old_tfs)
    ws_old.append(old_hdrs)
    r_old = _base_row("J-OLD", "Approved")
    ws_old.append([r_old.get(h, "NA") for h in old_hdrs])
    wb_old.save(wb_old_path)
    from modules.config_loader import load_config  # noqa: E402
    from modules.diagram_input import read_workbook  # noqa: E402
    old_wb = read_workbook(wb_old_path, load_config(ROOT), step2.logging.getLogger("t"))
    assert len(old_wb.rows) == 1 and old_wb.rows[0]["journey_type"] == "push" and old_wb.rows[0]["trigger"] == "inbound"

    print("ALL 14 ACCEPTANCE TESTS PASSED")


if __name__ == "__main__":
    run_tests()
