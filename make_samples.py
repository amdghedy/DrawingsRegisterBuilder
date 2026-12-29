#!/usr/bin/env python3
"""Generate sample PDF (with layers) and DXF (title-block attributes) drawings.

    python make_samples.py [output_dir]

Writes  <output_dir>/pdf/*.pdf  and  <output_dir>/cad/*.dxf  used by the demo/tests.
"""
import math
import os
import sys

# ===================================================================== DXF writer


class Dxf:
    def __init__(self):
        self._h = 0x200
        self.layers = {}
        self.blocks = []          # list of (name, handle, br_handle, tags)
        self.model = []
        self.paper_active = []    # entities of the first paper layout (in ENTITIES, 67=1)
        self.layouts = []         # dicts

    def h(self):
        self._h += 1
        return "%X" % self._h

    def layer(self, name, aci=7):
        self.layers[name] = aci

    # ---- entity constructors -> tag lists
    def _e(self, typ, layer, extra, paper=False):
        t = [(0, typ), (5, self.h()), (8, layer)]
        if paper:
            t.append((67, 1))
        return t + extra

    def line(self, layer, x1, y1, x2, y2, paper=False):
        return self._e("LINE", layer, [(10, x1), (20, y1), (30, 0), (11, x2), (21, y2), (31, 0)], paper)

    def poly(self, layer, pts, closed=False, bulges=None, paper=False):
        ex = [(90, len(pts)), (70, 1 if closed else 0)]
        for i, (x, y) in enumerate(pts):
            ex += [(10, x), (20, y)]
            if bulges and bulges[i]:
                ex.append((42, bulges[i]))
        return self._e("LWPOLYLINE", layer, [(100, "AcDbPolyline")] + ex, paper)

    def rect(self, layer, x0, y0, x1, y1, paper=False):
        return self.poly(layer, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True, None, paper)

    def circle(self, layer, cx, cy, r, paper=False):
        return self._e("CIRCLE", layer, [(10, cx), (20, cy), (30, 0), (40, r)], paper)

    def arc(self, layer, cx, cy, r, a1, a2, paper=False):
        return self._e("ARC", layer, [(10, cx), (20, cy), (30, 0), (40, r), (50, a1), (51, a2)], paper)

    def text(self, layer, x, y, h, s, rot=0, ha=0, va=0, paper=False):
        ex = [(10, x), (20, y), (30, 0), (40, h), (1, s), (50, rot), (7, "STANDARD")]
        if ha or va:
            ex += [(72, ha), (11, x), (21, y), (31, 0)]
            ex += [(73, va)]
        return self._e("TEXT", layer, ex, paper)

    def mtext(self, layer, x, y, h, s, ap=1, paper=False):
        return self._e("MTEXT", layer, [(100, "AcDbMText"), (10, x), (20, y), (30, 0), (40, h),
                                        (41, 100), (71, ap), (1, s)], paper)

    def attdef(self, layer, tag, default, x, y, h):
        return self._e("ATTDEF", layer, [(10, x), (20, y), (30, 0), (40, h), (1, default),
                                         (3, tag), (2, tag), (70, 0)])

    def insert(self, layer, name, x, y, sx=1, sy=1, rot=0, attribs=(), paper=False):
        ex = [(2, name), (10, x), (20, y), (30, 0), (41, sx), (42, sy), (43, 1), (50, rot)]
        if attribs:
            ex = [(66, 1)] + ex
        t = self._e("INSERT", layer, ex, paper)
        for tag, val, ax, ay, ah, alayer in attribs:
            t += [(0, "ATTRIB"), (5, self.h()), (8, alayer)]
            if paper:
                t.append((67, 1))
            t += [(10, ax), (20, ay), (30, 0), (40, ah), (1, val), (2, tag), (70, 0), (50, rot)]
        if attribs:
            t += [(0, "SEQEND"), (5, self.h()), (8, layer)]
        return t

    def viewport(self, cx, cy, w, h, vcx, vcy, vh, vid=2):
        t = [(0, "VIEWPORT"), (5, self.h()), (8, "VPORTS"), (67, 1), (100, "AcDbViewport"),
             (10, cx), (20, cy), (30, 0), (40, w), (41, h), (68, 1), (69, vid),
             (12, vcx), (22, vcy), (45, vh), (51, 0)]
        return t

    def add_block(self, name, ents, base=(0, 0)):
        self.blocks.append((name, self.h(), self.h(), ents, base))

    def add_layout(self, name, tab, paper_w, paper_h, ents, active=False):
        self.layouts.append({"name": name, "tab": tab, "w": paper_w, "h": paper_h,
                             "ents": ents, "active": active, "br": self.h(), "obj": self.h()})

    # ---- serialise
    def dumps(self):
        o = []

        def w(c, v):
            o.append("%3d\n%s" % (c, v))

        def sec(name):
            w(0, "SECTION")
            w(2, name)

        def end():
            w(0, "ENDSEC")

        def emit(tags):
            for c, v in tags:
                if isinstance(v, float):
                    v = repr(round(v, 6))
                w(c, v)

        sec("HEADER")
        w(9, "$ACADVER"); w(1, "AC1015")
        w(9, "$DWGCODEPAGE"); w(3, "ANSI_1252")
        w(9, "$INSUNITS"); w(70, 4)
        end()
        # tables
        model_br, paper_br = self.h(), self.h()
        sec("TABLES")
        w(0, "TABLE"); w(2, "LAYER"); w(5, self.h()); w(70, len(self.layers) + 1)
        for nm, aci in [("0", 7)] + list(self.layers.items()):
            w(0, "LAYER"); w(5, self.h()); w(100, "AcDbSymbolTableRecord"); w(100, "AcDbLayerTableRecord")
            w(2, nm); w(70, 0); w(62, aci); w(6, "CONTINUOUS")
        w(0, "ENDTAB")
        w(0, "TABLE"); w(2, "BLOCK_RECORD"); w(5, self.h()); w(70, 0)
        brs = [("*Model_Space", model_br), ("*Paper_Space", paper_br)]
        pnames = {}
        # first layout -> *Paper_Space, others -> *Paper_Space0, 1...
        for i, l in enumerate(self.layouts):
            pn = "*Paper_Space" if i == 0 else "*Paper_Space%d" % (i - 1)
            pnames[l["name"]] = pn
            if i > 0:
                brs.append((pn, l["br"]))
            else:
                brs[1] = (pn, l["br"])
        for b in self.blocks:
            brs.append((b[0], b[2]))
        for nm, hh in brs:
            w(0, "BLOCK_RECORD"); w(5, hh); w(100, "AcDbSymbolTableRecord")
            w(100, "AcDbBlockTableRecord"); w(2, nm)
        w(0, "ENDTAB")
        end()
        # blocks
        sec("BLOCKS")

        def blk(name, hh, ents, base=(0, 0)):
            w(0, "BLOCK"); w(5, self.h()); w(8, "0"); w(100, "AcDbEntity"); w(100, "AcDbBlockBegin")
            w(2, name); w(70, 0); w(10, base[0]); w(20, base[1]); w(30, 0); w(3, name)
            for e in ents:
                emit(e)
            w(0, "ENDBLK"); w(5, self.h()); w(8, "0")
        blk("*Model_Space", model_br, [])
        for i, l in enumerate(self.layouts):
            if l["active"] or i == 0:
                blk(pnames[l["name"]], l["br"], [])
            else:
                blk(pnames[l["name"]], l["br"], l["ents"])
        for nm, hh, br, ents, base in self.blocks:
            blk(nm, br, ents, base)
        end()
        sec("ENTITIES")
        for e in self.model:
            emit(e)
        for i, l in enumerate(self.layouts):
            if l["active"] or i == 0:
                for e in l["ents"]:
                    emit(e)
        end()
        sec("OBJECTS")
        w(0, "DICTIONARY"); w(5, self.h()); w(100, "AcDbDictionary")
        for l in self.layouts:
            w(3, l["name"]); w(350, l["obj"])
        # model layout
        for nm, tab, br, ww, hh in [("Model", 0, model_br, 0, 0)] + [
                (l["name"], l["tab"], l["br"], l["w"], l["h"]) for l in self.layouts]:
            w(0, "LAYOUT"); w(5, self.h()); w(100, "AcDbPlotSettings"); w(1, "")
            w(44, ww); w(45, hh); w(72, 1)
            w(100, "AcDbLayout"); w(1, nm); w(70, 1); w(71, tab); w(330, br)
        end()
        w(0, "EOF")
        return "\n".join(o) + "\n"


def tb_block(d, name, w=180.0, h=60.0):
    """Title block: ATTDEFs + border lines + labels. Origin = lower-left corner."""
    e = []
    e.append(d.rect("TB-LINE", 0, 0, w, h))
    e.append(d.line("TB-LINE", 0, 20, w, 20))
    e.append(d.line("TB-LINE", 120, 0, 120, h))
    e.append(d.line("TB-LINE", 150, 20, 150, 45))
    e.append(d.line("TB-LINE", 0, 45, w, 45))
    e.append(d.line("TB-LINE", 40, 0, 40, 20))
    e.append(d.line("TB-LINE", 80, 0, 80, 20))
    for s, x, y in [("PROJECT", 2, 52), ("TITLE", 2, 41), ("DWG NO.", 122, 16), ("REV", 152, 41),
                    ("SCALE", 2, 16), ("DATE", 42, 16), ("DRAWN", 82, 16)]:
        e.append(d.text("TB-LABEL", x, y, 2.0, s))
    e.append(d.attdef("TB-ATTR", "PROJECT", "PROJECT NAME", 3, 48, 4))
    e.append(d.attdef("TB-ATTR", "TITLE", "DRAWING TITLE", 3, 28, 5))
    e.append(d.attdef("TB-ATTR", "DWG_NO", "DWG-000", 123, 6, 4.5))
    e.append(d.attdef("TB-ATTR", "REV", "A", 156, 30, 5))
    e.append(d.attdef("TB-ATTR", "SCALE", "1:100", 3, 6, 4))
    e.append(d.attdef("TB-ATTR", "DATE", "01/01/2026", 43, 6, 3.5))
    d.add_block(name, e)


def tb_insert(d, name, x, y, vals, paper=True):
    at = [("PROJECT", vals["project"], x + 3, y + 48, 4, "TB-ATTR"),
          ("TITLE", vals["title"], x + 3, y + 28, 5, "TB-ATTR"),
          ("DWG_NO", vals["number"], x + 123, y + 6, 4.5, "TB-ATTR"),
          ("REV", vals["rev"], x + 156, y + 30, 5, "TB-ATTR"),
          ("SCALE", vals["scale"], x + 3, y + 6, 4, "TB-ATTR"),
          ("DATE", vals["date"], x + 43, y + 6, 3.5, "TB-ATTR")]
    return d.insert("TB-INSERT", name, x, y, attribs=at, paper=paper)


def sample_model(d):
    """Some model-space geometry (plan-like) in metres*1000 (mm)."""
    m = d.model
    for k in range(6):
        m.append(d.line("A-WALL", 0, k * 3000, 20000, k * 3000))
    for k in range(9):
        m.append(d.line("A-WALL", k * 2500, 0, k * 2500, 15000))
    m.append(d.poly("A-GRID", [(1000, 1000), (9000, 1000), (9000, 6000), (5000, 6000), (5000, 9000)],
                    False, [0, 0.5, 0, -0.4, 0]))
    m.append(d.circle("A-COL", 12000, 7000, 1500))
    m.append(d.arc("A-DOOR", 3000, 3000, 900, 0, 90))
    m.append(d.text("A-ANNO", 2000, 12000, 250, "LEVEL 1 FLOOR PLAN"))
    m.append(d.mtext("A-ANNO", 14000, 12000, 200, "NOTE 1\\PALL DIMENSIONS IN MM"))


def sheet_frame(d, W, H, paper=True):
    return [d.rect("BORDER", 0, 0, W, H, paper), d.rect("BORDER", 10, 10, W - 10, H - 10, paper)]


def make_cad(out):
    os.makedirs(out, exist_ok=True)
    # --------------------------------------------------------------- 1. A1 sheet, block attributes
    d = Dxf()
    for n, c in [("BORDER", 7), ("A-WALL", 1), ("A-GRID", 3), ("A-COL", 5), ("A-DOOR", 6),
                 ("A-ANNO", 2), ("TB-LINE", 7), ("TB-LABEL", 8), ("TB-ATTR", 2), ("TB-INSERT", 7),
                 ("VPORTS", 8)]:
        d.layer(n, c)
    tb_block(d, "TB_A1")
    sample_model(d)
    W, H = 841.0, 594.0
    ents = sheet_frame(d, W, H)
    ents.append(d.viewport(300, 330, 560, 400, 10000, 7500, 400 * 50.0))
    ents.append(tb_insert(d, "TB_A1", W - 10 - 180, 10, dict(
        project="CAIRO TOWER", title="LEVEL 1 FLOOR PLAN", number="CT-ARC-DWG-0101", rev="B",
        scale="1:50", date="12/03/2026")))
    d.add_layout("A1 Floor Plan", 1, W, H, ents, active=True)
    open(os.path.join(out, "A1_FloorPlan_blockattr.dxf"), "w", newline="").write(d.dumps())

    # --------------------------------------------------------------- 2. three layouts (A3), same block
    d = Dxf()
    for n, c in [("BORDER", 7), ("A-WALL", 1), ("A-GRID", 3), ("A-COL", 5), ("A-DOOR", 6), ("A-ANNO", 2),
                 ("TB-LINE", 7), ("TB-LABEL", 8), ("TB-ATTR", 2), ("TB-INSERT", 7), ("VPORTS", 8)]:
        d.layer(n, c)
    tb_block(d, "TB_A3")
    sample_model(d)
    W, H = 420.0, 297.0
    data = [("CT-STR-DWG-0201", "FOUNDATION PLAN", "0", "1:100"),
            ("CT-STR-DWG-0202", "GROUND FLOOR SLAB PLAN", "A", "1:100"),
            ("CT-STR-DWG-0203", "COLUMN SCHEDULE & DETAILS", "C", "1:25")]
    for i, (no, ti, rev, sc) in enumerate(data):
        ents = sheet_frame(d, W, H)
        ents.append(d.viewport(150, 170, 270, 190, 10000, 7500, 190 * 100.0, vid=2))
        ents.append(tb_insert(d, "TB_A3", W - 10 - 180, 10, dict(
            project="CAIRO TOWER", title=ti, number=no, rev=rev, scale=sc, date="0%d/04/2026" % (i + 1))))
        d.add_layout("STR-%02d" % (i + 1), i + 1, W, H, ents, active=(i == 0))
    d.add_layout("Spare (empty)", 4, W, H, [], active=False)
    open(os.path.join(out, "Structural_Set_3layouts.dxf"), "w", newline="").write(d.dumps())

    # --------------------------------------------------------------- 3. plain text title block (no attributes)
    d = Dxf()
    for n, c in [("BORDER", 7), ("TB-LINE", 7), ("TB-TITLE", 2), ("TB-NUMBER", 3), ("TB-REV", 1),
                 ("TB-PRJ", 4), ("TB-DISC", 5), ("TB-SEQ", 6), ("TB-TYPE", 8), ("A-ANNO", 7)]:
        d.layer(n, c)
    W, H = 420.0, 297.0
    ents = sheet_frame(d, W, H)
    x0, y0 = W - 10 - 180, 10
    ents += [d.rect("TB-LINE", x0, y0, x0 + 180, y0 + 60), d.line("TB-LINE", x0, y0 + 20, x0 + 180, y0 + 20),
             d.line("TB-LINE", x0 + 120, y0, x0 + 120, y0 + 60)]
    ents.append(d.text("TB-TITLE", x0 + 4, y0 + 30, 5, "WATER SUPPLY LAYOUT"))
    ents.append(d.text("TB-TITLE", x0 + 4, y0 + 24, 3, "(ZONE B)"))
    ents.append(d.text("TB-NUMBER", x0 + 124, y0 + 6, 4.5, "NOT-USED-0000"))
    ents.append(d.text("TB-REV", x0 + 150, y0 + 40, 5, "C"))
    # ISO number assembled from four cells (project - discipline - type - sequence)
    for k, (lay, s) in enumerate([("TB-PRJ", "PRJ01"), ("TB-DISC", "MEC"), ("TB-TYPE", "DR"), ("TB-SEQ", "0105")]):
        ents.append(d.text(lay, x0 + 4 + k * 30, y0 + 6, 4, s))
    ents.append(d.text("A-ANNO", 40, 250, 6, "SCALE 1:200"))
    ents = [e if (67, 1) in e else e[:3] + [(67, 1)] + e[3:] for e in ents]
    d.add_layout("Layout1", 1, W, H, ents, active=True)
    open(os.path.join(out, "Plain_TextTitleBlock_ISO_cells.dxf"), "w", newline="").write(d.dumps())

    # --------------------------------------------------------------- 4. two title blocks in model space
    d = Dxf()
    for n, c in [("BORDER", 7), ("TB-LINE", 7), ("TB-LABEL", 8), ("TB-ATTR", 2), ("TB-INSERT", 7), ("A-ANNO", 7)]:
        d.layer(n, c)
    tb_block(d, "TITLEBLOCK_A3")
    W, H = 420.0, 297.0
    for i, (no, ti) in enumerate([("CT-ELE-DWG-0301", "LIGHTING LAYOUT - GROUND FLOOR"),
                                  ("CT-ELE-DWG-0302", "LIGHTING LAYOUT - FIRST FLOOR")]):
        ox = i * (W + 100)
        d.model += [d.rect("BORDER", ox, 0, ox + W, H), d.rect("BORDER", ox + 10, 10, ox + W - 10, H - 10)]
        d.model.append(tb_insert(d, "TITLEBLOCK_A3", ox + W - 10 - 180, 10, dict(
            project="CAIRO TOWER", title=ti, number=no, rev=str(i), scale="1:100", date="15/05/2026"), paper=False))
        d.model.append(d.text("A-ANNO", ox + 40, 200, 8, "DRAWING AREA %d" % (i + 1)))
    open(os.path.join(out, "Model_TwoSheets_split.dxf"), "w", newline="").write(d.dumps())


# ===================================================================== PDF writer


def _esc(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class Pdf:
    def __init__(self):
        self.pages = []
        self.layers = []

    def page(self, w, h):
        p = {"w": w, "h": h, "ops": [], "cur": None}
        self.pages.append(p)
        return p

    def layer(self, p, name):
        if name is None:
            self._end(p)
            return
        if name not in self.layers:
            self.layers.append(name)
        self._end(p)
        p["ops"].append("/OC /Lyr%d BDC" % self.layers.index(name))
        p["cur"] = name

    def _end(self, p):
        if p["cur"] is not None:
            p["ops"].append("EMC")
            p["cur"] = None

    def text(self, p, x, y, size, s, layer=None, font="F1"):
        if not s:
            return
        self.layer(p, layer)
        p["ops"].append("BT /%s %s Tf %.2f %.2f Td (%s) Tj ET" % (font, size, x, y, _esc(s)))

    def rect(self, p, x, y, w, h, layer=None, lw=0.5):
        self.layer(p, layer)
        p["ops"].append("%s w %.2f %.2f %.2f %.2f re S" % (lw, x, y, w, h))

    def line(self, p, x1, y1, x2, y2, layer=None, lw=0.5):
        self.layer(p, layer)
        p["ops"].append("%s w %.2f %.2f m %.2f %.2f l S" % (lw, x1, y1, x2, y2))

    def save(self, path):
        objs = []

        def add(b):
            objs.append(b)
            return len(objs)
        cat = add(None)
        pages_id = add(None)
        font1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        font2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
        ocg_ids = [add(("<< /Type /OCG /Name (%s) >>" % _esc(n)).encode()) for n in self.layers]
        props = " ".join("/Lyr%d %d 0 R" % (i, o) for i, o in enumerate(ocg_ids))
        page_ids = []
        for p in self.pages:
            self._end(p)
            data = "\n".join(p["ops"]).encode("latin-1")
            c = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
            pg = add(("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] /Contents %d 0 R "
                      "/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> /Properties << %s >> >> >>"
                      % (pages_id, p["w"], p["h"], c, font1, font2, props)).encode())
            page_ids.append(pg)
        objs[pages_id - 1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (
            " ".join("%d 0 R" % i for i in page_ids), len(page_ids))).encode()
        oc = ""
        if ocg_ids:
            refs = " ".join("%d 0 R" % i for i in ocg_ids)
            oc = "/OCProperties << /OCGs [%s] /D << /Order [%s] /ON [%s] >> >>" % (refs, refs, refs)
        objs[cat - 1] = ("<< /Type /Catalog /Pages %d 0 R %s >>" % (pages_id, oc)).encode()
        out = bytearray(b"%PDF-1.7\n")
        offs = []
        for i, b in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + b + b"\nendobj\n"
        xr = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, xr)
        open(path, "wb").write(bytes(out))


def pdf_sheet(pdf, w, h, no, title, rev, scale, date, project="CAIRO TOWER", layered=True, extra=True):
    p = pdf.page(w, h)
    L = (lambda n: n) if layered else (lambda n: None)
    m = 28
    pdf.rect(p, 0.5 * m, 0.5 * m, w - m, h - m, L("BORDER"), 1.0)
    pdf.rect(p, m, m, w - 2 * m, h - 2 * m, L("BORDER"), 2.0)
    bw, bh = 510.0, 170.0                       # title block (pt)
    x0, y0 = w - m - bw, m
    pdf.rect(p, x0, y0, bw, bh, L("TB-LINES"), 1.0)
    pdf.line(p, x0, y0 + 57, x0 + bw, y0 + 57, L("TB-LINES"))
    pdf.line(p, x0 + 340, y0, x0 + 340, y0 + bh, L("TB-LINES"))
    pdf.line(p, x0 + 425, y0 + 57, x0 + 425, y0 + 128, L("TB-LINES"))
    pdf.line(p, x0, y0 + 128, x0 + bw, y0 + 128, L("TB-LINES"))
    for s, dx, dy in [("PROJECT", 6, 160), ("TITLE", 6, 120), ("DRAWING NO.", 346, 49),
                      ("REV", 431, 120), ("SCALE", 6, 49), ("DATE", 120, 49)]:
        pdf.text(p, x0 + dx, y0 + dy, 6, s, L("TB-LABELS"))
    pdf.text(p, x0 + 8, y0 + 142, 12, project, L("A-PROJECT"), "F2")
    pdf.text(p, x0 + 8, y0 + 90, 15, title, L("A-TITLE"), "F2")
    pdf.text(p, x0 + 350, y0 + 18, 14, no, L("A-DWGNO"), "F2")
    pdf.text(p, x0 + 436, y0 + 85, 20, rev, L("A-REV"), "F2")
    pdf.text(p, x0 + 8, y0 + 18, 12, scale, L("A-SCALE"))
    pdf.text(p, x0 + 122, y0 + 18, 10, date, L("A-DATE"))
    if extra:
        pdf.text(p, 80, h - 90, 24, "GENERAL ARRANGEMENT", L("A-ANNO"))
        pdf.text(p, 80, h - 130, 12, "NOTE: DO NOT SCALE FROM THIS DRAWING", L("A-ANNO"))
        pdf.line(p, 80, h - 200, w - 100, h - 600, L("A-GEOM"), 1.5)
        pdf.rect(p, 200, 300, 400, 250, L("A-GEOM"), 1.0)
    return p


def make_pdf(out):
    os.makedirs(out, exist_ok=True)
    A3 = (1190.55, 841.89)
    A1 = (2383.94, 1683.78)
    rows = [("CT-ARC-DWG-0101", "LEVEL 1 FLOOR PLAN", "B", "1:50", "12/03/2026"),
            ("CT-ARC-DWG-0102", "LEVEL 2 FLOOR PLAN", "A", "1:50", "13/03/2026"),
            ("CT-ARC-DWG-0201", "NORTH & SOUTH ELEVATIONS", "C", "1:100", "20/03/2026"),
            ("CT-ARC-DWG-0301", "BUILDING SECTIONS A-A, B-B", "0", "1:100", "02/04/2026"),
            ("CT-STR-DWG-0101", "FOUNDATION LAYOUT (REV. NOTES)", "D", "1:75", "09/04/2026")]
    for i, r in enumerate(rows):
        pdf = Pdf()
        pdf_sheet(pdf, *A3, *r)
        pdf.save(os.path.join(out, "PDF_A3_layers_%02d.pdf" % (i + 1)))
    pdf = Pdf()
    pdf_sheet(pdf, *A1, "CT-ARC-DWG-0001", "SITE PLAN", "A", "1:500", "01/03/2026")
    pdf.save(os.path.join(out, "PDF_A1_layers_SitePlan.pdf"))
    pdf = Pdf()
    for k in range(3):
        pdf_sheet(pdf, *A3, "CT-MEP-DWG-010%d" % (k + 1), "MECHANICAL SERVICES LAYOUT %d" % (k + 1), "A",
                  "1:100", "05/05/2026")
    pdf.save(os.path.join(out, "PDF_multipage_3sheets.pdf"))
    # no layers -> only X/Y region mapping works; ISO number in four cells
    pdf = Pdf()
    p = pdf_sheet(pdf, *A3, "", "", "", "1:200", "10/06/2026", layered=False, extra=False)
    w, h = A3
    x0, y0 = w - 28 - 510, 28
    pdf.text(p, x0 + 350, y0 + 18, 14, "", None)
    for k, s in enumerate(["PRJ01", "MEC", "DR", "0105"]):
        pdf.text(p, x0 + 310 + k * 56, y0 + 30, 12, s, None)
    pdf.text(p, x0 + 8, y0 + 90, 15, "PLUMBING RISER DIAGRAM", None, "F2")
    pdf.save(os.path.join(out, "PDF_nolayers_ISO_cells.pdf"))


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
    make_cad(os.path.join(out, "cad"))
    make_pdf(os.path.join(out, "pdf"))
    print("samples written to", out)
