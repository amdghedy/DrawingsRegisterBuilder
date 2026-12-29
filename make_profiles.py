#!/usr/bin/env python3
"""Writes the example mapping profiles (profiles/*.json) that match the bundled samples."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import mapping as mp

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles")


BLK = "TB_*;TITLEBLOCK*"   # several block-name patterns separated by ;


def part(method, **kw):
    p = mp.new_part(method)
    p.update(kw)
    return p


def grid(cols, rows, cells):
    return {"mode": "grid", "cols": cols, "rows": rows, "cells": cells}


def build(name, mode, spec, options=None):
    m = mp.default_mapping(mode)
    m["name"] = name
    for f in m["fields"]:
        s = spec.get(f["key"])
        if s:
            f["mode"] = s.get("mode", "first")
            f["join"] = s.get("join", "-")
            f["parts"] = s["parts"]
    if options:
        for k, v in options.items():
            m["options"][k].update(v) if isinstance(v, dict) else m["options"].__setitem__(k, v)
    with open(os.path.join(OUT, name + ".json"), "w", encoding="utf-8") as fh:
        json.dump(m, fh, indent=2)
    return m


def main():
    os.makedirs(OUT, exist_ok=True)
    # 1. CAD - title-block BLOCK ATTRIBUTES (the most common case)
    build("CAD_block_attributes_title_block", "cad", {
        "drawing_number": {"parts": [part("block_attr", block=BLK, tag="DWG_NO")]},
        "title": {"parts": [part("block_attr", block=BLK, tag="TITLE")]},
        "revision": {"parts": [part("block_attr", block=BLK, tag="REV")]},
        "scale": {"parts": [part("block_attr", block=BLK, tag="SCALE")]},
        "date": {"parts": [part("block_attr", block=BLK, tag="DATE")]},
    })
    # 1b. CAD - several sheets drawn side by side in MODEL space: one register row per title-block INSERT
    build("CAD_modelspace_split_by_title_block", "cad", {
        "drawing_number": {"parts": [part("block_attr", block=BLK, tag="DWG_NO")]},
        "title": {"parts": [part("block_attr", block=BLK, tag="TITLE")]},
        "revision": {"parts": [part("block_attr", block=BLK, tag="REV")]},
        "scale": {"parts": [part("block_attr", block=BLK, tag="SCALE")]},
        "date": {"parts": [part("block_attr", block=BLK, tag="DATE")]},
    }, options={"cad": {"sheet_source": "model", "split_block": "TITLEBLOCK*"}})
    # 2. CAD - plain text title block, ISO number ASSEMBLED from 4 grid cells (42 x 30 grid)
    G = (42, 30)
    build("CAD_ISO_number_from_4_grid_cells", "cad", {
        "drawing_number": {"mode": "assemble", "join": "-", "parts": [
            part("region", layer="TB-PRJ", region=grid(*G, [[24, 28]])),
            part("region", layer="TB-DISC", region=grid(*G, [[26, 28]])),
            part("region", layer="TB-TYPE", region=grid(*G, [[29, 28]])),
            part("region", layer="TB-SEQ", region=grid(*G, [[32, 28], [33, 28]]))]},
        "title": {"parts": [part("layer_text", layer="TB-TITLE", sep=" ")]},
        "revision": {"parts": [part("layer_text", layer="TB-REV")]},
    })
    # 3. PDF - PDF layers (OCG) -> fields
    build("PDF_layers_A_TITLE_A_DWGNO", "pdf", {
        "drawing_number": {"parts": [part("layer_text", layer="A-DWGNO")]},
        "title": {"parts": [part("layer_text", layer="A-TITLE")]},
        "revision": {"parts": [part("layer_text", layer="A-REV")]},
        "scale": {"parts": [part("layer_text", layer="A-SCALE")]},
        "date": {"parts": [part("layer_text", layer="A-DATE")]},
    })
    # 4. PDF - no layers: X/Y grid cells (24 x 16) + corner offsets
    G = (48, 40)
    build("PDF_no_layers_grid_cells", "pdf", {
        "drawing_number": {"mode": "assemble", "join": "-", "parts": [
            part("region", region=grid(*G, [[39, 37]])),
            part("region", region=grid(*G, [[41, 37]])),
            part("region", region=grid(*G, [[43, 37]])),
            part("region", region=grid(*G, [[46, 37]]))]},
        "title": {"parts": [part("region", region={"mode": "abs", "anchor": "br", "x": [300, 560], "y": [108, 135]})]},
        "scale": {"parts": [part("pattern", regex=r"(1\s*:\s*\d+)")]},
    })


if __name__ == "__main__":
    main()
    print("profiles written to", OUT)
