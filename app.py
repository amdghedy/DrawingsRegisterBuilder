#!/usr/bin/env python3
"""Drawings Register Builder - local web app (Flask).

Run:  python app.py            then open http://127.0.0.1:5055
"""
import json
import math
import os
import shutil
import sys
import uuid

from flask import Flask, jsonify, request, send_file, send_from_directory

from core import cad_engine, mapping as mp, pdf_engine, register, sheetinfo
from core.dxf_parser import DxfError

FROZEN = getattr(sys, "frozen", False)
BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
cad_engine.CONFIG_PATH = os.path.join(APP_DIR, "settings.json")
WORK = os.environ.get("DRAWREG_WORKDIR", os.path.join(APP_DIR, "workdir"))
for d in ("uploads", "samples", "cache", "render"):
    os.makedirs(os.path.join(WORK, d), exist_ok=True)

app = Flask(__name__, static_folder=os.path.join(BASE, "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3
VERSION = "1.0.0"

SAMPLES = {}      # id -> {path, mode, name}
VIEW_CACHE = {}   # (id, key, opts) -> view dict
PDF_TEXT_CACHE = {}


def _kind(path):
    return "pdf" if path.lower().endswith(".pdf") else "cad"


def _err(msg, code=400):
    return jsonify({"error": msg}), code


def _opts_from_request():
    try:
        return cad_engine.CadOptions(json.loads(request.args.get("opts") or "{}"))
    except ValueError:
        return cad_engine.CadOptions({})


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


@app.errorhandler(DxfError)
def _dxf_err(e):
    return _err(str(e), 422)


@app.errorhandler(Exception)
def _any_err(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    import traceback
    traceback.print_exc()
    return _err("%s: %s" % (type(e).__name__, e), 500)


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def _conv_label(conv):
    kind, path = conv
    if kind == "oda":
        return "ODA File Converter"
    return "LibreDWG (bundled)" if path == cad_engine.bundled_converter() else "LibreDWG"


@app.route("/api/env")
def env():
    conv = cad_engine.find_converter()
    return jsonify({"version": VERSION, "dwg_converter": ({"kind": conv[0], "path": conv[1], "label": _conv_label(conv)} if conv else None),
                    "workdir": WORK})


@app.route("/api/converter", methods=["GET", "POST"])
def converter():
    if request.method == "POST":
        p = ((request.get_json(force=True) or {}).get("path") or "").strip().strip('"')
        if p and not os.path.isfile(p):
            return _err("File not found: " + p, 404)
        cad_engine.save_settings({"dwg_converter_path": p})
    conv = cad_engine.find_converter()
    return jsonify({"found": bool(conv), "kind": conv[0] if conv else None, "path": conv[1] if conv else None,
                    "label": _conv_label(conv) if conv else None,
                    "custom_path": cad_engine.get_settings().get("dwg_converter_path", ""),
                    "bundled": cad_engine.bundled_converter(), "platform": sys.platform})


@app.route("/api/converter/test", methods=["POST"])
def converter_test():
    conv = cad_engine.find_converter()
    if not conv:
        return jsonify({"ok": False, "message": "No converter found."})
    kind, exe = conv
    if kind == "oda":
        return jsonify({"ok": True, "message": "ODA File Converter found: " + exe + " (conversion is checked on the first DWG)."})
    try:
        r = cad_engine._run([exe, "--version"], timeout=30)
    except DxfError as e:
        return jsonify({"ok": False, "message": str(e)})
    out = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    ok = r.returncode == 0 and bool(out)
    return jsonify({"ok": ok, "message": (out[0] if out else "no output (exit %s)" % r.returncode) + "  -  " + exe})


# ------------------------------------------------------------------ files
@app.route("/api/upload", methods=["POST"])
def upload():
    mode = request.form.get("mode", "cad")
    exts = register.allowed_ext(mode)
    batch = request.form.get("batch") or uuid.uuid4().hex[:8]
    dest = os.path.join(WORK, "uploads", batch)
    os.makedirs(dest, exist_ok=True)
    ok, rejected = [], []
    for f in request.files.getlist("files"):
        name = os.path.basename(f.filename or "")
        if not name:
            continue
        if not name.lower().endswith(exts):
            rejected.append({"name": name, "reason": "not a %s file (current mode: %s)" % (
                "/".join(exts), mode.upper())})
            continue
        p = os.path.join(dest, name)
        k = 1
        while os.path.exists(p):
            stem, ext = os.path.splitext(name)
            p = os.path.join(dest, "%s_%d%s" % (stem, k, ext))
            k += 1
        f.save(p)
        ok.append({"path": p, "name": name, "size": os.path.getsize(p)})
    return jsonify({"batch": batch, "files": ok, "rejected": rejected})


@app.route("/api/folder", methods=["POST"])
def folder():
    j = request.get_json(force=True)
    path = os.path.expanduser((j.get("path") or "").strip().strip('"'))
    mode = j.get("mode", "cad")
    try:
        files = register.find_files(path, mode, bool(j.get("recursive", True)))
    except FileNotFoundError as e:
        return _err(str(e), 404)
    other = ".dwg/.dxf" if mode == "pdf" else ".pdf"
    return jsonify({"files": [{"path": p, "name": os.path.basename(p), "size": os.path.getsize(p)}
                              for p in files], "ignored_hint": other})


# ------------------------------------------------------------------ sample
def _sheet_list(sid, opts):
    s = SAMPLES[sid]
    if s["kind"] == "pdf":
        info = pdf_engine.pdf_info(s["path"])
        return ([{"key": str(i), "label": "Page %d  (%s)" % (i + 1, sheetinfo.pdf_size_name(p["w"], p["h"]) or "?"),
                  "w": p["w"], "h": p["h"]} for i, p in enumerate(info["pages"])], info["layers"])
    dxf = cad_engine.load_dxf(s["path"], os.path.join(WORK, "cache"))
    out = []
    for sh in cad_engine.iter_sheets(dxf, opts, want_geometry=False):
        out.append({"key": sh.key, "label": sh.label + ("" if not sh.texts else "  (%d texts)" % len(sh.texts)),
                    "w": sh.W, "h": sh.H})
    return out, sorted(dxf.layers.keys())


@app.route("/api/sample", methods=["POST"])
def sample_create():
    mode = request.form.get("mode") or (request.get_json(silent=True) or {}).get("mode", "cad")
    sid = uuid.uuid4().hex[:8]
    if "file" in request.files:
        f = request.files["file"]
        name = os.path.basename(f.filename)
        if not name.lower().endswith(register.allowed_ext(mode)):
            return _err("Sample must be a %s file in %s mode" % ("/".join(register.allowed_ext(mode)), mode.upper()))
        d = os.path.join(WORK, "samples", sid)
        os.makedirs(d)
        path = os.path.join(d, name)
        f.save(path)
    else:
        j = request.get_json(force=True)
        path = j.get("path", "")
        name = os.path.basename(path)
        if not os.path.isfile(path):
            return _err("File not found: " + path, 404)
        if not name.lower().endswith(register.allowed_ext(mode)):
            return _err("Sample must be a %s file in %s mode" % ("/".join(register.allowed_ext(mode)), mode.upper()))
    SAMPLES[sid] = {"path": path, "mode": mode, "name": name, "kind": _kind(path)}
    opts = cad_engine.CadOptions(json.loads(request.form.get("opts") or "{}")) if request.form else cad_engine.CadOptions({})
    sheets, layers = _sheet_list(sid, opts)
    return jsonify({"id": sid, "name": name, "kind": SAMPLES[sid]["kind"], "sheets": sheets, "layers": layers})


@app.route("/api/sample/<sid>/sheets")
def sample_sheets(sid):
    if sid not in SAMPLES:
        return _err("Unknown sample", 404)
    sheets, layers = _sheet_list(sid, _opts_from_request())
    return jsonify({"sheets": sheets, "layers": layers})


def _pdf_texts(sid, idx):
    k = (sid, idx)
    if k not in PDF_TEXT_CACHE:
        rd = pdf_engine.PdfReader(SAMPLES[sid]["path"])
        try:
            PDF_TEXT_CACHE[k] = rd.page_texts(idx)
        finally:
            rd.close()
        if len(PDF_TEXT_CACHE) > 12:
            PDF_TEXT_CACHE.pop(next(iter(PDF_TEXT_CACHE)))
    return PDF_TEXT_CACHE[k]


def _cad_sheet(sid, key, opts, geometry):
    s = SAMPLES[sid]
    ck = ("cad", sid, key, opts.sig(), geometry)
    if ck in VIEW_CACHE:
        return VIEW_CACHE[ck]
    dxf = cad_engine.load_dxf(s["path"], os.path.join(WORK, "cache"))
    sh = next(iter(cad_engine.iter_sheets(dxf, opts, want_geometry=geometry, only_key=key)), None)
    if sh is None:
        raise DxfError("Sheet '%s' not found" % key)
    VIEW_CACHE[ck] = sh
    if len(VIEW_CACHE) > 6:
        VIEW_CACHE.pop(next(iter(VIEW_CACHE)))
    return sh


def _text_json(t):
    keys = ("id", "t", "kind", "layer", "block", "path", "tag", "hidden", "x0", "y0", "x1", "y1", "h", "rot")
    d = {k: t.get(k) for k in keys}
    for k in ("bx", "by", "lh"):
        if k in t:
            d[k] = round(t[k], 4)
    for k in ("x0", "y0", "x1", "y1", "h", "rot"):
        d[k] = round(d[k], 4) if d[k] is not None else 0
    d["vp"] = bool(t.get("vp"))
    if t.get("rgb"):
        d["c"] = _hex(t["rgb"])
    return d


@app.route("/api/sample/<sid>/view")
def sample_view(sid):
    if sid not in SAMPLES:
        return _err("Unknown sample", 404)
    s = SAMPLES[sid]
    key = request.args.get("key", "0")
    if s["kind"] == "pdf":
        idx = int(key)
        texts, W, H = _pdf_texts(sid, idx)
        info = pdf_engine.pdf_info(s["path"])
        counts = {}
        for t in texts:
            counts[t["layer"]] = counts.get(t["layer"], 0) + 1
        layers = [{"name": n, "n": counts.get(n, 0)} for n in info["layers"]]
        for n, c in counts.items():
            if n and n not in info["layers"]:
                layers.append({"name": n, "n": c})
        if "" in counts:
            layers.append({"name": "", "n": counts[""], "label": "(no layer)"})
        return jsonify({"kind": "pdf", "W": W, "H": H, "texts": [_text_json(t) for t in texts],
                        "layers": layers, "image": "/api/sample/%s/image/%d.png" % (sid, idx),
                        "size": sheetinfo.pdf_size_name(W, H)})
    opts = _opts_from_request()
    sh = _cad_sheet(sid, key, opts, True)
    W, H = sh.W, sh.H
    nd = 3 if W < 1e4 else 1
    layer_names = sorted(sh.layers.keys())
    lidx = {n: i for i, n in enumerate(layer_names)}
    thr = W * 2e-4
    polys = []
    for layer, rgb, pts, hidden in sh.polys:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if max(xs) - min(xs) + max(ys) - min(ys) < thr and len(pts) < 4:
            continue
        flat = []
        for x, y in pts:
            flat.append(round(x, nd))
            flat.append(round(y, nd))
        polys.append({"l": lidx[layer], "c": _hex(rgb), "p": flat})
    total = sum(len(p["p"]) for p in polys)
    while total > 3_000_000 and thr < W:
        thr *= 2
        polys = [p for p in polys if (len(p["p"]) > 8 or max(p["p"][0::2]) - min(p["p"][0::2]) > thr)]
        total = sum(len(p["p"]) for p in polys)
    counts = {}
    for t in sh.texts:
        counts[t["layer"]] = counts.get(t["layer"], 0) + 1
    layers = [{"name": n, "off": sh.layers[n]["off"], "n": counts.get(n, 0)} for n in layer_names]
    return jsonify({"kind": "cad", "W": W, "H": H, "texts": [_text_json(t) for t in sh.texts],
                    "layers": layers, "polys": polys, "units": sh.units,
                    "size": sheetinfo.paper_size_name(*sh.paper_mm) if sh.paper_mm else "",
                    "paper_mm": sh.paper_mm, "vp_scale": sh.vp_scale})


@app.route("/api/sample/<sid>/image/<int:page>.png")
def sample_image(sid, page):
    if sid not in SAMPLES or SAMPLES[sid]["kind"] != "pdf":
        return _err("Unknown sample", 404)
    out = os.path.join(WORK, "render", "%s_%d.png" % (sid, page))
    if not os.path.exists(out):
        pdf_engine.render_page(SAMPLES[sid]["path"], page, out)
    return send_file(out, mimetype="image/png", max_age=3600)


@app.route("/api/sample/<sid>/crop/<int:page>.png")
def sample_crop(sid, page):
    if sid not in SAMPLES or SAMPLES[sid]["kind"] != "pdf":
        return _err("Unknown sample", 404)
    a = request.args
    data = pdf_engine.render_crop(SAMPLES[sid]["path"], page, float(a["x0"]), float(a["y0"]),
                                  float(a["x1"]), float(a["y1"]), float(a.get("w", 1600)))
    if data is None:
        return _err("crop not available", 404)
    import io
    return send_file(io.BytesIO(data), mimetype="image/png", max_age=600)


@app.route("/api/samples_dir")
def samples_dir():
    mode = request.args.get("mode", "cad")
    return jsonify({"path": os.path.join(BASE, "samples", "pdf" if mode == "pdf" else "cad")})


@app.route("/api/test", methods=["POST"])
def test_mapping():
    j = request.get_json(force=True)
    sid = j.get("sample_id")
    if sid not in SAMPLES:
        return _err("Attach a sample drawing first", 404)
    s = SAMPLES[sid]
    mapping = j["mapping"]
    key = str(j.get("key", "0"))
    if s["kind"] == "pdf":
        texts, W, H = _pdf_texts(sid, int(key))
        vp, size = None, sheetinfo.pdf_size_name(W, H)
    else:
        copt = cad_engine.CadOptions(mapping.get("options", {}).get("cad", {}))
        sh = _cad_sheet(sid, key, copt, False)
        texts, W, H, vp = sh.texts, sh.W, sh.H, sh.vp_scale
        size = sheetinfo.paper_size_name(*sh.paper_mm) if sh.paper_mm else ""
    ex = mp.extract_sheet(texts, W, H, mapping, s["mode"])
    scale, src = sheetinfo.detect_scale(texts, W, H, vp)
    return jsonify({"fields": ex, "auto_scale": scale, "auto_scale_source": src, "size": size})


# ------------------------------------------------------------------ scan
@app.route("/api/scan", methods=["POST"])
def scan():
    j = request.get_json(force=True)
    mapping = j["mapping"]
    mode = mapping.get("mode", "cad")
    exts = register.allowed_ext(mode)
    files, bad = [], []
    for p in j.get("files", []):
        if not p.lower().endswith(exts):
            bad.append(p)
        elif os.path.isfile(p):
            files.append(p)
        else:
            bad.append(p)
    if bad:
        return _err("%d file(s) are not valid for %s mode or not found, e.g. %s" % (
            len(bad), mode.upper(), os.path.basename(bad[0])))
    if not files:
        return _err("No files to scan")
    job = register.start_job(files, mapping, os.path.join(WORK, "cache"))
    return jsonify({"id": job.id})


@app.route("/api/job/<jid>")
def job(jid):
    jb = register.JOBS.get(jid)
    if not jb:
        return _err("Unknown job", 404)
    return jsonify(jb.public(with_rows=(jb.state != "running" or request.args.get("rows") == "1")))


@app.route("/api/job/<jid>/cancel", methods=["POST"])
def job_cancel(jid):
    jb = register.JOBS.get(jid)
    if jb:
        jb.cancel = True
    return jsonify({"ok": True})


@app.route("/api/export", methods=["POST"])
def export():
    j = request.get_json(force=True)
    bio = register.build_xlsx(j["rows"], j["mapping"], j.get("meta"))
    return send_file(bio, as_attachment=True, download_name=j.get("name", "Drawings_Register.xlsx"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/profiles")
def profiles():
    mode = request.args.get("mode", "cad")
    out = []
    pdir = os.path.join(BASE, "profiles")
    for fn in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []:
        if fn.endswith(".json"):
            try:
                with open(os.path.join(pdir, fn), encoding="utf-8") as fh:
                    j = json.load(fh)
            except (OSError, ValueError):
                continue
            if j.get("mode") == mode:
                out.append(fn[:-5])
    return jsonify({"profiles": out})


@app.route("/api/profiles/<name>")
def profile_get(name):
    name = os.path.basename(name)
    p = os.path.join(BASE, "profiles", name + ".json")
    if not os.path.isfile(p):
        return _err("Unknown profile", 404)
    return send_file(p, mimetype="application/json")


@app.route("/api/default_mapping")
def default_mapping():
    return jsonify(mp.default_mapping(request.args.get("mode", "cad")))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5055)
    ap.add_argument("--open", action="store_true", default=FROZEN, help="open the browser")
    a = ap.parse_args()
    if a.open:
        import threading
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open("http://%s:%d" % (a.host, a.port))).start()
    print("Drawings Register Builder  ->  http://%s:%d" % (a.host, a.port))
    conv = cad_engine.find_converter()
    print("DWG converter:", conv[1] if conv else "not found (DXF/PDF work; see tools/build_libredwg.sh for DWG)")
    app.run(host=a.host, port=a.port, threaded=True)


if __name__ == "__main__":
    main()
