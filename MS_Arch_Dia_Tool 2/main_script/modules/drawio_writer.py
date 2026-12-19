"""Writes uncompressed .drawio XML files safely using xml.etree.ElementTree and atomic rename."""
import csv
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def safe_filename(jid, used):
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", str(jid or "journey"))[:80] or "journey"
    cand = clean
    idx = 2
    while cand.lower() in used:
        suffix = "-%d" % idx
        cand = clean[: 80 - len(suffix)] + suffix
        idx += 1
    used.add(cand.lower())
    return cand + ".drawio"


def _add_page(mxfile, page):
    diag = ET.SubElement(mxfile, "diagram", {"id": page.id, "name": page.name})
    model = ET.SubElement(diag, "mxGraphModel", {"grid": "1", "gridSize": "10", "page": "0"})
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})

    for it in page.items:
        if it.kind == "edge":
            obj_attrs = {"id": it.id, "label": it.label, "tooltip": it.tooltip}
            for k, v in it.attrs.items():
                obj_attrs[k] = str(v)
            obj = ET.SubElement(root, "object", obj_attrs)
            cell = ET.SubElement(obj, "mxCell", {
                "style": it.style,
                "edge": "1",
                "parent": it.parent,
                "source": it.src_id,
                "target": it.dst_id,
            })
            geom = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
            if it.waypoints:
                arr = ET.SubElement(geom, "Array", {"as": "points"})
                for wx, wy in it.waypoints:
                    ET.SubElement(arr, "mxPoint", {"x": str(int(wx)), "y": str(int(wy))})
        elif it.kind == "node" or it.tooltip or it.attrs:
            obj_attrs = {"id": it.id, "label": it.label}
            if it.tooltip:
                obj_attrs["tooltip"] = it.tooltip
            for k, v in it.attrs.items():
                obj_attrs[k] = str(v)
            obj = ET.SubElement(root, "object", obj_attrs)
            cell = ET.SubElement(obj, "mxCell", {
                "style": it.style,
                "vertex": "1",
                "parent": it.parent,
            })
            ET.SubElement(cell, "mxGeometry", {
                "x": str(int(it.x)),
                "y": str(int(it.y)),
                "width": str(int(it.w)),
                "height": str(int(it.h)),
                "as": "geometry",
            })
        else:
            cell = ET.SubElement(root, "mxCell", {
                "id": it.id,
                "value": it.label,
                "style": it.style,
                "vertex": "1",
                "parent": it.parent,
            })
            ET.SubElement(cell, "mxGeometry", {
                "x": str(int(it.x)),
                "y": str(int(it.y)),
                "width": str(int(it.w)),
                "height": str(int(it.h)),
                "as": "geometry",
            })


def write_drawio(pages, out_path):
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mxfile = ET.Element("mxfile", {"host": "mule-arch-tool", "generator": "phase2"})
    for page in pages:
        _add_page(mxfile, page)
    tree = ET.ElementTree(mxfile)
    try:
        ET.indent(tree, space="  ")
    except AttributeError:
        pass
    tmp = p.with_name(p.name + ".tmp")
    tree.write(tmp, encoding="utf-8", xml_declaration=False)
    os.replace(tmp, p)
    if os.name == "posix":
        os.chmod(p, 0o600)


def write_index_csv(entries, out_path):
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["JourneyID", "File", "ExcelRow"])
        w.writeheader()
        w.writerows(entries)
    if os.name == "posix":
        os.chmod(p, 0o600)
