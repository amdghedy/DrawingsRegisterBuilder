LibreDWG - bundled DWG -> DXF converter
=======================================
win64/dwg2dxf.exe + DLLs are the unmodified official LibreDWG 0.13.3 Windows 64-bit binaries.
  Source / release : https://github.com/LibreDWG/libredwg  (tag 0.13.3)
  Upstream archive : libredwg-0.13.3-win64.zip  sha256 b5133f8b6bd71b7e682a06ef5f99c93b40d628a791c30a31924a80d258c87173
  Licence          : GNU GPL v3 or later (see COPYING). Drawings Register Builder only *runs* dwg2dxf.exe as a
                     separate program (it does not link to it); you may replace these files with any newer build.

Use a different converter:  set the environment variable DWG2DXF=C:\path\to\dwg2dxf.exe
Linux / macOS:  run  tools/build_libredwg.sh  (builds LibreDWG from source into tools/libredwg/linux64/).
