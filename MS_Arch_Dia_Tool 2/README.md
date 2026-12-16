# Mule Architecture Tool - Phase 1 (code -> Excel)

Reads API repositories from Bitbucket Cloud (read only) and writes ONE Excel with all journeys.
No AI runs at runtime. Python 3.11+ and `openpyxl` only (standard library for everything else).

## First run
1. `pip install -r requirements.txt` (company mirror).
2. Copy `credentials.template.yml` to `../credentials.yml` (one folder ABOVE the tool), fill it, restrict file access to your user.
   Or set environment variables (BITBUCKET_TOKEN, ANYPOINT_CLIENT_ID, ANYPOINT_CLIENT_SECRET, ANYPOINT_ORG_ID, ANYPOINT_ENV_ID_PROD ...).
3. Open `property/main_config.yml`: fill every `<<FILL_ME>>`, check the `[REQUIRED]` lines. Network: `property/connection.yml`.
4. `python main_script/step1_make_excel.py --make-template` then fill `user_input/input.xlsx` (Run = TRUE, First API = repository name).
5. `python main_script/step1_make_excel.py` (add `--yes` to never be asked questions). Result: `output/excel/`.
6. After ANY change run `python tests/selftest.py` (works offline on `tests/sample_repos`).

## What you get
Sheet `Mule Journey - Main` (28 columns; row 1 = T/F "show in diagram" switches), plus Functionality Details, Client Apps,
Batch Jobs, Unknown Patterns, Auto-Selection Log, Run Summary. You fill `Status` (Ready/Approved) yourself.

## Rules built in
Only the path starting at each entry endpoint is followed. A box stays in the column of its layer (xapi 1, papi 2, sapi 3); arrows may skip a column.
Commented-out code is never a journey (see Functionality Details). Chains longer than 3 APIs: the rest is named in Review Flags.
Unknown connector or unreadable item -> flagged, never guessed, the run continues. A failed input row never stops the others.
Secrets: environment/credentials file only, sent only in headers, redacted in logs, never in Excel. Certificates are always checked.

## NOT verified - confirm during testing (all configurable)
- Bitbucket: `project_token` needs the Premium plan; alternatives `repo_tokens`, `api_token` are untested.
- Anypoint: per-API contracts URL and analytics URL are empty on purpose (path not confirmed). Without them the script uses the
  documented applications -> contracts route. Scope names of the connected app are not confirmed.
- SAP attribute names (RFC function, IDoc type): inferred by pattern and flagged "inferred". SharePoint connector prefix unknown;
  SharePoint is recognised by host name (property/destination_hosts.txt).
- Connector list 2 (`connectors_mulesoft_live.txt`) is a starter list, not synced with MuleSoft.
- Exact Mule XML attribute names of the connectors beyond http / anypoint-mq were not tested on your real code.

## Not built yet




## HOW FUNCTIONAL SUMMARY API3 DATA (EX: LIVE 7/NOT LIVE 1, DISABLED 0 ) CALCULATED:

In **Column W (`Function Summary API 3`)**, `LIVE 7 / NOT LIVE 1 / DISABLED 0 of 8` summarizes **all entry functions** (HTTP endpoints, APIkit flows, schedulers, MQ subscribers) inside that API (`Mule API 3` — e.g. `sfdc2-accounts-sapi` from your earlier screenshot).

### How each count is calculated (`ChainBuilder.function_status` in [chain_builder.py](file:///Users/gouravshivhare/Downloads/Code-AppCode-Script%20Folders/MuleSoft_Arch_Tool%202/main_script/modules/chain_builder.py#L283-L289))

- **Total (`of 8`):** Total entry functions found in that API's Mule XML.
- **`LIVE` (`7`):** Entry functions where **at least 1** outbound path is active and reaches a fully resolved destination (no unresolved `${...}`, no dynamic `#[...]` URL/path, and any downstream API/MQ consumer is resolved).
- **`NOT LIVE` (`1`):** Entry functions whose flow is active (not commented out), **but no path is `LIVE`**—for example:
  - No outbound call in active code (e.g. APIkit's `any: /console/*`),
  - Unresolved `${...}` or dynamic `#[...]` target, or
  - Downstream endpoint or MQ consumer not found.
- **`DISABLED` (`0`):** Entry functions where the flow is commented out in XML, or **all** of its outbound calls are commented out.

---

### Example (from your `sfdc2-accounts-sapi` screenshot)
- `• subscribe: ... → SALESFORCE-create` → reaches Salesforce cleanly → counted as **`LIVE`**.
- `• any: /console/* → no outbound call` → active flow with no outbound call → counted as **`NOT LIVE`** (that's the `1` in `NOT LIVE 1`).

To see the exact status of all 8 functions individually, check the **`Functionality Details`** tab in your Phase 1 Excel—each function is listed there with `LIVE`, `ACTIVE_NOT_LIVE`, or `DISABLED`.
Phase 2 (diagram script changes: T/F row, Animate, Focus, process diagram, scope, integrated/independent output), GitHub provider,
support script (connector list update), extra diagram formats, desktop/mobile packaging.
