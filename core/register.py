"""Bulk scanning of PDF / CAD files and Excel register export."""
import io
import os
import re
import threading
import time
import traceback
import uuid
from datetime import datetime

from . import cad_engine, mapping as mp, pdf_engine, sheetinfo
from .dxf_parser import DxfError

CAD_EXT = (".dwg", ".dxf")
PDF_EXT = (".pdf",)


def allowed_ext(mode):
    return PDF_EXT if mode == "pdf" else CAD_EXT


def find_files(folder, mode, recursive=True):
    exts = allowed_ext(mode)
    out = []
    if not os.path.isdir(folder):
        raise FileNotFoundError("Folder not found: %s" % folder)
    if recursive:
        for root, _dirs, files in os.walk(folder):
            for f in files:
                if f.lower().endswith(exts) and not f.startswith("~"):
                    out.append(os.path.join(root, f))
    else:
        for f in os.listdir(folder):
            p = os.path.join(folder, f)
            if os.path.isfile(p) and f.lower().endswith(exts) and not f.startswith("~"):
                out.append(p)
    return sorted(out, key=lambda p: p.lower())


def parse_pages(spec, n):
    spec = (spec or "all").strip().lower()
    if spec in ("all", ""):
        return list(range(n))
    if spec == "first":
        return [0] if n else []
    pages = set()
    for part in re.split(r"[,;]", spec):
        part = part.strip()
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
        if m:
            pages.update(range(int(m.group(1)) - 1, int(m.group(2))))
        elif part.isdigit():
            pages.add(int(part) - 1)
    return sorted(p for p in pages if 0 <= p < n)


def _row(path, sheet_label, source, mapping, ex, texts, W, H, size, vp_scale=None, notes=None):
    opts = mapping.get("options", {})
    values = {f["key"]: ex[f["key"]]["value"] for f in mapping["fields"]}
    warn = []
    for f in mapping["fields"]:
        warn += ["%s: %s" % (f["label"], w) for w in ex[f["key"]]["warnings"]]
    scale, scale_src = "", ""
    skey = next((f["key"] for f in mapping["fields"] if f["key"] == "scale"), None)
    mapped = values.get(skey, "") if skey else ""
    if mapped:
        scale, scale_src = mapped, "mapped"
    elif opts.get("auto_scale", True):
        scale, scale_src = sheetinfo.detect_scale(texts, W, H, vp_scale)
        if skey and scale:
            values[skey] = scale
    missing = [f["label"] for f in mapping["fields"]
               if f.get("required") and not values.get(f["key"])]
    status = "OK" if not missing else "MISSING: " + ", ".join(missing)
    return {
        "file": os.path.basename(path), "path": path, "sheet": sheet_label, "source": source,
        "values": values, "size": size, "scale": scale, "scale_source": scale_src,
        "status": status, "notes": "; ".join((notes or []) + warn),
    }


def scan_pdf(path, mapping):
    rows = []
    rd = pdf_engine.PdfReader(path)
    try:
        pages = parse_pages(mapping["options"].get("pdf", {}).get("pages", "all"), len(rd))
        for i in pages:
            texts, W, H = rd.page_texts(i)
            ex = mp.extract_sheet(texts, W, H, mapping, "pdf")
            size = sheetinfo.pdf_size_name(W, H) if mapping["options"].get("auto_size", True) else ""
            rows.append(_row(path, "Page %d" % (i + 1), "PDF", mapping, ex, texts, W, H, size))
    finally:
        rd.close()
    return rows


def scan_cad(path, mapping, cache_dir):
    dxf = cad_engine.load_dxf(path, cache_dir)
    copt = cad_engine.CadOptions(mapping["options"].get("cad", {}))
    src = os.path.splitext(path)[1][1:].upper()
    rows = []
    for sh in cad_engine.iter_sheets(dxf, copt, want_geometry=False):
        ex = mp.extract_sheet(sh.texts, sh.W, sh.H, mapping, "cad")
        size = ""
        if mapping["options"].get("auto_size", True):
            if sh.paper_mm:
                size = sheetinfo.paper_size_name(*sh.paper_mm)
            elif sh.kind == "paper" or copt.split_block:
                size = sheetinfo.paper_size_name(sh.W, sh.H)
                if size and size.endswith(" mm"):   # only report standard A0..A4 sizes when derived from extents
                    size = ""
        rows.append(_row(path, sh.label, src, mapping, ex, sh.texts, sh.W, sh.H, size,
                         vp_scale=sh.vp_scale))
    return rows


def scan_file(path, mapping, cache_dir):
    mode = mapping.get("mode", "cad")
    rows = scan_pdf(path, mapping) if mode == "pdf" else scan_cad(path, mapping, cache_dir)
    if mapping["options"].get("skip_empty", True):
        keep = [r for r in rows if any(v for v in r["values"].values())]
        skipped = len(rows) - len(keep)
        rows = keep
        if not rows:
            rows = [{"file": os.path.basename(path), "path": path, "sheet": "",
                     "source": os.path.splitext(path)[1][1:].upper(),
                     "values": {f["key"]: "" for f in mapping["fields"]}, "size": "",
                     "scale": "", "scale_source": "",
                     "status": "NO DATA FOUND",
                     "notes": "No sheet produced any mapped value (%d sheet(s) checked)" % skipped}]
    return rows


# ----------------------------------------------------------------- jobs
JOBS = {}


class Job:
    def __init__(self, files, mapping, cache_dir):
        self.id = uuid.uuid4().hex[:10]
        self.files, self.mapping, self.cache_dir = files, mapping, cache_dir
        self.done = 0
        self.rows, self.errors = [], []
        self.state = "running"
        self.current = ""
        self.cancel = False
        self.started = time.time()
        self.finished = None

    def run(self):
        try:
            for p in self.files:
                if self.cancel:
                    self.state = "cancelled"
                    break
                self.current = os.path.basename(p)
                try:
                    self.rows.extend(scan_file(p, self.mapping, self.cache_dir))
                except Exception as ex:  # keep scanning the remaining files
                    msg = str(ex) if isinstance(ex, (DxfError, FileNotFoundError)) else \
                        "%s: %s" % (type(ex).__name__, ex)
                    self.errors.append({"file": os.path.basename(p), "path": p, "error": msg})
                    self.rows.append({"file": os.path.basename(p), "path": p, "sheet": "",
                                      "source": os.path.splitext(p)[1][1:].upper(),
                                      "values": {f["key"]: "" for f in self.mapping["fields"]},
                                      "size": "", "scale": "", "scale_source": "",
                                      "status": "ERROR", "notes": msg})
                    traceback.print_exc()
                self.done += 1
            if self.state == "running":
                self.state = "done"
        finally:
            self.finished = time.time()

    def public(self, with_rows=True):
        d = {"id": self.id, "state": self.state, "done": self.done, "total": len(self.files),
             "current": self.current, "errors": self.errors,
             "elapsed": round((self.finished or time.time()) - self.started, 1)}
        if with_rows:
            d["rows"] = self.rows
        return d


def start_job(files, mapping, cache_dir):
    job = Job(files, mapping, cache_dir)
    JOBS[job.id] = job
    threading.Thread(target=job.run, daemon=True).start()
    return job


# ----------------------------------------------------------------- Excel
def build_xlsx(rows, mapping, meta=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    meta = meta or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "Drawing Register"
    fields = mapping["fields"]
    headers = ["No."] + [f["label"] for f in fields]
    keys = [f["key"] for f in fields]
    has_scale_field = "scale" in keys
    if not has_scale_field:
        headers.append("Scale")
    headers += ["Sheet Size", "File Name", "Sheet / Page", "Source", "Status", "Notes"]
    ws.append(headers)
    hfill = PatternFill("solid", fgColor="1F3A5F")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hfill
        c.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
        c.border = border
    ws.row_dimensions[1].height = 24

    dn_key = "drawing_number" if "drawing_number" in keys else (keys[0] if keys else None)
    counts = {}
    for r in rows:
        v = (r["values"].get(dn_key) or "").strip().upper() if dn_key else ""
        if v:
            counts[v] = counts.get(v, 0) + 1
    bad = PatternFill("solid", fgColor="FDE2E2")
    warn = PatternFill("solid", fgColor="FFF3CD")
    dup = PatternFill("solid", fgColor="E8D5F5")
    for n, r in enumerate(rows, 1):
        vals = [n] + [r["values"].get(k, "") for k in keys]
        if not has_scale_field:
            vals.append(r.get("scale", ""))
        notes = r.get("notes", "")
        isdup = dn_key and counts.get((r["values"].get(dn_key) or "").strip().upper(), 0) > 1
        if isdup:
            notes = ("DUPLICATE drawing number; " + notes).strip("; ")
        vals += [r.get("size", ""), r["file"], r.get("sheet", ""), r.get("source", ""),
                 r["status"], notes]
        ws.append(vals)
        row_idx = ws.max_row
        st = r["status"]
        fill = None
        if st.startswith(("ERROR", "NO DATA")):
            fill = bad
        elif st.startswith("MISSING"):
            fill = warn
        elif isdup:
            fill = dup
        for c in ws[row_idx]:
            c.border = border
            c.alignment = Alignment(vertical="top", wrap_text=True)
        if fill:
            for c in ws[row_idx]:
                c.fill = fill
    widths = {"No.": 6, "Drawing Number": 28, "Drawing Title": 48, "Revision": 10, "Scale": 12,
              "Date": 14, "Sheet Size": 12, "File Name": 34, "Sheet / Page": 16, "Source": 9,
              "Status": 22, "Notes": 50}
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 20)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(headers)), max(ws.max_row, 1))
    ws.sheet_view.zoomScale = 100
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"

    # summary
    s = wb.create_sheet("Summary")
    ok = sum(1 for r in rows if r["status"] == "OK")
    s.append(["Drawings Register - scan summary"])
    s["A1"].font = Font(bold=True, size=14)
    s.append([])
    for k, v in [("Generated", datetime.now().strftime("%Y-%m-%d %H:%M")),
                 ("Mode", "PDF layers / regions" if mapping.get("mode") == "pdf"
                  else "CAD block attributes / layers / regions"),
                 ("Files scanned", len({r["path"] for r in rows})),
                 ("Drawings (rows)", len(rows)), ("Complete (OK)", ok),
                 ("Missing required fields", sum(1 for r in rows if r["status"].startswith("MISSING"))),
                 ("No data / errors", sum(1 for r in rows if r["status"].startswith(("ERROR", "NO DATA")))),
                 ("Duplicate drawing numbers", sum(1 for k, v in counts.items() if v > 1))]:
        s.append([k, v])
    for k, v in (meta or {}).items():
        s.append([k, v])
    s.column_dimensions["A"].width = 30
    s.column_dimensions["B"].width = 50
    for r in s.iter_rows(min_row=3, max_col=1):
        r[0].font = Font(bold=True)

    # mapping documentation
    m = wb.create_sheet("Mapping")
    m.append(["Field", "Mode", "Join", "Part", "Method", "Layer", "Block", "Tag", "Region", "Regex"])
    for c in m[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hfill
    for f in fields:
        if not f.get("parts"):
            m.append([f["label"], f.get("mode"), f.get("join"), "-", "(not mapped)"])
        for i, p in enumerate(f.get("parts") or [], 1):
            reg = p.get("region")
            rtxt = ""
            if reg:
                if reg.get("mode") == "grid":
                    rtxt = "grid %sx%s cells %s" % (reg.get("cols"), reg.get("rows"), reg.get("cells"))
                elif reg.get("mode") == "abs":
                    rtxt = "abs %s x%s y%s" % (reg.get("anchor"), reg.get("x"), reg.get("y"))
                else:
                    rtxt = "rect " + ", ".join("%.3f" % v for v in (reg.get("rect") or []))
            m.append([f["label"], f.get("mode"), f.get("join"), i, p.get("method"),
                      p.get("layer"), p.get("block"), p.get("tag"), rtxt, p.get("regex")])
    for i, w in enumerate([22, 10, 6, 6, 12, 22, 22, 14, 44, 20], 1):
        m.column_dimensions[get_column_letter(i)].width = w

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio
