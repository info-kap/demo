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
cfg = re.sub(r"(?m)^repository_provider:\s*\S+", "repository_provider:"""Self-test: runs the Phase 1 script on tests/sample_repos (no network, no secrets) and checks the result.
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
    (any(x["Mule API 3"] == "sappwr-orders-sapi" and x["Destination System"] == "SAP" and
         "Z_RFC_SD_SALESDOCUMENT_CREATE" in x["Connection Type (before Destination)"] for x in rows),
     "orders journey (xapi -> papi -> MQ -> sapi -> SAP RFC) not found"),
    (any("MQ-publish: sappwr-orders-fifoqueue" in x["Connection Type API2-API3"] for x in rows), "MQ hop missing"),
    (not any("old-orders" in str(x) for x in rows), "commented-out call leaked into a journey"),
    (not any("SHOULD_NEVER_BE_READ" in str(v) for x in rows for v in x.values()), "secure file was read"),
    (all(x.get("Journey Type") == "push" and x.get("Trigger") == "inbound" for x in rows),
     "existing push rows must default to push / inbound"),
]

# Offline assign_layers + invented-name Part A pull journey checks (items a-e) + Part B & C
sys.path.insert(0, str(ROOT / "main_script"))
from modules.chain_builder import assign_layers  # noqa: E402
from modules.code_parser import format_cron_plain  # noqa: E402
from modules.anypoint_reader import AnypointReader  # noqa: E402

assert assign_layers(["pa-demo", "ea-demo"])[0] == {0: 2, 1: 1}, "PAPI->XAPI must keep fixed layers"
assert assign_layers(["pa-one", "pa-two"])[0] == {0: 1, 1: 2}, "PAPI->PAPI positional fallback broken"
assert assign_layers(["svc-a", "svc-b"])[0] == {0: 1, 1: 2}, "Non-prefixed positional fallback broken"

assert format_cron_plain("0 0 2 * * ?", "UTC") == ("daily 02:00 (UTC)", False)
assert format_cron_plain("0 30 6 ? * MON") == ("weekly Mon 06:30", False)
assert format_cron_plain("${cron.expr}") == ("time not resolved", True)

# Part C: AnypointReader.scheduler_check (empty template skips quietly, mismatch flags, error never raises)
import logging as _log  # noqa: E402
_ar_empty = AnypointReader({"anypoint": {"scheduler_url_template": ""}}, None, {"anypoint_org_id": "o"}, _log.getLogger("t"))
assert _ar_empty.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == ""

class _StubHttp:
    def __init__(self, payload=None, fail=False):
        self.payload, self.fail = payload, fail
    def request(self, *a, **kw):
        return 200, b'{"access_token":"tok"}'
    def get_json(self, *a, **kw):
        if self.fail:
            raise RuntimeError("unreachable")
        return self.payload

_creds = {"anypoint_org_id": "o", "anypoint_client_id": "id", "anypoint_client_secret": "sec", "env_ids": {"dev": "e1"}}
_ar_diff = AnypointReader({"anypoint": {"scheduler_url_template": "/sched/{org}/{env}/{app}"}},
                          _StubHttp({"cronExpression": "0 0 3 * * ?"}), _creds, _log.getLogger("t"))
assert _ar_diff.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == "schedule differs: code 0 0 2 * * ?, Anypoint 0 0 3 * * ?"
_ar_err = AnypointReader({"anypoint": {"scheduler_url_template": "/sched/{org}/{env}/{app}"}},
                         _StubHttp(fail=True), _creds, _log.getLogger("t"))
assert _ar_err.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == ""

pull_dir = Path(tempfile.mkdtemp())
_NS = (
    'xmlns="http://www.mulesoft.org/schema/mule/core" '
    'xmlns:http="http://www.mulesoft.org/schema/mule/http" '
    'xmlns:db="http://www.mulesoft.org/schema/mule/db" '
    'xmlns:anypoint-mq="http://www.mulesoft.org/schema/mule/anypoint-mq" '
    'xmlns:batch="http://www.mulesoft.org/schema/mule/batch"'
)
for slug, files in {
    "pa-beta-papi": {
        "src/main/mule/global.xml": (
            '<mule ' + _NS + '><http:request-config name="HTTP_EA"/><http:request-config name="HTTP_SA"/>'
            '<anypoint-mq:config name="MQ_CFG"/></mule>'
        ),
        "src/main/mule/sync.xml": (
            '<mule ' + _NS + '><flow name="pull-sync-flow">'
            '<scheduler><scheduling-strategy><cron expression="0 0/15 * * * ?"/></scheduling-strategy></scheduler>'
            '<http:request config-ref="HTTP_EA" method="GET" path="/api/v1/items"/>'
            '<http:request config-ref="HTTP_SA" method="POST" path="/api/v1/items"/>'
            '<anypoint-mq:publish config-ref="MQ_CFG" destination="items-out-q"/>'
            '</flow></mule>'
        ),
    },
    "ea-alpha-xapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><http:request-config name="HTTP_LEGACY"/></mule>',
        "src/main/mule/items.xml": (
            '<mule ' + _NS + '><flow name="get:\\api\\v1\\items:cfg">'
            '<http:listener config-ref="L" path="/api/v1/items"/>'
            '<http:request config-ref="HTTP_LEGACY" method="GET" path="/erp/items"/>'
            '</flow></mule>'
        ),
    },
    "sa-gamma-sapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><db:config name="DB_Warehouse"/></mule>',
        "src/main/mule/items.xml": (
            '<mule ' + _NS + '><flow name="post:\\api\\v1\\items:cfg">'
            '<http:listener config-ref="L" path="/api/v1/items"/>'
            '<db:insert config-ref="DB_Warehouse"/>'
            '</flow></mule>'
        ),
    },
    "pa-direct-papi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:request-config name="HTTP_SA_DIR"/></mule>',
        "src/main/mule/direct.xml": (
            '<mule ' + _NS + '><flow name="direct-fetch-flow">'
            '<scheduler><scheduling-strategy><fixed-frequency frequency="10" timeUnit="MINUTES"/></scheduling-strategy></scheduler>'
            '<http:request config-ref="HTTP_SA_DIR" method="GET" path="/api/v1/direct"/>'
            '</flow></mule>'
        ),
    },
    "sa-direct-sapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><http:request-config name="HTTP_EXT"/></mule>',
        "src/main/mule/direct.xml": (
            '<mule ' + _NS + '><flow name="get:\\api\\v1\\direct:cfg">'
            '<http:listener config-ref="L" path="/api/v1/direct"/>'
            '<http:request config-ref="HTTP_EXT" method="GET" path="/ext/data"/>'
            '</flow></mule>'
        ),
    },
    "pa-batch-papi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:request-config name="HTTP_SA"/></mule>',
        "src/main/mule/ordersync.xml": (
            '<mule ' + _NS + '>'
            '<flow name="sched-entry">'
            '<scheduler><scheduling-strategy><cron expression="0 0 2 * * ?"/></scheduling-strategy></scheduler>'
            '<flow-ref name="helper-sub"/>'
            '</flow>'
            '<sub-flow name="helper-sub"><batch:execute job-ref="ordersync-batch"/></sub-flow>'
            '<batch:job jobName="ordersync-batch">'
            '<batch:process-records>'
            '<batch:step name="step-one"><http:request config-ref="HTTP_SA" method="POST" path="/api/v1/items"/></batch:step>'
            '<batch:aggregator name="agg-one"/>'
            '</batch:process-records>'
            '</batch:job>'
            '<batch:job jobName="orphan-batch"><batch:process-records><batch:step name="s1"/></batch:process-records></batch:job>'
            '</mule>'
        ),
    },
}.items():
    for rel, content in files.items():
        fp = pull_dir / slug / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")

pull_in = pull_dir / "input.xlsx"
wb_in = openpyxl.Workbook()
ws_in = wb_in.active
ws_in.append(["Run*", "First API (repository name)*", "Branch", "Environment", "Repo Override (optional)"])
ws_in.append([True, "pa-beta-papi", "main", "dev", ""])
wb_in.save(pull_in)
pull_cfg = (
    "connection:\n  provider: local_folder\n  local_repos_dir: %s\n  default_branch: main\n"
    "  tls_verify: true\n  timeout_seconds: 10\n  max_retries: 0\n"
    "anypoint:\n  enabled: false\n  analytics_url_template: ''\n"
    "run:\n  append_to_last_excel: false\n" % str(pull_dir)
)
pull_cfg_path = pull_dir / "cfg.yml"
pull_cfg_path.write_text(pull_cfg, encoding="utf-8")
before_pull = set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx")))
rp = subprocess.run([sys.executable, str(ROOT / "main_script" / "step1_make_excel.py"), "--config", str(pull_cfg_path), "--yes",
                     "--input", str(pull_in)], capture_output=True, text=True)
new_pull = sorted(set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx"))) - before_pull)
assert new_pull, "no pull Excel written:\n" + rp.stdout + rp.stderr
ws_p = openpyxl.load_workbook(new_pull[-1])["Mule Journey - Main"]
hdr_p = [c.value for c in ws_p[2]]
rows_p = [dict(zip(hdr_p, x)) for x in ws_p.iter_rows(min_row=3, values_only=True)]
checks.extend([
    (len(rows_p) == 2, "expected 2 pull rows (one per destination), got %d" % len(rows_p)),
    (all(r.get("Journey Type") == "pull" for r in rows_p), "Journey Type should be pull"),
    (all(r.get("Mule API 1") == "ea-alpha-xapi" and r.get("Mule API 2") == "pa-beta-papi" for r in rows_p),
     "Pull API layers 1 & 2 not fixed"),
])

# Test b & e: direct PAPI->SAPI pull + --append keeps untouched JourneyIDs
pull_in2 = pull_dir / "input2.xlsx"
wb_in2 = openpyxl.Workbook()
ws_in2 = wb_in2.active
ws_in2.append(["Run*", "First API (repository name)*", "Branch", "Environment", "Repo Override (optional)"])
ws_in2.append([True, "pa-direct-papi", "main", "dev", ""])
ws_in2.append([True, "pa-batch-papi", "main", "dev", ""])
wb_in2.save(pull_in2)
before_app = set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx")))
ra = subprocess.run([sys.executable, str(ROOT / "main_script" / "step1_make_excel.py"), "--config", str(pull_cfg_path),
                     "--yes", "--append", "--input", str(pull_in2)], capture_output=True, text=True)
new_app = sorted(set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx"))) - before_app)
assert new_app, "no append Excel written:\n" + ra.stdout + ra.stderr
wb_app = openpyxl.load_workbook(new_app[-1])
ws_a = wb_app["Mule Journey - Main"]
hdr_a = [c.value for c in ws_a[2]]
rows_a = [dict(zip(hdr_a, x)) for x in ws_a.iter_rows(min_row=3, values_only=True)]
orig_jids = sorted(r["JourneyID"] for r in rows_p)
kept_jids = sorted(r["JourneyID"] for r in rows_a if r.get("Mule API 2") == "pa-beta-papi")
dir_rows = [r for r in rows_a if r.get("Mule API 2") == "pa-direct-papi"]
batch_rows_main = [r for r in rows_a if r.get("Mule API 2") == "pa-batch-papi"]
ws_bj = wb_app["Batch Jobs"]
hdr_bj = [c.value for c in ws_bj[1]]
rows_bj = [dict(zip(hdr_bj, x)) for x in ws_bj.iter_rows(min_row=2, values_only=True)]
checks.extend([
    (orig_jids == kept_jids, "untouched JourneyIDs changed after --append: %s vs %s" % (orig_jids, kept_jids)),
    (len(dir_rows) == 1 and dir_rows[0].get("Journey Type") == "pull" and dir_rows[0].get("Mule API 3") == "sa-direct-sapi",
     "direct PAPI->SAPI pull row missing"),
    (any("batch: ordersync-batch, daily 02:00" in str(r.get("Trigger")) for r in batch_rows_main),
     "batch Trigger not traced from transitive scheduler"),
    (any(b.get("Batch job") == "ordersync-batch" and b.get("Kind") == "aggregator" for b in rows_bj),
     "Batch Jobs sheet missing aggregator row"),
    (any(b.get("Batch job") == "orphan-batch" and b.get("Plain schedule") == "trigger not found" for b in rows_bj),
     "orphan batch job missing 'trigger not found'"),
])

bad = [m for ok, m in checks if not ok]
print("SELFTEST", "FAILED: " + "; ".join(bad) if bad else "PASSED (%d checks)" % len(checks))
sys.exit(1 if bad else 0)
 local", cfg)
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
    (any(x["Mule API 3"] == "sappwr-orders-sapi" and x["Destination System"] == "SAP" and
         "Z_RFC_SD_SALESDOCUMENT_CREATE" in x["Connection Type (before Destination)"] for x in rows),
     "orders journey (xapi -> papi -> MQ -> sapi -> SAP RFC) not found"),
    (any("MQ-publish: sappwr-orders-fifoqueue" in x["Connection Type API2-API3"] for x in rows), "MQ hop missing"),
    (not any("old-orders" in str(x) for x in rows), "commented-out call leaked into a journey"),
    (not any("SHOULD_NEVER_BE_READ" in str(v) for x in rows for v in x.values()), "secure file was read"),
    (all(x.get("Journey Type") == "push" and x.get("Trigger") == "inbound" for x in rows),
     "existing push rows must default to push / inbound"),
]

# Offline assign_layers + invented-name Part A pull journey checks (items a-e) + Part B & C
sys.path.insert(0, str(ROOT / "main_script"))
from modules.chain_builder import assign_layers  # noqa: E402
from modules.code_parser import format_cron_plain  # noqa: E402
from modules.anypoint_reader import AnypointReader  # noqa: E402

assert assign_layers(["pa-demo", "ea-demo"])[0] == {0: 2, 1: 1}, "PAPI->XAPI must keep fixed layers"
assert assign_layers(["pa-one", "pa-two"])[0] == {0: 1, 1: 2}, "PAPI->PAPI positional fallback broken"
assert assign_layers(["svc-a", "svc-b"])[0] == {0: 1, 1: 2}, "Non-prefixed positional fallback broken"

assert format_cron_plain("0 0 2 * * ?", "UTC") == ("daily 02:00 (UTC)", False)
assert format_cron_plain("0 30 6 ? * MON") == ("weekly Mon 06:30", False)
assert format_cron_plain("${cron.expr}") == ("time not resolved", True)

# Part C: AnypointReader.scheduler_check (empty template skips quietly, mismatch flags, error never raises)
import logging as _log  # noqa: E402
_ar_empty = AnypointReader({"anypoint": {"scheduler_url_template": ""}}, None, {"anypoint_org_id": "o"}, _log.getLogger("t"))
assert _ar_empty.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == ""

class _StubHttp:
    def __init__(self, payload=None, fail=False):
        self.payload, self.fail = payload, fail
    def request(self, *a, **kw):
        return 200, b'{"access_token":"tok"}'
    def get_json(self, *a, **kw):
        if self.fail:
            raise RuntimeError("unreachable")
        return self.payload

_creds = {"anypoint_org_id": "o", "anypoint_client_id": "id", "anypoint_client_secret": "sec", "env_ids": {"dev": "e1"}}
_ar_diff = AnypointReader({"anypoint": {"scheduler_url_template": "/sched/{org}/{env}/{app}"}},
                          _StubHttp({"cronExpression": "0 0 3 * * ?"}), _creds, _log.getLogger("t"))
assert _ar_diff.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == "schedule differs: code 0 0 2 * * ?, Anypoint 0 0 3 * * ?"
_ar_err = AnypointReader({"anypoint": {"scheduler_url_template": "/sched/{org}/{env}/{app}"}},
                         _StubHttp(fail=True), _creds, _log.getLogger("t"))
assert _ar_err.scheduler_check("pa-beta-papi", "dev", "0 0 2 * * ?") == ""

pull_dir = Path(tempfile.mkdtemp())
_NS = (
    'xmlns="http://www.mulesoft.org/schema/mule/core" '
    'xmlns:http="http://www.mulesoft.org/schema/mule/http" '
    'xmlns:db="http://www.mulesoft.org/schema/mule/db" '
    'xmlns:anypoint-mq="http://www.mulesoft.org/schema/mule/anypoint-mq" '
    'xmlns:batch="http://www.mulesoft.org/schema/mule/batch"'
)
for slug, files in {
    "pa-beta-papi": {
        "src/main/mule/global.xml": (
            '<mule ' + _NS + '><http:request-config name="HTTP_EA"/><http:request-config name="HTTP_SA"/>'
            '<anypoint-mq:config name="MQ_CFG"/></mule>'
        ),
        "src/main/mule/sync.xml": (
            '<mule ' + _NS + '><flow name="pull-sync-flow">'
            '<scheduler><scheduling-strategy><cron expression="0 0/15 * * * ?"/></scheduling-strategy></scheduler>'
            '<http:request config-ref="HTTP_EA" method="GET" path="/api/v1/items"/>'
            '<http:request config-ref="HTTP_SA" method="POST" path="/api/v1/items"/>'
            '<anypoint-mq:publish config-ref="MQ_CFG" destination="items-out-q"/>'
            '</flow></mule>'
        ),
    },
    "ea-alpha-xapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><http:request-config name="HTTP_LEGACY"/></mule>',
        "src/main/mule/items.xml": (
            '<mule ' + _NS + '><flow name="get:\\api\\v1\\items:cfg">'
            '<http:listener config-ref="L" path="/api/v1/items"/>'
            '<http:request config-ref="HTTP_LEGACY" method="GET" path="/erp/items"/>'
            '</flow></mule>'
        ),
    },
    "sa-gamma-sapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><db:config name="DB_Warehouse"/></mule>',
        "src/main/mule/items.xml": (
            '<mule ' + _NS + '><flow name="post:\\api\\v1\\items:cfg">'
            '<http:listener config-ref="L" path="/api/v1/items"/>'
            '<db:insert config-ref="DB_Warehouse"/>'
            '</flow></mule>'
        ),
    },
    "pa-direct-papi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:request-config name="HTTP_SA_DIR"/></mule>',
        "src/main/mule/direct.xml": (
            '<mule ' + _NS + '><flow name="direct-fetch-flow">'
            '<scheduler><scheduling-strategy><fixed-frequency frequency="10" timeUnit="MINUTES"/></scheduling-strategy></scheduler>'
            '<http:request config-ref="HTTP_SA_DIR" method="GET" path="/api/v1/direct"/>'
            '</flow></mule>'
        ),
    },
    "sa-direct-sapi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:listener-config name="L"/><http:request-config name="HTTP_EXT"/></mule>',
        "src/main/mule/direct.xml": (
            '<mule ' + _NS + '><flow name="get:\\api\\v1\\direct:cfg">'
            '<http:listener config-ref="L" path="/api/v1/direct"/>'
            '<http:request config-ref="HTTP_EXT" method="GET" path="/ext/data"/>'
            '</flow></mule>'
        ),
    },
    "pa-batch-papi": {
        "src/main/mule/global.xml": '<mule ' + _NS + '><http:request-config name="HTTP_SA"/></mule>',
        "src/main/mule/ordersync.xml": (
            '<mule ' + _NS + '>'
            '<flow name="sched-entry">'
            '<scheduler><scheduling-strategy><cron expression="0 0 2 * * ?"/></scheduling-strategy></scheduler>'
            '<flow-ref name="helper-sub"/>'
            '</flow>'
            '<sub-flow name="helper-sub"><batch:execute job-ref="ordersync-batch"/></sub-flow>'
            '<batch:job jobName="ordersync-batch">'
            '<batch:process-records>'
            '<batch:step name="step-one"><http:request config-ref="HTTP_SA" method="POST" path="/api/v1/items"/></batch:step>'
            '<batch:aggregator name="agg-one"/>'
            '</batch:process-records>'
            '</batch:job>'
            '<batch:job jobName="orphan-batch"><batch:process-records><batch:step name="s1"/></batch:process-records></batch:job>'
            '</mule>'
        ),
    },
}.items():
    for rel, content in files.items():
        fp = pull_dir / slug / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")

pull_in = pull_dir / "input.xlsx"
wb_in = openpyxl.Workbook()
ws_in = wb_in.active
ws_in.append(["API Name", "Branch", "Env"])
ws_in.append(["pa-beta-papi", "main", "dev"])
wb_in.save(pull_in)
pull_cfg = (
    "connection:\n  provider: local_folder\n  local_repos_dir: %s\n  default_branch: main\n"
    "  tls_verify: true\n  timeout_seconds: 10\n  max_retries: 0\n"
    "anypoint:\n  enabled: false\n  analytics_url_template: ''\n"
    "run:\n  append_to_last_excel: false\n" % str(pull_dir)
)
pull_cfg_path = pull_dir / "cfg.yml"
pull_cfg_path.write_text(pull_cfg, encoding="utf-8")
before_pull = set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx")))
rp = subprocess.run([sys.executable, str(ROOT / "main_script" / "step1_make_excel.py"), "--config", str(pull_cfg_path), "--yes",
                     "--input", str(pull_in)], capture_output=True, text=True)
new_pull = sorted(set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx"))) - before_pull)
assert new_pull, "no pull Excel written:\n" + rp.stdout + rp.stderr
ws_p = openpyxl.load_workbook(new_pull[-1])["Mule Journey - Main"]
hdr_p = [c.value for c in ws_p[2]]
rows_p = [dict(zip(hdr_p, x)) for x in ws_p.iter_rows(min_row=3, values_only=True)]
checks.extend([
    (len(rows_p) == 2, "expected 2 pull rows (one per destination), got %d" % len(rows_p)),
    (all(r.get("Journey Type") == "pull" for r in rows_p), "Journey Type should be pull"),
    (all(r.get("Mule API 1") == "ea-alpha-xapi" and r.get("Mule API 2") == "pa-beta-papi" for r in rows_p),
     "Pull API layers 1 & 2 not fixed"),
])

# Test b & e: direct PAPI->SAPI pull + --append keeps untouched JourneyIDs
pull_in2 = pull_dir / "input2.xlsx"
wb_in2 = openpyxl.Workbook()
ws_in2 = wb_in2.active
ws_in2.append(["API Name", "Branch", "Env"])
ws_in2.append(["pa-direct-papi", "main", "dev"])
ws_in2.append(["pa-batch-papi", "main", "dev"])
wb_in2.save(pull_in2)
before_app = set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx")))
ra = subprocess.run([sys.executable, str(ROOT / "main_script" / "step1_make_excel.py"), "--config", str(pull_cfg_path),
                     "--yes", "--append", "--input", str(pull_in2)], capture_output=True, text=True)
new_app = sorted(set(glob.glob(str(ROOT / "output" / "excel" / "*.xlsx"))) - before_app)
assert new_app, "no append Excel written:\n" + ra.stdout + ra.stderr
wb_app = openpyxl.load_workbook(new_app[-1])
ws_a = wb_app["Mule Journey - Main"]
hdr_a = [c.value for c in ws_a[2]]
rows_a = [dict(zip(hdr_a, x)) for x in ws_a.iter_rows(min_row=3, values_only=True)]
orig_jids = sorted(r["JourneyID"] for r in rows_p)
kept_jids = sorted(r["JourneyID"] for r in rows_a if r.get("Mule API 2") == "pa-beta-papi")
dir_rows = [r for r in rows_a if r.get("Mule API 2") == "pa-direct-papi"]
batch_rows_main = [r for r in rows_a if r.get("Mule API 2") == "pa-batch-papi"]
ws_bj = wb_app["Batch Jobs"]
hdr_bj = [c.value for c in ws_bj[1]]
rows_bj = [dict(zip(hdr_bj, x)) for x in ws_bj.iter_rows(min_row=2, values_only=True)]
checks.extend([
    (orig_jids == kept_jids, "untouched JourneyIDs changed after --append: %s vs %s" % (orig_jids, kept_jids)),
    (len(dir_rows) == 1 and dir_rows[0].get("Journey Type") == "pull" and dir_rows[0].get("Mule API 3") == "sa-direct-sapi",
     "direct PAPI->SAPI pull row missing"),
    (any("batch: ordersync-batch, daily 02:00" in str(r.get("Trigger")) for r in batch_rows_main),
     "batch Trigger not traced from transitive scheduler"),
    (any(b.get("Batch job") == "ordersync-batch" and b.get("Kind") == "aggregator" for b in rows_bj),
     "Batch Jobs sheet missing aggregator row"),
    (any(b.get("Batch job") == "orphan-batch" and b.get("Plain schedule") == "trigger not found" for b in rows_bj),
     "orphan batch job missing 'trigger not found'"),
])

bad = [m for ok, m in checks if not ok]
print("SELFTEST", "FAILED: " + "; ".join(bad) if bad else "PASSED (%d checks)" % len(checks))
sys.exit(1 if bad else 0)
