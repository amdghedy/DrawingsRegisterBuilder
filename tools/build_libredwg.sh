#!/usr/bin/env bash
# Builds the free LibreDWG dwg2dxf converter from source (Linux / macOS) into tools/libredwg/linux64/
# Needs: git, cmake, a C compiler.  Takes a few minutes.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"
git clone --depth 1 --branch 0.13.3 https://github.com/LibreDWG/libredwg "$TMP/src" 2>/dev/null \
  || git clone --depth 1 https://github.com/LibreDWG/libredwg "$TMP/src"
cmake -S "$TMP/src" -B "$TMP/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DENABLE_LTO=OFF -DDISABLE_WERROR=ON -DLIBREDWG_DISABLE_JSON=ON
cmake --build "$TMP/build" --target dwg2dxf -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
mkdir -p "$HERE/libredwg/linux64"
cp "$TMP/build/dwg2dxf" "$HERE/libredwg/linux64/dwg2dxf"
cp "$TMP/src/COPYING" "$HERE/libredwg/COPYING"
rm -rf "$TMP"
echo "OK: $HERE/libredwg/linux64/dwg2dxf"
