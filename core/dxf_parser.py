"""Dependency-free ASCII DXF reader (R12 .. R2018).

Reads only what a drawings-register tool needs: layers, blocks, entities
(geometry + text + INSERT/ATTRIB), layouts and viewports.
"""
import colorsys
import re


class DxfError(Exception):
    pass


# ---------------------------------------------------------------- colours
_ACI_BASE = {
    1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 255, 0), 4: (0, 255, 255),
    5: (0, 0, 255), 6: (255, 0, 255), 7: (255, 255, 255), 8: (128, 128, 128),
    9: (192, 192, 192),
}
_ACI_GRAY = {250: 0x33, 251: 0x50, 252: 0x69, 253: 0x82, 254: 0xBE, 255: 0xFF}
_VALUES = [1.0, 0.8, 0.6, 0.5, 0.3]


def aci_rgb(i):
    """AutoCAD colour index -> (r, g, b)."""
    if i in _ACI_BASE:
        return _ACI_BASE[i]
    if i in _ACI_GRAY:
        g = _ACI_GRAY[i]
        return (g, g, g)
    if 10 <= i <= 249:
        n = i - 10
        hue = (n // 10) * 15.0 / 360.0
        k = n % 10
        val = _VALUES[k // 2]
        sat = 1.0 if k % 2 == 0 else 0.5
        r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
        return (round(r * 255), round(g * 255), round(b * 255))
    return (255, 255, 255)


# ---------------------------------------------------------------- decoding
def _codepage(cp):
    cp = (cp or "").strip().lower()
    m = re.match(r"ansi_(\d+)$", cp)
    if m:
        return "cp" + m.group(1)
    table = {"dos850": "cp850", "dos437": "cp437", "dos720": "cp720",
             "dos864": "cp864", "iso8859-1": "latin-1", "iso8859-6": "iso8859-6",
             "utf-8": "utf-8", "utf8": "utf-8"}
    return table.get(cp, "cp1252")


def decode_dxf_bytes(raw):
    if raw[:18] == b"AutoCAD Binary DXF":
        raise DxfError("Binary DXF is not supported. Save/convert as ASCII DXF "
                       "(e.g. dwg2dxf without -b).")
    head = raw[:400000]
    m = re.search(rb"\$ACADVER\s*\r?\n\s*1\s*\r?\n\s*(AC\d+)", head)
    ver = m.group(1).decode() if m else "AC1009"
    if ver >= "AC1021":
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("cp1252", errors="replace")
    m = re.search(rb"\$DWGCODEPAGE\s*\r?\n\s*3\s*\r?\n\s*([^\r\n]+)", head)
    enc = _codepage(m.group(1).decode("ascii", "ignore")) if m else "cp1252"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("cp1252", errors="replace")


def clean_text(s):
    """Decode DXF/AutoCAD text escapes (%%d, \\U+XXXX, MTEXT formatting)."""
    if not s:
        return ""
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace("%%d", "\u00b0").replace("%%D", "\u00b0")
    s = s.replace("%%p", "\u00b1").replace("%%P", "\u00b1")
    s = s.replace("%%c", "\u00d8").replace("%%C", "\u00d8")
    s = re.sub(r"%%[uUoO]", "", s)
    s = re.sub(r"%%(\d{3})", lambda m: chr(int(m.group(1))), s)
    return s


def clean_mtext(s):
    """Strip MTEXT formatting codes; paragraph breaks become newlines."""
    s = clean_text(s)
    s = s.replace("\\\\", "\x00BS\x00").replace("\\{", "\x00LB\x00").replace("\\}", "\x00RB\x00")
    s = re.sub(r"\\[Pp]", "\n", s)
    s = s.replace("\\~", " ")
    s = re.sub(r"\\S([^;^/#]*)[/#^]([^;]*);", r"\1/\2", s)
    s = re.sub(r"\\[fFHhCcTtQqWwAaLlOoKk][^;\\]*;", "", s)
    s = re.sub(r"\\[LlOoKk]", "", s)
    s = s.replace("{", "").replace("}", "")
    s = s.replace("\x00BS\x00", "\\").replace("\x00LB\x00", "{").replace("\x00RB\x00", "}")
    return s


# ---------------------------------------------------------------- model
class Ent:
    __slots__ = ("type", "tags", "d", "attribs", "verts")

    def __init__(self, etype, tags):
        self.type = etype
        self.tags = tags
        d = {}
        for c, v in tags:
            if c not in d:
                d[c] = v
        self.d = d
        self.attribs = []
        self.verts = []

    def f(self, code, default=0.0):
        try:
            return float(self.d[code])
        except (KeyError, ValueError):
            return default

    def i(self, code, default=0):
        try:
            return int(float(self.d[code]))
        except (KeyError, ValueError):
            return default

    def s(self, code, default=""):
        return self.d.get(code, default)

    def all(self, code):
        return [v for c, v in self.tags if c == code]


class Layer:
    def __init__(self, name, aci=7, rgb=None, off=False):
        self.name, self.aci, self.rgb, self.off = name, aci, rgb, off


class Layout:
    def __init__(self, name, block, tab=0, is_model=False, paper_w=0.0, paper_h=0.0):
        self.name, self.block, self.tab = name, block, tab
        self.is_model = is_model
        self.paper_w, self.paper_h = paper_w, paper_h


class Dxf:
    def __init__(self):
        self.header = {}
        self.layers = {}
        self.blocks = {}          # name -> (base_xy, [Ent])
        self.blocks_lower = {}
        self.entities = []        # ENTITIES section (model + active paper)
        self.layouts = []
        self.insunits = 0
        self.dimscale = 1.0
        self.version = ""

    def block(self, name):
        b = self.blocks.get(name)
        if b is None:
            b = self.blocks.get(self.blocks_lower.get(name.lower(), ""))
        return b

    def layer_entities(self, layout):
        if layout.is_model:
            ents = [e for e in self.entities if e.i(67, 0) != 1]
            b = self.block("*Model_Space")
            return ents + (b[1] if b else [])
        b = self.block(layout.block)
        ents = list(b[1]) if b else []
        if layout.block.lower() == "*paper_space":
            ents += [e for e in self.entities if e.i(67, 0) == 1]
        return ents


def _tags(text):
    lines = text.split("\n")
    out = []
    n = len(lines) - 1
    i = 0
    while i < n:
        try:
            c = int(lines[i].strip())
        except ValueError:
            i += 1
            continue
        out.append((c, lines[i + 1].rstrip("\r")))
        i += 2
    return out


def _records(tags):
    recs = []
    cur = None
    for t in tags:
        if t[0] == 0:
            cur = [t]
            recs.append(cur)
        elif cur is not None:
            cur.append(t)
    return recs


def _build_entities(records):
    ents = []
    parent = None
    for rec in records:
        t = rec[0][1].strip().upper()
        if t == "SEQEND":
            parent = None
            continue
        e = Ent(t, rec[1:])
        if t == "ATTRIB" and parent is not None and parent.type == "INSERT":
            parent.attribs.append(e)
            continue
        if t == "VERTEX" and parent is not None and parent.type == "POLYLINE":
            parent.verts.append(e)
            continue
        ents.append(e)
        parent = e if t in ("INSERT", "POLYLINE") else None
    return ents


def parse_dxf(raw):
    text = decode_dxf_bytes(raw)
    tags = _tags(text)
    if not tags:
        raise DxfError("Empty or invalid DXF file")
    dxf = Dxf()
    sections = {}
    i, n = 0, len(tags)
    while i < n:
        if tags[i] == (0, "SECTION") and i + 1 < n and tags[i + 1][0] == 2:
            name = tags[i + 1][1].strip().upper()
            j = i + 2
            start = j
            while j < n and not (tags[j][0] == 0 and tags[j][1].strip() == "ENDSEC"):
                j += 1
            sections[name] = tags[start:j]
            i = j
        i += 1
    if "ENTITIES" not in sections and "BLOCKS" not in sections:
        raise DxfError("DXF has no ENTITIES/BLOCKS section")

    # HEADER
    hdr = sections.get("HEADER", [])
    var = None
    for c, v in hdr:
        if c == 9:
            var = v.strip()
        elif var and var not in dxf.header:
            dxf.header[var] = v.strip()
    dxf.version = dxf.header.get("$ACADVER", "")
    try:
        dxf.insunits = int(dxf.header.get("$INSUNITS", 0))
    except ValueError:
        pass
    try:
        dxf.dimscale = float(dxf.header.get("$DIMSCALE", 1.0))
    except ValueError:
        pass

    # TABLES
    brec = {}
    for rec in _records(sections.get("TABLES", [])):
        t = rec[0][1].strip().upper()
        if t == "LAYER":
            e = Ent(t, rec[1:])
            name = e.s(2).strip()
            col = e.i(62, 7)
            lay = Layer(name, abs(col) or 7, None, off=(col < 0 or bool(e.i(70, 0) & 1)))
            if 420 in e.d:
                v = e.i(420, 0)
                lay.rgb = ((v >> 16) & 255, (v >> 8) & 255, v & 255)
            dxf.layers[name] = lay
        elif t == "BLOCK_RECORD":
            e = Ent(t, rec[1:])
            h = e.s(5) or e.s(105)
            if h:
                brec[h.strip().upper()] = e.s(2).strip()

    # BLOCKS
    cur_name, cur_base, cur_recs = None, (0.0, 0.0), []
    for rec in _records(sections.get("BLOCKS", [])):
        t = rec[0][1].strip().upper()
        if t == "BLOCK":
            e = Ent(t, rec[1:])
            cur_name = e.s(2).strip() or e.s(3).strip()
            cur_base = (e.f(10), e.f(20))
            cur_recs = []
        elif t == "ENDBLK":
            if cur_name is not None:
                dxf.blocks[cur_name] = (cur_base, _build_entities(cur_recs))
                dxf.blocks_lower[cur_name.lower()] = cur_name
            cur_name = None
        elif cur_name is not None:
            cur_recs.append(rec)

    # ENTITIES
    dxf.entities = _build_entities(_records(sections.get("ENTITIES", [])))

    # OBJECTS -> layouts
    layouts = []
    for rec in _records(sections.get("OBJECTS", [])):
        if rec[0][1].strip().upper() != "LAYOUT":
            continue
        e = Ent("LAYOUT", rec[1:])
        # group 1 appears twice: page-setup name (AcDbPlotSettings), then the layout
        # name inside the AcDbLayout subclass -> take the one after "100 AcDbLayout"
        seen, name = False, ""
        for c, v in e.tags:
            if c == 100 and v.strip() == "AcDbLayout":
                seen = True
            elif c == 1 and seen:
                name = v.strip()
                break
        if not name:
            vals = [v.strip() for v in e.all(1) if v.strip()]
            name = vals[-1] if vals else ""
        if not name:
            continue
        handles = e.all(330)
        blk = brec.get(handles[-1].strip().upper(), "") if handles else ""
        tab = e.i(71, 0)
        pw, ph = e.f(44), e.f(45)
        if e.i(72, 1) == 0:  # inches
            pw, ph = pw * 25.4, ph * 25.4
        layouts.append(Layout(name, blk, tab, is_model=(name.lower() == "model"
                                                         or blk.lower() == "*model_space"),
                              paper_w=pw, paper_h=ph))
    layouts.sort(key=lambda l: (not l.is_model, l.tab))
    papers = [l for l in layouts if not l.is_model]
    for k, l in enumerate(papers):
        if not l.block or dxf.block(l.block) is None and l.block.lower() != "*paper_space":
            l.block = "*Paper_Space" if k == 0 else "*Paper_Space%d" % (k - 1)
    if not any(l.is_model for l in layouts):
        layouts.insert(0, Layout("Model", "*Model_Space", 0, True))
    if not papers:
        has_ps = any(e.i(67, 0) == 1 for e in dxf.entities) or any(
            k.lower().startswith("*paper_space") for k in dxf.blocks)
        if has_ps:
            names = sorted(k for k in dxf.blocks if k.lower().startswith("*paper_space"))
            if not names or any(e.i(67, 0) == 1 for e in dxf.entities):
                names = ["*Paper_Space"] + [k for k in names if k.lower() != "*paper_space"]
            for k, b in enumerate(names):
                layouts.append(Layout("Layout%d" % (k + 1) if len(names) > 1 else "Layout1",
                                      b, k + 1))
    dxf.layouts = layouts
    return dxf
