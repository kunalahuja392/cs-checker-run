"""Read darkened bubbles of an OMR answer sheet in code (18 Dec: Gemini read only the header -> 0/100 uploaded; a
Gemini bubble read was off by one column). Layout: answer grid of 2 blocks x 4 options (A-D), 50 rows (Q1-50, Q51-100).
read(gray_image) -> list of {"q", "opt", "y", "x", "x2"} (0-1 page fractions), or None if the grid is not found."""
import cv2, numpy as np

W = 1776


def _clusters(vals, tol):
    vals = sorted(vals); out = [[vals[0]]]
    for v in vals[1:]:
        if v - out[-1][-1] <= tol: out[-1].append(v)
        else: out.append([v])
    return out


def read(pil_gray, rows_per_block=50):
    """Reads the grid at several working widths (bubble size differs per scan) and takes the majority answer per
    question; a question the reads disagree on is flagged unclear. None if fewer than 2 widths find the grid."""
    reads = [r for r in (_read(pil_gray, rows_per_block, W) for W in (1150, 1250, 1400, 1550, 1776, 2000, 2300)) if r]
    if not reads: return None
    out = []
    for i in range(2 * rows_per_block):
        opts = [r[i]["opt"] for r in reads]
        best = max(set(opts), key=opts.count)
        a = dict(next(r[i] for r in reads if r[i]["opt"] == best))
        a["unclear"] = a["unclear"] or opts.count(best) < len(opts)
        a["votes"] = f"{opts.count(best)}/{len(opts)}"
        out.append(a)
    return out


def _read(pil_gray, rows_per_block, W):
    g0 = np.array(pil_gray.convert("L"))
    h0, w0 = g0.shape
    g = cv2.resize(g0, (W, int(h0 * W / w0)), interpolation=cv2.INTER_CUBIC); h, w = g.shape
    cs = cv2.HoughCircles(cv2.medianBlur(g, 3), cv2.HOUGH_GRADIENT, dp=1, minDist=14, param1=80, param2=18,
                          minRadius=7, maxRadius=15)
    if cs is None: return None
    cs = cs[0]; r = float(np.median(cs[:, 2]))
    cols = [float(np.median(c)) for c in _clusters(list(cs[:, 0]), r * 0.6) if len(c) >= 12]
    best = None
    for i in range(len(cols) - 7):
        c8 = cols[i:i + 8]; d = np.diff(c8); a, b = d[:3], d[4:]
        if np.ptp(a) < r and np.ptp(b) < r and abs(a.mean() - b.mean()) < r and d[3] > a.mean() * 1.5:
            best = c8
    if best is None: return None
    yy, xx = np.ogrid[-int(r):int(r) + 1, -int(r):int(r) + 1]
    mask = yy ** 2 + xx ** 2 <= (0.6 * r) ** 2
    out = []
    for blk in (0, 1):                      # each block tracked on its own: photos are often skewed
        bx = best[4 * blk:4 * blk + 4]
        rowy = _rows(g, cs, bx, r, rows_per_block)
        if rowy is None: return None
        for k in range(rows_per_block):
            y = int(rowy[k]); v = []
            for x in bx:
                p = g[y - int(r):y + int(r) + 1, int(x) - int(r):int(x) + int(r) + 1].astype(float)
                v.append(255 - p[mask].mean() if p.shape == mask.shape else 0)
            base = min(v)                           # the lightest bubble on this row = empty
            top = max(v) - base
            filled = [i for i, a in enumerate(v) if a - base > 25 and a - base >= 0.6 * top]
            unclear = any(a - base > 18 for i, a in enumerate(v) if i not in filled)
            out.append({"q": k + 1 + blk * rows_per_block, "opt": ",".join("ABCD"[i] for i in filled) or "-",
                        "unclear": unclear, "y": y / h, "x": (bx[0] - 3 * r) / w, "x2": (bx[3] + r) / w})
    return sorted(out, key=lambda a: a["q"])


def _rows(g, cs, bx, r, n):
    """Rows of one block from the detected bubble circles: the longest run of rows on a steady pitch, one missing
    row filled in. Exactly n rows or None (then the sheet is held for a hand check)."""
    inside = cs[(cs[:, 0] > bx[0] - 2 * r) & (cs[:, 0] < bx[-1] + 2 * r)]
    ys = [float(np.median(c)) for c in _clusters(list(inside[:, 1]), r * 0.7) if len(c) >= 2]
    if len(ys) < n * 0.6: return None
    pitch = float(np.median([d for d in np.diff(ys) if r * 1.6 < d < r * 3.5]))
    runs, cur = [], [ys[0]]
    for y in ys[1:]:
        d = y - cur[-1]
        if 0.75 * pitch <= d <= 1.3 * pitch: cur.append(y)
        elif 1.75 * pitch <= d <= 2.3 * pitch: cur += [(cur[-1] + y) / 2, y]       # one row not detected
        else: runs.append(cur); cur = [y]
    runs.append(cur)
    run = max(runs, key=len)
    return dict(enumerate(run)) if len(run) == n else None
