#!/usr/bin/env python3
"""Phase 1: read API repositories (Bitbucket) and write the journeys Excel.
Usage:  python step1_make_excel.py [--input user_input/input.xlsx] [--env prod] [--yes] [--make-template]
No AI runs here. Read-only access. Secrets never reach the Excel or the log."""
import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from modules.anypoint_reader import AnypointReader                      # noqa: E402
from modules.chain_builder import ChainBuilder, assign_layers            # noqa: E402
from modules.code_parser import norm_path                                # noqa: E402
from modules.config_loader import (ConfigError, check_python, find_placeholders,   # noqa: E402
                                   load_config, load_credentials)
from modules.excel_writer import (read_existing_workbook, read_input, write_clean_workbook,  # noqa: E402
                                  write_input_template, write_workbook)
from modules.http_client import HttpClient                               # noqa: E402
from modules.registry import Registry                                    # noqa: E402
from modules.repo_reader import make_reader                              # noqa: E402
from modules.util import now_stamp, setup_logging                        # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def title(tok):
    return re.sub(r"[-_]+", " ", tok).strip().title()


def code_candidates(pr, fn, ign=()):
    if fn.kind == "scheduler":
        return ["Scheduler"]
    out = []
    for f in pr.closure(fn.flow):
        if any(p.search(f.name) for p in ign):      # logging helper flows say nothing about the source
            continue
        m = re.match(r"(?i)impl[-_](.+)", Path(f.file).stem)
        if m and title(m.group(1)) not in out:
            out.append(title(m.group(1)))
    return out


def _source_abbr(source):
    s = (source or "").strip()
    if not s or s.lower() in ("unknown source", "na", "n/a"):
        return "uns"
    words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in re.split(r"[\s\-_]+", s)]
    words = [w for w in words if w]
    if not words:
        return "uns"
    if len(words) == 1:
        return words[0][:6]
    return "".join(w[:3] for w in words[:2])[:6]


_STOP_FLOW_TOKENS = {
    "xapi", "papi", "sapi", "impl", "main", "flow", "subflow", "config", "json",
    "application", "post", "get", "put", "patch", "delete", "http", "https",
    "rehlko", "prod", "pord", "dev", "qa", "int", "azure", "api",
}


def _app_business(app, api_name):
    s = re.sub(r"[-_](?:prod|pord|qa|dev|int)$", "", (app or "").strip(), flags=re.I)
    api_pat = re.escape(api_name or "").replace(r"\-", r"[-_]?")
    if api_pat:
        s = re.sub(r"^a*" + api_pat + r"[-_]*", "", s, flags=re.I)
    s = re.sub(r"[-_]+", " ", s).strip()
    return s.title() if s else ""


def resolve_sources(pr, fn, apps, analytics, reg, ign=()):
    cands = code_candidates(pr, fn, ign) or ["Unknown Source"]
    api_words = set(re.split(r"[-_]", pr.name.lower())) | _STOP_FLOW_TOKENS
    flow_tokens = {
        t for f in pr.closure(fn.flow)
        for t in re.split(r"[-_:\\/]+", f.name.lower())
        if len(t) >= 4 and t not in api_words
    }
    out = []
    for cand in cands:
        cl = re.sub(r"[\s\-_]", "", cand.lower())
        matched = []
        for app in apps:
            an = re.sub(r"[\s\-_]", "", app.lower())
            ms, mb = reg.mapped_app(app)
            if (cl in an and cl != "unknownsource") or (ms and re.sub(r"[\s\-_]", "", reg.canonical_system(ms).lower()) == cl) \
                    or any(t in an for t in flow_tokens):
                matched.append((app, ms, mb))
        names = {m[0] for m in matched}
        mon = any(r["app"] in names and norm_path(r["path"]) == norm_path(fn.path) for r in analytics)
        source = next((m[1] for m in matched if m[1]), cand)
        business = next((m[2] for m in matched if m[2]), "")
        if not business:
            ms2, mb2 = reg.mapped_app("%s %s" % (source, fn.pattern))
            if ms2 and source == "Unknown Source":
                source = ms2
            business = mb2
        if not business and matched:
            business = _app_business(matched[0][0], pr.name)
        canon_src = reg.canonical_system(source)
        if not business:
            business = canon_src if canon_src != "Unknown Source" else "Unknown Business"
        score = (cand != "Unknown Source") + bool(matched) + mon
        out.append({"source": canon_src, "business": business,
                    "client": "; ".join(sorted(names)) or "Unknown", "cand": cand,
                    "confidence": {3: "HIGH", 2: "MEDIUM", 1: "LOW"}.get(score, "NONE"),
                    "ev_contract": bool(matched), "ev_monitor": mon})
    return out


def main():
    ap = argparse.ArgumentParser(description="Phase 1: repositories -> journeys Excel")
    ap.add_argument("--input")
    ap.add_argument("--config")
    ap.add_argument("--env")
    ap.add_argument("--yes", action="store_true", help="never ask questions on the console")
    ap.add_argument("--make-template", action="store_true", help="create user_input/input.xlsx and stop")
    ap.add_argument("--append", action=argparse.BooleanOptionalAction, default=None,
                    help="merge with newest Excel (--append) or write fresh (--no-append), overriding main_config.yml")
    args = ap.parse_args()
    try:
        check_python()
        cfg = load_config(ROOT, args.config)
    except ConfigError as e:
        print("ERROR:", e)
        return 2
    log, logpath = setup_logging(cfg.path("log_folder", "log"), cfg.get("logging.level", "INFO"))
    inp = Path(args.input) if args.input else ROOT / "user_input" / "input.xlsx"
    if args.make_template:
        write_input_template(inp)
        log.info("Template written: %s", inp)
        return 0
    started = time.time()
    try:
        src_mode = str(cfg.get("anypoint.consumer_source", "both")).lower()
        need = [p for p in find_placeholders(cfg.data) if not (src_mode == "none" and p.startswith("anypoint."))]
        if need:
            raise ConfigError("These settings still read <<FILL_ME>>: " + ", ".join(need))
        if not inp.is_file():
            raise ConfigError("Input Excel not found: %s (run with --make-template)" % inp)
        creds = load_credentials(cfg, log)
        http = HttpClient(cfg.data["connection"], creds, log)
        reader = make_reader(cfg, http, creds, log)
        reg = Registry(ROOT / "property", bool(cfg.get("auto_register_connectors", True)), log)
        anyp = None
        if src_mode != "none":
            a = AnypointReader(cfg, http, creds, log)
            if a.available():
                anyp = a
            else:
                log.warning("Anypoint credentials are missing: consumers will show 'Unknown'.")
        rows_in = [r for r in read_input(inp) if r["run"]]
        if not rows_in:
            raise ConfigError("No row in the input Excel has Run = TRUE.")
    except (ConfigError, ValueError, OSError) as e:
        log.error("%s", e)
        return 2

    builders, data = {}, {"rows": [], "details": [], "apps": [], "batch": [], "unknown": [],
                          "autosel": [], "summary": []}
    results, counters, summ_cache = [], {}, {}
    wait_cfg = cfg.get("confirm_next_api", True) and not args.yes
    ign = [re.compile(x, re.I) for x in (cfg.get("ignore_call_patterns", ["logger"]) or [])]
    disabled_skipped = 0

    for r in rows_in:
        env = r["env"] or args.env or str(cfg.get("environments.default", "prod"))
        try:
            b = builders.get(env) or builders.setdefault(env, ChainBuilder(cfg, reader, reg, log, env, bool(wait_cfg)))
            slug = r["override"] or r["api"]
            if slug not in b.slugs:
                near = [s for s in b.slugs if r["api"].lower() in s.lower()][:5]
                raise RuntimeError("repository '%s' not found in project (similar: %s)" % (slug, near or "none"))
            if r["override"]:
                b.autosel.append({"from_api": "(input)", "call": "first API", "host": r["api"], "chosen": slug,
                                  "reason": "Repo Override column", "how": "override"})
            b.branches[slug] = r["branch"] or b.default_branch
            pr = b.get(slug)
            if pr is None:
                raise RuntimeError(b.failed.get(slug, "repository could not be read"))
            apps, note = [], "Anypoint not used"
            analytics = []
            if anyp and src_mode in ("contracts", "both"):
                apps, note = anyp.consumers(slug, env, pr.autodiscovery_ids)
            if anyp and src_mode in ("analytics", "both"):
                analytics, n2 = anyp.analytics(slug, env, cfg.get("anypoint.lookback_days", 30))
                note = (note + " | " + n2).strip(" |")
            if not pr.functions:
                raise RuntimeError("no endpoint, scheduler or subscriber found in %s" % slug)

            def summary_for(api):
                if api in summ_cache:
                    return summ_cache[api]
                p2 = b.parsed.get(api)
                if p2 is None or not cfg.get("compute_function_summary", True):
                    txt = ("n/a", "")
                else:
                    st = [b.function_status(api, f) for f in p2.functions]
                    lines = []
                    for f in p2.functions:
                        cs = sorted({c.label for c in p2.calls_in(f)[0] if c.status == "ACTIVE"})
                        lines.append("\u2022 %s \u2192 %s" % (f.pattern, ", ".join(cs[:3]) or "no outbound call"))
                    mx = int(cfg.get("core_functionality_max_lines", 5))
                    more = "\n\u2022 +%d more (see Functionality Details)" % (len(lines) - mx) if len(lines) > mx else ""
                    txt = ("LIVE %d / NOT LIVE %d / DISABLED %d of %d%s" % (
                        st.count("LIVE"), st.count("ACTIVE_NOT_LIVE"), st.count("DISABLED"), len(st),
                        (" + %d batch job(s)" % len(p2.batch_jobs)) if p2.batch_jobs else ""),
                        "\n".join(lines[:mx]) + more)
                summ_cache[api] = txt
                return txt

            made = 0

            def _is_fetch_path(p):
                if not p.leaf:
                    return False
                conn = (p.leaf.get("conn") or "").lower()
                if conn.startswith(("http-get", "db-select", "sftp-read", "sftp-list", "ftp-read", "ftp-list")):
                    return True
                if conn.startswith("sap") and any(w in conn for w in ("get", "read", "query", "fetch", "list")):
                    return True
                return False

            def _emit_row(fn, source, conn_src, business, client, confidence,
                          journey_type, trigger, node_groups, dest_leaf):
                nonlocal made
                counters["_total"] = counters.get("_total", 0) + 1
                made += 1
                dest_sys = dest_leaf["system"] if dest_leaf else ""
                dest_abbr = _source_abbr(dest_sys) if dest_sys else "na"
                seen_apis = []
                for nodes in node_groups:
                    for n in nodes:
                        if n.api not in seen_apis:
                            seen_apis.append(n.api)
                row = {"jid": "%s-%s-%s-%02d" % (_source_abbr(source), slug, dest_abbr, counters["_total"]),
                       "func": fn.pattern,
                       "business": business, "source": source, "conn_src": conn_src,
                       "client": client, "confidence": confidence, "env": env,
                       "repos": "; ".join("%s@%s" % (a, b.parsed[a].branch) for a in seen_apis if a in b.parsed),
                       "journey_type": journey_type, "trigger": trigger,
                       "status": "", "animate": "FALSE", "focus": "FALSE"}
                all_overflow = []
                for nodes in node_groups:
                    apis = [n.api for n in nodes]
                    layers, ov = assign_layers(apis)
                    all_overflow.extend(ov)
                    for i, n in enumerate(nodes):
                        L = layers.get(i)
                        if not L:
                            continue
                        row["api%d" % L] = n.api
                        row["sum%d" % L], row["core%d" % L] = summary_for(n.api)
                        if i >= 1 and L == 2 and not row.get("conn12"):
                            row["conn12"] = n.conn_in
                        elif i >= 1 and L == 1 and not row.get("conn12"):
                            row["conn12"] = n.conn_in
                        elif i >= 1 and L == 3:
                            row["conn23"] = n.conn_in
                        if n.notifs and not row.get("notif"):
                            row["notif"], row["notif_from"] = " / ".join(n.notifs), "API %d" % L
                if dest_leaf:
                    row["dest"], row["conn_dest"] = dest_leaf["system"], dest_leaf["conn"]
                return row, all_overflow

            def _append_row(row, status, raw_flags, s, overflow):
                fl = list(raw_flags)
                if overflow:
                    fl.append("chain longer than 3 APIs; not shown: " + ", ".join(dict.fromkeys(overflow)))
                if s["confidence"] in ("LOW", "NONE"):
                    fl.append("source '%s' is a guess from code names (%s)" % (s["cand"], s["confidence"]))
                if note and "Unknown" in s["client"]:
                    fl.append(note)
                row["flags"] = "\n".join(dict.fromkeys(fl))
                row["flags"] = ("[%s] " % status + row["flags"]).strip()
                data["rows"].append(row)

            is_papi = ("papi" in slug.lower()) or slug.lower().startswith("pa-")
            for fn in pr.functions:
                paths = b.walk(slug, fn)
                srcs = resolve_sources(pr, fn, apps, analytics, reg, ign)
                active_paths = []
                for p in paths:
                    if p.status == "DISABLED":          # commented-out code is listed on 'Functionality Details' only
                        disabled_skipped += 1
                        continue
                    active_paths.append(p)

                trig = (fn.batch_trigger or fn.schedule or "batch") if fn.kind == "scheduler" else "inbound"
                extra_sched_flags = []
                if fn.kind == "scheduler":
                    if getattr(fn, "schedule_unresolved", False):
                        extra_sched_flags.append("schedule time not resolved: %s" % (getattr(fn, "raw_schedule", "") or fn.flow))
                    if anyp:
                        sf = anyp.scheduler_check(slug, env, getattr(fn, "raw_schedule", "") or trig)
                        if sf:
                            extra_sched_flags.append(sf)
                fetch_paths = [p for p in active_paths if _is_fetch_path(p)] if (is_papi and fn.kind == "scheduler") else []
                send_paths = [p for p in active_paths if not _is_fetch_path(p)] if fetch_paths else []

                if fetch_paths:
                    if send_paths:
                        for fp in fetch_paths:
                            for sp in send_paths:
                                for s in srcs:
                                    row, ov = _emit_row(
                                        fn, fp.leaf["system"], fp.leaf["conn"],
                                        s["business"], s["client"], s["confidence"],
                                        "pull", trig, [fp.nodes, sp.nodes], sp.leaf,
                                    )
                                    st = fp.status if fp.status == sp.status else ("%s/%s" % (fp.status, sp.status))
                                    _append_row(row, st, fp.flags + sp.flags + extra_sched_flags, s, ov)
                    else:
                        for fp in fetch_paths:
                            for s in srcs:
                                row, ov = _emit_row(
                                    fn, fp.leaf["system"], fp.leaf["conn"],
                                    s["business"], s["client"], s["confidence"],
                                    "pull", trig, [fp.nodes], None,
                                )
                                _append_row(row, fp.status, fp.flags + extra_sched_flags, s, ov)
                    continue

                for p in active_paths:
                    for s in srcs:
                        row, ov = _emit_row(
                            fn, s["source"], fn.conn_label,
                            s["business"], s["client"], s["confidence"],
                            "push", trig, [p.nodes], p.leaf,
                        )
                        _append_row(row, p.status, p.flags + extra_sched_flags, s, ov)
            for app in apps:
                hit = [s for fn in pr.functions for s in resolve_sources(pr, fn, [app], analytics, reg, ign)
                       if s["ev_contract"]]
                data["apps"].append([slug, app, "yes", "yes" if any(x["app"] == app for x in analytics) else "no",
                                     ", ".join(sorted({h["cand"] for h in hit})) or "none",
                                     hit[0]["source"] if hit else "Unknown", hit[0]["business"] if hit else "Unknown Business",
                                     hit[0]["confidence"] if hit else "NONE"])
            results.append((r["row"], slug, "OK" if made else "NO JOURNEY", "%d journey row(s). %s" % (made, note)))
        except Exception as e:                         # one bad row never stops the others
            log.error("Input row %s failed: %s", r["row"], e)
            results.append((r["row"], r["api"], "FAILED", str(e)))

    for b in builders.values():
        data["autosel"] += [[x["from_api"], x["call"], x["host"], x["chosen"], x["reason"], x["how"]] for x in b.autosel]
        for api, pr in list(b.parsed.items()):
            for fn in pr.functions:
                calls = pr.calls_in(fn)[0]
                data["details"].append([api, fn.pattern, fn.flow or "UNRESOLVED", b.function_status(api, fn),
                                        "%s \u2192 %s" % (fn.pattern, ", ".join(sorted({c.label for c in calls})) or "no outbound call"),
                                        "\n".join(sorted({"%s [%s]" % (c.label, c.status) for c in calls})),
                                        pr.flows[fn.flow].file if fn.flow in pr.flows else ""])
            for f in pr.flows.values():
                if f.cls in ("ACTIVE_UNREACHABLE", "COMMENTED_OUT"):
                    data["details"].append([api, "(flow)", f.name, f.cls, "", "", f.file])
            for j in pr.batch_jobs:
                running = ", ".join(j["triggers"]) or "UNRESOLVED"
                dests = ", ".join(sorted({b.leaf_system(c) for c in j["calls"]})) or "NA"
                src_sys = "scheduler" if not j.get("trigger_not_found") else "NA"
                link = "%s | %s" % (api, running)
                steps = j["steps"] or [{"kind": "job", "name": "(no steps)"}]
                for st in steps:
                    sname = st["name"] if isinstance(st, dict) else str(st)
                    skind = st["kind"] if isinstance(st, dict) else "step"
                    data["batch"].append([
                        api, j["job"], sname, skind, running,
                        j.get("plain_schedule", ""), j.get("raw_cron", ""),
                        j.get("timezone", ""), src_sys, dests, link,
                    ])
            for u in pr.unknown:
                data["unknown"].append([api, u["prefix"], u["element"], u["file"], u["flow"], u["snippet"],
                                        "Add to property/connectors_verified.txt (or ask for help) and run again"])
        for api, why in b.failed.items():
            data["details"].append([api, "(repository)", "", "NOT ANALYSED", why, "", ""])
    s = data["summary"]
    s += [["Run finished (seconds)", "%.0f" % (time.time() - started)], ["Log file", str(logpath)],
          ["Provider / project", "%s / %s" % (cfg.get("repository_provider"), cfg.get("bitbucket.project_key"))],
          ["Journey rows written", str(len(data["rows"]))],
          ["Commented-out paths not written as journeys", str(disabled_skipped)]]
    s += [["Input row %s (%s)" % (a, b_), "%s - %s" % (c, d)] for a, b_, c, d in results]
    for env, b in builders.items():
        s.append(["Repositories analysed (%s)" % env, ", ".join(sorted(b.parsed)) or "none"])
        for api, pr in list(b.parsed.items()):
            for w in pr.warnings[:10]:
                s.append(["Warning %s" % api, w])
            if pr.registered_pending:
                s.append(["Connector prefixes added as 'pending'", ", ".join(pr.registered_pending)])
    if anyp and anyp.problems:
        s += [["Anypoint problem", p] for p in anyp.problems[:10]]
    out = ROOT / "output" / "excel"
    out.mkdir(parents=True, exist_ok=True)
    append_mode = bool(cfg.get("excel.append_to_last_excel", False)) if args.append is None else args.append
    if append_mode:
        prev_files = sorted(out.glob("Mule_Journeys-*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
        if prev_files:
            try:
                prev = read_existing_workbook(str(prev_files[0]))
                clean_files = sorted(out.glob("Mule_Journeys_Clean-*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
                clean_by_jid = {}
                if clean_files and clean_files[0].stat().st_mtime >= prev_files[0].stat().st_mtime:
                    try:
                        c_prev = read_existing_workbook(str(clean_files[0]))
                        clean_by_jid = {r.get("jid", ""): r for r in c_prev["rows"] if r.get("jid")}
                    except Exception:
                        pass
                ok_slugs = {slug for _, slug, st, _ in results if st == "OK"}
                touched = ok_slugs | {api for b in builders.values() for api in b.parsed}
                old_by_jid = {r.get("jid", ""): r for r in prev["rows"] if r.get("jid")}
                for jid, cr in clean_by_jid.items():
                    if jid in old_by_jid:
                        for fld in ("status", "animate", "focus"):
                            if cr.get(fld):
                                old_by_jid[jid][fld] = cr[fld]
                kept_rows, old_rerun = [], []
                for r in prev["rows"]:
                    is_rerun = r.get("api1") in ok_slugs or any(
                        r.get("jid", "").startswith(sl + "-") or ("-" + sl + "-") in r.get("jid", "")
                        for sl in ok_slugs
                    )
                    (old_rerun if is_rerun else kept_rows).append(r)

                def _sig(row_d):
                    return (
                        (row_d.get("api1") or "").strip().lower(),
                        (row_d.get("func") or "").strip().lower(),
                        (row_d.get("dest") or "NA").strip().lower() or "na",
                        (row_d.get("source") or "").strip().lower(),
                    )

                old_by_sig = {}
                for r in old_rerun:
                    old_by_sig.setdefault(_sig(r), []).append(r)
                rerun_apis = {r.get("api1") for r in old_rerun if r.get("api1")}
                max_num = 0
                for pr_row in prev["rows"]:
                    m = re.search(r"-(\d+)$", pr_row.get("jid", ""))
                    if m:
                        max_num = max(max_num, int(m.group(1)))

                matched_old_jids = set()
                for nr in data["rows"]:
                    cands = old_by_sig.get(_sig(nr), [])
                    if len(cands) == 1:
                        old = cands[0]
                        nr["jid"] = old["jid"]
                        matched_old_jids.add(old["jid"])
                        if not nr.get("status") and old.get("status"):
                            nr["status"] = old["status"]
                        if nr.get("animate", "FALSE") == "FALSE" and old.get("animate") in ("TRUE", "T", "YES", "Y", "1"):
                            nr["animate"] = old["animate"]
                        if nr.get("focus", "FALSE") == "FALSE" and old.get("focus") in ("TRUE", "T", "YES", "Y", "1"):
                            nr["focus"] = old["focus"]
                    else:
                        max_num += 1
                        nr["jid"] = re.sub(r"-\d+$", "-%02d" % max_num, nr["jid"])
                        if nr.get("api1") in rerun_apis:
                            nr["flags"] = (nr.get("flags", "") + "\ncarryover not matched").strip()

                for old in old_rerun:
                    if old.get("jid") not in matched_old_jids:
                        s.append(["Removed journey on re-run",
                                  "%s (%s | %s -> %s)" % (old.get("jid", ""), old.get("func", ""),
                                                          old.get("source", ""), old.get("dest", ""))])
                data["rows"] = kept_rows + data["rows"]
                for k in ("details", "apps", "batch", "unknown", "autosel"):
                    kept = [row for row in prev[k] if row and row[0] not in touched]
                    data[k] = kept + data[k]
                log.info("Merged with %s: kept %d existing journey row(s), total %d.",
                         prev_files[0].name, len(kept_rows), len(data["rows"]))
            except Exception as e:
                log.warning("Could not merge with previous Excel %s: %s", prev_files[0].name, e)
    stamp = now_stamp()
    path = out / ("Mule_Journeys-%s.xlsx" % stamp)
    write_workbook(str(path), data, cfg)
    if cfg.get("excel.write_clean_excel", False):
        clean_path = out / ("Mule_Journeys_Clean-%s.xlsx" % stamp)
        write_clean_workbook(str(clean_path), data["rows"], cfg)
        log.info("Clean Excel written: %s", clean_path)
    ok = sum(1 for x in results if x[2] == "OK")
    log.info("Excel written: %s  (%d journey rows; %d of %d input rows OK)", path, len(data["rows"]), ok, len(results))
    return 0 if ok == len(results) else (1 if ok else 3)


if __name__ == "__main__":
    sys.exit(main())
