"""Mule Architecture Tool - Phase 2 (Excel -> draw.io diagram).

Reads the Phase 1 workbook ('Mule Journey - Main'), filters approved journeys,
and writes draw.io files into output/integrated/ and output/independent/.
"""
import argparse
import logging
import os
import sys
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from modules.config_loader import ConfigError, check_python, load_config  # noqa: E402
from modules.diagram_input import DiagramInputError, read_workbook, write_skipped_csv  # noqa: E402
from modules.diagram_layout import layout_architecture, layout_process  # noqa: E402
from modules.diagram_model import build_model  # noqa: E402
from modules.drawio_writer import safe_filename, write_drawio, write_index_csv  # noqa: E402
from modules.registry import Registry  # noqa: E402
from modules.util import RedactingFilter, now_stamp  # noqa: E402


class _WarningCounter(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.count = 0

    def emit(self, record):
        self.count += 1


def _setup_phase2_logging(log_dir, level, stamp):
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, "phase2-run-%s.log" % stamp)
    logger = logging.getLogger("archtool.phase2")
    logger.handlers.clear()
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        h.addFilter(RedactingFilter())
        logger.addHandler(h)
    wc = _WarningCounter()
    logger.addHandler(wc)
    return logger, path, wc


def _ensure_inside_root(path_obj, label):
    resolved = Path(path_obj).resolve()
    root_real = ROOT.resolve()
    if resolved != root_real and root_real not in resolved.parents:
        raise ConfigError("%s resolves outside tool folder: %s" % (label, resolved))
    return resolved


def _newest_excel():
    excel_dir = ROOT / "output" / "excel"
    if not excel_dir.is_dir():
        return None
    cands = sorted(excel_dir.glob("Mule_Journeys-*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0] if cands else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Generate draw.io diagrams from Phase 1 Excel.")
    ap.add_argument("--input", default="", help="Path to .xlsx workbook")
    ap.add_argument("--config", default="", help="Path to main_config.yml")
    ap.add_argument("--env", default="", help="Environment filter (prod, qa, dev)")
    ap.add_argument("--scope", default="", help="ALL, comma-separated JourneyIDs, or @file.txt")
    ap.add_argument("--mode", default="", choices=["", "integrated", "independent", "both"])
    ap.add_argument("--type", default="", choices=["", "architecture", "process", "both"])
    ap.add_argument("--animate", default=None, help="Comma-separated JourneyIDs to animate")
    ap.add_argument("--focus", default=None, help="Comma-separated JourneyIDs to focus")
    ap.add_argument("--include-blank-status", action="store_true", help="Also draw rows with blank Status")
    ap.add_argument("--allow-single-api", action="store_true", help="Also draw 1-API journeys (e.g. Scheduler -> SAPI)")
    ap.add_argument("--line-spacing", type=int, default=None, help="1-10 scale for arrow spacing (overrides main_config.yml)")
    ap.add_argument("--component-spacing", type=int, default=None, help="1-10 scale for box/lane spacing (overrides main_config.yml)")
    ap.add_argument("--yes", action="store_true", help="Accepted for symmetry with Phase 1")
    args = ap.parse_args(argv)

    stamp = now_stamp()
    log = None
    log_path = None
    try:
        check_python()
        cfg = load_config(ROOT, args.config or None)
        if args.line_spacing is not None:
            cfg.data.setdefault("diagram", {})["line_spacing"] = args.line_spacing
        if args.component_spacing is not None:
            cfg.data.setdefault("diagram", {})["component_spacing"] = args.component_spacing
        log_dir = _ensure_inside_root(cfg.path("log_folder", "log"), "log_folder")
        log, log_path, wc = _setup_phase2_logging(str(log_dir), cfg.get("logging.level", "INFO"), stamp)

        mode = (args.mode or str(cfg.get("diagram.mode", "integrated"))).lower()
        dtype = (args.type or str(cfg.get("diagram.type", "architecture"))).lower()
        if mode in ("integrated", "both") and dtype in ("process", "both"):
            log.error("This functionality is not available in integrated mode because of data volume and readability. "
                      "Use independent mode with a scope.")
            return 4

        inp_path = Path(args.input) if args.input else _newest_excel()
        if not inp_path:
            raise DiagramInputError("No input .xlsx specified and no Mule_Journeys-*.xlsx found in output/excel/.", 2)

        out_int_dir = _ensure_inside_root(cfg.path("diagram.output_integrated", "output/integrated"), "output_integrated")
        out_ind_dir = _ensure_inside_root(cfg.path("diagram.output_independent", "output/independent"), "output_independent")
        rep_dir = _ensure_inside_root(cfg.path("diagram.reports_folder", "output/reports"), "reports_folder")

        wb = read_workbook(
            inp_path, cfg, log,
            env_arg=args.env or None,
            scope_arg=args.scope or None,
            include_blank_status=args.include_blank_status,
            allow_single_api=args.allow_single_api,
        )

        skip_csv = rep_dir / ("skipped-rows-%s.csv" % stamp)
        write_skipped_csv(wb.skipped, str(skip_csv))
        reason_counts = Counter(r["Reason code"] for r in wb.skipped)
        log.info("Skipped rows (%d) written to %s %s", len(wb.skipped), skip_csv,
                 dict(reason_counts) if reason_counts else "")

        if not wb.rows:
            log.error("No eligible rows after filtering; nothing written.")
            return 3

        max_ind = int(cfg.get("diagram.max_independent_files", 200))
        if mode in ("independent", "both") and len(wb.rows) > max_ind:
            log.error("Eligible journeys (%d) exceed max_independent_files (%d). Use --scope to select fewer.",
                      len(wb.rows), max_ind)
            return 4

        reg = Registry(ROOT / "property", auto_register=False, log=log)
        anim_override = [x.strip() for x in args.animate.split(",")] if args.animate is not None else None
        foc_override = [x.strip() for x in args.focus.split(",")] if args.focus is not None else None
        scope_desc = (args.scope or "ALL").strip() or "ALL"
        max_nodes = int(cfg.get("diagram.max_nodes_per_diagram", 400))

        files_written = []
        total_nodes = 0
        total_edges = 0
        anim_count = 0
        foc_count = 0
        ind_failed = 0

        if mode in ("integrated", "both"):
            model = build_model(
                wb.rows, wb.switches, reg, cfg, log,
                env=wb.env, scope_desc=scope_desc, is_integrated=True,
                animate_override=anim_override, focus_override=foc_override,
            )
            if len(model.nodes) > max_nodes:
                log.error("Integrated diagram has %d nodes (max %d). Use --scope or --mode independent.",
                          len(model.nodes), max_nodes)
                return 4
            page = layout_architecture(model, cfg, ROOT, stamp, log)
            out_file = out_int_dir / ("MuleSoft-Architecture-Diagram-%s.drawio" % stamp)
            write_drawio([page], out_file)
            files_written.append(str(out_file))
            total_nodes += len(model.nodes)
            total_edges += len(model.edges)
            anim_count = len(model.animate_ids)
            foc_count = len(model.focus_ids)

        if mode in ("independent", "both"):
            run_dir = out_ind_dir / stamp
            used_names = set()
            index_entries = []
            for r in wb.rows:
                model = build_model(
                    [r], wb.switches, reg, cfg, log,
                    env=wb.env, scope_desc=r["jid"], is_integrated=False,
                    animate_override=anim_override, focus_override=foc_override,
                )
                if len(model.nodes) > max_nodes:
                    log.error("Journey '%s' exceeds max_nodes_per_diagram (%d > %d); skipped.",
                              r["jid"], len(model.nodes), max_nodes)
                    ind_failed += 1
                    continue
                pages = []
                if dtype in ("architecture", "both"):
                    pages.append(layout_architecture(model, cfg, ROOT, stamp, log))
                if dtype in ("process", "both"):
                    pages.append(layout_process(r, model, cfg, ROOT, stamp, log))
                fname = safe_filename(r["jid"], used_names)
                out_file = run_dir / fname
                write_drawio(pages, out_file)
                files_written.append(str(out_file))
                index_entries.append({"JourneyID": r["jid"], "File": fname, "ExcelRow": r["excel_row"]})
                if mode == "independent":
                    total_nodes += len(model.nodes)
                    total_edges += len(model.edges)
                    anim_count += len(model.animate_ids)
                    foc_count += len(model.focus_ids)
            if index_entries:
                idx_csv = run_dir / "_index.csv"
                write_index_csv(index_entries, idx_csv)
                files_written.append(str(idx_csv))

        log.info(
            "Phase 2 summary | read=%d eligible=%d skipped=%s nodes=%d edges=%d animated=%d focused=%d warnings=%d files=%s",
            wb.total_read, len(wb.rows), dict(reason_counts), total_nodes, total_edges,
            anim_count, foc_count, wc.count, files_written,
        )
        return 1 if (ind_failed > 0 and files_written) else (2 if ind_failed > 0 else 0)

    except DiagramInputError as e:
        if log:
            log.error("%s", e)
        else:
            print("ERROR:", e, file=sys.stderr)
        return e.exit_code
    except ConfigError as e:
        if log:
            log.error("%s", e)
        else:
            print("ERROR:", e, file=sys.stderr)
        return 2
    except Exception as e:
        if log:
            log.error("Unexpected error: %s", e)
            for h in log.handlers:
                if isinstance(h, logging.FileHandler):
                    h.stream.write(traceback.format_exc() + "\n")
                    h.flush()
        else:
            print("ERROR:", e, file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
