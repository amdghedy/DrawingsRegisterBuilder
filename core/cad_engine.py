"""CAD (DXF / DWG) engine: flatten entities, build "sheets", convert DWG."""
import fnmatch
import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

from .dxf_parser import Dxf, DxfError, aci_rgb, clean_mtext, clean_text, parse_dxf

IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
FLIPX = (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_DEPTH = 10


def mm(p, c):
    a1, b1, c1, d1, e1, f1 = p
    a2, b2, c2, d2, e2, f2 = c
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def ap(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def trans(tx, ty):
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def rot_m(deg):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (c, s, -s, c, 0.0, 0.0)


def scale_m(sx, sy):
    return (sx, 0.0, 0.0, sy, 0.0, 0.0)


# ------------------------------------------------------------ pattern helper
def pat_match(pattern, value):
    """Case-insensitive wildcard (* ?) match; several patterns separated by ';' or ','."""
    if not pattern:
        return True
    value = (value or "").lower()
    for p in re.split(r"[;,]", pattern):
        p = p.strip().lower()
        if p and fnmatch.fnmatchcase(value, p):
            return True
    return False


def pat_regex(pattern):
    parts = [p.strip() for p in re.split(r"[;,]", pattern or "") if p.strip()]
    if not parts:
        return None
    return re.compile("|".join(fnmatch.translate(p) for p in parts), re.I)


# ------------------------------------------------------------ flatten
class Flat:
    def __init__(self, want_polys=True, frame_re=None):
        self.polys = []          # (layer, rgb, pts)
        self.texts = []
        self.viewports = []
        self.px, self.py = [], []
        self.fx, self.fy = [], []
        self.want_polys = want_polys
        self.frame_re = frame_re
        self.inserts = []        # top-level INSERT info for split-by-block

    def emit(self, layer, rgb, pts, hidden=False):
        if len(pts) < 2 and not (len(pts) == 1):
            return
        if not hidden:
            for x, y in pts:
                self.px.append(x)
                self.py.append(y)
            if self.frame_re is not None and self.frame_re.match(layer):
                for x, y in pts:
                    self.fx.append(x)
                    self.fy.append(y)
        if self.want_polys:
            self.polys.append((layer, rgb, pts, hidden))


def _arc_pts(cx, cy, r, a1, a2):
    sweep = a2 - a1
    n = max(2, int(math.ceil(abs(sweep) / math.radians(6))))
    return [(cx + r * math.cos(a1 + sweep * i / n), cy + r * math.sin(a1 + sweep * i / n))
            for i in range(n + 1)]


def _bulge_pts(p1, p2, b):
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    c = math.hypot(dx, dy)
    if c < 1e-12 or abs(b) < 1e-9:
        return [p1, p2]
    s = (c / 2.0) * abs(b)
    r = ((c / 2.0) ** 2 + s * s) / (2.0 * s)
    mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
    nlx, nly = -dy / c, dx / c
    off = (r - s) if b > 0 else -(r - s)
    cx, cy = mx + nlx * off, my + nly * off
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    sweep = 4.0 * math.atan(b)
    n = max(2, int(math.ceil(abs(sweep) / math.radians(6))))
    pts = [(cx + r * math.cos(a1 + sweep * i / n), cy + r * math.sin(a1 + sweep * i / n))
           for i in range(n + 1)]
    pts[0], pts[-1] = p1, p2
    return pts


def _spline_pts(e):
    ctrl, fit, knots, weights = [], [], [], []
    cur = None
    for c, v in e.tags:
        try:
            if c == 10:
                cur = [float(v), 0.0]
                ctrl.append(cur)
            elif c == 20 and cur is not None:
                cur[1] = float(v)
            elif c == 11:
                cur = None
                fit.append([float(v), 0.0])
            elif c == 21 and fit:
                fit[-1][1] = float(v)
            elif c == 40:
                knots.append(float(v))
            elif c == 41:
                weights.append(float(v))
        except ValueError:
            pass
    deg = e.i(71, 3)
    n = len(ctrl)
    if n >= deg + 1 and len(knots) == n + deg + 1 and deg >= 1:
        t0, t1 = knots[deg], knots[n]
        if t1 > t0:
            out = []
            steps = max(16, n * 8)
            for k in range(steps + 1):
                t = t0 + (t1 - t0) * k / steps
                if k == steps:
                    t = t1 - (t1 - t0) * 1e-9
                # find span
                span = deg
                while span < n - 1 and knots[span + 1] <= t:
                    span += 1
                d = [ctrl[span - deg + j][:] for j in range(deg + 1)]
                for r in range(1, deg + 1):
                    for j in range(deg, r - 1, -1):
                        i = span - deg + j
                        den = knots[i + deg - r + 1] - knots[i]
                        a = 0.0 if den == 0 else (t - knots[i]) / den
                        d[j] = [(1 - a) * d[j - 1][0] + a * d[j][0],
                                (1 - a) * d[j - 1][1] + a * d[j][1]]
                out.append((d[deg][0], d[deg][1]))
            return out
    src = fit if len(fit) >= 2 else ctrl
    return [(p[0], p[1]) for p in src]


def _est_width(line, h, wf=1.0):
    return max(1, len(line)) * h * 0.6 * wf


def _text_item(e, kind, mat, layer, rgb, block_path, block, hidden, flip, tag=""):
    if kind == "MTEXT":
        raw = clean_mtext("".join(e.all(3)) + e.s(1))
    else:
        raw = clean_text(e.s(1))
    raw = raw.replace("\r", "")
    if not raw.strip():
        return None
    lines = raw.split("\n")
    h = e.f(40, 0.0) or 1.0
    ax, ay = e.f(10), e.f(20)
    if kind == "MTEXT":
        refw = e.f(41, 0.0)
        w = max(_est_width(l, h) for l in lines)
        if refw > 0:
            w = min(w, refw)
        lh = h * 1.5
        H = (len(lines) - 1) * lh + h
        apnt = e.i(71, 1) or 1
        col, row = (apnt - 1) % 3, (apnt - 1) // 3
        hoff = col * 0.5
        if row == 0:
            y0, y1 = -H, 0.0
        elif row == 1:
            y0, y1 = -H / 2.0, H / 2.0
        else:
            y0, y1 = 0.0, H
        x0, x1 = -hoff * w, (1 - hoff) * w
        bx_l, by_l = x0, y1 - h
        if 11 in e.d:
            rot = math.degrees(math.atan2(e.f(21), e.f(11)))
        else:
            rot = e.f(50)
    else:
        lh = h * 1.5
        wf = e.f(41, 1.0) or 1.0
        ha = e.i(72, 0)
        va = e.i(74 if kind == "ATTRIB" else 73, 0)
        line = lines[0]
        if ha in (3, 5) and 11 in e.d:
            dx, dy = e.f(11) - ax, e.f(21) - ay
            w = math.hypot(dx, dy) or _est_width(line, h, wf)
            rot = math.degrees(math.atan2(dy, dx))
            x0, x1, y0, y1 = 0.0, w, 0.0, h
            bx_l, by_l = 0.0, 0.0
        else:
            if (ha or va) and 11 in e.d:
                ax, ay = e.f(11), e.f(21)
            w = _est_width(line, h, wf)
            hoff = {0: 0.0, 1: 0.5, 2: 1.0, 4: 0.5}.get(ha, 0.0)
            if ha == 4 or va == 2:
                yb = -h / 2.0
            elif va == 3:
                yb = -h
            else:
                yb = 0.0
            x0, x1 = -hoff * w, (1 - hoff) * w
            y0, y1 = yb, yb + h
            bx_l, by_l = x0, yb
            rot = e.f(50)
    if flip:
        ax = -ax
    r = math.radians(rot)
    cr, sr = math.cos(r), math.sin(r)

    def tw(lx, ly):
        return ap(mat, ax + lx * cr - ly * sr, ay + lx * sr + ly * cr)

    corners = [tw(x0, y0), tw(x1, y0), tw(x1, y1), tw(x0, y1)]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    bx, by = tw(bx_l, by_l)
    hs = math.hypot(mat[2], mat[3]) or 1.0
    rw = rot + math.degrees(math.atan2(mat[1], mat[0]))
    return {
        "t": raw.strip("\n"), "kind": kind.lower(), "layer": layer,
        "block": block, "path": ">".join(block_path), "tag": tag, "hidden": hidden,
        "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys),
        "bx": bx, "by": by, "rot": rw, "h": h * hs, "lh": lh * hs, "vp": False,
    }


def _color(e, lname, ctx_rgb, dxf):
    if 420 in e.d:
        v = e.i(420, 0)
        return ((v >> 16) & 255, (v >> 8) & 255, v & 255)
    c = e.i(62, 256)
    if c == 256:
        lay = dxf.layers.get(lname)
        if lay is None:
            return (255, 255, 255)
        return lay.rgb or aci_rgb(lay.aci)
    if c == 0:
        return ctx_rgb or (255, 255, 255)
    return aci_rgb(abs(c))


def flatten(dxf, ents, mat, ctx_layer, ctx_rgb, path, out, depth=0, in_paper=False):
    for e in ents:
        t = e.type
        if t in ("ATTDEF", "HATCH", "POINT", "IMAGE", "WIPEOUT", "XLINE", "RAY", "MLINE"):
            continue
        lname = e.s(8, "0").strip() or "0"
        if lname == "0" and ctx_layer is not None:
            lname = ctx_layer
        lay = dxf.layers.get(lname)
        hidden = bool(lay and lay.off) or e.i(60, 0) == 1
        if t == "INSERT":
            _do_insert(dxf, e, mat, lname, ctx_rgb, path, out, depth, hidden)
            continue
        rgb = _color(e, lname, ctx_rgb, dxf)
        flip = e.f(230, 1.0) < 0
        m = mm(mat, FLIPX) if flip else mat
        pts = None
        closed = False
        if t == "LINE":
            pts = [ap(mat, e.f(10), e.f(20)), ap(mat, e.f(11), e.f(21))]
        elif t == "LWPOLYLINE":
            verts, cur = [], None
            for c, v in e.tags:
                try:
                    if c == 10:
                        cur = [float(v), 0.0, 0.0]
                        verts.append(cur)
                    elif c == 20 and cur is not None:
                        cur[1] = float(v)
                    elif c == 42 and cur is not None:
                        cur[2] = float(v)
                except ValueError:
                    pass
            closed = bool(e.i(70, 0) & 1)
            pts = _poly_from(verts, closed)
            pts = [ap(m, x, y) for x, y in pts]
        elif t == "POLYLINE":
            fl = e.i(70, 0)
            if fl & (16 | 64):
                continue
            verts = []
            for v in e.verts:
                if v.i(70, 0) & (16 | 128):
                    continue
                verts.append([v.f(10), v.f(20), v.f(42)])
            closed = bool(fl & 1)
            pts = _poly_from(verts, closed)
            pts = [ap(m, x, y) for x, y in pts]
        elif t == "CIRCLE":
            pts = [ap(m, x, y) for x, y in _arc_pts(e.f(10), e.f(20), e.f(40), 0.0, 2 * math.pi)]
        elif t == "ARC":
            a1, a2 = math.radians(e.f(50)), math.radians(e.f(51))
            if a2 <= a1:
                a2 += 2 * math.pi
            pts = [ap(m, x, y) for x, y in _arc_pts(e.f(10), e.f(20), e.f(40), a1, a2)]
        elif t == "ELLIPSE":
            cx, cy = e.f(10), e.f(20)
            mx, my = e.f(11), e.f(21)
            ratio = e.f(40, 1.0)
            s0, s1 = e.f(41, 0.0), e.f(42, 2 * math.pi)
            if s1 <= s0:
                s1 += 2 * math.pi
            n = max(16, int((s1 - s0) / (math.pi / 36)))
            nx, ny = -my * ratio, mx * ratio
            pts = []
            for k in range(n + 1):
                a = s0 + (s1 - s0) * k / n
                pts.append(ap(mat, cx + mx * math.cos(a) + nx * math.sin(a),
                              cy + my * math.cos(a) + ny * math.sin(a)))
        elif t == "SPLINE":
            pts = [ap(mat, x, y) for x, y in _spline_pts(e)]
        elif t in ("SOLID", "TRACE", "3DFACE"):
            p = [(e.f(10 + k), e.f(20 + k)) for k in range(4)]
            order = [0, 1, 3, 2, 0] if t != "3DFACE" else [0, 1, 2, 3, 0]
            pts = [ap(m, p[k][0], p[k][1]) for k in order]
        elif t == "LEADER":
            vs, cur = [], None
            for c, v in e.tags:
                try:
                    if c == 10:
                        cur = [float(v), 0.0]
                        vs.append(cur)
                    elif c == 20 and cur is not None:
                        cur[1] = float(v)
                except ValueError:
                    pass
            pts = [ap(mat, x, y) for x, y in vs]
        elif t in ("TEXT", "MTEXT"):
            item = _text_item(e, t, mat, lname, rgb, path, path[-1] if path else "",
                              hidden, flip)
            if item:
                item["rgb"] = rgb
                out.texts.append(item)
            continue
        elif t == "DIMENSION":
            bn = e.s(2).strip()
            blk = dxf.block(bn) if bn else None
            if blk and depth < MAX_DEPTH:
                flatten(dxf, blk[1], mat, lname, rgb, path + [bn], out, depth + 1, in_paper)
            continue
        elif t == "VIEWPORT":
            vid = e.i(69, 0)
            w, h = e.f(40), e.f(41)
            if vid == 1 or w <= 0 or h <= 0:
                continue
            cx, cy = e.f(10), e.f(20)
            out.viewports.append({
                "id": vid, "cx": cx, "cy": cy, "w": w, "h": h,
                "vcx": e.f(12), "vcy": e.f(22), "vh": e.f(45), "twist": e.f(51),
            })
            rect = [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                    (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2), (cx - w / 2, cy - h / 2)]
            out.emit("Defpoints", (128, 128, 128), [ap(mat, x, y) for x, y in rect], hidden)
            continue
        if pts:
            out.emit(lname, rgb, pts, hidden)


def _poly_from(verts, closed):
    pts = []
    n = len(verts)
    if n == 0:
        return pts
    segs = n if closed else n - 1
    for i in range(segs):
        v1, v2 = verts[i], verts[(i + 1) % n]
        seg = _bulge_pts((v1[0], v1[1]), (v2[0], v2[1]), v1[2]) if v1[2] else [
            (v1[0], v1[1]), (v2[0], v2[1])]
        if pts:
            seg = seg[1:]
        pts.extend(seg)
    if n == 1:
        pts = [(verts[0][0], verts[0][1])]
    return pts


def _do_insert(dxf, e, mat, lname, ctx_rgb, path, out, depth, hidden):
    bname = e.s(2).strip()
    blk = dxf.block(bname)
    rgb = _color(e, lname, ctx_rgb, dxf)
    flip = e.f(230, 1.0) < 0
    # attribs live in the coordinate system of the container
    for a in e.attribs:
        alname = a.s(8, "0").strip() or "0"
        if alname == "0":
            alname = lname
        lay = dxf.layers.get(alname)
        ahidden = bool(lay and lay.off) or bool(a.i(70, 0) & 1) or a.i(60, 0) == 1
        item = _text_item(a, "ATTRIB", mat, alname, _color(a, alname, rgb, dxf),
                          path + [bname], bname, ahidden, a.f(230, 1.0) < 0,
                          tag=a.s(2).strip())
        if item:
            item["invisible"] = bool(a.i(70, 0) & 1)
            item["rgb"] = _color(a, alname, rgb, dxf)
            out.texts.append(item)
    if depth == 0:
        out.inserts.append({"block": bname, "ent": e, "mat": mat, "layer": lname})
    if blk is None or depth >= MAX_DEPTH:
        return
    base = blk[0]
    ix, iy = e.f(10), e.f(20)
    sx = e.f(41, 1.0) or 1.0
    sy = e.f(42, 1.0) or 1.0
    rot = e.f(50)
    cols = max(1, e.i(70, 1))
    rows = max(1, e.i(71, 1))
    dx, dy = e.f(44), e.f(45)
    if cols * rows > 400:
        cols = rows = 1
    rm = rot_m(rot)
    for r in range(rows):
        for c in range(cols):
            ox, oy = ix, iy
            if c or r:
                ox += (c * dx) * rm[0] + (r * dy) * rm[2]
                oy += (c * dx) * rm[1] + (r * dy) * rm[3]
            mo = mm(trans(ox, oy), mm(rm, mm(scale_m(sx, sy), trans(-base[0], -base[1]))))
            if flip:
                mo = mm(FLIPX, mo)
            flatten(dxf, blk[1], mm(mat, mo), lname, rgb, path + [bname], out, depth + 1)


# ------------------------------------------------------------ sheets
class Sheet:
    def __init__(self):
        self.key = ""
        self.label = ""
        self.layout = ""
        self.kind = "paper"
        self.minx = self.miny = 0.0
        self.maxx = self.maxy = 1.0
        self.texts = []          # view-space texts
        self.polys = []          # view-space polylines (only with geometry)
        self.layers = {}         # name -> {color, off}
        self.paper_mm = None     # (w,h) from layout plot settings
        self.vp_scale = None
        self.units = 0

    @property
    def W(self):
        return max(self.maxx - self.minx, 1e-9)

    @property
    def H(self):
        return max(self.maxy - self.miny, 1e-9)


def robust_extent(xs, ys):
    n = len(xs)
    if n == 0:
        return None
    sx, sy = sorted(xs), sorted(ys)
    if n < 60:
        return sx[0], sy[0], sx[-1], sy[-1]

    def rng(s):
        lo, hi = s[int(n * 0.005)], s[min(n - 1, int(n * 0.995))]
        span = hi - lo
        lo = max(s[0], lo - 0.1 * span)
        hi = min(s[-1], hi + 0.1 * span)
        return lo, hi
    x0, x1 = rng(sx)
    y0, y1 = rng(sy)
    return x0, y0, x1, y1


def _clip_seg(p, q, r):
    """Liang-Barsky clip of segment pq against rect r=(x0,y0,x1,y1)."""
    x0, y0, x1, y1 = r
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if pp == 0:
            if qq < 0:
                return None
        else:
            t = qq / pp
            if pp < 0:
                if t > t1:
                    return None
                t0 = max(t0, t)
            else:
                if t < t0:
                    return None
                t1 = min(t1, t)
    return ((p[0] + t0 * dx, p[1] + t0 * dy), (p[0] + t1 * dx, p[1] + t1 * dy))


def _add_viewports(dxf, flat, model_flat, want_polys):
    for vp in flat.viewports:
        if vp["vh"] <= 0:
            continue
        s = vp["h"] / vp["vh"]
        tw = math.radians(vp["twist"])
        c, sn = math.cos(-tw), math.sin(-tw)
        rect = (vp["cx"] - vp["w"] / 2, vp["cy"] - vp["h"] / 2,
                vp["cx"] + vp["w"] / 2, vp["cy"] + vp["h"] / 2)

        def tf(x, y):
            x -= vp["vcx"]
            y -= vp["vcy"]
            return (vp["cx"] + s * (x * c - y * sn), vp["cy"] + s * (x * sn + y * c))

        vp["scale"] = s
        if want_polys:
            for layer, rgb, pts, hidden in model_flat.polys:
                if hidden:
                    continue
                tp = [tf(x, y) for x, y in pts]
                xs = [p[0] for p in tp]
                ys = [p[1] for p in tp]
                if max(xs) < rect[0] or min(xs) > rect[2] or max(ys) < rect[1] or min(ys) > rect[3]:
                    continue
                cur = []
                for i in range(len(tp) - 1):
                    cs = _clip_seg(tp[i], tp[i + 1], rect)
                    if cs is None:
                        if len(cur) > 1:
                            flat.polys.append((layer, rgb, cur, False))
                        cur = []
                        continue
                    if cur and abs(cur[-1][0] - cs[0][0]) < 1e-9 and abs(cur[-1][1] - cs[0][1]) < 1e-9:
                        cur.append(cs[1])
                    else:
                        if len(cur) > 1:
                            flat.polys.append((layer, rgb, cur, False))
                        cur = [cs[0], cs[1]]
                if len(cur) > 1:
                    flat.polys.append((layer, rgb, cur, False))
        for t in model_flat.texts:
            if t["hidden"]:
                continue
            cx, cy = (t["x0"] + t["x1"]) / 2, (t["y0"] + t["y1"]) / 2
            px, py = tf(cx, cy)
            if not (rect[0] <= px <= rect[2] and rect[1] <= py <= rect[3]):
                continue
            bx, by = tf(t["bx"], t["by"])
            hw, hh = (t["x1"] - t["x0"]) * s / 2, (t["y1"] - t["y0"]) * s / 2
            nt = dict(t)
            nt.update(x0=px - hw, x1=px + hw, y0=py - hh, y1=py + hh, bx=bx, by=by,
                      rot=t["rot"] - vp["twist"], h=t["h"] * s, lh=t["lh"] * s, vp=True)
            flat.texts.append(nt)


def _model_flat(dxf, cache, want_polys):
    key = ("model", want_polys)
    if key not in cache:
        lay = next((l for l in dxf.layouts if l.is_model), None)
        f = Flat(want_polys)
        if lay:
            flatten(dxf, dxf.layer_entities(lay), IDENT, None, None, [], f)
        cache[key] = f
    return cache[key]


def _view_sheet(dxf, flat, layout, key, label, ext, want_polys, texts_filter=None):
    sh = Sheet()
    sh.key, sh.label, sh.layout = key, label, layout.name
    sh.kind = "model" if layout.is_model else "paper"
    sh.units = dxf.insunits
    if layout.paper_w > 1 and layout.paper_h > 1 and not layout.is_model:
        sh.paper_mm = (layout.paper_w, layout.paper_h)
    sh.minx, sh.miny, sh.maxx, sh.maxy = ext
    maxy, minx = sh.maxy, sh.minx
    vps = [v for v in flat.viewports if v.get("scale")]
    if vps:
        big = max(vps, key=lambda v: v["w"] * v["h"])
        sh.vp_scale = 1.0 / big["scale"] if big["scale"] else None
    tid = 0
    for t in flat.texts:
        if texts_filter and not texts_filter(t):
            continue
        d = dict(t)
        d["id"] = tid
        tid += 1
        d["x0"], d["x1"] = t["x0"] - minx, t["x1"] - minx
        d["y0"], d["y1"] = maxy - t["y1"], maxy - t["y0"]
        d["bx"], d["by"] = t["bx"] - minx, maxy - t["by"]
        d["rot"] = -t["rot"]
        sh.texts.append(d)
    if want_polys:
        for layer, rgb, pts, hidden in flat.polys:
            sh.polys.append((layer, rgb, [(x - minx, maxy - y) for x, y in pts], hidden))
            if layer not in sh.layers:
                lay = dxf.layers.get(layer)
                sh.layers[layer] = {"off": bool(lay and lay.off)}
        for lname, lay in dxf.layers.items():
            sh.layers.setdefault(lname, {"off": lay.off})
    return sh


def _layout_extents(flat):
    if flat.fx:
        r = (min(flat.fx), min(flat.fy), max(flat.fx), max(flat.fy))
        if r[2] > r[0] and r[3] > r[1]:
            return r
    r = robust_extent(flat.px, flat.py)
    if r is None:
        xs = [(t["x0"] + t["x1"]) / 2 for t in flat.texts]
        ys = [(t["y0"] + t["y1"]) / 2 for t in flat.texts]
        r = (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 1.0, 1.0)
    x0, y0, x1, y1 = r
    if x1 - x0 < 1e-6:
        x1 = x0 + 1.0
    if y1 - y0 < 1e-6:
        y1 = y0 + 1.0
    return (x0, y0, x1, y1)


class CadOptions:
    def __init__(self, d=None):
        d = d or {}
        self.sheet_source = d.get("sheet_source", "paper")       # paper | model | all
        self.exclude_layouts = d.get("exclude_layouts", "")
        self.frame_layer = d.get("frame_layer", "")
        self.split_block = d.get("split_block", "")
        self.viewports = bool(d.get("viewports", True))

    def sig(self):
        return (self.sheet_source, self.exclude_layouts, self.frame_layer,
                self.split_block, self.viewports)


def select_layouts(dxf, opts):
    out = []
    models = [l for l in dxf.layouts if l.is_model]
    papers = [l for l in dxf.layouts if not l.is_model]
    papers = [l for l in papers if not pat_match(opts.exclude_layouts, l.name) or
              not opts.exclude_layouts]
    if opts.exclude_layouts:
        papers = [l for l in dxf.layouts if not l.is_model
                  and not pat_match(opts.exclude_layouts, l.name)]
    papers = [l for l in papers if dxf.layer_entities(l)]
    if opts.sheet_source == "model":
        out = models
    elif opts.sheet_source == "all":
        out = models + papers
    else:
        # default: paper-space layouts that carry text / title-block inserts; many real DWGs keep everything
        # in model space and only have empty "Layout1" tabs (viewports only) - then use the model.
        with_text = [l for l in papers if any(e.type in ("TEXT", "MTEXT", "INSERT") for e in dxf.layer_entities(l))]
        out = with_text or models or papers
    return out


def iter_sheets(dxf, opts, want_geometry=False, only_key=None, cache=None):
    cache = cache if cache is not None else {}
    frame_re = pat_regex(opts.frame_layer)
    for layout in select_layouts(dxf, opts):
        if only_key is not None and not (only_key == layout.name
                                         or only_key.startswith(layout.name + "#")):
            continue
        flat = Flat(want_geometry, frame_re)
        flatten(dxf, dxf.layer_entities(layout), IDENT, None, None, [], flat)
        if opts.viewports and flat.viewports and not layout.is_model:
            _add_viewports(dxf, flat, _model_flat(dxf, cache, want_geometry), want_geometry)
        if opts.split_block:
            n = 0
            for ins in flat.inserts:
                if not pat_match(opts.split_block, ins["block"]):
                    continue
                n += 1
                sub = Flat(False)
                _do_insert(dxf, ins["ent"], ins["mat"], ins["layer"], None, [], sub, 0, False)
                r = robust_extent(sub.px, sub.py) if len(sub.px) < 60 else (
                    min(sub.px), min(sub.py), max(sub.px), max(sub.py))
                if (r is None or r[2] - r[0] < 1e-6 or r[3] - r[1] < 1e-6) and sub.texts:
                    # block without linework (e.g. attribute-only title block): use its text extents
                    xs = [t["x0"] for t in sub.texts] + [t["x1"] for t in sub.texts]
                    ys = [t["y0"] for t in sub.texts] + [t["y1"] for t in sub.texts]
                    pad_t = max((t.get("h") or 0) for t in sub.texts) or 1.0
                    r = (min(xs) - pad_t, min(ys) - pad_t, max(xs) + pad_t, max(ys) + pad_t)
                if r is None or r[2] - r[0] < 1e-6 or r[3] - r[1] < 1e-6:
                    continue
                key = "%s#%d" % (layout.name, n)
                if only_key is not None and only_key != key:
                    continue
                pad = 1e-6 * max(r[2] - r[0], r[3] - r[1])

                def inside(t, r=r, pad=pad):
                    cx, cy = (t["x0"] + t["x1"]) / 2, (t["y0"] + t["y1"]) / 2
                    return r[0] - pad <= cx <= r[2] + pad and r[1] - pad <= cy <= r[3] + pad
                yield _view_sheet(dxf, flat, layout, key,
                                  "%s / %s #%d" % (layout.name, ins["block"], n), r,
                                  want_geometry, inside)
            continue
        ext = _layout_extents(flat)
        yield _view_sheet(dxf, flat, layout, layout.name, layout.name, ext, want_geometry)


# ------------------------------------------------------------ DWG conversion
_TOOLS = os.path.join(
    getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "tools",
    "libredwg",
)


CONFIG_PATH = None   # set by app.py -> <app>/settings.json


def get_settings():
    import json
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}


def save_settings(d):
    import json
    s = get_settings()
    s.update(d)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=2)


def bundled_converter():
    """Path of the LibreDWG dwg2dxf shipped in tools/libredwg/<platform>/ (or None)."""
    if sys.platform.startswith("win"):
        cands = [os.path.join(_TOOLS, "win64", "dwg2dxf.exe")]
    else:
        cands = [os.path.join(_TOOLS, "linux64", "dwg2dxf"), os.path.join(_TOOLS, "local", "bin", "dwg2dxf")]
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def find_converter():
    """Return (kind, path) for an available DWG->DXF converter, or None.

    Order: DWG2DXF env var > path saved in settings.json > bundled LibreDWG (tools/libredwg) > dwg2dxf on PATH > ODA File Converter.
    """
    env = os.environ.get("DWG2DXF")
    if env and os.path.exists(env):
        return ("libredwg", env)
    custom = get_settings().get("dwg_converter_path")
    if custom and os.path.isfile(custom):
        return ("oda" if "odafileconverter" in os.path.basename(custom).lower() else "libredwg", custom)
    b = bundled_converter()
    if b:
        return ("libredwg", b)
    p = shutil.which("dwg2dxf")
    if p:
        return ("libredwg", p)
    oda = os.environ.get("ODA_CONVERTER")
    cands = [oda] if oda else []
    cands += [shutil.which("ODAFileConverter")]
    for base in (r"C:\Program Files\ODA", r"C:\Program Files (x86)\ODA"):
        if os.path.isdir(base):
            for d in os.listdir(base):
                cands.append(os.path.join(base, d, "ODAFileConverter.exe"))
    for c in cands:
        if c and os.path.exists(c):
            return ("oda", c)
    return None


def _run(cmd, **kw):
    """subprocess.run without a flashing console window on Windows; timeouts become DxfError."""
    if sys.platform.startswith("win"):
        kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    except subprocess.TimeoutExpired:
        raise DxfError("DWG conversion timed out (file too large or converter hung)")
    except OSError as e:
        raise DxfError("Cannot start the DWG converter (%s): %s" % (cmd[0], e))


def convert_dwg(path, cache_dir):
    """Convert a DWG file to ASCII DXF (cached). Returns the DXF path."""
    with open(path, "rb") as fh:
        magic = fh.read(6)
    if not magic.startswith(b"AC10") and not magic.startswith(b"MC0.") and not magic.startswith(b"AC1.") \
            and not magic.startswith(b"AC2"):
        raise DxfError("'%s' is not a valid DWG file (bad header)." % os.path.basename(path))
    st = os.stat(path)
    h = hashlib.sha1(("%s|%d|%d" % (os.path.abspath(path), st.st_size, int(st.st_mtime))).encode()).hexdigest()[:16]
    os.makedirs(cache_dir, exist_ok=True)
    out = os.path.join(cache_dir, h + ".dxf")
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return out
    conv = find_converter()
    if not conv:
        raise DxfError(
            "No DWG converter found. Install LibreDWG (free, open source: dwg2dxf) and put it "
            "on PATH (or set DWG2DXF=<full path>), or save the drawings as DXF.")
    kind, exe = conv
    if kind == "libredwg":
        tmpd = tempfile.mkdtemp(prefix="dwg_")
        try:
            src = os.path.join(tmpd, "in.dwg")
            shutil.copyfile(path, src)
            dst = os.path.join(tmpd, "out.dxf")
            r = _run([exe, "-y", "-o", dst, src], timeout=300, cwd=tmpd)
            if not os.path.exists(dst):
                # newer DWG versions: ask LibreDWG to write an older DXF dialect it supports
                r2 = _run([exe, "-y", "--as", "r2013", "-o", dst, src], timeout=300, cwd=tmpd)
                if not os.path.exists(dst):
                    r2 = _run([exe, "-y", src], timeout=300, cwd=tmpd)
                    alt = os.path.join(tmpd, "in.dxf")
                    if os.path.exists(alt):
                        dst = alt
                    else:
                        raise DxfError("dwg2dxf failed (the DWG may be a version LibreDWG cannot read; try ODA File "
                                       "Converter or save as DXF). %s" % ((r.stderr or r.stdout or r2.stderr or r2.stdout)[-300:]))
            shutil.copyfile(dst, out)
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)
    else:
        tin, tout = tempfile.mkdtemp(prefix="oda_in_"), tempfile.mkdtemp(prefix="oda_out_")
        try:
            name = os.path.basename(path)
            shutil.copyfile(path, os.path.join(tin, name))
            _run([exe, tin, tout, "ACAD2018", "DXF", "0", "1", name], timeout=600)
            res = os.path.join(tout, os.path.splitext(name)[0] + ".dxf")
            if not os.path.exists(res):
                raise DxfError("ODA File Converter failed to convert " + name)
            shutil.copyfile(res, out)
        finally:
            shutil.rmtree(tin, ignore_errors=True)
            shutil.rmtree(tout, ignore_errors=True)
    return out


_DXF_CACHE = {}


def load_dxf(path, cache_dir):
    """Parse a .dxf or .dwg (via converter) file. Cached in memory by mtime."""
    ext = os.path.splitext(path)[1].lower()
    real = path
    if ext == ".dwg":
        real = convert_dwg(path, cache_dir)
    st = os.stat(real)
    key = (os.path.abspath(real), st.st_size, int(st.st_mtime))
    if key in _DXF_CACHE:
        return _DXF_CACHE[key]
    with open(real, "rb") as fh:
        dxf = parse_dxf(fh.read())
    if len(_DXF_CACHE) > 4:
        _DXF_CACHE.pop(next(iter(_DXF_CACHE)))
    _DXF_CACHE[key] = dxf
    return dxf
