"""Drawing scale and paper-size detection."""
import math
import re

_NUM = r"\d+(?:\.\d+)?"
LABELLED = re.compile(
    r"(?i)\b(?:scales?|scl|sc)\b\.?\s*[:=\-]?\s*("
    r"(?:%s\s*[:/]\s*%s)|N\.?\s?T\.?\s?S\.?|AS\s+SHOWN|VARIES|"
    r"(?:1\s*(?:mm|cm|m|\")\s*=\s*%s\s*(?:mm|cm|m|ft|'|in)?))" % (_NUM, _NUM, _NUM))
RATIO = re.compile(r"^\s*(%s)\s*[:/]\s*(%s)\s*$" % (_NUM, _NUM))
SCALE_WORD = re.compile(r"(?i)^\s*scales?\s*:?\s*$")


def _norm(v):
    v = re.sub(r"\s+", " ", v.strip())
    if re.match(r"^%s\s*[:/]\s*%s$" % (_NUM, _NUM), v):
        v = re.sub(r"\s*[:/]\s*", ":", v)
    return v


def detect_scale(texts, W, H, vp_scale=None):
    """Return (scale_text, source). Tries attributes, 'SCALE x:y' labels, a SCALE
    caption with a neighbouring ratio, and finally a standalone 1:N text near the
    bottom-right corner (title block)."""
    for t in texts:
        if t.get("tag") and "scale" in t["tag"].lower() and t["t"].strip():
            return _norm(t["t"]), "attribute " + t["tag"]
    for t in texts:
        for line in t["t"].split("\n"):
            m = LABELLED.search(line)
            if m:
                return _norm(m.group(1)), "label"
    ratios = [t for t in texts if RATIO.match(t["t"]) and not t.get("hidden")]
    for t in texts:
        if SCALE_WORD.match(t["t"]):
            cx, cy = (t["x0"] + t["x1"]) / 2, (t["y0"] + t["y1"]) / 2
            best, bd = None, 1e18
            for r in ratios:
                rx, ry = (r["x0"] + r["x1"]) / 2, (r["y0"] + r["y1"]) / 2
                dx, dy = rx - cx, ry - cy
                if dx < -t["h"] * 2 or dy < -t["h"] * 2:
                    continue
                d = math.hypot(dx, dy)
                if d < bd and d < 0.2 * max(W, H):
                    best, bd = r, d
            if best:
                return _norm(best["t"]), "caption"
    cands = []
    for r in ratios:
        m = RATIO.match(r["t"])
        a, b = float(m.group(1)), float(m.group(2))
        if a == 1 or b == 1:
            cx, cy = (r["x0"] + r["x1"]) / 2, (r["y0"] + r["y1"]) / 2
            cands.append((math.hypot(W - cx, H - cy), r))
    if cands:
        cands.sort(key=lambda c: c[0])
        return _norm(cands[0][1]["t"]), "ratio text"
    if vp_scale and 0.001 <= vp_scale <= 100000:
        v = ("%.4f" % vp_scale).rstrip("0").rstrip(".")
        return "1:" + v, "viewport"
    return "", ""


_SIZES_MM = {
    "A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420),
    "A4": (210, 297), "A5": (148, 210),
    "ANSI A": (216, 279), "ANSI B": (279, 432), "ANSI C": (432, 559),
    "ANSI D": (559, 864), "ANSI E": (864, 1118),
    "ARCH D": (610, 914), "ARCH E": (914, 1219),
}


def paper_size_name(w_mm, h_mm):
    if not w_mm or not h_mm:
        return ""
    a, b = sorted((w_mm, h_mm))
    for name, (x, y) in _SIZES_MM.items():
        tol = max(4.0, 0.02 * y)
        if abs(a - x) <= tol and abs(b - y) <= tol:
            return name
    return "%dx%d mm" % (round(b), round(a))


def pdf_size_name(w_pt, h_pt):
    return paper_size_name(w_pt * 25.4 / 72.0, h_pt * 25.4 / 72.0)
