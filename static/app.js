'use strict';
/* Drawings Register Builder - front end (vanilla JS, no external dependencies) */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const COLORS = ['#2f6fd6', '#e67e22', '#1a9c5b', '#c0392b', '#8e44ad', '#16a2b8', '#d4a017', '#e84393', '#5d6d7e'];
const colLetter = c => { let s = ''; c++; while (c > 0) { const m = (c - 1) % 26; s = String.fromCharCode(65 + m) + s; c = Math.floor((c - 1) / 26); } return s; };
const S = {
  mode: null, files: [], sample: null, sheetKey: null, view: null, mapping: null, tool: 'pan',
  arm: null, sel: null, hover: null, test: null, hl: {}, rows: [], job: null, step: 1, hlLayer: null, batch: null,
  env: null,
};

/* ------------------------------------------------------------------ helpers */
async function api(url, opt = {}) {
  const r = await fetch(url, opt);
  let j = null;
  try { j = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw new Error((j && j.error) || r.statusText);
  return j;
}
const post = (u, b) => api(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });
function toast(msg, err) {
  const d = document.createElement('div');
  d.textContent = msg; if (err) d.className = 'err';
  $('#toast').appendChild(d);
  setTimeout(() => d.remove(), err ? 7000 : 3800);
}
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const fmtSize = n => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
const dirname = p => { const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\')); return i > 0 ? p.slice(0, i) : ''; };
function getPath(o, p) { return p.split('.').reduce((a, k) => (a == null ? a : a[k]), o); }
function setPath(o, p, v) {
  const ks = p.split('.'); const last = ks.pop();
  const t = ks.reduce((a, k) => a[k], o); t[last] = v;
}
const okExt = n => (S.mode === 'pdf' ? ['.pdf'] : ['.dwg', '.dxf']).some(e => n.toLowerCase().endsWith(e));
const newPart = (method = 'region') => ({
  method, layer: '', block: '', tag: '', region: null, rmatch: 'center', regex: '', pick: 'all', index: 1,
  sep: ' ', prefix: '', suffix: '', case: '',
});

/* ------------------------------------------------------------------ mode */
const mapKey = m => 'drawreg.map.' + m;
function loadMapping(m) {
  try {
    const j = JSON.parse(localStorage.getItem(mapKey(m)) || 'null');
    if (j && j.fields && j.options && j.mode === m) return j;
  } catch (e) { /* ignore */ }
  return null;
}
function saveMapping() { try { localStorage.setItem(mapKey(S.mode), JSON.stringify(S.mapping)); } catch (e) { /* ignore */ } }

async function setMode(m, force) {
  if (S.mode && S.mode !== m && !force && (S.files.length || S.sample || S.rows.length)) {
    if (!confirm('Switching the scenario clears the file list, the sample and the results.\n(Your mapping is remembered separately for each scenario.)\n\nContinue?')) return;
  }
  S.mode = m; S.files = []; S.sample = null; S.view = null; S.rows = []; S.test = null; S.arm = null; S.sel = null; S.hl = {}; S.sheetKey = null;
  S.mapping = loadMapping(m) || await api('/api/default_mapping?mode=' + m);
  S.mapping.mode = m;
  $('#modeGate').classList.remove('on');
  $$('#modeSwitch button').forEach(b => b.classList.toggle('on', b.dataset.mode === m));
  $('#modePill').textContent = m === 'pdf' ? 'PDF mode' : 'CAD mode';
  $('#modeHelp').innerHTML = m === 'pdf'
    ? 'Add the <b>.pdf</b> drawings. Title / number are read from <b>PDF layers</b> (optional content groups) or from <b>X/Y regions</b> of each page. Other file types are rejected in this mode.'
    : 'Add the <b>.dwg</b> / <b>.dxf</b> drawings. Title / number are read from <b>block attributes</b> (block name + tag), <b>layer text</b> or <b>X/Y regions</b> of each layout. PDFs are rejected in this mode.';
  $('#mapHelp').innerHTML = m === 'pdf'
    ? 'Each field has one or more <b>sources</b>: <i>PDF layer text</i>, <i>X/Y region</i> (grid cell, rectangle or offset from a corner) or <i>text pattern</i>. Use <b>Pick</b> and then click the text in the drawing.'
    : 'Each field has one or more <b>sources</b>: <i>Block attribute</i> (block + tag), <i>Layer text</i>, <i>X/Y region</i> or <i>text pattern</i>. Use <b>Pick</b> and then click the text in the drawing.';
  $('#sampleInput').accept = m === 'pdf' ? '.pdf' : '.dwg,.dxf';
  $('#fileInput').accept = $('#sampleInput').accept;
  $('#sampleName').textContent = 'No sample attached';
  $('#sheetSel').innerHTML = '';
  renderFiles(); renderFields(); renderLayers(); renderPick(); renderResults(); fillExamples();
  viewerReset();
  goStep(1);
}

function goStep(n) {
  S.step = n;
  $$('.step').forEach((s, i) => s.classList.toggle('on', i + 1 === n));
  $$('#steps button').forEach(b => b.classList.toggle('on', +b.dataset.step === n));
  if (n === 2) { setTimeout(() => { viewerResize(); if (S.view && !V.fitted) viewerFit(); }, 30); }
  if (n === 3) renderRunSummary();
}

/* ------------------------------------------------------------------ files */
function addFiles(list) {
  const have = new Set(S.files.map(f => f.path));
  let n = 0;
  for (const f of list) if (!have.has(f.path)) { S.files.push({ ...f, checked: true }); have.add(f.path); n++; }
  S.files.sort((a, b) => a.path.toLowerCase().localeCompare(b.path.toLowerCase()));
  renderFiles();
  return n;
}
function renderFiles() {
  const tb = $('#fileTbl tbody');
  tb.innerHTML = S.files.map((f, i) => `<tr>
    <td><input type="checkbox" data-i="${i}" ${f.checked ? 'checked' : ''}></td>
    <td>${esc(f.name)}</td><td class="muted small">${esc(dirname(f.path))}</td><td class="num">${fmtSize(f.size)}</td>
    <td><button class="btn small" data-sample="${i}">Use as sample</button> <button class="btn small danger" data-del="${i}">&times;</button></td></tr>`).join('');
  const sel = S.files.filter(f => f.checked).length;
  $('#fileCount').textContent = S.files.length ? `${S.files.length} file(s) · ${sel} selected` : 'No files yet';
}
$('#fileTbl').addEventListener('click', e => {
  const t = e.target;
  if (t.dataset.sample != null) { attachSample({ path: S.files[+t.dataset.sample].path }); goStep(2); }
  if (t.dataset.del != null) { S.files.splice(+t.dataset.del, 1); renderFiles(); }
});
$('#fileTbl').addEventListener('change', e => {
  if (e.target.dataset.i != null) { S.files[+e.target.dataset.i].checked = e.target.checked; renderFiles(); }
});
$('#selAll').onclick = () => { S.files.forEach(f => f.checked = true); renderFiles(); };
$('#selNone').onclick = () => { S.files.forEach(f => f.checked = false); renderFiles(); };
$('#clearFiles').onclick = () => { S.files = []; renderFiles(); };
$('#toStep2').onclick = () => goStep(2);
$('#toStep3').onclick = () => goStep(3);

async function uploadFiles(files) {
  const all = [...files];
  const good = all.filter(f => okExt(f.name));
  const bad = all.length - good.length;
  if (bad) toast(`${bad} file(s) ignored - not valid in ${S.mode.toUpperCase()} mode`, true);
  if (!good.length) return;
  let done = 0, i = 0;
  while (i < good.length) {
    const fd = new FormData(); let bytes = 0; const chunk = [];
    while (i < good.length && chunk.length < 15 && bytes < 120e6) { chunk.push(good[i]); bytes += good[i].size; i++; }
    chunk.forEach(f => fd.append('files', f, f.name));
    fd.append('mode', S.mode); if (S.batch) fd.append('batch', S.batch);
    try {
      const r = await api('/api/upload', { method: 'POST', body: fd });
      S.batch = r.batch; addFiles(r.files); done += r.files.length;
      toast(`Uploaded ${done}/${good.length}`);
    } catch (e) { toast('Upload failed: ' + e.message, true); return; }
  }
  if (S.mode === 'cad' && good.some(f => /\.dwg$/i.test(f.name)) && S.env && !S.env.dwg_converter)
    toast('DWG files need the free LibreDWG converter (dwg2dxf). See README. DXF works without it.', true);
}
$('#fileInput').onchange = e => { uploadFiles(e.target.files); e.target.value = ''; };
$('#dirInput').onchange = e => { uploadFiles(e.target.files); e.target.value = ''; };
const drop = $('#drop');
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', async e => {
  const out = [];
  const walk = async entry => {
    if (entry.isFile) out.push(await new Promise(r => entry.file(r)));
    else if (entry.isDirectory) {
      const rd = entry.createReader();
      let batch;
      do { batch = await new Promise(r => rd.readEntries(r)); for (const x of batch) await walk(x); } while (batch.length);
    }
  };
  const items = [...(e.dataTransfer.items || [])].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (items.length) { for (const it of items) await walk(it); } else out.push(...e.dataTransfer.files);
  uploadFiles(out);
});
async function scanFolder(path) {
  try {
    const r = await post('/api/folder', { path, mode: S.mode, recursive: $('#folderRec').checked });
    const n = addFiles(r.files);
    toast(r.files.length ? `Found ${r.files.length} file(s), ${n} new` : `No ${S.mode.toUpperCase()} files found in that folder (${r.ignored_hint} are ignored in this mode)`, !r.files.length);
  } catch (e) { toast(e.message, true); }
}
$('#folderBtn').onclick = () => { const p = $('#folderPath').value.trim(); if (p) scanFolder(p); };
$('#folderPath').addEventListener('keydown', e => { if (e.key === 'Enter') $('#folderBtn').click(); });
$('#demoBtn').onclick = async () => {
  const r = await api('/api/samples_dir?mode=' + S.mode);
  $('#folderPath').value = r.path; scanFolder(r.path);
};

/* ------------------------------------------------------------------ sample */
async function attachSample(src) {
  try {
    msg('Loading sample…');
    let r;
    if (src instanceof File) {
      const fd = new FormData(); fd.append('file', src, src.name); fd.append('mode', S.mode);
      fd.append('opts', JSON.stringify(S.mapping.options.cad || {}));
      r = await api('/api/sample', { method: 'POST', body: fd });
    } else {
      r = await post('/api/sample', { path: src.path, mode: S.mode });
    }
    S.sample = r; S.test = null; S.hl = {}; S.sel = null;
    $('#sampleName').textContent = r.name;
    fillSheetSel();
    if (!r.sheets.length) { msg(''); toast('This file has no drawable sheets (check Options → sheet source).', true); return; }
    await loadSheet(r.sheets[0].key);
  } catch (e) { msg(''); toast(e.message, true); }
}
function fillSheetSel() {
  $('#sheetSel').innerHTML = (S.sample ? S.sample.sheets : []).map(s => `<option value="${esc(s.key)}">${esc(s.label)}</option>`).join('');
  if (S.sheetKey) $('#sheetSel').value = S.sheetKey;
}
$('#sampleInput').onchange = e => { if (e.target.files[0]) attachSample(e.target.files[0]); e.target.value = ''; };
$('#sheetSel').onchange = e => loadSheet(e.target.value);

async function refreshSheets() {
  if (!S.sample) return;
  try {
    const r = await api(`/api/sample/${S.sample.id}/sheets?opts=${encodeURIComponent(JSON.stringify(S.mapping.options.cad || {}))}`);
    S.sample.sheets = r.sheets; S.sample.layers = r.layers; fillSheetSel();
    if (r.sheets.length) await loadSheet(r.sheets[0].key); else { S.view = null; viewerReset(); toast('No sheets with these options', true); }
  } catch (e) { toast(e.message, true); }
}

async function loadSheet(key) {
  msg('Loading sheet…');
  try {
    const q = S.sample.kind === 'cad' ? '&opts=' + encodeURIComponent(JSON.stringify(S.mapping.options.cad || {})) : '';
    const v = await api(`/api/sample/${S.sample.id}/view?key=${encodeURIComponent(key)}${q}`);
    S.sheetKey = key; S.view = v; S.sel = null; S.hover = null; S.hlLayer = null;
    $('#sheetSel').value = key;
    viewerLoad(v);
    renderLayers(); renderPick(); renderFields();
    msg('');
    await runTest();
    $('#stInfo').textContent = `${v.kind.toUpperCase()} · ${v.texts.length} texts` + (v.size ? ` · ${v.size}` : '');
  } catch (e) { msg(''); toast(e.message, true); }
}
function msg(t) { const m = $('#cvMsg'); m.textContent = t; m.style.display = t ? 'block' : 'none'; }

/* ------------------------------------------------------------------ viewer */
const cv = $('#cv'), ctx = cv.getContext('2d');
const V = { k: 1, tx: 0, ty: 0, w: 0, h: 0, dpr: 1, img: null, tile: null, groups: [], layerVis: [], fitted: false, raf: 0, space: false, drag: null, rect: null };

function viewerReset() {
  V.img = null; V.tile = null; V.groups = []; V.layerVis = []; V.fitted = false; S.view = null;
  $('#cvEmpty').style.display = 'flex'; requestDraw();
}
function viewerResize() {
  const r = $('#cwrap').getBoundingClientRect();
  V.dpr = window.devicePixelRatio || 1; V.w = r.width; V.h = r.height;
  cv.width = Math.round(r.width * V.dpr); cv.height = Math.round(r.height * V.dpr);
  requestDraw();
}
window.addEventListener('resize', debounce(() => { viewerResize(); }, 100));
function dispColor(hex) {
  if (!hex) return '#e6e6e6';
  const n = parseInt(hex.slice(1), 16); let r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  if (r > 240 && g > 240 && b > 240) return '#e8ebf0';
  const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  if (lum < 0.38) { const m = 0.55; r = Math.round(r + (255 - r) * m); g = Math.round(g + (255 - g) * m); b = Math.round(b + (255 - b) * m); }
  return `rgb(${r},${g},${b})`;
}
function viewerLoad(v) {
  $('#cvEmpty').style.display = 'none';
  V.tile = null; V.img = null; V.groups = []; V.layerVis = [];
  if (v.kind === 'pdf') {
    const im = new Image();
    im.onload = () => { requestDraw(); scheduleTile(); };
    im.src = v.image; V.img = im;
  } else {
    const byColor = new Map();
    for (const p of v.polys) {
      const a = Float32Array.from(p.p); let x0 = 1e30, y0 = 1e30, x1 = -1e30, y1 = -1e30;
      for (let i = 0; i < a.length; i += 2) { if (a[i] < x0) x0 = a[i]; if (a[i] > x1) x1 = a[i]; if (a[i + 1] < y0) y0 = a[i + 1]; if (a[i + 1] > y1) y1 = a[i + 1]; }
      const c = dispColor(p.c);
      if (!byColor.has(c)) byColor.set(c, []);
      byColor.get(c).push({ l: p.l, a, x0, y0, x1, y1 });
    }
    V.groups = [...byColor].map(([color, items]) => ({ color, items }));
    V.layerVis = v.layers.map(l => !l.off);
  }
  V.fitted = false; viewerResize(); viewerFit();
}
function viewerFit() {
  if (!S.view) return; const pad = 16;
  V.k = Math.min((V.w - 2 * pad) / S.view.W, (V.h - 2 * pad) / S.view.H);
  V.tx = (V.w - S.view.W * V.k) / 2; V.ty = (V.h - S.view.H * V.k) / 2; V.fitted = true; requestDraw(); scheduleTile();
}
function zoomRect(x0, y0, x1, y1) {
  const pad = 16; V.k = Math.min((V.w - 2 * pad) / (x1 - x0), (V.h - 2 * pad) / (y1 - y0));
  V.tx = (V.w - (x1 - x0) * V.k) / 2 - x0 * V.k; V.ty = (V.h - (y1 - y0) * V.k) / 2 - y0 * V.k; requestDraw(); scheduleTile();
}
function zoomAt(f, px, py) {
  const k = Math.min(Math.max(V.k * f, 0.005), 400);
  V.tx = px - (px - V.tx) * (k / V.k); V.ty = py - (py - V.ty) * (k / V.k); V.k = k; requestDraw(); scheduleTile();
}
const toWorld = (px, py) => [(px - V.tx) / V.k, (py - V.ty) / V.k];
const toScreen = (x, y) => [x * V.k + V.tx, y * V.k + V.ty];
function requestDraw() { if (!V.raf) V.raf = requestAnimationFrame(draw); }

const scheduleTile = debounce(async () => {
  const v = S.view; if (!v || v.kind !== 'pdf' || !V.img || !V.img.naturalWidth) return;
  const ppu = V.img.naturalWidth / v.W;                       // base image pixels per unit
  if (V.k * V.dpr < ppu * 1.2) { V.tile = null; requestDraw(); return; }  // base image is sharp enough
  const [a, b] = toWorld(0, 0), [c, d] = toWorld(V.w, V.h);
  const x0 = Math.max(0, a), y0 = Math.max(0, b), x1 = Math.min(v.W, c), y1 = Math.min(v.H, d);
  if (x1 <= x0 || y1 <= y0) return;
  const w = Math.min(3200, Math.round((x1 - x0) * V.k * V.dpr));
  const url = `/api/sample/${S.sample.id}/crop/${S.sheetKey}.png?x0=${x0}&y0=${y0}&x1=${x1}&y1=${y1}&w=${w}`;
  const im = new Image(); const key = S.sheetKey;
  im.onload = () => { if (key === S.sheetKey) { V.tile = { img: im, x0, y0, x1, y1, ok: true }; requestDraw(); } };
  im.src = url;
}, 260);

function gridSpec() {
  const a = S.arm && S.arm.kind === 'region' ? getArmPart() : null;
  if (a && a.region && a.region.mode === 'grid') return { cols: a.region.cols, rows: a.region.rows, cells: a.region.cells || [], armed: true };
  return { cols: Math.max(1, +$('#gridCols').value || 12), rows: Math.max(1, +$('#gridRows').value || 8), cells: [], armed: false };
}
function regionRectJS(reg, W, H) {
  if (!reg) return null;
  if (reg.mode === 'grid') {
    if (!reg.cells || !reg.cells.length) return null;
    const cs = reg.cells.map(c => c[0]), rs = reg.cells.map(c => c[1]);
    return [Math.min(...cs) / reg.cols * W, Math.min(...rs) / reg.rows * H, (Math.max(...cs) + 1) / reg.cols * W, (Math.max(...rs) + 1) / reg.rows * H];
  }
  if (reg.mode === 'frac') { const r = reg.rect; if (!r) return null; return [Math.min(r[0], r[2]) * W, Math.min(r[1], r[3]) * H, Math.max(r[0], r[2]) * W, Math.max(r[1], r[3]) * H]; }
  if (reg.mode === 'abs') {
    const xs = [...reg.x].map(Number).sort((a, b) => a - b), ys = [...reg.y].map(Number).sort((a, b) => a - b);
    const an = reg.anchor || 'br';
    const x0 = an.endsWith('l') ? xs[0] : W - xs[1], x1 = an.endsWith('l') ? xs[1] : W - xs[0];
    const y0 = an.startsWith('t') ? ys[0] : H - ys[1], y1 = an.startsWith('t') ? ys[1] : H - ys[0];
    return [x0, y0, x1, y1];
  }
  return null;
}
function makeRegion(mode, rect, cur) {
  const v = S.view;
  if (mode === 'frac') return { mode, rect: rect ? [rect[0] / v.W, rect[1] / v.H, rect[2] / v.W, rect[3] / v.H].map(x => Math.round(x * 10000) / 10000) : [0.6, 0.8, 1, 1] };
  if (mode === 'grid') {
    const cols = (cur && cur.cols) || +$('#gridCols').value || 12, rows = (cur && cur.rows) || +$('#gridRows').value || 8; const cells = [];
    if (rect) for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const cx = (c + 0.5) / cols * v.W, cy = (r + 0.5) / rows * v.H;
      if (cx >= rect[0] && cx <= rect[2] && cy >= rect[1] && cy <= rect[3]) cells.push([c, r]);
    }
    return { mode, cols, rows, cells };
  }
  const an = (cur && cur.anchor) || (rect ? ((rect[0] + rect[2]) / 2 < v.W / 2 ? 'l' : 'r') : 'r');
  let anchor = cur && cur.anchor;
  if (!anchor) anchor = ((rect ? (rect[1] + rect[3]) / 2 < v.H / 2 : false) ? 't' : 'b') + an.slice(-1);
  const r = rect || [v.W * 0.6, v.H * 0.8, v.W, v.H];
  const x = anchor.endsWith('l') ? [r[0], r[2]] : [v.W - r[2], v.W - r[0]];
  const y = anchor.startsWith('t') ? [r[1], r[3]] : [v.H - r[3], v.H - r[1]];
  const rd = n => Math.round(n * 100) / 100;
  return { mode: 'abs', anchor, x: x.map(rd), y: y.map(rd) };
}

function draw() {
  V.raf = 0;
  const c = ctx; c.setTransform(V.dpr, 0, 0, V.dpr, 0, 0); c.clearRect(0, 0, V.w, V.h);
  const v = S.view; if (!v) return;
  c.save(); c.translate(V.tx, V.ty); c.scale(V.k, V.k);
  if (v.kind === 'pdf') {
    c.fillStyle = '#fff'; c.fillRect(0, 0, v.W, v.H);
    if (V.img && V.img.complete && V.img.naturalWidth) { c.imageSmoothingQuality = 'high'; c.drawImage(V.img, 0, 0, v.W, v.H); }
    if (V.tile && V.tile.ok) c.drawImage(V.tile.img, V.tile.x0, V.tile.y0, V.tile.x1 - V.tile.x0, V.tile.y1 - V.tile.y0);
    c.strokeStyle = 'rgba(0,0,0,.35)'; c.lineWidth = 1 / V.k; c.strokeRect(0, 0, v.W, v.H);
  } else {
    c.fillStyle = '#1d222b'; c.fillRect(0, 0, v.W, v.H);
    c.strokeStyle = '#3d4756'; c.lineWidth = 1 / V.k; c.strokeRect(0, 0, v.W, v.H);
    drawGeometry();
  }
  c.restore();
  if (v.kind === 'cad') drawCadTexts();
  drawOverlays();
  $('#stZoom').textContent = 'zoom ' + Math.round(V.k / (Math.min((V.w - 32) / v.W, (V.h - 32) / v.H)) * 100) + '%';
}
function drawGeometry() {
  const c = ctx; const [wx0, wy0] = toWorld(0, 0), [wx1, wy1] = toWorld(V.w, V.h); const minS = 0.7 / V.k;
  c.lineWidth = 1 / V.k; c.lineJoin = 'round'; c.lineCap = 'round';
  for (const g of V.groups) {
    c.strokeStyle = g.color; c.beginPath(); let any = false;
    for (const p of g.items) {
      if (V.layerVis[p.l] === false) continue;
      if (p.x1 < wx0 || p.x0 > wx1 || p.y1 < wy0 || p.y0 > wy1) continue;
      if (p.x1 - p.x0 < minS && p.y1 - p.y0 < minS) continue;
      const a = p.a; c.moveTo(a[0], a[1]);
      for (let i = 2; i < a.length; i += 2) c.lineTo(a[i], a[i + 1]);
      any = true;
    }
    if (any) c.stroke();
  }
}
function drawCadTexts() {
  const c = ctx, v = S.view; const lidx = layerIndex();
  for (const t of v.texts) {
    if (t.hidden) continue;
    if (lidx[t.layer] != null && V.layerVis[lidx[t.layer]] === false) continue;
    const px = t.h * V.k * 1.3; if (px < 3.5) continue;
    const [sx, sy] = toScreen(t.bx, t.by);
    if (sx < -300 || sy < -300 || sx > V.w + 300 || sy > V.h + 300) continue;
    c.save(); c.translate(sx, sy); c.rotate(t.rot * Math.PI / 180);
    c.font = px + 'px Arial, Helvetica, sans-serif'; c.fillStyle = dispColor(t.c); c.textBaseline = 'alphabetic';
    const lines = t.t.split('\n');
    for (let i = 0; i < lines.length; i++) c.fillText(lines[i], 0, i * t.lh * V.k);
    c.restore();
  }
}
let _lidx = null, _lidxFor = null;
function layerIndex() {
  if (_lidxFor !== S.view) { _lidx = {}; (S.view.layers || []).forEach((l, i) => { _lidx[l.name] = i; }); _lidxFor = S.view; }
  return _lidx;
}
function boxPath(c, x0, y0, x1, y1) { const [a, b] = toScreen(x0, y0), [d, e] = toScreen(x1, y1); c.rect(a, b, d - a, e - b); }
function drawOverlays() {
  const c = ctx, v = S.view; const W = v.W, H = v.H;
  c.save(); c.lineWidth = 1;
  // text boxes
  if ($('#showTexts').checked) {
    c.strokeStyle = v.kind === 'pdf' ? 'rgba(31,95,191,.45)' : 'rgba(255,200,60,.35)'; c.beginPath();
    for (const t of v.texts) { if (!t.hidden) boxPath(c, t.x0, t.y0, t.x1, t.y1); }
    c.stroke();
  }
  // layer highlight (pdf)
  if (S.hlLayer != null) {
    c.strokeStyle = '#ff9f1a'; c.fillStyle = 'rgba(255,159,26,.22)'; c.beginPath();
    for (const t of v.texts) if (t.layer === S.hlLayer) boxPath(c, t.x0, t.y0, t.x1, t.y1);
    c.fill(); c.stroke();
  }
  // grid
  if ($('#showGrid').checked) {
    const g = gridSpec(); c.strokeStyle = v.kind === 'pdf' ? 'rgba(200,40,40,.35)' : 'rgba(120,190,255,.35)'; c.beginPath();
    for (let i = 0; i <= g.cols; i++) { const [x, y0] = toScreen(i / g.cols * W, 0), [, y1] = toScreen(0, H); c.moveTo(x, y0); c.lineTo(x, y1); }
    for (let j = 0; j <= g.rows; j++) { const [x0, y] = toScreen(0, j / g.rows * H), [x1] = toScreen(W, 0); c.moveTo(x0, y); c.lineTo(x1, y); }
    c.stroke();
    const cw = W / g.cols * V.k, ch = H / g.rows * V.k;
    if (cw > 26 && ch > 18) {
      c.fillStyle = v.kind === 'pdf' ? 'rgba(200,40,40,.55)' : 'rgba(160,210,255,.6)'; c.font = '10px sans-serif'; c.textBaseline = 'top';
      for (let i = 0; i < g.cols; i++) { const [x, y] = toScreen(i / g.cols * W, 0); if (y > -2 && y < V.h) c.fillText(colLetter(i), x + 3, Math.max(y, 0) + 2); }
      for (let j = 0; j < g.rows; j++) { const [x, y] = toScreen(0, j / g.rows * H); if (x > -2 && x < V.w) c.fillText(String(j + 1), Math.max(x, 0) + 3, y + 2); }
    }
    if (g.armed) {
      c.fillStyle = 'rgba(240,160,32,.35)'; c.strokeStyle = '#f0a020'; c.lineWidth = 2; c.beginPath();
      for (const [ci, ri] of g.cells) boxPath(c, ci / g.cols * W, ri / g.rows * H, (ci + 1) / g.cols * W, (ri + 1) / g.rows * H);
      c.fill(); c.stroke(); c.lineWidth = 1;
    }
  }
  // mapped regions
  S.mapping.fields.forEach((f, fi) => {
    const col = COLORS[fi % COLORS.length];
    (f.parts || []).forEach((p, pi) => {
      const r = regionRectJS(p.region, W, H); if (!r) return;
      const armed = S.arm && S.arm.fi === fi && S.arm.pi === pi;
      c.save(); c.strokeStyle = col; c.lineWidth = armed ? 3 : 2; c.setLineDash([6, 4]); c.beginPath(); boxPath(c, ...r); c.stroke(); c.restore();
      const [sx, sy] = toScreen(r[0], r[1]); c.fillStyle = col; c.font = '600 11px sans-serif'; c.textBaseline = 'bottom';
      const lab = f.label + (f.parts.length > 1 ? ' #' + (pi + 1) : ''); const tw = c.measureText(lab).width + 8;
      c.fillRect(sx, sy - 15, tw, 15); c.fillStyle = '#fff'; c.fillText(lab, sx + 4, sy - 2);
    });
  });
  // matched texts
  S.mapping.fields.forEach((f, fi) => {
    const ids = S.hl[f.key]; if (!ids || !ids.length) return; const col = COLORS[fi % COLORS.length];
    c.strokeStyle = col; c.fillStyle = col + '40'; c.lineWidth = 2; c.beginPath();
    const set = new Set(ids);
    for (const t of v.texts) if (set.has(t.id)) boxPath(c, t.x0, t.y0, t.x1, t.y1);
    c.fill(); c.stroke();
  });
  // hover / selected
  const one = (id, stroke, w) => { const t = v.texts.find(x => x.id === id); if (!t) return; c.strokeStyle = stroke; c.lineWidth = w; c.beginPath(); boxPath(c, t.x0, t.y0, t.x1, t.y1); c.stroke(); };
  if (S.hover != null && S.hover !== S.sel) one(S.hover, '#ffffff', 1.5);
  if (S.sel != null) one(S.sel, '#ff3b30', 2.5);
  // rubber band
  if (V.rect) { c.strokeStyle = '#f0a020'; c.fillStyle = 'rgba(240,160,32,.2)'; c.lineWidth = 2; c.beginPath(); boxPath(c, ...V.rect); c.fill(); c.stroke(); }
  c.restore();
}

function textAt(wx, wy) {
  const v = S.view; let best = null, ba = 1e30; const tol = 2 / V.k;
  for (const t of v.texts) {
    if (t.hidden) continue;
    if (wx >= t.x0 - tol && wx <= t.x1 + tol && wy >= t.y0 - tol && wy <= t.y1 + tol) {
      const a = (t.x1 - t.x0) * (t.y1 - t.y0); if (a < ba) { ba = a; best = t; }
    }
  }
  return best;
}
function getArmPart() { const a = S.arm; return a ? S.mapping.fields[a.fi].parts[a.pi] : null; }

cv.addEventListener('contextmenu', e => e.preventDefault());
cv.addEventListener('wheel', e => {
  if (!S.view) return; e.preventDefault();
  const r = cv.getBoundingClientRect(); zoomAt(e.deltaY < 0 ? 1.18 : 1 / 1.18, e.clientX - r.left, e.clientY - r.top);
}, { passive: false });
cv.addEventListener('pointerdown', e => {
  if (!S.view) return; cv.setPointerCapture(e.pointerId);
  const r = cv.getBoundingClientRect(); const px = e.clientX - r.left, py = e.clientY - r.top;
  const draw = S.tool === 'draw' && e.button === 0 && !V.space;
  V.drag = { sx: px, sy: py, tx: V.tx, ty: V.ty, moved: false, draw, btn: e.button, w0: toWorld(px, py) };
  cv.style.cursor = draw ? 'crosshair' : 'grabbing';
});
cv.addEventListener('pointermove', e => {
  if (!S.view) return;
  const r = cv.getBoundingClientRect(); const px = e.clientX - r.left, py = e.clientY - r.top; const [wx, wy] = toWorld(px, py);
  const d = V.drag;
  if (d) {
    if (Math.abs(px - d.sx) + Math.abs(py - d.sy) > 3) d.moved = true;
    if (d.draw) { if (d.moved) { V.rect = [Math.min(d.w0[0], wx), Math.min(d.w0[1], wy), Math.max(d.w0[0], wx), Math.max(d.w0[1], wy)]; requestDraw(); } }
    else { V.tx = d.tx + (px - d.sx); V.ty = d.ty + (py - d.sy); requestDraw(); }
  } else {
    const t = textAt(wx, wy); const id = t ? t.id : null;
    if (id !== S.hover) { S.hover = id; requestDraw(); }
    cv.style.cursor = S.tool === 'draw' ? 'crosshair' : (t ? 'pointer' : 'grab');
  }
  const v = S.view, g = gridSpec();
  const inside = wx >= 0 && wy >= 0 && wx <= v.W && wy <= v.H;
  const cell = inside ? colLetter(Math.min(g.cols - 1, Math.floor(wx / v.W * g.cols))) + (Math.min(g.rows - 1, Math.floor(wy / v.H * g.rows)) + 1) : '-';
  const u = v.kind === 'pdf' ? 'pt' : '';
  $('#stCursor').textContent = `x ${wx.toFixed(1)}${u}  y ${wy.toFixed(1)}${u}  (${(wx / v.W * 100).toFixed(1)}%, ${(wy / v.H * 100).toFixed(1)}%)  cell ${cell}  | from bottom-right: ${(v.W - wx).toFixed(1)}, ${(v.H - wy).toFixed(1)}`;
});
cv.addEventListener('pointerup', e => {
  const d = V.drag; V.drag = null; if (!S.view || !d) return;
  cv.style.cursor = S.tool === 'draw' ? 'crosshair' : 'grab';
  const r = cv.getBoundingClientRect(); const [wx, wy] = toWorld(e.clientX - r.left, e.clientY - r.top);
  if (d.draw && d.moved) { const rect = V.rect; V.rect = null; finishRect(rect); requestDraw(); return; }
  V.rect = null;
  if (d.moved) { scheduleTile(); return; }
  if (e.button === 0) handleClick(wx, wy);
});
document.addEventListener('keydown', e => {
  if (e.code === 'Space' && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) { V.space = true; }
  if (e.key === 'Escape') { if (S.arm) disarm(); }
});
document.addEventListener('keyup', e => { if (e.code === 'Space') V.space = false; });

function handleClick(wx, wy) {
  const v = S.view;
  if (S.arm && S.arm.kind === 'region') {
    const p = getArmPart();
    if (p.region && p.region.mode === 'grid') {
      if (wx < 0 || wy < 0 || wx > v.W || wy > v.H) return;
      const c = Math.min(p.region.cols - 1, Math.floor(wx / v.W * p.region.cols)), r = Math.min(p.region.rows - 1, Math.floor(wy / v.H * p.region.rows));
      const i = p.region.cells.findIndex(x => x[0] === c && x[1] === r);
      if (i >= 0) p.region.cells.splice(i, 1); else p.region.cells.push([c, r]);
      mappingChanged(true); return;
    }
    toast('Switch to “Draw region” and drag a rectangle (tool is selected for you).'); setTool('draw'); return;
  }
  const t = textAt(wx, wy);
  if (S.arm && S.arm.kind === 'text') {
    if (!t) { toast('Click on a text to use it', true); return; }
    const f = S.mapping.fields[S.arm.fi]; const old = f.parts[S.arm.pi];
    const np = autoPartFromText(t); np.pick = old.pick; np.sep = old.sep; f.parts[S.arm.pi] = np;
    disarm(); mappingChanged(true); S.sel = t.id; renderPick(); return;
  }
  S.sel = t ? t.id : null; renderPick(); requestDraw();
}
function finishRect(rect) {
  if (!S.arm || S.arm.kind !== 'region') { return; }
  const p = getArmPart(); const mode = (p.region && p.region.mode) || 'frac';
  const reg = makeRegion(mode, rect, p.region || undefined);
  if (mode === 'grid') { reg.cols = p.region.cols; reg.rows = p.region.rows; }
  p.region = reg; disarm(); mappingChanged(true);
}
function setTool(t) {
  S.tool = t; $$('#toolSeg button').forEach(b => b.classList.toggle('on', b.dataset.tool === t));
  cv.style.cursor = t === 'draw' ? 'crosshair' : 'grab';
}
$$('#toolSeg button').forEach(b => b.onclick = () => setTool(b.dataset.tool));
$('#zIn').onclick = () => zoomAt(1.4, V.w / 2, V.h / 2);
$('#zOut').onclick = () => zoomAt(1 / 1.4, V.w / 2, V.h / 2);
$('#zFit').onclick = viewerFit;
$('#zTB').onclick = () => { if (S.view) zoomRect(S.view.W * 0.52, S.view.H * 0.55, S.view.W, S.view.H); };
['showGrid', 'showTexts', 'gridCols', 'gridRows'].forEach(id => $('#' + id).addEventListener('input', requestDraw));

function arm(kind, fi, pi) {
  if (!S.view) { toast('Attach a sample drawing first', true); return; }
  S.arm = { kind, fi, pi };
  const p = getArmPart();
  if (kind === 'region') {
    if (!p.region) p.region = makeRegion('grid', null);
    if (p.region.mode !== 'grid') setTool('draw'); else setTool('pan');
    if (p.region.mode === 'grid') $('#showGrid').checked = true;
    msg(p.region.mode === 'grid' ? 'Click grid cells (or drag a rectangle with “Draw region”) to select the cell(s). Esc = done' : 'Drag a rectangle on the drawing (Esc = cancel)');
    if (p.region.mode === 'grid') setTool('pan');
  } else { setTool('pan'); msg('Click the text you want to use for “' + S.mapping.fields[fi].label + '” (Esc = cancel)'); }
  renderFields(); requestDraw();
}
function disarm() { S.arm = null; msg(''); setTool('pan'); renderFields(); requestDraw(); }

function autoPartFromText(t) {
  const v = S.view, p = newPart('region');
  if (S.mode === 'cad' && t.kind === 'attrib') { p.method = 'block_attr'; p.block = t.block; p.tag = t.tag; return p; }
  const same = v.texts.filter(x => x.layer === t.layer && !x.hidden && (x.block || '') === (t.block || '')).length;
  const pad = Math.max(t.h * 0.6, Math.max(v.W, v.H) * 0.002);
  const rect = [Math.max(0, t.x0 - pad) / v.W, Math.max(0, t.y0 - pad) / v.H, Math.min(v.W, t.x1 + pad) / v.W, Math.min(v.H, t.y1 + pad) / v.H].map(x => Math.round(x * 10000) / 10000);
  if (t.layer && t.layer !== '0') {
    p.method = 'layer_text'; p.layer = t.layer; if (S.mode === 'cad' && t.block) p.block = t.block;
    if (same > 1) p.region = { mode: 'frac', rect };
  } else { p.method = 'region'; p.region = { mode: 'frac', rect }; }
  return p;
}

/* ------------------------------------------------------------------ layers + pick card */
function renderLayers() {
  const box = $('#layerList'); const v = S.view;
  if (!v) { box.innerHTML = ''; $('#layerHint').textContent = ''; return; }
  $('#layerHint').textContent = v.kind === 'cad' ? '· click = show/hide, double-click = isolate' : '· click = highlight the texts of a layer';
  box.innerHTML = v.layers.map((l, i) => {
    const off = v.kind === 'cad' ? V.layerVis[i] === false : false;
    const hl = v.kind === 'pdf' && S.hlLayer === l.name && S.hlLayer != null;
    return `<span class="lay ${off ? 'off' : ''} ${hl ? 'hl' : ''}" data-i="${i}">${esc(l.label || l.name || '(none)')}<i>${l.n || ''}</i></span>`;
  }).join('') || '<span class="muted small">no layers</span>';
}
$('#layerList').addEventListener('click', e => {
  const t = e.target.closest('.lay'); if (!t || !S.view) return; const i = +t.dataset.i;
  if (S.view.kind === 'cad') V.layerVis[i] = V.layerVis[i] === false; else S.hlLayer = S.hlLayer === S.view.layers[i].name ? null : S.view.layers[i].name;
  renderLayers(); requestDraw();
});
$('#layerList').addEventListener('dblclick', e => {
  const t = e.target.closest('.lay'); if (!t || !S.view || S.view.kind !== 'cad') return; const i = +t.dataset.i;
  const only = V.layerVis.every((x, j) => (j === i) === x);
  V.layerVis = V.layerVis.map((_, j) => only ? !S.view.layers[j].off : j === i); renderLayers(); requestDraw();
});
function cellOf(t) {
  const g = gridSpec(), v = S.view; const cx = (t.x0 + t.x1) / 2, cy = (t.y0 + t.y1) / 2;
  return colLetter(Math.min(g.cols - 1, Math.max(0, Math.floor(cx / v.W * g.cols)))) + (Math.min(g.rows - 1, Math.max(0, Math.floor(cy / v.H * g.rows))) + 1);
}
function renderPick() {
  const box = $('#pickCard'); const v = S.view; const t = v && v.texts.find(x => x.id === S.sel);
  if (!t) { box.innerHTML = '<div class="muted small">Click any text in the drawing to inspect it, then map it to a field.</div>'; return; }
  const firstFree = Math.max(0, S.mapping.fields.findIndex(f => !(f.parts || []).length));
  box.innerHTML = `<div class="small"><b>“${esc(t.t.replace(/\n/g, ' ⏎ '))}”</b></div>
   <div class="small muted">${t.kind === 'attrib' ? 'block attribute' : t.kind}${t.vp ? ' (via viewport)' : ''} · layer <b>${esc(t.layer || '(none)')}</b>${t.block ? ' · block <b>' + esc(t.block) + '</b>' : ''}${t.tag ? ' · tag <b>' + esc(t.tag) + '</b>' : ''}
   · cell <b>${cellOf(t)}</b> · x ${(t.x0 / v.W * 100).toFixed(1)}–${(t.x1 / v.W * 100).toFixed(1)}% · y ${(t.y0 / v.H * 100).toFixed(1)}–${(t.y1 / v.H * 100).toFixed(1)}%</div>
   <div class="row gap" style="margin-top:6px"><select id="pickField">${S.mapping.fields.map((f, i) => `<option value="${i}" ${i === firstFree ? 'selected' : ''}>${esc(f.label)}</option>`).join('')}</select>
   <button class="btn small primary" id="pickAdd">Use as source for this field</button></div>`;
  $('#pickAdd').onclick = () => {
    const f = S.mapping.fields[+$('#pickField').value]; f.parts = f.parts || []; f.parts.push(autoPartFromText(t));
    if (f.parts.length > 1 && f.mode === 'first') { /* keep fallback chain */ }
    mappingChanged(true); toast(`Added a source to “${f.label}”`);
  };
}

/* ------------------------------------------------------------------ mapping UI */
const METHODS = {
  cad: [['block_attr', 'Block attribute (block + tag)'], ['layer_text', 'Layer text'], ['region', 'X/Y region'], ['pattern', 'Text pattern (regex)']],
  pdf: [['layer_text', 'PDF layer text'], ['region', 'X/Y region'], ['pattern', 'Text pattern (regex)']],
};
function dl() {
  const v = S.view; if (!v) return '';
  const layers = v.layers.map(l => l.name).filter(Boolean), blocks = [...new Set(v.texts.map(t => t.block).filter(Boolean))], tags = [...new Set(v.texts.map(t => t.tag).filter(Boolean))];
  return `<datalist id="dlLayers">${layers.map(x => `<option value="${esc(x)}">`).join('')}</datalist><datalist id="dlBlocks">${blocks.map(x => `<option value="${esc(x)}">`).join('')}</datalist><datalist id="dlTags">${tags.map(x => `<option value="${esc(x)}">`).join('')}</datalist>`;
}
const inp = (path, val, ph, extra = '') => `<input type="text" data-p="${path}" value="${esc(val)}" placeholder="${esc(ph || '')}" ${extra}>`;
function regionHTML(fi, pi, p) {
  const r = p.region; if (!r) return '';
  const base = `fields.${fi}.parts.${pi}.region`;
  let body = '';
  if (r.mode === 'grid') {
    body = `<div class="r"><label class="f">Columns<input type="number" min="1" max="60" data-p="${base}.cols" data-t="num" data-rr="1" value="${r.cols}"></label>
      <label class="f">Rows<input type="number" min="1" max="60" data-p="${base}.rows" data-t="num" data-rr="1" value="${r.rows}"></label></div>
      <div class="small">Cells: ${(r.cells || []).length ? r.cells.map(c => `<span class="cell">${colLetter(c[0])}${c[1] + 1}</span>`).join('') : '<span class="muted">none selected</span>'}
      <button class="btn small" data-act="clearcells" data-fi="${fi}" data-pi="${pi}">clear</button></div>`;
  } else if (r.mode === 'frac') {
    const rc = r.rect || [0, 0, 1, 1];
    body = `<div class="r">${['X from %', 'Y from %', 'X to %', 'Y to %'].map((l, k) => `<label class="f">${l}<input type="number" step="0.1" data-p="${base}.rect.${k}" data-t="pct" value="${(rc[k] * 100).toFixed(1)}"></label>`).join('')}</div>
      <div class="muted small">Percent of the sheet, measured from the top-left corner.</div>`;
  } else {
    body = `<div class="r"><label class="f">Measured from<select data-p="${base}.anchor" data-rr="1">${[['br', 'bottom-right'], ['bl', 'bottom-left'], ['tr', 'top-right'], ['tl', 'top-left']].map(([k, l]) => `<option value="${k}" ${r.anchor === k ? 'selected' : ''}>${l} corner</option>`).join('')}</select></label>
      <button class="btn small" data-act="nearest" data-fi="${fi}" data-pi="${pi}" title="Re-anchor to the nearest corner keeping the same area">nearest corner</button></div>
      <div class="r">${[['X near', 'x.0'], ['X far', 'x.1'], ['Y near', 'y.0'], ['Y far', 'y.1']].map(([l, k]) => `<label class="f">${l}<input type="number" step="any" data-p="${base}.${k}" data-t="num" value="${r[k[0]][+k[2]]}"></label>`).join('')}</div>
      <div class="muted small">Distances in sheet units (${S.mode === 'pdf' ? 'PDF points' : 'drawing units'}) inward from the chosen corner &mdash; the same title-block position works for any sheet size.</div>`;
  }
  return `<div class="r" style="margin-top:6px"><label class="f">Region type<select data-p="${base}.mode" data-regmode="1" data-fi="${fi}" data-pi="${pi}">
      <option value="grid" ${r.mode === 'grid' ? 'selected' : ''}>Grid cells (X/Y grid)</option><option value="frac" ${r.mode === 'frac' ? 'selected' : ''}>Rectangle (% of sheet)</option><option value="abs" ${r.mode === 'abs' ? 'selected' : ''}>Offsets from a corner</option></select></label>
      <label class="f">Text counts if<select data-p="fields.${fi}.parts.${pi}.rmatch">${[['center', 'its centre is inside'], ['any', 'it overlaps'], ['inside', 'fully inside']].map(([k, l]) => `<option value="${k}" ${p.rmatch === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <button class="btn small primary" data-act="armregion" data-fi="${fi}" data-pi="${pi}">${r.mode === 'grid' ? 'Select cells on drawing' : 'Draw on drawing'}</button></div>${body}`;
}
function partHTML(f, fi, p, pi) {
  const b = `fields.${fi}.parts.${pi}`; const cad = S.mode === 'cad';
  const armed = S.arm && S.arm.fi === fi && S.arm.pi === pi;
  const opts = METHODS[S.mode].map(([k, l]) => `<option value="${k}" ${p.method === k ? 'selected' : ''}>${l}</option>`).join('');
  let fields = '';
  if (p.method === 'block_attr') fields = `<div class="r"><label class="f">Block name (wildcards * ?)${inp(b + '.block', p.block, 'e.g. TB_A1*', 'list="dlBlocks"')}</label><label class="f">Attribute tag${inp(b + '.tag', p.tag, 'e.g. DWG_NO', 'list="dlTags"')}</label></div>
     <div class="r"><label class="f">Layer (optional)${inp(b + '.layer', p.layer, 'any', 'list="dlLayers"')}</label></div>`;
  else if (p.method === 'layer_text') fields = `<div class="r"><label class="f">${cad ? 'CAD layer' : 'PDF layer'} name (wildcards * ?)${inp(b + '.layer', p.layer, 'e.g. A-TITLE', 'list="dlLayers"')}</label>${cad ? `<label class="f">Block (optional)${inp(b + '.block', p.block, 'any', 'list="dlBlocks"')}</label>` : ''}</div>`;
  else if (p.method === 'region') fields = `<div class="r"><label class="f">${cad ? 'CAD layer' : 'PDF layer'} (optional filter)${inp(b + '.layer', p.layer, 'any layer', 'list="dlLayers"')}</label></div>`;
  else fields = `<div class="r"><label class="f">Regular expression (group 1 is used)${inp(b + '.regex', p.regex, 'e.g. (CT-[A-Z]{3}-DWG-\\d+)')}</label></div>
     <div class="r"><label class="f">Layer (optional)${inp(b + '.layer', p.layer, 'any', 'list="dlLayers"')}</label></div>`;
  const restrict = p.method === 'region' ? '' : `<label class="chk"><input type="checkbox" data-act="toggleregion" data-fi="${fi}" data-pi="${pi}" ${p.region ? 'checked' : ''}> also restrict to an X/Y region</label>`;
  const more = `<details class="more"><summary>More options</summary><div class="grid2">
     <label class="f">When several texts match<select data-p="${b}.pick">${['all:join all', 'first:first', 'last:last', 'longest:longest', 'shortest:shortest', 'index:Nth'].map(x => { const [k, l] = x.split(':'); return `<option value="${k}" ${p.pick === k ? 'selected' : ''}>${l}</option>`; }).join('')}</select></label>
     <label class="f">N (for Nth)<input type="number" min="1" data-p="${b}.index" data-t="num" value="${p.index}"></label>
     <label class="f">Join text with${inp(b + '.sep', p.sep, '" "')}</label>
     <label class="f">Clean-up regex (keep group 1)${p.method === 'pattern' ? '<input disabled placeholder="n/a">' : inp(b + '.regex', p.regex, 'optional')}</label>
     <label class="f">Prefix${inp(b + '.prefix', p.prefix)}</label><label class="f">Suffix${inp(b + '.suffix', p.suffix)}</label>
     <label class="f">Letter case<select data-p="${b}.case">${[['', 'as is'], ['upper', 'UPPER'], ['lower', 'lower'], ['title', 'Title']].map(([k, l]) => `<option value="${k}" ${p.case === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div></details>`;
  return `<div class="part ${armed ? 'armed' : ''}" data-part="${fi}.${pi}">
    <div class="r"><label class="f" style="flex:2">Source ${pi + 1} &mdash; method<select data-p="${b}.method" data-method="1" data-fi="${fi}" data-pi="${pi}">${opts}</select></label>
      <button class="btn small ${armed && S.arm.kind === 'text' ? 'primary' : ''}" data-act="armtext" data-fi="${fi}" data-pi="${pi}" title="Then click a text in the drawing">&#127919; Pick</button>
      ${f.parts.length > 1 ? `<button class="btn small" data-act="up" data-fi="${fi}" data-pi="${pi}" title="move up">&uarr;</button><button class="btn small" data-act="down" data-fi="${fi}" data-pi="${pi}" title="move down">&darr;</button>` : ''}
      <button class="btn small danger" data-act="delpart" data-fi="${fi}" data-pi="${pi}">&times;</button></div>
    ${fields}${restrict}${regionHTML(fi, pi, p)}${more}
    <div class="res" data-res="${fi}.${pi}"></div></div>`;
}
function fieldHTML(f, fi) {
  const col = COLORS[fi % COLORS.length]; f.parts = f.parts || [];
  return `<div class="field"><div class="fhead"><span class="sw" style="background:${col}"></span>
     <input type="text" class="lbl" data-p="fields.${fi}.label" value="${esc(f.label)}" title="Column title in Excel">
     <label class="chk"><input type="checkbox" data-p="fields.${fi}.required" ${f.required ? 'checked' : ''}> required</label>
     <select data-p="fields.${fi}.mode" data-rr="1" title="How several sources are combined"><option value="first" ${f.mode === 'first' ? 'selected' : ''}>first source that finds text</option><option value="assemble" ${f.mode === 'assemble' ? 'selected' : ''}>assemble all sources</option></select>
     ${f.mode === 'assemble' ? `<label class="chk">joiner <input type="text" class="n3" data-p="fields.${fi}.join" value="${esc(f.join)}"></label>` : ''}
     <span style="margin-left:auto"></span><button class="btn small danger" data-act="delfield" data-fi="${fi}" title="Remove field">&times;</button></div>
     <div class="fval" data-fval="${fi}"></div>
     ${f.parts.map((p, pi) => partHTML(f, fi, p, pi)).join('')}
     <div style="padding:6px 10px 10px"><button class="btn small" data-act="addpart" data-fi="${fi}">+ Add source</button>
     ${f.parts.length ? '' : '<span class="muted small"> No source yet &mdash; add one, or click a text in the drawing.</span>'}</div></div>`;
}
function renderFields() {
  const sc = $('.mapCol') ? $('.mapCol').scrollTop : 0;
  $('#fields').innerHTML = dl() + S.mapping.fields.map(fieldHTML).join('');
  $('.mapCol').scrollTop = sc; updateResults();
}
const scheduleTest = debounce(() => runTest(), 350);
function mappingChanged(rerender) {
  saveMapping(); if (rerender) renderFields(); requestDraw(); scheduleTest(); renderPick();
}
$('#fields').addEventListener('input', e => {
  const t = e.target; if (!t.dataset.p || t.dataset.regmode || t.dataset.method || t.type === 'select-one') return;
  applyInput(t);
});
$('#fields').addEventListener('change', e => {
  const t = e.target;
  if (t.dataset.act === 'toggleregion') {
    const p = S.mapping.fields[+t.dataset.fi].parts[+t.dataset.pi]; p.region = t.checked ? makeRegion('grid', null) : null; mappingChanged(true); return;
  }
  if (!t.dataset.p) return;
  if (t.dataset.regmode) {
    const fi = +t.dataset.fi, pi = +t.dataset.pi; const p = S.mapping.fields[fi].parts[pi]; const mode = t.value;
    const rect = S.view ? regionRectJS(p.region, S.view.W, S.view.H) : null;
    p.region = makeRegion(mode, rect, mode === 'grid' && p.region && p.region.cols ? { cols: p.region.cols, rows: p.region.rows } : undefined);
    if (S.arm) disarm(); mappingChanged(true); return;
  }
  if (t.dataset.method) {
    const p = S.mapping.fields[+t.dataset.fi].parts[+t.dataset.pi]; p.method = t.value;
    if (p.method === 'region' && !p.region) p.region = makeRegion('grid', null);
    mappingChanged(true); return;
  }
  applyInput(t); if (t.dataset.rr) mappingChanged(true);
});
function applyInput(t) {
  let v = t.type === 'checkbox' ? t.checked : t.value;
  if (t.dataset.t === 'num') v = parseFloat(v); if (t.dataset.t === 'pct') v = parseFloat(v) / 100;
  if ((t.dataset.t === 'num' || t.dataset.t === 'pct') && isNaN(v)) return;
  setPath(S.mapping, t.dataset.p, v);
  const m = t.dataset.p.match(/region\.cols|region\.rows/);
  if (m) { const pm = t.dataset.p.replace(/\.(cols|rows)$/, ''); const r = getPath(S.mapping, pm); if (r) r.cells = (r.cells || []).filter(c => c[0] < r.cols && c[1] < r.rows); }
  saveMapping(); requestDraw(); scheduleTest();
}
$('#fields').addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b || b.tagName === 'INPUT') return;
  const fi = +b.dataset.fi, pi = +b.dataset.pi, act = b.dataset.act; const f = S.mapping.fields[fi];
  if (act === 'addpart') { f.parts.push(newPart(S.mode === 'cad' ? 'block_attr' : 'layer_text')); mappingChanged(true); }
  else if (act === 'delpart') { if (S.arm) disarm(); f.parts.splice(pi, 1); mappingChanged(true); }
  else if (act === 'up' && pi > 0) { [f.parts[pi - 1], f.parts[pi]] = [f.parts[pi], f.parts[pi - 1]]; mappingChanged(true); }
  else if (act === 'down' && pi < f.parts.length - 1) { [f.parts[pi + 1], f.parts[pi]] = [f.parts[pi], f.parts[pi + 1]]; mappingChanged(true); }
  else if (act === 'delfield') { if (confirm(`Remove field “${f.label}”?`)) { S.mapping.fields.splice(fi, 1); mappingChanged(true); } }
  else if (act === 'armtext') { if (S.arm && S.arm.kind === 'text' && S.arm.fi === fi && S.arm.pi === pi) disarm(); else arm('text', fi, pi); }
  else if (act === 'armregion') { if (S.arm && S.arm.kind === 'region' && S.arm.fi === fi && S.arm.pi === pi) disarm(); else arm('region', fi, pi); }
  else if (act === 'clearcells') { f.parts[pi].region.cells = []; mappingChanged(true); }
  else if (act === 'nearest') {
    const p = f.parts[pi]; const rect = regionRectJS(p.region, S.view.W, S.view.H); if (rect) { p.region = makeRegion('abs', rect); mappingChanged(true); }
  }
});
$('#addField').onclick = () => {
  const n = prompt('Name of the new field / column (e.g. Discipline, Status, Issue Date):'); if (!n) return;
  const key = n.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'field' + S.mapping.fields.length;
  let k = key, i = 2; while (S.mapping.fields.some(f => f.key === k)) k = key + '_' + (i++);
  S.mapping.fields.push({ key: k, label: n, required: false, mode: 'first', join: '-', parts: [] });
  mappingChanged(true); renderPick();
};
$('#profSave').onclick = () => {
  const blob = new Blob([JSON.stringify(S.mapping, null, 2)], { type: 'application/json' });
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `drawings_register_profile_${S.mode}.json`; a.click();
};
$('#profLoad').onchange = async e => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  try {
    const j = JSON.parse(await f.text());
    if (!j.fields || !j.options) throw new Error('not a profile file');
    if (j.mode !== S.mode) throw new Error(`This profile is for ${String(j.mode).toUpperCase()} mode. Switch the scenario first.`);
    S.mapping = j; mappingChanged(true); toast('Profile loaded');
    if (S.sample && S.mode === 'cad') refreshSheets();
  } catch (err) { toast('Cannot load profile: ' + err.message, true); }
};
async function fillExamples() {
  const sel = $('#profExamples'); if (!sel) return;
  try {
    const r = await api('/api/profiles?mode=' + S.mode);
    sel.innerHTML = '<option value="">Load an example profile…</option>' + r.profiles.map(n => `<option value="${esc(n)}">${esc(n.replace(/_/g, ' '))}</option>`).join('');
  } catch (e) { /* optional */ }
}
$('#profExamples').onchange = async e => {
  const n = e.target.value; e.target.value = ''; if (!n) return;
  try {
    const j = await api('/api/profiles/' + encodeURIComponent(n));
    j.mode = S.mode; S.mapping = j; S.hl = {}; mappingChanged(true); toast('Loaded example profile: ' + n);
    if (S.sample && S.mode === 'cad') refreshSheets();
  } catch (err) { toast('Cannot load profile: ' + err.message, true); }
};
$('#profReset').onclick = async () => {
  if (!confirm('Reset all field mappings and options to defaults?')) return;
  S.mapping = await api('/api/default_mapping?mode=' + S.mode); S.mapping.mode = S.mode; S.hl = {}; mappingChanged(true);
};

async function runTest() {
  if (!S.sample || !S.view) { updateResults(); return; }
  const tok = (runTest.tok = (runTest.tok || 0) + 1);
  try {
    const r = await post('/api/test', { sample_id: S.sample.id, key: S.sheetKey, mapping: S.mapping });
    if (tok !== runTest.tok) return;
    S.test = r; S.hl = {}; for (const k in r.fields) S.hl[k] = r.fields[k].ids;
    updateResults(); requestDraw();
  } catch (e) { toast(e.message, true); }
}
function updateResults() {
  const r = S.test;
  S.mapping.fields.forEach((f, fi) => {
    const fv = $(`[data-fval="${fi}"]`); if (!fv) return;
    const res = r && r.fields[f.key];
    if (!S.view) fv.innerHTML = '<span class="muted">attach a sample to test</span>';
    else if (!f.parts.length) fv.innerHTML = '<span class="muted">not mapped</span>';
    else if (!res) fv.innerHTML = '<span class="muted">…</span>';
    else {
      fv.className = 'fval' + (res.value ? '' : ' miss');
      fv.innerHTML = res.value ? `Result: <b>${esc(res.value)}</b>` : 'Result: <b>— nothing found —</b>';
      if (res.warnings && res.warnings.length) fv.innerHTML += ` <span class="muted small">(${esc(res.warnings.join('; '))})</span>`;
    }
    f.parts.forEach((p, pi) => {
      const el = $(`[data-res="${fi}.${pi}"]`); if (!el) return; const pr = res && res.parts[pi];
      el.innerHTML = !pr ? '' : pr.value ? `<span class="ok">&#10003;</span> <code>${esc(pr.value)}</code>` : `<span class="no">no match${pr.warning ? ' — ' + esc(pr.warning) : ''}</span>`;
    });
  });
  const ai = $('#autoInfo');
  ai.textContent = r ? `This sheet: size ${r.size || '?'} · scale ${r.auto_scale || 'not detected'}${r.auto_scale_source ? ' (' + r.auto_scale_source + ')' : ''}` : '';
}

/* ------------------------------------------------------------------ options dialog */
function openOptions() {
  const o = S.mapping.options; o.cad = o.cad || {}; o.pdf = o.pdf || {};
  const common = `<label class="f"><span><input type="checkbox" id="oScale" ${o.auto_scale ? 'checked' : ''}> Auto-detect drawing scale when the Scale field is empty</span></label>
    <label class="f"><span><input type="checkbox" id="oSize" ${o.auto_size ? 'checked' : ''}> Detect sheet size (A0…A4 / ANSI)</span></label>
    <label class="f"><span><input type="checkbox" id="oSkip" ${o.skip_empty ? 'checked' : ''}> Skip sheets where nothing was found (cover pages, empty layouts)</span></label>`;
  const cad = `<label class="f">Which sheets per CAD file?<select id="oSrc"><option value="paper" ${o.cad.sheet_source === 'paper' ? 'selected' : ''}>Paper-space layouts with text (fallback: Model)</option><option value="model" ${o.cad.sheet_source === 'model' ? 'selected' : ''}>Model space only</option><option value="all" ${o.cad.sheet_source === 'all' ? 'selected' : ''}>Model + all layouts</option></select></label>
    <label class="f">Exclude layouts named (wildcards, comma separated)<input type="text" id="oExc" value="${esc(o.cad.exclude_layouts)}" placeholder="e.g. *template*, Spare*"></label>
    <label class="f">Sheet-frame layer (optional – makes the X/Y grid follow the border)<input type="text" id="oFrame" value="${esc(o.cad.frame_layer)}" placeholder="e.g. BORDER"></label>
    <label class="f">Several sheets in one layout: one sheet per INSERT of block (optional)<input type="text" id="oSplit" value="${esc(o.cad.split_block)}" placeholder="e.g. TITLEBLOCK*"></label>
    <label class="f"><span><input type="checkbox" id="oVp" ${o.cad.viewports !== false ? 'checked' : ''}> Include model-space content shown through layout viewports</span></label>`;
  const pdf = `<label class="f">Pages to scan<input type="text" id="oPages" value="${esc(o.pdf.pages || 'all')}" placeholder="all | first | 1,3-5"></label>`;
  $('#optBody').innerHTML = (S.mode === 'cad' ? cad : pdf) + common;
  $('#optDialog').showModal();
}
$('#optBtn').onclick = openOptions;
$('#optDialog').addEventListener('close', () => {
  if (!$('#oScale')) return; const o = S.mapping.options; const before = JSON.stringify(o.cad);
  o.auto_scale = $('#oScale').checked; o.auto_size = $('#oSize').checked; o.skip_empty = $('#oSkip').checked;
  if (S.mode === 'cad') o.cad = { sheet_source: $('#oSrc').value, exclude_layouts: $('#oExc').value, frame_layer: $('#oFrame').value, split_block: $('#oSplit').value, viewports: $('#oVp').checked };
  else o.pdf = { pages: $('#oPages').value || 'all' };
  saveMapping(); if (S.mode === 'cad' && JSON.stringify(o.cad) !== before) refreshSheets(); else scheduleTest();
});

/* ------------------------------------------------------------------ run + results */
function renderRunSummary() {
  const sel = S.files.filter(f => f.checked).length;
  const unm = S.mapping.fields.filter(f => !f.parts.length).map(f => f.label);
  $('#runSummary').innerHTML = `${sel} of ${S.files.length} file(s) selected · <b>${S.mode.toUpperCase()}</b> mode · ${S.mapping.fields.length - unm.length} of ${S.mapping.fields.length} fields mapped${unm.length ? ' (not mapped: ' + esc(unm.join(', ')) + ')' : ''}`;
  $('#runBtn').disabled = !sel;
}
$('#runBtn').onclick = async () => {
  const files = S.files.filter(f => f.checked).map(f => f.path);
  if (!files.length) { toast('Select files in step 1', true); return; }
  if (!S.mapping.fields.some(f => f.parts.length)) { toast('Map at least one field in step 2', true); return; }
  try {
    const r = await post('/api/scan', { mapping: S.mapping, files });
    S.job = r.id; $('#progWrap').hidden = false; $('#cancelBtn').hidden = false; $('#runBtn').disabled = true; $('#resCard').hidden = true;
    pollJob();
  } catch (e) { toast(e.message, true); }
};
$('#cancelBtn').onclick = () => { if (S.job) post(`/api/job/${S.job}/cancel`, {}); };
async function pollJob() {
  try {
    const j = await api('/api/job/' + S.job);
    const pct = j.total ? Math.round(j.done / j.total * 100) : 0;
    $('#progBar').style.width = pct + '%';
    $('#progText').textContent = `${j.done}/${j.total} files · ${j.current || ''} · ${j.elapsed}s`;
    if (j.state === 'running') { setTimeout(pollJob, 500); return; }
    $('#cancelBtn').hidden = true; $('#runBtn').disabled = false;
    S.rows = j.rows || []; $('#progText').textContent = `${j.state === 'cancelled' ? 'Cancelled' : 'Done'} · ${j.total} file(s) in ${j.elapsed}s`;
    renderResults();
    if (j.errors.length) toast(`${j.errors.length} file(s) could not be read - see the Status column`, true);
  } catch (e) { toast(e.message, true); }
}
function columns() {
  const f = S.mapping.fields; const hasScale = f.some(x => x.key === 'scale');
  return { f, hasScale };
}
function renderResults() {
  const card = $('#resCard');
  if (!S.rows.length) { card.hidden = true; return; }
  card.hidden = false; const { f, hasScale } = columns();
  const ok = S.rows.filter(r => r.status === 'OK').length;
  $('#resTitle').textContent = `Results · ${S.rows.length} drawing(s) · ${ok} complete · ${S.rows.length - ok} need attention`;
  $('#resTbl thead').innerHTML = `<tr><th>#</th><th>File</th><th>Sheet</th>${f.map(x => `<th>${esc(x.label)}</th>`).join('')}${hasScale ? '' : '<th>Scale</th>'}<th>Size</th><th>Status</th><th>Notes</th></tr>`;
  const only = $('#onlyIssues').checked; let n = 0;
  $('#resTbl tbody').innerHTML = S.rows.map((r, i) => {
    if (only && r.status === 'OK') return ''; n++;
    const cls = r.status === 'OK' ? 'ok' : (r.status.startsWith('MISSING') ? 'warn' : 'bad');
    return `<tr data-i="${i}"><td>${i + 1}</td><td>${esc(r.file)}</td><td>${esc(r.sheet)}</td>${f.map(x => `<td contenteditable data-k="${esc(x.key)}">${esc(r.values[x.key] || '')}</td>`).join('')}${hasScale ? '' : `<td contenteditable data-k="__scale">${esc(r.scale)}</td>`}<td contenteditable data-k="__size">${esc(r.size)}</td><td><span class="tag ${cls}" data-st>${esc(r.status)}</span></td><td class="small muted">${esc(r.notes)}</td></tr>`;
  }).join('');
}
$('#onlyIssues').onchange = renderResults;
$('#resTbl').addEventListener('focusout', e => {
  const td = e.target.closest('td[data-k]'); if (!td) return; const tr = td.parentElement; const r = S.rows[+tr.dataset.i]; const k = td.dataset.k; const v = td.textContent.trim();
  if (k === '__scale') r.scale = v; else if (k === '__size') r.size = v; else r.values[k] = v;
  if (r.status === 'OK' || r.status.startsWith('MISSING')) {
    const miss = S.mapping.fields.filter(x => x.required && !r.values[x.key]).map(x => x.label);
    r.status = miss.length ? 'MISSING: ' + miss.join(', ') : 'OK';
    const st = tr.querySelector('[data-st]'); st.textContent = r.status; st.className = 'tag ' + (miss.length ? 'warn' : 'ok');
  }
});
function tableMatrix() {
  const { f, hasScale } = columns();
  const head = ['No.', ...f.map(x => x.label), ...(hasScale ? [] : ['Scale']), 'Sheet Size', 'File Name', 'Sheet / Page', 'Status', 'Notes'];
  const rows = S.rows.map((r, i) => [i + 1, ...f.map(x => r.values[x.key] || ''), ...(hasScale ? [] : [r.scale]), r.size, r.file, r.sheet, r.status, r.notes]);
  return [head, ...rows];
}
$('#csvBtn').onclick = () => {
  const csv = '﻿' + tableMatrix().map(r => r.map(c => '"' + String(c ?? '').replace(/"/g, '""') + '"').join(',')).join('\r\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' })); a.download = 'Drawings_Register.csv'; a.click();
};
$('#xlsxBtn').onclick = async () => {
  try {
    const r = await fetch('/api/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rows: S.rows, mapping: S.mapping, name: 'Drawings_Register.xlsx' }) });
    if (!r.ok) throw new Error((await r.json()).error || r.statusText);
    const blob = await r.blob(); const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'Drawings_Register.xlsx'; a.click();
  } catch (e) { toast('Export failed: ' + e.message, true); }
};

/* ------------------------------------------------------------------ boot */
$$('#modeSwitch button').forEach(b => b.onclick = () => setMode(b.dataset.mode));
$$('#modeGate .bigcard').forEach(b => b.onclick = () => setMode(b.dataset.mode, true));
$$('#steps button').forEach(b => b.onclick = () => goStep(+b.dataset.step));
async function refreshEnv() {
  try {
    S.env = await api('/api/env');
    $('#envBadge').innerHTML = S.env.dwg_converter ? `DWG converter: <b>${esc(S.env.dwg_converter.label)}</b> ✓` : 'DWG converter: <b>not found</b> — click to set up (DXF &amp; PDF work)';
    $('#envBadge').title = S.env.dwg_converter ? S.env.dwg_converter.path + '  (click for settings)' : 'Click to configure the DWG converter';
  } catch (e) { /* ignore */ }
}
async function openConverter() {
  const r = await api('/api/converter');
  $('#convStatus').innerHTML = r.found ? `Active: <b>${esc(r.label)}</b><br><span class="muted">${esc(r.path)}</span>` : '<b style="color:#b42318">No converter found</b> — DWG files cannot be read until one is set up.';
  $('#convPath').value = r.custom_path || ''; $('#convMsg').textContent = '';
  $('#convDialog').showModal();
}
$('#envBadge').onclick = () => openConverter().catch(e => toast(e.message, true));
$('#convSave').onclick = async () => {
  try { await post('/api/converter', { path: $('#convPath').value }); await refreshEnv(); await openConverter(); $('#convMsg').textContent = 'Saved.'; }
  catch (e) { $('#convMsg').textContent = e.message; }
};
$('#convTest').onclick = async () => {
  $('#convMsg').textContent = 'Testing…';
  try { const r = await post('/api/converter/test', {}); $('#convMsg').innerHTML = (r.ok ? '✓ ' : '✗ ') + esc(r.message); } catch (e) { $('#convMsg').textContent = e.message; }
};
(async function boot() {
  await refreshEnv();
  $('#modeGate').classList.add('on');
  // test hook for automated UI tests
  window.__S = S; window.__V = V; window.__setMode = setMode;
})();
