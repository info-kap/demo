"""Self-test: runs the Phase 1 script on tests/sample_repos (no network, no secrets) and checks the result.
Run after ANY change to the script or the connector lists:   python tests/selftest.py"""
import glob
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
cfg = (ROOT / "property" / "main_config.yml").read_text(encoding="utf-8")
cfg = re.sub(r"(?m)^repository_provider:\s*\S+", "repository_provider: local", cfg)
tmp = Path(tempfile.mkdtemp()) / "test_config.yml"
tmp.write_text(cfg, encoding="utf-8")
before = set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx")))
r = subprocess.run([sys.executable, str(ROOT / "main_script" / "step1_make_excel.py"), "--config", str(tmp), "--yes",
                    "--input", str(ROOT / "user_input" / "input.xlsx")], capture_output=True, text=True)
new = sorted(set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx"))) - before)
assert new, "no Excel written:\n" + r.stdout + r.stderr
ws = openpyxl.load_workbook(new[-1])["Mule Journey - Main"]
hdr = [c.value for c in ws[2]]
rows = [dict(zip(hdr, x)) for x in ws.iter_rows(min_row=3, values_only=True)]
checks = [
    (len(rows) == 3, "expected 3 journey rows, got %d" % len(rows)),
    (any(x["Mule API 3"] == "sapp-orders-sapi" and x["Destination System"] == "SAP" and
         "Z_RFC_SD_SALESDOCUMENT_CREATE" in x["Connection Type (before Destination)"] for x in rows),
     "orders journey (xapi -> papi -> MQ -> sapi -> SAP RFC) not found"),
    (any("MQ-publish: sapp-orders-fifoqueue" in x["Connection Type API2-API3"] for x in rows), "MQ hop missing"),
    (not any("old-orders" in str(x) for x in rows), "commented-out call leaked into a journey"),
    (not any("SHOULD_NEVER_BE_READ" in str(v) for x in rows for v in x.values()), "secure file was read"),
]
bad = [m for ok, m in checks if not ok]
print("SELFTEST", "FAILED: " + "; ".join(bad) if bad else "PASSED (%d checks)" % len(checks))
sys.exit(1 if bad else 0)
