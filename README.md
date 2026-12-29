# Drawings Register Builder

Scans bulk **CAD (.dwg / .dxf)** or **PDF** drawings, reads the drawing number / title / revision / scale
from the title block, and writes an **Excel drawings register (.xlsx)**. Free / open-source only, runs
locally in your browser - nothing is uploaded anywhere.

## Screenshot

![Drawings Register Builder](screenshots/drawings-register-builder.png)

## Start (Windows)
1. Install Python 3.9+ (python.org, tick "Add to PATH").
2. Double-click **run.bat** (first run creates a virtual environment and installs 4 packages), the browser opens
   at http://127.0.0.1:5055.  macOS / Linux: `./run.sh`.
3. Self-check: `python tests/smoke_test.py`

## Workflow
1. **Pick a scenario** - *PDF* or *CAD*. They are never mixed: the other file type is rejected on upload, and each
   scenario keeps its own mapping.
2. **Files** - drop files / a folder, or type a folder path (sub-folders included). "Use bundled samples" loads `samples/`.
3. **Sample & mapping** - attach one representative drawing. It is drawn with zoom (wheel) / pan (drag) /
   fit / title-block buttons, a grid overlay, a layer list and text boxes. Map every field (Drawing Number, Title,
   Revision, Scale, Date, + your own fields) to one or more **sources**. Results update live under each field.
4. **Run & export** - scan, fix any cell by hand, download the **.xlsx** ("Drawing Register", "Summary", "Mapping" sheets).

### Source types
| Source | Use when |
|---|---|
| **Block attribute** (CAD) | Title block is a block with attributes: block name (wildcards, `;` for several, e.g. `TB_*;TITLEBLOCK*`) + attribute tag (`DWG_NO`). Most robust. |
| **Layer text** | Text lives on a known CAD layer / **PDF layer (OCG)** e.g. `A-TITLE`. Optional block / X-Y region filter. |
| **X/Y region** | Fixed position. Choose *Grid cells* (divide the sheet into N x M cells, click cells - A1, B3 ...), a *% rectangle*, or *offsets from a corner* (e.g. 0-180 mm in, 5-30 mm up from bottom-right - the same title block works for any sheet size). |
| **Text pattern** | Regex over the sheet text, group 1 used, e.g. `(CT-[A-Z]{3}-DWG-\d+)`. |

**Pick** = click a text in the drawing and the matching source (block+tag, layer, or region) is created for you.
**Multi-cell drawing numbers (ISO 19650 style):** set the field to *assemble all sources* and add one source per
cell (project / originator / discipline / type / sequence) with a joiner such as `-`.
Sources in *first source that finds text* mode act as a fallback chain.

### Other things it does
* **Scale** - read from your mapping, otherwise auto-detected (attribute SCALE, "SCALE 1:100" label, 1:50 captions,
  paper-space viewport scale). **Sheet size** from layout / page size (A0-A4).
* **CAD layouts** - each paper-space layout = one register row. Options: model space, or *split model space by title-block
  INSERT* (several sheets drawn side by side). Viewports render the model view in the viewer.
* **Profiles** - Save / Load JSON, plus bundled examples (`profiles/`), e.g. an ISO number built from 4 grid cells.
* **Checks** - missing required fields are flagged in Status; duplicate drawing numbers get a purple row + note in the Excel; unreadable files become error rows.

## DWG files
DWG is a closed format, so the tool converts DWG -> DXF with a free converter (result cached) and then reads the DXF.
* **Windows: nothing to install.** The official **LibreDWG 0.13.3** `dwg2dxf.exe` (GPLv3, open source) is bundled in
  `tools/libredwg/win64/` and used automatically. The header shows "DWG converter: LibreDWG (bundled)".
* **Linux / macOS:** run `tools/build_libredwg.sh` once (needs git, cmake, a C compiler) - it builds `dwg2dxf` into
  `tools/libredwg/linux64/`.
* Optional alternatives, picked up automatically: your own build via env `DWG2DXF=<path>`, `dwg2dxf` on PATH, or the free
  **ODA File Converter** (`C:\Program Files\ODA\...` or env `ODA_CONVERTER`). Order: `DWG2DXF` > path saved in the app > bundled > PATH > ODA.
* **In the app:** click the "DWG converter" badge in the header to see which converter is active, set a custom path
  (saved in `settings.json`) and press **Test converter**. If a DWG fails the first time, the tool retries with
  `--as r2013` automatically.
LibreDWG reads all DWG versions but may skip some very new (2010+) objects; if a drawing looks incomplete, convert it with
ODA File Converter to DXF yourself and attach the DXF instead. Bundled licence / source link: `tools/libredwg/README.txt`.
Verification: I built the same LibreDWG version (0.13.3) from its official source on Linux and ran this app on its real
sample DWGs (R13, R14, 2000, 2004, 2007, 2010, 2013, 2018): all converted, and text, MTEXT, block attributes and
geometry were read and drawn. The bundled **Windows** `dwg2dxf.exe` could not be executed in the build sandbox (no Windows);
its version/usage strings match 0.13.3. If you prefer, replace it with the official release from
https://github.com/LibreDWG/libredwg/releases (sha256 in `tools/libredwg/README.txt`) or point the app at your own copy.
Many real DWGs keep everything in model space with empty "Layout1" tabs - the tool detects that and uses model space.

## Known limits (be aware)
* Built-in DXF reader handles **ASCII DXF** (R12-2018). Save binary DXF as ASCII. XREFs and proxy/ACIS objects are not drawn.
  Dynamic blocks are matched by their name as stored in the file. Hatch fills are not drawn (outlines are).
* PDF text must be real text (not scanned images / outlined text). Layer filters need PDFs exported with layers
  (AutoCAD "Include layer information"); otherwise use regions or patterns.
* Tested here with generated sample drawings (included) in a headless browser. **Real DWG conversion could not be tested in
  the build sandbox** - please test with your own DWG and report anything odd.

## Layout
`app.py` Flask server - `core/` DXF parser, CAD & PDF engines, mapping engine, Excel writer - `static/` UI -
`profiles/` example mappings - `samples/` test drawings (`make_samples.py`, `make_profiles.py` regenerate them).
Licences: Flask BSD, openpyxl MIT, pdfminer.six MIT, pypdfium2 Apache-2/BSD.
