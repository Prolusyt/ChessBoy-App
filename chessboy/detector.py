"""Find chessboards in a screenshot.

The detector looks for the 8x8 lattice of squares rather than the board's
outer border, so it works even when the board blends into the page. Every
candidate is then verified by checking that the square colours alternate in a
checkerboard pattern.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

MIN_CELL = 9      # px; smaller boards are not worth reading
MAX_CELL = 260
MIN_CONTRAST = 18.0
MIN_CONSISTENCY = 0.72


@dataclass
class BoardRegion:
    x: float          # top-left corner in image pixels
    y: float
    size: float       # side length in image pixels
    light: np.ndarray  # RGB colour of the light squares (top-left square parity)
    dark: np.ndarray
    score: float

    @property
    def cell(self) -> float:
        return self.size / 8

    def rect(self) -> tuple[int, int, int, int]:
        return int(round(self.x)), int(round(self.y)), int(round(self.size)), int(round(self.size))


def _square_blobs(gray: np.ndarray) -> np.ndarray:
    """Return (cx, cy, w) of square-shaped regions enclosed by edges."""
    edges = cv2.Canny(gray, 18, 50)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    regions = cv2.bitwise_not(edges)
    n, _, stats, centroids = cv2.connectedComponentsWithStats(regions, connectivity=4)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if w < MIN_CELL - 3 or w > MAX_CELL or abs(w - h) > max(2, 0.08 * w):
            continue
        # A cell holding a piece loses the piece's area; its bounding box is still square.
        if area < 0.30 * w * h:
            continue
        # +0.5: Canny marks the darker-side pixel, shifting blobs half a pixel up-left
        out.append((x + w / 2.0 + 0.5, y + h / 2.0 + 0.5, float(max(w, h))))
    return np.array(out, np.float64).reshape(-1, 3)


def _components(blobs: np.ndarray) -> list[np.ndarray]:
    """Group blobs that sit on a common lattice with neighbouring pitch."""
    n = len(blobs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = np.argsort(blobs[:, 0])
    xs = blobs[order, 0]
    for oi, i in enumerate(order):
        cx, cy, w = blobs[i]
        pitch_hi = w * 1.6 + 6
        j_end = np.searchsorted(xs, cx + pitch_hi * 1.05)
        for oj in range(oi + 1, j_end):
            j = order[oj]
            cx2, cy2, w2 = blobs[j]
            if abs(w - w2) > 0.12 * max(w, w2) + 2:
                continue
            dx, dy = abs(cx2 - cx), abs(cy2 - cy)
            p = (w + w2) / 2
            tol = 0.15 * p + 2
            # pitch is the cell size plus the eaten edge line, so a bit more than w
            ok_x = dx < tol or (p - tol < dx < p * 1.25 + 6)
            ok_y = dy < tol or (p - tol < dy < p * 1.25 + 6)
            if ok_x and ok_y and (dx > tol or dy > tol):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [blobs[g] for g in groups.values() if len(g) >= 10]


def _fit_lattice(group: np.ndarray) -> tuple[float, float, float, np.ndarray, np.ndarray] | None:
    """Fit cx = x0 + col*p, cy = y0 + row*p. Returns (x0, y0, p, cols, rows)."""
    w = np.median(group[:, 2])
    # Whole squares all have the same size. A square with a corner cut off (by an arrow
    # drawn on the board) is smaller and off-centre, so it would pull the fit.
    same = np.abs(group[:, 2] - w) <= max(1.5, 0.04 * w)
    if same.sum() >= 10:
        group = group[same]
    xs, ys = group[:, 0], group[:, 1]
    # initial pitch: median distance between horizontally adjacent blobs
    dists = []
    for cx, cy, _ in group:
        same_row = group[(np.abs(group[:, 1] - cy) < 0.3 * w) & (group[:, 0] > cx + 0.5 * w)]
        if len(same_row):
            dists.append(same_row[:, 0].min() - cx)
    if not dists:
        return None
    p = float(np.median(dists))
    if p < w * 0.85:
        return None
    for _ in range(3):
        x_ref, y_ref = xs.min(), ys.min()
        cols = np.round((xs - x_ref) / p)
        rows = np.round((ys - y_ref) / p)
        # least squares for pitch with shared scale on both axes
        a = np.concatenate([cols, rows])
        b = np.concatenate([xs - x_ref, ys - y_ref])
        a_c = a - a.mean()
        if (a_c ** 2).sum() == 0:
            return None
        p = float((a_c * (b - b.mean())).sum() / (a_c ** 2).sum())
    # Real squares fill their lattice cell up to the eaten edge line. Pieces of squares
    # cut apart by an arrow (e.g. triangles with a square bounding box) are much smaller.
    if w < p - max(4.0, 0.15 * p):
        return None
    x0 = float(np.median(xs - cols * p))
    y0 = float(np.median(ys - rows * p))
    resid = np.hypot(xs - (x0 + cols * p), ys - (y0 + rows * p))
    keep = resid < 0.2 * p + 1.5
    return x0, y0, p, cols[keep].astype(int), rows[keep].astype(int)


def _cell_colors(img: np.ndarray, x: float, y: float, cell: float) -> np.ndarray | None:
    """Median background colour of each of the 64 cells, sampled at cell corners."""
    h, w = img.shape[:2]
    if x < -1 or y < -1 or x + 8 * cell > w + 1 or y + 8 * cell > h + 1:
        return None
    inset = max(1, int(round(cell * 0.09)))
    patch = max(1, int(round(cell * 0.10)))
    colors = np.zeros((8, 8, 3), np.float32)
    for r in range(8):
        for c in range(8):
            x1, y1 = int(round(x + c * cell)), int(round(y + r * cell))
            x2, y2 = int(round(x + (c + 1) * cell)), int(round(y + (r + 1) * cell))
            pts = []
            for px, py in ((x1 + inset, y1 + inset), (x2 - inset - patch, y1 + inset),
                           (x1 + inset, y2 - inset - patch), (x2 - inset - patch, y2 - inset - patch)):
                px, py = min(max(px, 0), w - patch), min(max(py, 0), h - patch)
                pts.append(img[py:py + patch, px:px + patch].reshape(-1, 3))
            colors[r, c] = np.median(np.concatenate(pts), axis=0)
    return colors


def checkerboard_score(img: np.ndarray, x: float, y: float, cell: float):
    """Return (score, light, dark) for a candidate board, score 0 if not a board."""
    colors = _cell_colors(img, x, y, cell)
    if colors is None:
        return 0.0, None, None
    parity = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(bool)
    a = np.median(colors[~parity], axis=0)
    b = np.median(colors[parity], axis=0)
    contrast = float(np.linalg.norm(a - b))
    if contrast < MIN_CONTRAST:
        return 0.0, None, None
    da = np.linalg.norm(colors - a, axis=2)
    db = np.linalg.norm(colors - b, axis=2)
    own = np.where(parity, db, da)
    other = np.where(parity, da, db)
    ok = (own < other) & (own < 0.45 * contrast)
    consistency = float(ok.mean())
    # Every row and column must alternate; a single colour band is not a board.
    rows_ok = ok.mean(axis=1).min()
    cols_ok = ok.mean(axis=0).min()
    if consistency < MIN_CONSISTENCY or rows_ok < 0.5 or cols_ok < 0.5:
        return 0.0, None, None
    light, dark = (a, b) if a.sum() >= b.sum() else (b, a)
    return consistency * min(1.0, contrast / 40.0), light, dark


def detect_boards(img: np.ndarray) -> list[BoardRegion]:
    """Detect all chessboards in an RGB screenshot."""
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    blobs = _square_blobs(gray)
    if len(blobs) < 10:
        return []
    candidates: list[tuple[BoardRegion, int]] = []   # with the number of squares supporting it
    for group in _components(blobs):
        fit = _fit_lattice(group)
        if fit is None:
            continue
        x0, y0, p, cols, rows = fit
        if len(cols) < 10:
            continue
        c_lo, c_hi, r_lo, r_hi = cols.min(), cols.max(), rows.min(), rows.max()
        if c_hi - c_lo > 7 or r_hi - r_lo > 7:
            # Lattice wider than a board (e.g. two boards touching); try every window.
            c_range = range(c_lo, c_hi - 6)
            r_range = range(r_lo, r_hi - 6)
        else:
            c_range = range(c_hi - 7, c_lo + 1)
            r_range = range(r_hi - 7, r_lo + 1)
        for c0 in c_range:
            for r0 in r_range:
                bx, by = x0 + (c0 - 0.5) * p, y0 + (r0 - 0.5) * p
                s, light, dark = checkerboard_score(img, bx, by, p)
                if s > 0:
                    support = int(((cols >= c0) & (cols < c0 + 8) & (rows >= r0) & (rows < r0 + 8)).sum())
                    candidates.append((BoardRegion(bx, by, 8 * p, light, dark, s), support))
    candidates.sort(key=lambda bs: (-bs[0].score, -bs[1], -bs[0].size))
    chosen: list[BoardRegion] = []
    for cand, _ in candidates:
        if any(_overlap(cand, ch) > 0.15 for ch in chosen):
            continue
        chosen.append(cand)
    return chosen


def _overlap(a: BoardRegion, b: BoardRegion) -> float:
    ix = max(0.0, min(a.x + a.size, b.x + b.size) - max(a.x, b.x))
    iy = max(0.0, min(a.y + a.size, b.y + b.size) - max(a.y, b.y))
    inter = ix * iy
    return inter / min(a.size ** 2, b.size ** 2)


def crop_board(img: np.ndarray, board: BoardRegion, cell_px: int = 64) -> np.ndarray:
    """Resample the board to a square image of 8*cell_px pixels."""
    n = 8 * cell_px
    scale = board.size / n
    if scale > 1.05:
        x, y, s = (int(round(v)) for v in (board.x, board.y, board.size))
        h, w = img.shape[:2]
        x, y = max(0, x), max(0, y)
        region = img[y:min(h, y + s), x:min(w, x + s)]
        return cv2.resize(region, (n, n), interpolation=cv2.INTER_AREA)
    m = np.array([[scale, 0, board.x + 0.5 * scale - 0.5],
                  [0, scale, board.y + 0.5 * scale - 0.5]], np.float32)
    return cv2.warpAffine(img, m, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)
