"""Computes coordinates, port spreading, waypoints, labels, tooltips, and styles for draw.io pages."""
import base64
import html
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path

LANE_PITCH = 440
START_X = 40
TITLE_Y = 10
TITLE_H = 30
HEADING_Y = 50
HEADING_H = 30
FIRST_NODE_Y = 110
NODE_GAP_Y = 50
STD_W = 200
STD_H = 60
API_W = 220
API_H_SUM = 90
API_H_PLAIN = 60
MAX_NODE_H = 650
NOTIF_OFFSET_Y = 140
NOTIF_GAP_X = 40

API_FILLS = {
    "api1": "#BBDEFB",
    "api2": "#90CAF9",
    "api3": "#64B5F6",
}
FIXED_SYSTEM_FILLS = {
    "salesforce": "#B3E5FC",
    "sap": "#FFE0B2",
    "qad": "#C8E6C9",
    "azure databricks": "#FFCDD2",
    "oracle cpq": "#FFF9C4",
}
PASTELS = [
    "#E3F2FD", "#E8F5E9", "#FFF3E0", "#F3E5F5",
    "#E0F7FA", "#FCE4EC", "#F1F8E9", "#FFFDE7",
]

_SUM_RE = re.compile(r"LIVE\s+(\d+)\s*/\s*NOT\s+LIVE\s+(\d+)\s*/\s*DISABLED\s+(\d+)", re.I)


@dataclass
class PageItem:
    kind: str                   # banner | heading | node | edge | badge | proc_child
    id: str
    label: str
    tooltip: str
    style: str
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    parent: str = "1"
    src_id: str = ""
    dst_id: str = ""
    waypoints: list = field(default_factory=list)
    attrs: dict = field(default_factory=dict)


@dataclass
class PageSpec:
    id: str
    name: str
    items: list = field(default_factory=list)


def _trunc(text, limit):
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "..."


def _load_logos(cfg, root, log):
    folder = Path(root) / str(cfg.get("diagram.logo_folder", "user_input/system_logo"))
    map_path = Path(root) / "property" / "logo_map.txt"
    logos = {}
    if not map_path.is_file():
        return logos
    folder_real = folder.resolve()
    for raw in map_path.read_text(encoding="utf-8-sig").splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or "|" not in s:
            continue
        sys_name, fname = [x.strip() for x in s.split("|", 1)]
        if not sys_name or not fname:
            continue
        fpath = (folder / fname).resolve()
        if folder_real not in fpath.parents:
            log.warning("Logo path '%s' escapes logo folder; skipped.", fname)
            continue
        if not fpath.is_file():
            log.warning("Logo file missing for '%s': %s", sys_name, fname)
            continue
        ext = fpath.suffix.lower().lstrip(".")
        if ext == "jpg":
            ext = "jpeg"
        if ext not in ("png", "jpeg", "gif"):
            log.warning("Unsupported logo format '%s' for '%s'; skipped.", ext, sys_name)
            continue
        if fpath.stat().st_size > 2 * 1024 * 1024:
            log.warning("Logo file '%s' exceeds 2 MB; skipped.", fname)
            continue
        b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
        for alias in sys_name.split(","):
            a = alias.strip().lower()
            if a:
                logos[a] = (ext, b64)
    return logos


def _system_fill(name):
    low = (name or "").strip().lower()
    if low in FIXED_SYSTEM_FILLS:
        return FIXED_SYSTEM_FILLS[low]
    return PASTELS[zlib.crc32(low.encode("utf-8")) % 8]


def _node_style(nd, model, cfg, logos, show_summary, w=STD_W, h=STD_H):
    dim_op = int(cfg.get("diagram.dim_opacity", 20))
    sw = 3 if nd.focused else 1
    parts = ["rounded=1", "arcSize=10", "html=1", "whiteSpace=wrap", "strokeWidth=%d" % sw]

    if nd.lane in API_FILLS:
        parts += ["fillColor=" + API_FILLS[nd.lane], "strokeColor=#1565C0", "verticalAlign=middle"]
    elif nd.lane == "notif":
        parts += ["fillColor=#E1BEE7", "strokeColor=#7B1FA2", "dashed=1"]
    elif nd.lane == "business":
        parts += ["fillColor=#F5F5F5", "strokeColor=#616161"]
        if nd.name.lower() == "unknown business":
            parts.append("dashed=1")
    else:
        parts += ["fillColor=" + _system_fill(nd.name), "strokeColor=#424242"]
        if nd.lane == "source" and model.switches.get("confidence", False):
            if any(c.upper() in ("LOW", "NONE") for c in nd.confidences):
                parts.append("dashed=1")
        logo = logos.get(nd.name.lower())
        if logo:
            try:
                pct = max(10, min(100, int(cfg.get("diagram.logo_size_percent", 50))))
            except (TypeError, ValueError):
                pct = 50
            if pct < 90:
                side = max(16, int(min(w, h) * pct / 100))
                parts.append("spacingLeft=%d" % (side + 8))

    if nd.dimmed:
        parts += ["opacity=%d" % dim_op, "textOpacity=%d" % dim_op]
    return ";".join(parts) + ";"


def _summary_line(raw_sum):
    m = _SUM_RE.search(raw_sum or "")
    if m:
        return "%s LIVE | %s NOT LIVE | %s OFF" % (m.group(1), m.group(2), m.group(3))
    s = (raw_sum or "").strip()
    return s[:30]


def _node_label(nd, model, cfg, show_summary, w=API_W, h=API_H_PLAIN):
    chars_per_line = max(12, int((w - 20) / 7))
    avail_h = (h - 24) if (nd.lane in API_FILLS and show_summary and nd.summaries) else (h - 12)
    max_lines = max(1, min(3, int(avail_h / 16)))
    box_cap = max(int(cfg.get("diagram.label_max_chars_box", 18)), chars_per_line * max_lines)
    disp = html.escape(_trunc(nd.name, box_cap))
    if nd.lane in API_FILLS and show_summary and nd.summaries:
        sline = html.escape(_summary_line(nd.summaries[0]))
        return "<b>%s</b><br/><font style=\"font-size:10px\">%s</font>" % (disp, sline)
    return "<b>%s</b>" % disp


def _node_tooltip(nd, model, cfg):
    max_lines = int(cfg.get("diagram.tooltip_max_lines", 12))
    lines = [nd.name]
    if model.switches.get("jid", False) and nd.journey_ids:
        jids = nd.journey_ids[:10]
        jtxt = ", ".join(jids)
        if len(nd.journey_ids) > 10:
            jtxt += " (plus %d more)" % (len(nd.journey_ids) - 10)
        lines.append("Journeys: " + jtxt)
    if nd.lane == "source":
        if model.switches.get("client", True) and nd.clients:
            lines.append("Client apps: " + ", ".join(nd.clients))
        if model.switches.get("confidence", False) and nd.confidences:
            lines.append("Confidence: " + ", ".join(nd.confidences))
    if nd.lane in API_FILLS:
        if nd.lane == "api2" and getattr(nd, "triggers", None):
            lines.append("Trigger: " + ", ".join(nd.triggers))
        if model.switches.get("repos", False) and nd.repos:
            lines.append("Source repos: " + ", ".join(nd.repos))
        if model.switches.get("core" + nd.lane[-1], True) and nd.cores:
            bullets = [ln.strip() for c in nd.cores for ln in c.splitlines() if ln.strip()]
            shown = bullets[:max_lines]
            lines += shown
            if len(bullets) > max_lines:
                lines.append("plus %d more, see Excel" % (len(bullets) - max_lines))
    if nd.lane == "notif" and nd.others_names:
        lines.append("Includes: " + ", ".join(nd.others_names))
    return "\n".join(lines)


def _edge_tooltip(ed, model):
    lines = [ed.label or "(unlabeled)"]
    if model.switches.get("jid", False) and ed.journey_ids:
        jids = ed.journey_ids[:10]
        jtxt = ", ".join(jids)
        if len(ed.journey_ids) > 10:
            jtxt += " (plus %d more)" % (len(ed.journey_ids) - 10)
        lines.append("Journeys: " + jtxt)
    for tip in ed.extra_tooltips:
        lines.append(tip)
    return "\n".join(lines)


def _port_y(idx, count, node_h, gap_min, gap_max):
    if count <= 1:
        return 0.5
    usable = max(20, node_h - 20)
    if (count - 1) * gap_max <= usable:
        gap = gap_max
    elif (count - 1) * gap_min <= usable:
        gap = gap_min
    else:
        gap = 6
    y = 0.5 + (idx - (count - 1) / 2.0) * gap / float(node_h)
    return max(0.05, min(0.95, y))


def _format_edge_label(label):
    s = str(label or "").strip()
    m = re.match(r"^(HTTP-[A-Za-z]+):\s*(.+)$", s, re.I)
    if m:
        return "%s (%s)" % (m.group(2).strip(), m.group(1))
    return s


def _edge_style(ed, exit_x, exit_y, entry_x, entry_y, cfg):
    dim_op = int(cfg.get("diagram.dim_opacity", 20))
    sw = 3 if ed.focused else 2
    is_mq = (ed.label or "").upper().startswith("MQ-")
    lbl_bg = "#EDE7F6" if is_mq else "#FFFFFF"
    lbl_fg = "#4A148C" if is_mq else ed.color
    parts = [
        "edgeStyle=orthogonalEdgeStyle",
        "rounded=1",
        "html=1",
        "strokeColor=" + ed.color,
        "strokeWidth=%d" % sw,
        "fontSize=10",
        "labelBackgroundColor=" + lbl_bg,
        "fontColor=" + lbl_fg,
        "exitX=%.3f" % exit_x,
        "exitY=%.3f" % exit_y,
        "entryX=%.3f" % entry_x,
        "entryY=%.3f" % entry_y,
    ]
    if is_mq:
        parts += ["labelBorderColor=#7B1FA2", "fontStyle=1", "spacing=3"]
    if ed.kind == "notif":
        parts.append("dashed=1")
    if getattr(ed, "reverse_arrow", False):
        parts.extend(["startArrow=classic", "endArrow=none"])
    if ed.animated:
        parts += ["dashed=1", "dashPattern=8 8", "flowAnimation=1"]
    if ed.dimmed:
        parts += ["opacity=%d" % dim_op, "textOpacity=%d" % dim_op]
    return ";".join(parts) + ";"


def _lane_title(lane):
    return {
        "business": "Business/User",
        "source": "Source System",
        "api1": "Mule API 1",
        "api2": "Mule API 2",
        "api3": "Mule API 3",
        "dest": "Destination System",
    }[lane]


def _scale_level(val, default=5):
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(1, min(10, n))


def layout_architecture(model, cfg, root, stamp, log, page_id="arch", page_name="Architecture Diagram"):
    from .diagram_model import LANE_ORDER
    logos = _load_logos(cfg, root, log)
    ls = _scale_level(cfg.get("diagram.line_spacing", 5), 5)
    cs = _scale_level(cfg.get("diagram.component_spacing", 5), 5)
    lane_pitch = 340 + (cs - 1) * 25
    node_gap_y = 30 + (cs - 1) * 5
    gap_min = max(12 + (ls - 1) * 3, int(cfg.get("diagram.edge_gap_min", 12)))
    gap_max = max(16 + (ls - 1) * 3, int(cfg.get("diagram.edge_gap_max", 15)))
    skip_step_y = 14 + int((ls - 1) * 2.5)
    skip_step_x = 10 + int((ls - 1) * 1.5)
    max_node_h = max(MAX_NODE_H, gap_min * 30)
    max_edge_chars = max(24, int(cfg.get("diagram.label_max_chars_edge", 15)))

    lane_idx = {ln: i for i, ln in enumerate(model.lanes)}
    lane_x = {ln: START_X + i * lane_pitch for ln, i in lane_idx.items()}

    # Count edges per node for dynamic height
    in_edges = {k: [] for k in model.nodes}
    out_edges = {k: [] for k in model.nodes}
    for ekey in model.edge_order:
        ed = model.edges[ekey]
        out_edges[ed.src_key].append(ed)
        in_edges[ed.dst_key].append(ed)

    # Compute node sizes & positions in each lane
    coords = {}
    lane_nodes = {ln: [] for ln in model.lanes}
    notif_nodes = []
    for k in model.node_order:
        nd = model.nodes[k]
        if nd.lane == "notif":
            notif_nodes.append(nd)
        else:
            lane_nodes[nd.lane].append(nd)

    show_sum_cfg = bool(cfg.get("diagram.show_function_summary", True))
    max_bottom = FIRST_NODE_Y + STD_H
    for ln in model.lanes:
        y = FIRST_NODE_Y
        for nd in lane_nodes[ln]:
            is_api = nd.lane in API_FILLS
            show_sum = is_api and show_sum_cfg and model.switches.get("sum" + nd.lane[-1], True) and bool(nd.summaries)
            w = API_W if is_api else STD_W
            base_h = (API_H_SUM if show_sum else API_H_PLAIN) if is_api else STD_H
            n_att = max(len(in_edges[nd.key]), len(out_edges[nd.key]))
            h = min(max_node_h, max(base_h, gap_min * (n_att + 1) + 20))
            coords[nd.key] = (lane_x[ln], y, w, h, show_sum)
            max_bottom = max(max_bottom, y + h)
            y += h + node_gap_y

    # Place notification nodes below everything (and below any skipped-lane tracks)
    skip_total = sum(1 for ek in model.edge_order if model.edges[ek].skip_lanes)
    if notif_nodes:
        ny = max_bottom + NOTIF_OFFSET_Y + skip_total * skip_step_y
        used_ranges = []
        for nd in notif_nodes:
            # Find caller lane x
            callers = [ed.src_key for ed in in_edges[nd.key]]
            cx = lane_x.get(callers[0][0], START_X) if callers else START_X
            nx = cx + 10
            while any(not (nx + STD_W + NOTIF_GAP_X <= rx1 or nx >= rx2 + NOTIF_GAP_X) for rx1, rx2 in used_ranges):
                nx += STD_W + NOTIF_GAP_X
            used_ranges.append((nx, nx + STD_W))
            coords[nd.key] = (nx, ny, STD_W, STD_H, False)

    # Build PageItems in Z-order: title & banner -> edges -> nodes -> badges
    items = []
    total_w = max(200, len(model.lanes) * lane_pitch - (lane_pitch - API_W))
    title_txt = "Architecture - %s - generated %s" % (model.scope_desc, stamp)
    if model.switches.get("env", False) and model.env:
        title_txt += " | Environment: %s" % model.env
    items.append(PageItem(
        kind="banner", id="title1", label=html.escape(title_txt), tooltip="",
        style="text;html=1;align=left;verticalAlign=middle;fontStyle=1;fontSize=16;fillColor=none;strokeColor=none;",
        x=START_X, y=TITLE_Y, w=total_w, h=TITLE_H,
    ))

    # Headings
    api_lanes = [ln for ln in ("api1", "api2", "api3") if ln in lane_idx]
    h_idx = 0
    for ln in model.lanes:
        if ln in api_lanes:
            continue
        h_idx += 1
        items.append(PageItem(
            kind="heading", id="hdr%d" % h_idx, label=html.escape(_lane_title(ln)), tooltip="",
            style="rounded=0;html=1;fontStyle=1;fontSize=14;fillColor=#E8EEF5;strokeColor=#B0BEC5;align=center;verticalAlign=middle;",
            x=lane_x[ln], y=HEADING_Y, w=STD_W, h=HEADING_H,
        ))
    if api_lanes:
        ax1 = lane_x[api_lanes[0]]
        ax2 = lane_x[api_lanes[-1]] + API_W
        items.append(PageItem(
            kind="heading", id="hdr_apis", label="", tooltip="",
            style="rounded=0;html=1;fillColor=#00A0DF;strokeColor=#0077B6;",
            x=ax1, y=HEADING_Y, w=ax2 - ax1, h=HEADING_H,
        ))
        for ln in api_lanes:
            items.append(PageItem(
                kind="heading", id="hdr_%s" % ln, label=html.escape(_lane_title(ln)), tooltip="",
                style="text;html=1;fontStyle=1;fontSize=14;fontColor=#FFFFFF;fillColor=none;strokeColor=none;align=center;verticalAlign=middle;",
                x=lane_x[ln], y=HEADING_Y, w=API_W, h=HEADING_H,
            ))

    # Assign node IDs
    node_ids = {k: "n%d" % (i + 1) for i, k in enumerate(model.node_order)}

    # Sort outgoing/incoming edges per node for port spreading
    out_sorted = {}
    for k, lst in out_edges.items():
        out_sorted[k] = sorted(lst, key=lambda e: (coords[e.dst_key][1], e.label))
    in_sorted = {}
    for k, lst in in_edges.items():
        in_sorted[k] = sorted(lst, key=lambda e: (coords[e.src_key][1], e.label))

    # Edges (Z-order before nodes)
    skip_ordered = sorted(
        [ek for ek in model.edge_order if model.edges[ek].skip_lanes],
        key=lambda ek: (coords[model.edges[ek].dst_key][1], model.edges[ek].label),
    )
    skip_rank = {ek: idx for idx, ek in enumerate(skip_ordered)}
    for i, ekey in enumerate(model.edge_order):
        ed = model.edges[ekey]
        sx, sy, sw, sh, _ = coords[ed.src_key]
        dx, dy, dw, dh, _ = coords[ed.dst_key]
        if ed.kind == "notif":
            n_out = [e for e in out_sorted[ed.src_key] if e.kind == "notif"]
            n_in = [e for e in in_sorted[ed.dst_key] if e.kind == "notif"]
            oi = n_out.index(ed) if ed in n_out else 0
            ii = n_in.index(ed) if ed in n_in else 0
            ex_x = max(0.1, min(0.9, 0.5 + (oi - (len(n_out) - 1) / 2.0) * 0.12))
            en_x = max(0.1, min(0.9, 0.5 + (ii - (len(n_in) - 1) / 2.0) * 0.12))
            ex_y, en_y = 1.0, 0.0
        elif ed.src_key[0] == ed.dst_key[0]:
            ex_x, ex_y, en_x, en_y = 1.0, 0.7, 1.0, 0.3
        else:
            o_idx = out_sorted[ed.src_key].index(ed)
            i_idx = in_sorted[ed.dst_key].index(ed)
            ex_x, en_x = 1.0, 0.0
            ex_y = _port_y(o_idx, len(out_sorted[ed.src_key]), sh, gap_min, gap_max)
            en_y = _port_y(i_idx, len(in_sorted[ed.dst_key]), dh, gap_min, gap_max)

        waypoints = []
        if ed.kind != "notif" and ed.src_key[0] == ed.dst_key[0]:
            loop_x = sx + sw + 28
            waypoints = [(loop_x, int(round(sy + ex_y * sh))), (loop_x, int(round(dy + en_y * dh)))]
        elif ed.skip_lanes:
            a_idx = lane_idx[ed.src_key[0]]
            b_idx = lane_idx[ed.dst_key[0]]
            low_bot = max(
                (coords[nd.key][1] + coords[nd.key][3]
                 for ln in model.lanes[a_idx:b_idx + 1]
                 for nd in lane_nodes[ln]),
                default=max_bottom,
            )
            rk = skip_rank[ekey]
            wy = low_bot + 40 + skip_step_y * rk
            corridor = max(60, lane_pitch - API_W - 40)
            tracks = max(4, corridor // max(8, skip_step_x))
            x_off_src = 22 + (rk % tracks) * max(8, skip_step_x - 2)
            x_off_dst = 30 + (rk % tracks) * skip_step_x
            entry_abs_y = int(round(dy + en_y * dh))
            waypoints = [(sx + sw + x_off_src, wy), (dx - x_off_dst, wy), (dx - x_off_dst, entry_abs_y)]

        short_lbl = _trunc(_format_edge_label(ed.label), max_edge_chars) if ed.label else ""
        items.append(PageItem(
            kind="edge",
            id="e%d" % (i + 1),
            label=html.escape(short_lbl),
            tooltip=_edge_tooltip(ed, model),
            style=_edge_style(ed, ex_x, ex_y, en_x, en_y, cfg),
            src_id=node_ids[ed.src_key],
            dst_id=node_ids[ed.dst_key],
            waypoints=waypoints,
            attrs={
                "tool": "mule-arch-phase2",
                "edge_key": "%s:%s->%s:%s" % (ed.src_key[0], ed.src_key[1], ed.dst_key[0], ed.dst_key[1]),
                "full_label": ed.label,
                "journey_ids": ",".join(ed.journey_ids),
                "excel_rows": ",".join(str(x) for x in ed.excel_rows),
            },
        ))

    # Nodes & Review Flag badges
    badges = []
    for k in model.node_order:
        nd = model.nodes[k]
        nx, ny, nw, nh, show_sum = coords[k]
        nid = node_ids[k]
        items.append(PageItem(
            kind="node",
            id=nid,
            label=_node_label(nd, model, cfg, show_sum, nw, nh),
            tooltip=_node_tooltip(nd, model, cfg),
            style=_node_style(nd, model, cfg, logos, show_sum, nw, nh),
            x=nx, y=ny, w=nw, h=nh,
            attrs={
                "tool": "mule-arch-phase2",
                "node_key": "%s:%s" % (nd.lane, nd.canonical),
                "lane": nd.lane,
                "full_name": nd.name,
                "journey_ids": ",".join(nd.journey_ids),
                "excel_rows": ",".join(str(x) for x in nd.excel_rows),
            },
        ))
        if nd.lane not in API_FILLS and nd.lane not in ("notif", "business"):
            logo = logos.get(nd.name.lower())
            if logo:
                ext, b64 = logo
                try:
                    pct = max(10, min(100, int(cfg.get("diagram.logo_size_percent", 50))))
                except (TypeError, ValueError):
                    pct = 50
                if pct >= 90:
                    lw = max(16, int(nw * pct / 100))
                    lh = max(16, int(nh * pct / 100))
                    lx, ly = (nw - lw) // 2, (nh - lh) // 2
                else:
                    side = max(16, int(min(nw, nh) * pct / 100))
                    lw, lh = side, side
                    lx, ly = 8, (nh - side) // 2
                badges.append(PageItem(
                    kind="logo",
                    id="logo_%s" % nid,
                    label="",
                    tooltip="",
                    style="shape=image;html=1;aspect=fixed;imageAspect=0;image=data:image/%s,%s;" % (ext, b64),
                    x=lx, y=ly, w=lw, h=lh,
                    parent=nid,
                ))
        if nd.lane in API_FILLS and getattr(nd, "triggers", None):
            is_batch = any(str(t).lower().startswith("batch:") for t in nd.triggers)
            b_lbl = "BATCH" if is_batch else "CRON"
            b_fill = "#5C6BC0" if is_batch else "#00897B"
            badges.append(PageItem(
                kind="badge",
                id="bt_%s" % nid,
                label=b_lbl,
                tooltip=html.escape("\n".join(nd.triggers)),
                style="rounded=1;html=1;fillColor=%s;fontColor=#FFFFFF;strokeColor=none;fontStyle=1;fontSize=9;" % b_fill,
                x=nx + 4, y=ny + 2, w=42, h=14,
            ))
        if nd.lane in API_FILLS and model.switches.get("flags", False) and nd.flags:
            flag_lines = [ln.strip() for f in nd.flags for ln in f.splitlines() if ln.strip()][:5]
            badges.append(PageItem(
                kind="badge",
                id="b_%s" % nid,
                label="!",
                tooltip="\n".join(flag_lines),
                style="ellipse;html=1;fillColor=#D32F2F;fontColor=#FFFFFF;strokeColor=#B71C1C;fontStyle=1;fontSize=11;",
                x=nx + nw - 16, y=ny, w=16, h=16,
            ))

    items.extend(badges)
    if any(getattr(ed, "direction", "push") == "pull" for ed in model.edges.values()):
        items.append(PageItem(
            kind="banner",
            id="legend_pull",
            label=html.escape("arrow = data direction, (pull) = fetched by the calling API"),
            tooltip="",
            style="rounded=1;html=1;fontSize=10;fillColor=#FFFDE7;strokeColor=#FBC02D;align=left;verticalAlign=middle;spacingLeft=8;",
            x=START_X, y=max_bottom + 24, w=430, h=30,
        ))
    return PageSpec(id=page_id, name=page_name, items=items)


def _parse_core_bullets(raw_core, max_funcs):
    if not raw_core or raw_core == "NA":
        return []
    funcs = []
    for raw in str(raw_core).splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("\u2022", "-", "*")):
            body = s.lstrip("\u2022-* ").strip()
            pat = re.split(r"\s*(?:\u2192|->)\s*", body, maxsplit=1)[0].strip()
            if pat:
                funcs.append(pat)
    if len(funcs) > max_funcs:
        extra = len(funcs) - max_funcs
        funcs = funcs[:max_funcs] + ["+ %d more" % extra]
    return funcs


def layout_process(row, model, cfg, root, stamp, log):
    """Build Process Diagram page for one independent journey."""
    arch = layout_architecture(model, cfg, root, stamp, log, page_id="proc", page_name="Process Diagram")
    max_funcs = int(cfg.get("diagram.process_max_functions_per_api", 5))
    max_box = int(cfg.get("diagram.label_max_chars_box", 18))

    # Determine expected path function pattern per API (1, 2, 3)
    path_pat = {}
    if row["func"] != "NA":
        path_pat["api1"] = row["func"]
    if row["api2"] != "NA" and row["conn12"] != "NA":
        path_pat["api2"] = re.sub(r"^HTTP-", "", row["conn12"], flags=re.I).strip()
    if row["api3"] != "NA":
        lbl = row["conn23"] if row["conn23"] != "NA" else row["conn12"]
        if lbl != "NA":
            path_pat["api3"] = re.sub(r"^HTTP-", "", lbl, flags=re.I).strip()

    node_by_id = {it.id: it for it in arch.items if it.kind == "node"}
    api_child_id = {}
    new_children = []
    c_idx = 0

    for nid, it in list(node_by_id.items()):
        lane = it.attrs.get("lane", "")
        if lane not in API_FILLS:
            continue
        api_idx = lane[-1]
        raw_core = row.get("core" + api_idx, "NA") if model.switches.get("core" + api_idx, True) else "NA"
        bullets = _parse_core_bullets(raw_core, max_funcs)
        target_pat = path_pat.get(lane, "")
        if not bullets and target_pat:
            bullets = [target_pat]
        elif target_pat and not any(b.lower() == target_pat.lower() for b in bullets):
            bullets.append(target_pat)

        n_kids = max(1, len(bullets))
        it.style = "swimlane;startSize=26;container=1;collapsible=0;horizontal=1;html=1;fillColor=%s;strokeColor=#1565C0;fontStyle=1;" % API_FILLS[lane]
        it.label = html.escape(_trunc(it.attrs.get("full_name", ""), max_box))
        it.h = 26 + 34 * n_kids + 10

        for i, btxt in enumerate(bullets):
            c_idx += 1
            cid = "pc%d" % c_idx
            is_path = bool(target_pat and btxt.lower() == target_pat.lower())
            is_dashed = (not is_path and btxt.startswith("+ "))
            cstyle = "rounded=1;html=1;whiteSpace=wrap;fontSize=10;"
            if is_path:
                cstyle += "fillColor=#FFF2CC;strokeColor=#D79B00;strokeWidth=2;fontStyle=1;"
                api_child_id[nid] = cid
            else:
                cstyle += "fillColor=#FFFFFF;strokeColor=#90A4AE;"
                if is_dashed:
                    cstyle += "dashed=1;"
            new_children.append(PageItem(
                kind="proc_child",
                id=cid,
                label=html.escape(_trunc(btxt, 28)),
                tooltip=btxt,
                style=cstyle,
                x=20, y=26 + 34 * i + 6, w=180, h=28,
                parent=nid,
            ))

    # Rewire edges to point to/from path children when available
    for it in arch.items:
        if it.kind == "edge":
            if it.src_id in api_child_id:
                it.src_id = api_child_id[it.src_id]
            if it.dst_id in api_child_id:
                it.dst_id = api_child_id[it.dst_id]

    arch.items.extend(new_children)
    return arch
