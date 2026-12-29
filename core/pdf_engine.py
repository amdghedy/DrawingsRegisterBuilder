"""PDF engine: text runs with their PDF layer (optional content group) + rendering.

* pdfminer.six  -> text positions and the layer (OCG) every glyph belongs to
* pypdfium2     -> page rendering (PNG)
"""
import math
import os
import threading

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdffont import PDFUnicodeNotDefined
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import resolve1
from pdfminer.psparser import PSLiteral
from pdfminer.utils import MATRIX_IDENTITY, decode_text

_PDFIUM_LOCK = threading.Lock()


def _ocg_name(obj, depth=0):
    obj = resolve1(obj)
    if not isinstance(obj, dict) or depth > 3:
        return None
    t = obj.get("Type")
    tname = t.name if isinstance(t, PSLiteral) else str(t)
    if tname == "OCMD":
        g = resolve1(obj.get("OCGs"))
        if isinstance(g, list) and g:
            g = g[0]
        return _ocg_name(g, depth + 1)
    nm = resolve1(obj.get("Name"))
    if isinstance(nm, bytes):
        try:
            return decode_text(nm)
        except Exception:
            return nm.decode("latin-1", "replace")
    if isinstance(nm, str):
        return nm
    return None


class _Collector(PDFPageAggregator):
    """Device that records every glyph together with its optional-content layer."""

    def __init__(self, rsrcmgr):
        super().__init__(rsrcmgr, pageno=1, laparams=None)
        self.chars = []
        self.stack = []
        self.res_stack = []

    def _cur_layer(self):
        for v in reversed(self.stack):
            if v:
                return v
        return None

    def begin_tag(self, tag, props=None):
        layer = None
        try:
            if getattr(tag, "name", "") == "OC" and props is not None:
                if isinstance(props, PSLiteral):
                    res = self.res_stack[-1] if self.res_stack else {}
                    pr = resolve1(res.get("Properties")) or {}
                    layer = _ocg_name(pr.get(props.name))
                else:
                    layer = _ocg_name(props)
        except Exception:
            layer = None
        self.stack.append(layer)

    def end_tag(self):
        if self.stack:
            self.stack.pop()

    def paint_path(self, *a, **k):
        return

    def render_image(self, *a, **k):
        return

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        try:
            text = font.to_unichr(cid)
            if not isinstance(text, str):
                text = ""
        except PDFUnicodeNotDefined:
            text = self.handle_undefined_char(font, cid)
        textwidth = font.char_width(cid)
        textdisp = font.char_disp(cid)
        item = LTChar(matrix, font, fontsize, scaling, rise, text, textwidth,
                      textdisp, ncs, graphicstate)
        self.chars.append((item, self._cur_layer()))
        return item.adv


class _Interp(PDFPageInterpreter):
    def render_contents(self, resources, streams, ctm=MATRIX_IDENTITY):
        self.device.res_stack.append(resources)
        try:
            super().render_contents(resources, streams, ctm)
        finally:
            self.device.res_stack.pop()


def _page_dims(page):
    x0, y0, x1, y1 = page.mediabox
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    w, h = x1 - x0, y1 - y0
    if page.rotate % 180 == 90:
        w, h = h, w
    return w, h


def _group_runs(chars, W, H):
    """Group consecutive glyphs (same layer / size / baseline) into text runs."""
    runs = []
    cur = None

    def finish():
        nonlocal cur
        if cur is None:
            return
        txt = cur["t"].strip()
        if txt:
            cur["t"] = txt
            runs.append(cur)
        cur = None

    for ch, layer in chars:
        txt = ch.get_text()
        if txt in ("\n", "\r"):
            finish()
            continue
        a, b, c, d, e, f = ch.matrix
        ang = math.atan2(b, a)
        size = ch.size or math.hypot(c, d) or 1.0
        x0, y0, x1, y1 = ch.bbox
        ux, uy = math.cos(ang), math.sin(ang)
        if cur is not None:
            dang = abs((ang - cur["ang"] + math.pi) % (2 * math.pi) - math.pi)
            along = (e - cur["ox"]) * cur["ux"] + (f - cur["oy"]) * cur["uy"]
            perp = -(e - cur["ox"]) * cur["uy"] + (f - cur["oy"]) * cur["ux"]
            gap = along - cur["end_along"]
            same = (layer == cur["layer"] and dang < 0.05
                    and abs(perp) < 0.35 * cur["size"]
                    and abs(size - cur["size"]) < 0.2 * cur["size"]
                    and -0.5 * cur["size"] < gap < 1.0 * cur["size"])
            if not same:
                finish()
        if cur is None:
            cur = {"t": "", "layer": layer, "size": size, "ang": ang, "ux": ux, "uy": uy,
                   "ox": e, "oy": f, "end_along": 0.0,
                   "x0": x0, "y0": y0, "x1": x1, "y1": y1, "last_gap_char": False}
        else:
            if gap > 0.25 * cur["size"] and not cur["t"].endswith(" ") and txt != " ":
                cur["t"] += " "
            cur["x0"], cur["y0"] = min(cur["x0"], x0), min(cur["y0"], y0)
            cur["x1"], cur["y1"] = max(cur["x1"], x1), max(cur["y1"], y1)
        cur["t"] += txt
        wchar = abs((x1 - x0) * ux) + abs((y1 - y0) * uy)
        cur["end_along"] = (e - cur["ox"]) * cur["ux"] + (f - cur["oy"]) * cur["uy"] + wchar
    finish()
    out = []
    for i, r in enumerate(runs):
        out.append({
            "id": i, "t": r["t"], "kind": "text", "layer": r["layer"] or "",
            "block": "", "path": "", "tag": "", "hidden": False,
            "x0": r["x0"], "x1": r["x1"], "y0": H - r["y1"], "y1": H - r["y0"],
            "h": r["size"], "rot": -math.degrees(r["ang"]),
        })
    return out


def pdf_info(path):
    """Number of pages, page sizes and the list of layers (OCGs)."""
    with open(path, "rb") as fh:
        parser = PDFParser(fh)
        doc = PDFDocument(parser)
        pages = []
        for p in PDFPage.create_pages(doc):
            w, h = _page_dims(p)
            pages.append({"w": w, "h": h, "rotate": p.rotate})
        layers = []
        try:
            ocp = resolve1(doc.catalog.get("OCProperties"))
            if ocp:
                for g in resolve1(ocp.get("OCGs")) or []:
                    n = _ocg_name(g)
                    if n is not None and n not in layers:
                        layers.append(n)
        except Exception:
            pass
    return {"pages": pages, "layers": layers}


class PdfReader:
    """Open a PDF once and extract text runs page by page."""

    def __init__(self, path):
        self.path = path
        self._fh = open(path, "rb")
        self._doc = PDFDocument(PDFParser(self._fh))
        self.pages = list(PDFPage.create_pages(self._doc))
        self.rsrc = PDFResourceManager()

    def close(self):
        try:
            self._fh.close()
        except Exception:
            pass

    def __len__(self):
        return len(self.pages)

    def page_texts(self, idx):
        page = self.pages[idx]
        W, H = _page_dims(page)
        dev = _Collector(self.rsrc)
        interp = _Interp(self.rsrc, dev)
        interp.process_page(page)
        texts = _group_runs(dev.chars, W, H)
        return texts, W, H


def render_page(path, idx, out_png, max_px=3800):
    """Render page `idx` to PNG using pdfium. Returns (pixel_w, pixel_h)."""
    import pypdfium2 as pdfium
    with _PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            page = pdf[idx]
            try:
                page.set_cropbox(*page.get_mediabox())
            except Exception:
                pass
            w, h = page.get_size()
            scale = min(6.0, max_px / max(w, h, 1.0))
            img = page.render(scale=scale).to_pil().convert("RGB")
            img.save(out_png, "PNG", optimize=False)
            return img.size
        finally:
            pdf.close()


def render_crop(path, idx, x0, y0, x1, y1, px_w):
    """Render a sharp crop (view units, origin top-left) of an unrotated page -> PNG bytes."""
    import io
    import pypdfium2 as pdfium
    with _PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            page = pdf[idx]
            if page.get_rotation() != 0:
                return None
            try:
                page.set_cropbox(*page.get_mediabox())
            except Exception:
                pass
            w, h = page.get_size()
            x0, x1 = max(0.0, x0), min(w, x1)
            y0, y1 = max(0.0, y0), min(h, y1)
            if x1 - x0 < 1e-3 or y1 - y0 < 1e-3:
                return None
            scale = min(12.0, max(0.2, px_w / (x1 - x0)))
            img = page.render(scale=scale, crop=(x0, h - y1, w - x1, y0)).to_pil().convert("RGB")
            bio = io.BytesIO()
            img.save(bio, "PNG")
            return bio.getvalue()
        finally:
            pdf.close()
