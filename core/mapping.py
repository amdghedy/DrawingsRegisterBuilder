"""Field mapping engine.

A mapping is a list of *fields* (Drawing Number, Title, ...).  Every field has one
or more *parts*.  A part locates text on a sheet through any combination of:

    layer   - CAD layer / PDF layer (OCG) name pattern   (* and ? wildcards)
    block   - CAD block name pattern (title-block INSERT)
    tag     - CAD attribute tag pattern
    region  - an X/Y area (grid cells, drawn rectangle, or offsets from a corner)
    regex   - post-process / pattern search

Fields either take the first part that yields text ("first") or join all parts
("assemble", e.g. an ISO drawing number built from several title-block cells).
"""
import re

from .cad_engine import pat_match

METHODS = ("block_attr", "layer_text", "region", "pattern")

DEFAULT_FIELDS = [
    {"key": "drawing_number", "label": "Drawing Number", "required": True},
    {"key": "title", "label": "Drawing Title", "required": True},
    {"key": "revision", "label": "Revision", "required": False},
    {"key": "scale", "label": "Scale", "required": False},
    {"key": "date", "label": "Date", "required": False},
]


def default_mapping(mode="cad"):
    fields = []
    for f in DEFAULT_FIELDS:
        fields.append({**f, "mode": "first", "join": "-", "parts": []})
    return {
        "version": 1,
        "mode": mode,
        "fields": fields,
        "options": {
            "auto_scale": True, "auto_size": True, "skip_empty": True,
            "cad": {"sheet_source": "paper", "exclude_layouts": "", "frame_layer": "",
                    "split_block": "", "viewports": True},
            "pdf": {"pages": "all"},
        },
    }


def new_part(method="region"):
    return {"method": method, "layer": "", "block": "", "tag": "", "region": None,
            "rmatch": "center", "regex": "", "pick": "all", "index": 1, "sep": " ",
            "prefix": "", "suffix": "", "case": ""}


# ----------------------------------------------------------------- regions
def region_rect(region, W, H):
    """Region definition -> (x0, y0, x1, y1) in sheet view units (origin top-left)."""
    if not region:
        return None
    mode = region.get("mode", "frac")
    if mode == "grid":
        cells = region.get("cells") or []
        cols, rows = max(1, int(region.get("cols", 1))), max(1, int(region.get("rows", 1)))
        if not cells:
            return None
        cs = [c[0] for c in cells]
        rs = [c[1] for c in cells]
        return (min(cs) / cols * W, min(rs) / rows * H,
                (max(cs) + 1) / cols * W, (max(rs) + 1) / rows * H)
    if mode == "frac":
        r = region.get("rect")
        if not r or len(r) != 4:
            return None
        x0, y0, x1, y1 = r
        return (min(x0, x1) * W, min(y0, y1) * H, max(x0, x1) * W, max(y0, y1) * H)
    if mode == "abs":
        anchor = region.get("anchor", "br")
        xr = region.get("x") or [0, 0]
        yr = region.get("y") or [0, 0]
        xa, xb = sorted((float(xr[0]), float(xr[1])))
        ya, yb = sorted((float(yr[0]), float(yr[1])))
        if anchor.endswith("l"):
            x0, x1 = xa, xb
        else:
            x0, x1 = W - xb, W - xa
        if anchor.startswith("t"):
            y0, y1 = ya, yb
        else:
            y0, y1 = H - yb, H - ya
        return (x0, y0, x1, y1)
    return None


def _in_rect(t, rect, how):
    x0, y0, x1, y1 = rect
    if how == "any":
        return not (t["x1"] < x0 or t["x0"] > x1 or t["y1"] < y0 or t["y0"] > y1)
    if how == "inside":
        tol = 0.01 * max(x1 - x0, y1 - y0)
        return (t["x0"] >= x0 - tol and t["x1"] <= x1 + tol
                and t["y0"] >= y0 - tol and t["y1"] <= y1 + tol)
    cx, cy = (t["x0"] + t["x1"]) / 2.0, (t["y0"] + t["y1"]) / 2.0
    return x0 <= cx <= x1 and y0 <= cy <= y1


def reading_order(items):
    """Sort texts top-to-bottom, left-to-right (line clustering)."""
    items = sorted(items, key=lambda t: (t["y0"] + t["y1"]) / 2.0)
    lines, cur, cur_y = [], [], None
    for t in items:
        cy = (t["y0"] + t["y1"]) / 2.0
        tol = 0.6 * max(t.get("h") or (t["y1"] - t["y0"]), 1e-9)
        if cur and abs(cy - cur_y) <= tol:
            cur.append(t)
        else:
            if cur:
                lines.append(cur)
            cur, cur_y = [t], cy
    if cur:
        lines.append(cur)
    out = []
    for ln in lines:
        out.extend(sorted(ln, key=lambda t: t["x0"]))
    return out


def _flat(s):
    return re.sub(r"\s+", " ", (s or "").replace("\n", " ")).strip()


def _apply_case(v, case):
    if case == "upper":
        return v.upper()
    if case == "lower":
        return v.lower()
    if case == "title":
        return v.title()
    return v


# ----------------------------------------------------------------- parts
def evaluate_part(texts, W, H, part, mode):
    """Return (value, [text ids used], warning|None)."""
    method = part.get("method", "region")
    layer, block, tag = part.get("layer", ""), part.get("block", ""), part.get("tag", "")
    region = part.get("region")
    rect = region_rect(region, W, H) if region else None
    how = part.get("rmatch", "center")
    warn = None
    if method == "block_attr" and mode == "cad" and not (block or tag):
        return "", [], "block name or attribute tag required"
    if method == "layer_text" and not layer:
        return "", [], "layer name required"
    if method == "region" and rect is None:
        return "", [], "region not set"
    if method == "pattern" and not part.get("regex"):
        return "", [], "regex required"
    cands = []
    for t in texts:
        if method in ("region", "pattern") and t.get("hidden"):
            continue
        if method == "block_attr" and t.get("kind") != "attrib":
            continue
        if layer and not pat_match(layer, t.get("layer", "")):
            continue
        if block and mode == "cad":
            names = [t.get("block", "")] + [p for p in (t.get("path") or "").split(">") if p]
            if not any(pat_match(block, n) for n in names):
                continue
        if tag and not pat_match(tag, t.get("tag", "")):
            continue
        if rect is not None and not _in_rect(t, rect, how):
            continue
        cands.append(t)
    if not cands:
        return "", [], warn
    if method == "block_attr" and not (rect is not None):
        ordered = cands  # keep file order for attributes
        if not tag:
            ordered = reading_order(cands)
    else:
        ordered = reading_order(cands)
    if method == "pattern":
        rx = re.compile(part["regex"], re.I)
        for t in ordered:
            for line in t["t"].split("\n"):
                m = rx.search(line)
                if m:
                    v = m.group(1) if m.groups() else m.group(0)
                    return _finish(_flat(v), part), [t["id"]], None
        return "", [], None
    pick = part.get("pick", "all")
    if pick == "first":
        sel = ordered[:1]
    elif pick == "last":
        sel = ordered[-1:]
    elif pick == "longest":
        sel = [max(ordered, key=lambda t: len(t["t"]))]
    elif pick == "shortest":
        sel = [min(ordered, key=lambda t: len(t["t"]))]
    elif pick == "index":
        i = max(1, int(part.get("index", 1))) - 1
        sel = ordered[i:i + 1]
    else:
        sel = ordered
    sep = part.get("sep", " ")
    sep = " " if sep is None else sep
    vals = [_flat(t["t"]) for t in sel]
    v = sep.join(x for x in vals if x)
    return _finish(v, part), [t["id"] for t in sel], warn


def _finish(v, part):
    rx = part.get("regex")
    if rx and part.get("method") != "pattern":
        try:
            m = re.search(rx, v, re.I)
        except re.error:
            m = None
        v = (m.group(1) if m and m.groups() else (m.group(0) if m else "")) if m else ""
    v = _apply_case(v.strip(), part.get("case", ""))
    if v:
        v = (part.get("prefix") or "") + v + (part.get("suffix") or "")
    return v


def evaluate_field(texts, W, H, field, mode):
    parts = field.get("parts") or []
    results = []
    for p in parts:
        v, ids, w = evaluate_part(texts, W, H, p, mode)
        results.append({"value": v, "ids": ids, "warning": w})
    warnings = [r["warning"] for r in results if r["warning"]]
    if field.get("mode", "first") == "assemble":
        vals = [r["value"] for r in results if r["value"]]
        value = (field.get("join", "-") if field.get("join") is not None else "-").join(vals)
        if parts and len(vals) < len(parts) and vals:
            warnings.append("only %d of %d parts found" % (len(vals), len(parts)))
        ids = [i for r in results for i in r["ids"]]
    else:
        value, ids = "", []
        for r in results:
            if r["value"]:
                value, ids = r["value"], r["ids"]
                break
    return {"value": value, "ids": ids, "parts": results, "warnings": warnings}


def extract_sheet(texts, W, H, mapping, mode):
    out = {}
    for f in mapping.get("fields", []):
        out[f["key"]] = evaluate_field(texts, W, H, f, mode)
    return out
