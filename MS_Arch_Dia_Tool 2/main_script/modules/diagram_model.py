"""Builds the deduplicated diagram graph (lanes, nodes, edges, colors, animate/focus) from filtered rows."""
import re
from collections import Counter
from dataclasses import dataclass, field

PALETTE = [
    "#004C97", "#B83B00", "#006B4E", "#8E24AA", "#C62828", "#00695C",
    "#1B5E20", "#283593", "#6A1B9A", "#4E342E", "#AD1457", "#1F2D3D",
]

LANE_ORDER = ["business", "source", "api1", "api2", "api3", "dest"]
LANE_TITLES = {
    "business": "Business/User",
    "source": "Source System",
    "api1": "Mule API 1",
    "api2": "Mule API 2",
    "api3": "Mule API 3",
    "dest": "Destination System",
}


def natural_key(s):
    return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in re.split(r"(\d+)", str(s or ""))]


@dataclass
class DiagramNode:
    key: tuple
    lane: str
    name: str
    canonical: str
    journey_ids: list = field(default_factory=list)
    excel_rows: list = field(default_factory=list)
    clients: list = field(default_factory=list)
    confidences: list = field(default_factory=list)
    cores: list = field(default_factory=list)
    summaries: list = field(default_factory=list)
    repos: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    others_names: list = field(default_factory=list)
    triggers: list = field(default_factory=list)
    focused: bool = False
    dimmed: bool = False


@dataclass
class DiagramEdge:
    key: tuple
    src_key: tuple
    dst_key: tuple
    label: str
    kind: str = "main"          # main | notif
    direction: str = "push"     # push | pull
    reverse_arrow: bool = False
    color: str = "#0072B2"
    journey_ids: list = field(default_factory=list)
    excel_rows: list = field(default_factory=list)
    extra_tooltips: list = field(default_factory=list)
    animated: bool = False
    focused: bool = False
    dimmed: bool = False
    skip_lanes: bool = False


@dataclass
class DiagramModel:
    lanes: list
    nodes: dict                 # key -> DiagramNode
    edges: dict                 # key -> DiagramEdge
    node_order: list            # list of keys in first-appearance order
    edge_order: list            # list of keys in first-appearance order
    animate_ids: set
    focus_ids: set
    env: str
    scope_desc: str
    switches: dict
    is_integrated: bool


def _true_api_lane(name, default_lane):
    n = (name or "").lower()
    if "xapi" in n or n.startswith("ea-"):
        return "api1"
    if "papi" in n or n.startswith("pa-"):
        return "api2"
    if "sapi" in n or n.startswith("sa-"):
        return "api3"
    return default_lane


def _add_unique(lst, val):
    if val and val != "NA" and val not in lst:
        lst.append(val)


def _parse_notif_names(raw):
    if not raw or raw == "NA":
        return []
    out = []
    for part in re.split(r"\s*/\s*|\s*,\s*", raw):
        p = part.strip()
        if p and p.upper() != "NA":
            out.append(p)
    return out


def _pick_notif_caller(raw_from, chain, jid, log):
    # chain is list of (lane, name) e.g. [("api1", "x"), ("api2", "y")]
    by_lane = {lane: name for lane, name in chain}
    norm_from = re.sub(r"[^a-z0-9]", "", (raw_from or "").lower())
    if norm_from in ("api1", "api2", "api3"):
        if norm_from in by_lane:
            return norm_from, int(norm_from[-1])
        last_lane = chain[-1][0]
        log.warning("Journey '%s': NOTIFICATION Connection From '%s' is NA in row; using %s.",
                    jid, raw_from, last_lane.upper())
        return last_lane, int(last_lane[-1])
    if "api2" in by_lane:
        return "api2", 2
    last_lane = chain[-1][0]
    return last_lane, int(last_lane[-1])


def build_model(rows, switches, registry, cfg, log, env="", scope_desc="ALL",
                is_integrated=True, animate_override=None, focus_override=None):
    sorted_rows = sorted(rows, key=lambda r: natural_key(r["jid"]))

    # Animate & Focus sets (CLI overrides column)
    if animate_override is not None:
        anim_raw = {x.strip().lower() for x in animate_override if x.strip()}
        animate_ids = {r["jid"] for r in sorted_rows if r["jid"].lower() in anim_raw}
    else:
        animate_ids = {r["jid"] for r in sorted_rows if r.get("animate")}

    if focus_override is not None:
        foc_raw = {x.strip().lower() for x in focus_override if x.strip()}
        focus_ids = {r["jid"] for r in sorted_rows if r["jid"].lower() in foc_raw}
    else:
        focus_ids = {r["jid"] for r in sorted_rows if r.get("focus")}

    # Journey colours in natural-sort JourneyID order
    j_colors = {r["jid"]: PALETTE[idx % len(PALETTE)] for idx, r in enumerate(sorted_rows)}

    # Pre-count notification names to collapse > 5 into top 4 + Others
    notif_counts = Counter()
    row_notifs = {}
    if switches.get("notif", True):
        for r in sorted_rows:
            names = _parse_notif_names(r["notif"])
            row_notifs[r["excel_row"]] = names
            for nm in names:
                notif_counts[nm.lower()] += 1
    top4_notifs = {nm for nm, _ in notif_counts.most_common(4)} if len(notif_counts) > 5 else None

    nodes, node_order = {}, []
    edges, edge_order = {}, []

    def ensure_node(lane, raw_name, r):
        if lane in ("business", "source", "dest"):
            canon = registry.canonical_system(raw_name)
        else:
            canon = raw_name.strip()
        key = (lane, canon.lower())
        if key not in nodes:
            nodes[key] = DiagramNode(key=key, lane=lane, name=canon, canonical=canon)
            node_order.append(key)
        nd = nodes[key]
        _add_unique(nd.journey_ids, r["jid"])
        if r["excel_row"] not in nd.excel_rows:
            nd.excel_rows.append(r["excel_row"])
        if r["jid"] in focus_ids:
            nd.focused = True
        return nd

    def ensure_edge(src_key, dst_key, label, kind, r, extra_tip="", skip_lanes=False,
                    direction="push", reverse_arrow=False):
        ekey = (src_key, dst_key, label, kind, direction)
        if ekey not in edges:
            edges[ekey] = DiagramEdge(
                key=ekey, src_key=src_key, dst_key=dst_key, label=label,
                kind=kind, direction=direction, reverse_arrow=reverse_arrow,
                color=j_colors[r["jid"]], skip_lanes=skip_lanes,
            )
            edge_order.append(ekey)
        ed = edges[ekey]
        _add_unique(ed.journey_ids, r["jid"])
        if r["excel_row"] not in ed.excel_rows:
            ed.excel_rows.append(r["excel_row"])
        if extra_tip:
            _add_unique(ed.extra_tooltips, extra_tip)
        if r["jid"] in animate_ids:
            ed.animated = True
        if r["jid"] in focus_ids:
            ed.focused = True
        return ed

    neutral = str(cfg.get("diagram.neutral_shared_edge_color", "#7F7F7F"))
    show_func = switches.get("func", True) and bool(cfg.get("diagram.show_function_pattern", True))
    show_biz = switches.get("business", True) and bool(cfg.get("diagram.show_business_user", True))

    for r in sorted_rows:
        j_type = "pull" if str(r.get("journey_type", "push")).strip().lower() == "pull" else "push"
        trig = str(r.get("trigger", "inbound") or "inbound").strip()

        def _dir_lbl(lbl):
            if j_type != "pull":
                return lbl
            return ("%s (pull)" % lbl) if lbl else "(pull)"

        biz_node = ensure_node("business", r["business"], r) if (show_biz and r["business"] != "NA") else None
        src_node = ensure_node("source", r["source"], r) if r["source"] != "NA" else None
        if src_node:
            if switches.get("client", True):
                for cl in re.split(r"\s*,\s*", r.get("client", "NA")):
                    _add_unique(src_node.clients, cl.strip())
            if switches.get("confidence", False):
                _add_unique(src_node.confidences, r.get("confidence", "NA"))

        chain = []
        for idx, lane in enumerate(("api1", "api2", "api3"), start=1):
            if r[lane] != "NA":
                true_lane = _true_api_lane(r[lane], lane)
                nd = ensure_node(true_lane, r[lane], r)
                if true_lane == "api2" and trig and trig.lower() != "inbound" and switches.get("trigger", True):
                    _add_unique(nd.triggers, trig)
                if switches.get("core%d" % idx, True):
                    _add_unique(nd.cores, r.get("core%d" % idx, "NA"))
                if switches.get("sum%d" % idx, True):
                    _add_unique(nd.summaries, r.get("sum%d" % idx, "NA"))
                if switches.get("repos", False):
                    for rp in re.split(r"\s*,\s*", r.get("repos", "NA")):
                        _add_unique(nd.repos, rp.strip())
                if switches.get("flags", False):
                    _add_unique(nd.flags, r.get("flags", "NA"))
                chain.append((lane, nd))

        dest_node = ensure_node("dest", r["dest"], r) if r["dest"] != "NA" else None

        func_lbl = r["func"] if (show_func and r["func"] != "NA") else ""
        src_lbl = r["conn_src"] if (switches.get("conn_src", True) and r["conn_src"] != "NA") else ""

        first_api = chain[0][1]
        if biz_node and src_node:
            ensure_edge(biz_node.key, src_node.key, func_lbl, "main", r, direction=j_type)
        elif biz_node and not src_node:
            ensure_edge(biz_node.key, first_api.key, func_lbl, "main", r, direction=j_type)

        if src_node:
            extra = r["func"] if (not biz_node and show_func and r["func"] != "NA") else ""
            ensure_edge(src_node.key, first_api.key, _dir_lbl(src_lbl), "main", r, extra_tip=extra, direction=j_type)

        for i in range(len(chain) - 1):
            l1, n1 = chain[i]
            l2, n2 = chain[i + 1]
            skips = (l1 == "api1" and l2 == "api3")
            if l1 == "api1" and l2 == "api2":
                lbl = r["conn12"] if (switches.get("conn12", True) and r["conn12"] != "NA") else ""
            elif l1 == "api2" and l2 == "api3":
                lbl = r["conn23"] if (switches.get("conn23", True) and r["conn23"] != "NA") else ""
            else:
                # Skipping API1 -> API3: conn23, else conn12
                lbl = ""
                if r["conn23"] != "NA":
                    if switches.get("conn23", True):
                        lbl = r["conn23"]
                elif r["conn12"] != "NA" and switches.get("conn12", True):
                    lbl = r["conn12"]
            rev = (j_type == "pull" and r["api1"] == "NA" and l1 == "api2" and l2 == "api3" and not dest_node)
            ensure_edge(n1.key, n2.key, _dir_lbl(lbl), "main", r, skip_lanes=skips,
                        direction=j_type, reverse_arrow=rev)

        if dest_node:
            last_api = chain[-1][1]
            dlbl = r["conn_dest"] if (switches.get("conn_dest", True) and r["conn_dest"] != "NA") else ""
            ensure_edge(last_api.key, dest_node.key, _dir_lbl(dlbl), "main", r, direction=j_type)

        # Notifications
        if switches.get("notif", True) and row_notifs.get(r["excel_row"]):
            caller_lane, caller_idx = _pick_notif_caller(
                r["notif_from"], [(l, nd.name) for l, nd in chain], r["jid"], log)
            caller_node = next(nd for l, nd in chain if l == caller_lane)
            for nm in row_notifs[r["excel_row"]]:
                disp = "Others" if (top4_notifs is not None and nm.lower() not in top4_notifs) else nm
                nnode = ensure_node("notif", disp, r)
                if disp == "Others":
                    _add_unique(nnode.others_names, nm)
                tip = ("called from API %d" % caller_idx) if switches.get("notif_from", True) else ""
                ensure_edge(caller_node.key, nnode.key, "", "notif", r, extra_tip=tip)

    # Finalize shared edge colors & focus dimming
    for ed in edges.values():
        if is_integrated and len(ed.journey_ids) > 1:
            ed.color = neutral
        if focus_ids and not ed.focused:
            ed.dimmed = True
    if focus_ids:
        for nd in nodes.values():
            if not nd.focused:
                nd.dimmed = True

    active_lanes = [ln for ln in LANE_ORDER if any(nd.lane == ln for nd in nodes.values())]

    return DiagramModel(
        lanes=active_lanes,
        nodes=nodes,
        edges=edges,
        node_order=node_order,
        edge_order=edge_order,
        animate_ids=animate_ids,
        focus_ids=focus_ids,
        env=env,
        scope_desc=scope_desc,
        switches=switches,
        is_integrated=is_integrated,
    )
