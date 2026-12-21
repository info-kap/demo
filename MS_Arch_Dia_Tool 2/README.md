# Mule Architecture Tool (Phase 1: Code → Excel, Phase 2: Excel → draw.io)

Reads Mule 4 repositories from Bitbucket Cloud (read-only), generates a structured Excel workbook of API journeys (**Phase 1**), and renders interactive `.drawio` architecture & process diagrams (**Phase 2**).  
No AI runs at runtime. Uses **Python 3.11+** and **`openpyxl`** only (standard library for everything else).

---

## 1. Quick Start

### Step 1 — Install & Configure Credentials
1. Install dependency:
   ```bat
   pip install -r requirements.txt
   ```
2. Copy `credentials.template.yml` to **`../credentials.yml`** (one folder **above** the tool folder) and fill your tokens, or set environment variables (`BITBUCKET_TOKEN`, `ANYPOINT_CLIENT_ID`, `ANYPOINT_CLIENT_SECRET`, `ANYPOINT_ORG_ID`, `ANYPOINT_ENV_ID_PROD`).
3. Review `property/main_config.yml` and `property/connection.yml` (see full variable reference below).

### Step 2 — Phase 1 (`step1_make_excel.py`: Code → Excel)
1. Create the input template:
   ```bat
   python main_script/step1_make_excel.py --make-template
   ```
2. Open `user_input/input.xlsx`, set **`Run*` = `TRUE`**, and enter each entry **`First API (repository name)*`** (plus optional `Branch`, `Environment`, `Repo Override`).
3. Run Phase 1:
   ```bat
   python main_script/step1_make_excel.py --yes
   ```
   - Outputs in `output/excel/`:
     - `Mule_Journeys-<DATE_TIME>.xlsx` (full 28-column workbook with 7 tabs)
     - `Mule_Journeys_Clean-<DATE_TIME>.xlsx` (17-column manager-friendly single-tab workbook, when `write_clean_excel: true`)

### Step 3 — Phase 2 (`step2_make_diagram.py`: Excel → draw.io)
1. Set **`Status`** to `Ready` or `Approved` in your Phase 1 Excel (or pass `--include-blank-status`).
2. Run Phase 2:
   ```bat
   python main_script/step2_make_diagram.py
   ```
   - Integrated output: `output/integrated/MuleSoft-Architecture-Diagram-<DATE_TIME>.drawio`
   - Independent output: `output/independent/<DATE_TIME>/<JourneyID>.drawio` + `_index.csv`
   - Skipped rows report: `output/reports/skipped-rows-<DATE_TIME>.csv`

### Step 4 — Offline Self-Tests (Run After Any Code Change)
```bat
python tests/selftest.py
python tests/selftest2.py
```

---

## 2. Complete `property/main_config.yml` Reference

### 2.1 General & Repository Discovery
| Variable | Default | Description & Example |
|---|---|---|
| `repository_provider` | `bitbucket` | Where code is read from: `bitbucket` \| `local` (for offline tests) \| `github` (planned). Example: `repository_provider: bitbucket` |
| `default_branch` | `main` | Branch read when `input.xlsx` has no branch or for downstream APIs. Automatically falls back to latest `release/*` (or `develop`/`master`) if `default_branch` has 0 files. Example: `default_branch: main` |
| `prefer_latest_release` | `false` | Set `true` to prefer the newest `release/*` branch over `default_branch` for downstream APIs even if `main` has files. Example: `prefer_latest_release: true` |
| `local_repos_folder` | `tests/sample_repos` | Folder path used only when `repository_provider: local`. Example: `local_repos_folder: tests/sample_repos` |
| `credentials_file` | `../credentials.yml` | Path to credentials file (kept outside the tool folder). Example: `credentials_file: ../credentials.yml` |
| `log_folder` | `log` | Folder where `run-*.log` and `phase2-run-*.log` are written. Example: `log_folder: log` |
| `logging.level` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`). Example: `level: INFO` |

### 2.2 `bitbucket:`
| Variable | Default | Description & Example |
|---|---|---|
| `bitbucket.api_base` | `https://api.bitbucket.org/2.0` | Bitbucket Cloud REST API base URL. |
| `bitbucket.workspace` | *(required)* | Your Bitbucket workspace ID. Example: `workspace: rehlko_source` |
| `bitbucket.project_key` | *(required)* | Bitbucket project key holding your API repos. Example: `project_key: RMV` |
| `bitbucket.token_mode` | `project_token` | Auth mode: `project_token` (1 read-only token for the project), `repo_tokens` (per-repo tokens in `credentials.yml`), or `api_token` (service account email + token). |

### 2.3 `anypoint:`
| Variable | Default | Description & Example |
|---|---|---|
| `anypoint.base_url` | `https://anypoint.mulesoft.com` | Anypoint control plane URL (EU: `https://eu1.anypoint.mulesoft.com`). |
| `anypoint.token_path` | `/accounts/api/v2/oauth2/token` | OAuth2 token endpoint path. |
| `anypoint.consumer_source` | `both` | How client consumers are fetched: `contracts` \| `analytics` \| `both` \| `none`. |
| `anypoint.lookback_days` | `30` | Days of analytics to read when `analytics_url_template` is configured. |
| `anypoint.contracts_url_template` | `/apimanager/api/v1/organizations/{org}/environments/{env}/apis/{api}/contracts` | Per-API contracts endpoint (uses read-only `View Contracts` scope; avoids `/apiplatform/repository/v2/.../applications` 403 errors). Leave blank to use the v2 applications fallback. |
| `anypoint.analytics_url_template` | *(empty)* | Optional analytics URL template (`{org}`, `{env}`, `{api}`, `{days}`). |

### 2.4 `environments:` & `repo_matching:`
| Variable | Default | Description & Example |
|---|---|---|
| `environments.default` | `prod` | Default environment when `input.xlsx` and `--env` are blank (`prod` \| `qa` \| `dev`). |
| `environments.file_suffixes` | `prod: [prd, prod]`, `qa: [qa, int]`, `dev: [dev]` | Maps environment name to `config-*.yaml` filename tokens. |
| `repo_matching.host_strip_prefixes` | `[rehlko-]` | Prefixes stripped from CloudHub hostnames before matching Bitbucket repo slugs (CloudHub 2.0 6-char suffixes like `-rzm0i8` are also stripped automatically). |

### 2.5 Phase 1 Behavior & `limits:`
| Variable | Default | Description & Example |
|---|---|---|
| `confirm_next_api` | `true` | Prompt interactively before accepting an auto-matched downstream repo (ignored when `--yes` is passed). |
| `confirm_wait_seconds` | `60` | Seconds to wait for console input before auto-accepting. |
| `learn_repo_choices` | `true` | Save confirmed repo choices into `property/repo_map.txt`. |
| `include_error_handler_calls` | `false` | `false` = normal calls inside `<error-handler>` are not journeys (notification calls like `sa-1003-notification` are still captured). |
| `ignore_call_patterns` | `[logger]` | Regex patterns for flows/queues/paths excluded from journeys. |
| `mq_scan_project` | `false` | Set `true` to scan all project repos to find MQ queue subscribers (slower, recommended when queue names don't contain the repo's words; raise `max_repos_per_run` above your total repo count). |
| `auto_register_connectors` | `true` | Automatically append unknown prefixes found in MuleSoft's live list to `property/connectors_verified.txt` as `pending`. |
| `compute_function_summary` | `true` | Compute `LIVE x / NOT LIVE y / DISABLED z of N` per API. |
| `core_functionality_max_lines` | `5` | Max bullet lines shown in Excel `Core Functionality` cells (full list goes to `Functionality Details`). |
| `limits.max_file_kb` | `1500` | Max file size (KB) read from Bitbucket. |
| `limits.max_files_per_repo` | `250` | Max XML/resource files read per repo. |
| `limits.max_repos_per_run` | `40` | Max repos analysed per run (set to `60`+ if `RMV` has 46 repos and `mq_scan_project: true`). |
| `limits.max_chain_depth` | `6` | Max API hops followed before stopping a chain. |

### 2.6 `excel:`
| Variable | Default | Description & Example |
|---|---|---|
| `excel.tf_row` | `above` | `above` = write Row 1 `T`/`F` diagram switches above headers \| `none`. |
| `excel.append_to_last_excel` | `false` | `true` = merge with newest `Mule_Journeys-*.xlsx` (replaces only re-run APIs, keeps all other APIs & `Status`/`Animate`/`Focus` intact). Overridden by `--append` / `--no-append`. |
| `excel.write_clean_excel` | `true` | `true` = also write `Mule_Journeys_Clean-<DATE_TIME>.xlsx` (17-column manager-friendly tab, synced automatically on `--append`). |

### 2.7 `diagram:` (Phase 2)
| Variable | Default | Description & Example |
|---|---|---|
| `diagram.sheet_name` | `Mule Journey - Main` | Worksheet name to read from Excel. |
| `diagram.mode` | `integrated` | `integrated` (all journeys in 1 file) \| `independent` (1 file per `JourneyID`) \| `both`. |
| `diagram.type` | `architecture` | `architecture` \| `process` (independent only) \| `both`. |
| `diagram.scope_journey_ids` | `[]` | Empty = all eligible journeys. Example: `[alta-azure-b2b-xapi-salesf-01, meslit-azure-b2b-xapi-sap-02]` |
| `diagram.status_allowed` | `[Ready, Approved]` | Only rows with these `Status` values are drawn (unless `--include-blank-status` is passed). |
| `diagram.include_blank_status` | `false` | `true` = also draw rows where `Status` is blank. |
| `diagram.max_independent_files` | `200` | Safety cap on number of independent `.drawio` files per run. |
| `diagram.max_nodes_per_diagram` | `400` | Safety cap on boxes per `.drawio` diagram. |
| `diagram.label_max_chars_edge` | `15` | Base edge label truncation config (layout uses `max(24, value)` so endpoint paths stay readable before `(HTTP-post)`). |
| `diagram.label_max_chars_box` | `18` | Minimum fallback box truncation; actual limit scales dynamically to the box width/height so API names wrap cleanly without `...` unless they exceed the box. |
| `diagram.edge_gap_min` | `12` | Minimum baseline port gap (scaled by `line_spacing`). |
| `diagram.edge_gap_max` | `15` | Maximum baseline port gap (scaled by `line_spacing`). |
| `diagram.line_spacing` | `5` | **1–10 scale** (`5` = default): controls vertical spacing between parallel arrows and skipped-lane tracks. Increase to `7–9` for dense 60+ repo diagrams; decrease to `2–4` for compact views. |
| `diagram.component_spacing` | `5` | **1–10 scale** (`5` = default): controls horizontal lane pitch (`340–565 px`) and vertical box gap (`30–75 px`). |
| `diagram.neutral_shared_edge_color` | `'#7F7F7F'` | Color used in integrated mode when 2+ journeys share an identical edge. |
| `diagram.dim_opacity` | `20` | Opacity (0–100) for non-focused nodes/edges when `Focus` is used. |
| `diagram.tooltip_max_lines` | `12` | Max `Core Functionality` lines shown in draw.io hover tooltips. |
| `diagram.show_function_summary` | `true` | `true` = show `x LIVE \| y NOT LIVE \| z OFF` inside API boxes; `false` = hide summary line. |
| `diagram.show_function_pattern` | `true` | `false` = hide `Function + Pattern` labels on `Business → Source` edges. |
| `diagram.show_business_user` | `true` | `false` = hide the `Business/User` column on the diagram. |
| `diagram.process_max_functions_per_api` | `5` | Max function boxes inside each API swimlane on `Process Diagram` pages. |
| `diagram.logo_folder` | `user_input/system_logo` | Folder containing PNG/JPG/GIF logos (up to 2 MB each). |
| `diagram.logo_size_percent` | `50` | **10–100**: logo size as % of component (`30–70` = left-aligned icon; `90–100` = centered full-box overlay). Rendered as a mouse-resizable child image in draw.io. |
| `diagram.output_integrated` | `output/integrated` | Output folder for integrated `.drawio` files. |
| `diagram.output_independent` | `output/independent` | Output folder for independent `.drawio` files and `_index.csv`. |
| `diagram.reports_folder` | `output/reports` | Output folder for `skipped-rows-*.csv`. |

---

## 3. Supporting Property & Mapping Files (`property/`)

| File | Format & Example |
|---|---|
| `property/connection.yml` | Network settings: `mode` (`direct` \| `proxy` \| `auto`), `proxy_url`, `timeout_seconds`, `retries`, `ca_bundle`, `allowed_hosts`. |
| `property/client_app_mapping.txt` | Maps Anypoint apps (and fallback `Source Sys` / `Function + Pattern`) to `Source Sys` & `Business/User`:<br>`alta \| Alta \| ACT` |
| `property/system_aliases.txt` | Normalizes system names in Excel/diagrams:<br>`Salesforce \| SF, salesforce, sfdc` |
| `property/mq_map.txt` | Fallback mapping from Anypoint MQ queue/exchange to target repo:<br>`sappwr-meslite-kpacevent-queue \| sappwr-rfc-sapi` |
| `property/repo_map.txt` | Maps host labels to Bitbucket repo slugs (auto-populated when `learn_repo_choices: true`):<br>`sfdc2-accounts-sapi-rzm0i8 \| sfdc2-accounts-sapi` |
| `property/logo_map.txt` | Maps system names (supports comma-separated aliases) to logo files in `user_input/system_logo/`:<br>`Salesforce, SF, sfdc \| SG.png` |
| `property/destination_hosts.txt` | Maps external host substrings to canonical destination system names:<br>`sharepoint.com \| SharePoint` |
| `property/connectors_verified.txt` | Connector registry (`element \| kind \| system \| id_attrs \| status`). |

---

## 4. Command-Line Flags

### Phase 1 (`python main_script/step1_make_excel.py`)
- `--make-template`: Create `user_input/input.xlsx` and exit.
- `--input <path>`: Custom input `.xlsx` path (default: `user_input/input.xlsx`).
- `--config <path>`: Custom `main_config.yml` path.
- `--env <prod|qa|dev>`: Default environment override.
- `--yes`: Non-interactive mode (never prompt on console).
- `--append` / `--no-append`: Force merging with (or ignoring) the newest `output/excel/Mule_Journeys-*.xlsx`, overriding `excel.append_to_last_excel`.

### Phase 2 (`python main_script/step2_make_diagram.py`)
- `--input <path>`: Input `.xlsx` (default: newest `output/excel/Mule_Journeys-*.xlsx`).
- `--config <path>`: Custom `main_config.yml` path.
- `--env <prod|qa|dev>`: Filter rows by Environment.
- `--scope <ALL|id1,id2|@file.txt>`: Filter by `JourneyID`.
- `--mode <integrated|independent|both>`: Output mode.
- `--type <architecture|process|both>`: Page type (`process` requires `independent` mode).
- `--animate <id1,id2>`: Animate edges for these `JourneyID`s (overrides `Animate` column).
- `--focus <id1,id2>`: Highlight these `JourneyID`s and dim others (overrides `Focus` column).
- `--include-blank-status`: Include rows where `Status` is blank.
- `--allow-single-api`: Also draw 1-API journeys (e.g., Scheduler/Batch → SAP).
- `--line-spacing <1..10>` / `--component-spacing <1..10>`: Override spacing scales at runtime.

---

## 5. Rules & Security
- **Layer rules:** `xapi`/`ea-` → `Mule API 1`, `papi`/`pa-` → `Mule API 2`, `sapi`/`sa-` → `Mule API 3`. Same-layer calls (e.g., PAPI → PAPI) stay in their true layer column on the diagram.
- **JourneyID format:** `<source_abbr>-<first_api>-<dest_abbr>-<nn>` (all lowercase; `uns` for Unknown Source; `na` for missing Destination; holistic sequential `01..N`).
- **Notifications:** Detected from direct calls, `<error-handler>` / `<configuration defaultErrorHandler-ref>`, `*error*`/`*common*` files, and `global.xml` `http:request-config` names/hosts containing `notif` (excluding URL paths). Defaults to `API 2` unless `API 1` or `API 3` is specified.
- **Security:** Secrets live only in env vars or `../credentials.yml`, are sent only in headers, and are redacted in logs. Certificates are always verified. `SKIP_NAME` blocks reading secured resources, keystores, and certificates. Formula-like Excel cells (`=`, `+`, `-`, `@`) are stored safely as text.

## 6. Not Built Yet
GitHub provider, support script (connector list update), extra diagram formats, desktop/mobile packaging.
