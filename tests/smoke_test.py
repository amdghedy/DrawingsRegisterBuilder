#!/usr/bin/env python3
"""End-to-end check of the extraction engine against the bundled samples:  python tests/smoke_test.py"""
import glob, json, os, sys
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from core import register  # noqa: E402

CACHE = os.path.join(BASE, "workdir", "cache")


def prof(n):
    with open(os.path.join(BASE, "profiles", n + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def rows(profile, files):
    out = []
    for f in files:
        out += register.scan_file(os.path.join(BASE, f), prof(profile), CACHE)
    return {(r["file"], r["sheet"]): r["values"] for r in out}


def check(name, got, expect):
    ok = all(got.get(k, {}).get(f) == v for k, d in expect.items() for f, v in d.items())
    print(("PASS  " if ok else "FAIL  ") + name)
    if not ok:
        print("   got:", json.dumps({str(k): v for k, v in got.items()}, indent=1)[:900])
    return ok


ok = True
ok &= check("CAD block attributes", rows("CAD_block_attributes_title_block", ["samples/cad/A1_FloorPlan_blockattr.dxf"]),
            {("A1_FloorPlan_blockattr.dxf", "A1 Floor Plan"): {"drawing_number": "CT-ARC-DWG-0101", "title": "LEVEL 1 FLOOR PLAN", "revision": "B"}})
ok &= check("CAD 3 paper layouts", rows("CAD_block_attributes_title_block", ["samples/cad/Structural_Set_3layouts.dxf"]),
            {("Structural_Set_3layouts.dxf", "STR-03"): {"drawing_number": "CT-STR-DWG-0203"}})
ok &= check("CAD model space split by title block", rows("CAD_modelspace_split_by_title_block", ["samples/cad/Model_TwoSheets_split.dxf"]),
            {("Model_TwoSheets_split.dxf", "Model / TITLEBLOCK_A3 #2"): {"drawing_number": "CT-ELE-DWG-0302"}})
ok &= check("CAD ISO number from 4 grid cells", rows("CAD_ISO_number_from_4_grid_cells", ["samples/cad/Plain_TextTitleBlock_ISO_cells.dxf"]),
            {("Plain_TextTitleBlock_ISO_cells.dxf", "Layout1"): {"drawing_number": "PRJ01-MEC-DR-0105"}})
ok &= check("PDF layers", rows("PDF_layers_A_TITLE_A_DWGNO", ["samples/pdf/PDF_A1_layers_SitePlan.pdf"]),
            {("PDF_A1_layers_SitePlan.pdf", "Page 1"): {"drawing_number": "CT-ARC-DWG-0001", "title": "SITE PLAN"}})
ok &= check("PDF multi-page", rows("PDF_layers_A_TITLE_A_DWGNO", ["samples/pdf/PDF_multipage_3sheets.pdf"]),
            {("PDF_multipage_3sheets.pdf", "Page 3"): {"drawing_number": "CT-MEP-DWG-0103"}})
ok &= check("PDF grid cells (no layers)", rows("PDF_no_layers_grid_cells", ["samples/pdf/PDF_nolayers_ISO_cells.pdf"]),
            {("PDF_nolayers_ISO_cells.pdf", "Page 1"): {"drawing_number": "PRJ01-MEC-DR-0105", "title": "PLUMBING RISER DIAGRAM"}})
print("ALL PASSED" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
