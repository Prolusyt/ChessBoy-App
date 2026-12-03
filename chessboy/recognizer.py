"""Turn a cropped board image into a chess position.

Each square is reduced to a piece silhouette (the pixels that differ from the
square's own background colour, with holes filled). Silhouettes are matched
against templates rendered from several open-source piece sets, which makes
the piece *type* independent of the site's artwork colours. The piece *colour*
is decided per board by clustering the brightness of the pieces' interiors.

If the user calibrates on a starting position, templates learned from that
exact piece set are added and preferred.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import chesscore as chess
import cv2
import numpy as np

CELL = 64          # px per square in the normalised board crop
SIL = 32           # silhouette resolution
TYPES = "PNBRQK"   # index = piece type - 1
EMPTY = -1

TEMPLATE_FILE = Path(__file__).resolve().parent / "templates.npz"


@dataclass
class CellFeature:
    occupied: bool
    sil: np.ndarray | None = None      # SIL x SIL float32 in [0, 1]
    aspect: float = 0.0                # bbox height / width
    height: float = 0.0                # bbox height / cell size
    luminance: float = 0.0             # mean brightness of the piece interior
    bg: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    # The silhouette's distance to every template of a bank, kept with the bank it is for.
    matched: "tuple[TemplateBank, np.ndarray] | None" = field(default=None, repr=False, compare=False)


def _background(cell: np.ndarray) -> tuple[np.ndarray, float]:
    n = cell.shape[0]
    inset, size = max(1, n // 20), max(2, n // 9)
    patches = [cell[inset:inset + size, inset:inset + size],
               cell[inset:inset + size, n - inset - size:n - inset],
               cell[n - inset - size:n - inset, inset:inset + size],
               cell[n - inset - size:n - inset, n - inset - size:n - inset]]
    px = np.concatenate([p.reshape(-1, 3) for p in patches]).astype(np.float32)
    # Use the two most similar corners so a coordinate label in one corner is ignored.
    meds = [np.median(p.reshape(-1, 3).astype(np.float32), axis=0) for p in patches]
    bg = np.median(np.array(meds), axis=0)
    dev = np.linalg.norm(px - bg, axis=1)
    noise = float(np.percentile(dev, 60))
    return bg, noise


def cell_feature(cell: np.ndarray, label_color: np.ndarray | None = None) -> CellFeature:
    """Extract the silhouette feature from one RGB square image of CELL px.

    ``label_color`` is the colour of the opposite squares; sites draw the
    a-h / 1-8 coordinates in that colour near the corners, so it is ignored there.
    """
    n = cell.shape[0]
    bg, noise = _background(cell)
    px = cell.astype(np.float32)
    diff = np.linalg.norm(px - bg, axis=2)
    thr = max(32.0, 3.0 * noise + 12.0)
    mask = (diff > thr).astype(np.uint8)
    if label_color is not None:
        z = int(n * 0.3)
        corners = np.zeros((n, n), bool)
        corners[:z, :z] = corners[:z, -z:] = corners[-z:, :z] = corners[-z:, -z:] = True
        # anything on the colour segment between square and label colour (antialiasing)
        seg = label_color.astype(np.float32) - bg
        t = np.clip(((px - bg) @ seg) / max(float(seg @ seg), 1.0), 0.0, 1.0)
        off_seg = np.linalg.norm(px - (bg + t[..., None] * seg), axis=2)
        label = corners & (off_seg < 22) & (t > 0.15)
        mask[label] = 0
    b = max(1, n // 32)
    mask[:b], mask[-b:], mask[:, :b], mask[:, -b:] = 0, 0, 0, 0

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    lo, hi = int(n * 0.3), int(n * 0.7)
    keep = np.zeros(count, bool)
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < n * n * 0.004:
            continue
        if x < hi and x + w > lo and y < hi and y + h > lo:
            keep[i] = True
    mask = keep[labels].astype(np.uint8)
    if mask.sum() < n * n * 0.04:
        return CellFeature(False, bg=bg)

    # fill holes: everything not reachable from the border is inside the piece
    flood = np.pad(1 - mask, 1, constant_values=1)
    ff_mask = np.zeros((n + 4, n + 4), np.uint8)
    cv2.floodFill(flood, ff_mask, (0, 0), 2)
    solid = ((flood[1:-1, 1:-1] != 2)).astype(np.uint8)

    ys, xs = np.nonzero(solid)
    y1, y2, x1, x2 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    h, w = y2 - y1, x2 - x1
    if h < n * 0.22 or (h * w) < n * n * 0.05:
        return CellFeature(False, bg=bg)

    side = max(h, w)
    canvas = np.zeros((side, side), np.float32)
    oy, ox = (side - h) // 2, (side - w) // 2
    canvas[oy:oy + h, ox:ox + w] = solid[y1:y2, x1:x2]
    sil = cv2.resize(canvas, (SIL, SIL), interpolation=cv2.INTER_AREA)

    inner = cv2.erode(solid, np.ones((3, 3), np.uint8), iterations=max(1, n // 32))
    if inner.sum() < 10:
        inner = solid
    lum = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)[inner.astype(bool)]
    return CellFeature(True, sil, h / w, h / n, float(np.median(lum)), bg)


OVERLAY_MIN_ALPHA = 0.35   # fainter tints can't be told apart from the pieces' own colours

# Arrow/circle colours of popular sites, used when a mark sits on one square colour only
# (a lone circle) so it can't be found by pairing. The opacity is measured from the image.
KNOWN_OVERLAY_COLORS = [
    (21, 120, 27), (136, 32, 32), (0, 48, 136), (230, 143, 0),  # lichess green, red, blue, yellow
    (255, 170, 0),                                              # chess.com
]


def _square_colors(n: int, light: np.ndarray, dark: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Image of 8*n px with the plain colour of every square, and the dark-square mask.

    The top-left square is light in either orientation.
    """
    return _square_colors_cached(n, np.asarray(light, np.float32).tobytes(),
                                 np.asarray(dark, np.float32).tobytes())


@lru_cache(maxsize=16)
def _square_colors_cached(n: int, light: bytes, dark: bytes) -> tuple[np.ndarray, np.ndarray]:
    tiles = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(bool)
    dark_sq = np.repeat(np.repeat(tiles, n, axis=0), n, axis=1)
    expect = np.where(dark_sq[..., None], np.frombuffer(dark, np.float32), np.frombuffer(light, np.float32))
    expect.flags.writeable = dark_sq.flags.writeable = False     # shared between calls
    return expect, dark_sq


def _flat_tints(px: np.ndarray, sel: np.ndarray, min_count: int) -> list[np.ndarray]:
    """Colours that cover at least ``min_count`` of the selected pixels, most frequent first."""
    if sel.sum() < min_count:
        return []
    cols = px[sel]
    q = (cols // 4).astype(np.int32)
    keys = (q[:, 0] << 12) | (q[:, 1] << 6) | q[:, 2]
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    means = np.stack([np.bincount(inverse, cols[:, ch], len(counts)) for ch in range(3)], axis=1)
    means /= counts[:, None]
    order = np.argsort(-counts)[:24]
    centers = means[order].astype(np.float32)
    weights = counts[order].astype(np.float32)
    out, used = [], np.zeros(len(centers), bool)
    for i in range(len(centers)):  # merge neighbouring bins, then keep the big ones
        if used[i]:
            continue
        near = (np.linalg.norm(centers - centers[i], axis=1) < 9) & ~used
        used |= near
        if weights[near].sum() >= min_count:
            out.append((centers[near] * weights[near, None]).sum(0) / weights[near].sum())
    return out


def find_overlays(crop: np.ndarray, light: np.ndarray, dark: np.ndarray) -> list[tuple[np.ndarray, float]]:
    """Find translucent arrows and circles drawn over the board, as (colour, opacity) pairs.

    An overlay of colour A and opacity a turns light squares into a*A + (1-a)*light
    and dark squares into a*A + (1-a)*dark: the two flat tints it leaves differ by
    exactly (1-a)*(light - dark). Pieces look the same on both square colours, so
    tints that pair up like this belong to an overlay. Tints that fill whole
    squares are the site's own square highlights (last move) and are kept.
    """
    small = np.ascontiguousarray(crop[::2, ::2])  # finding the tints needs no full resolution
    n = small.shape[0] // 8
    px = small.astype(np.float32)
    expect, dark_sq = _square_colors(n, light, dark)
    off = np.linalg.norm(px - expect, axis=2) > 24
    min_count = max(12, int(0.03 * n * n))
    if off.sum() < min_count:
        return []
    spread = (cv2.dilate(small, np.ones((3, 3), np.uint8)).astype(np.int16)
              - cv2.erode(small, np.ones((3, 3), np.uint8))).max(axis=2)
    cand = off & (spread <= 6)
    tints_l = _flat_tints(px, cand & ~dark_sq, min_count)
    tints_d = _flat_tints(px, cand & dark_sq, min_count)

    lv, dv = np.asarray(light, np.float32), np.asarray(dark, np.float32)
    v = lv - dv
    grow = np.ones((3, 3), np.uint8)
    found: list[tuple[np.ndarray, float]] = []
    for cl in tints_l:
        for cd in tints_d:
            diff = cl - cd
            t = float(diff @ v / max(float(v @ v), 1.0))
            if not 0.05 <= t <= 1 - OVERLAY_MIN_ALPHA:
                continue
            if np.linalg.norm(diff - t * v) > 6 + 0.05 * np.linalg.norm(v):
                continue
            # One drawing crosses from a light square straight into a dark one, so its two
            # tints touch along the square edge; unrelated tints elsewhere don't.
            near = cv2.dilate((cand & ~dark_sq & (np.linalg.norm(px - cl, axis=2) < 8)).astype(np.uint8),
                              grow, iterations=3).astype(bool)
            on = cand & dark_sq & (np.linalg.norm(px - cd, axis=2) < 8)
            if (near & on).sum() < max(3, n // 8):
                continue
            a = 1 - t
            color = ((cl - t * lv) + (cd - t * dv)) / (2 * a)
            if color.min() < -12 or color.max() > 267:
                continue
            found.append((np.clip(color, 0, 255), a))
    p_off, e_off = px[off], expect[off]
    for color in KNOWN_OVERLAY_COLORS:
        color = np.array(color, np.float32)
        if any(np.linalg.norm(color - c) < 30 for c, _ in found):
            continue
        # Pixels on the line from their square's colour towards this colour, and how far
        # along it they are (the opacity). A circle's ring is too thin to be "flat", so
        # all off-colour pixels count here.
        d = color - e_off
        s = ((p_off - e_off) * d).sum(axis=1) / np.maximum((d * d).sum(axis=1), 1.0)
        on_line = np.linalg.norm(p_off - e_off - s[:, None] * d, axis=1) < 6
        s = s[on_line & (s > OVERLAY_MIN_ALPHA) & (s < 0.97)]
        if len(s) < min_count:
            continue
        hist, edges = np.histogram(s, bins=32, range=(OVERLAY_MIN_ALPHA, 0.97))
        peak = int(np.argmax(hist))
        near = s[np.abs(s - (edges[peak] + edges[peak + 1]) / 2) < 0.03]
        if len(near) >= min_count:
            found.append((color, float(np.median(near))))

    # A tint that reaches all four corners of a square is the site's square highlight
    # (pieces never cover corners, arrows and circles don't reach them all).
    inset, patch = max(1, n // 16), max(2, n // 8)
    corner = np.zeros((n, n), bool)
    for ys in (slice(inset, inset + patch), slice(n - inset - patch, n - inset)):
        for xs in (slice(inset, inset + patch), slice(n - inset - patch, n - inset)):
            corner[ys, xs] = True
    keep = []
    for color, a in found:
        on = np.linalg.norm(px - (a * color + (1 - a) * expect), axis=2) < 10
        per_square = on.reshape(8, n, 8, n).transpose(0, 2, 1, 3)[..., corner].mean(axis=2)
        if per_square.max() < 0.75:
            keep.append((color, a))
    return keep


CHECK_GLOW_MIN_SHARE = 0.03   # share of a square that must be strongly red to count as a glow


def remove_check_glow(crop: np.ndarray, light: np.ndarray, dark: np.ndarray) -> np.ndarray:
    """Paint out the red glow sites draw under a king in check (lichess: a radial gradient).

    The glow is strongest in the middle of the square and fades before the corners,
    where the square's colour is measured, so it would be read as part of the piece:
    the king turns into a dark blob and is taken for another, black piece. A glow
    pixel is the square's colour mixed with pure red, so its green and blue are both
    scaled down by the same amount. Piece pixels don't fit that and are left alone.
    """
    n = crop.shape[0] // 8
    expect, _ = _square_colors(n, light, dark)
    # A glow is a big soft spot: every fourth pixel is enough to see which squares may have one.
    _, strong = _check_glow(crop[::4, ::4], expect[::4, ::4])
    share = strong.reshape(8, n // 4, 8, n // 4).mean(axis=(1, 3))
    out = crop
    for r, c in np.argwhere(share >= CHECK_GLOW_MIN_SHARE / 2):
        cell = (slice(r * n, (r + 1) * n), slice(c * n, (c + 1) * n))
        glow, strong = _check_glow(crop[cell], expect[cell])
        if strong.mean() >= CHECK_GLOW_MIN_SHARE:
            if out is crop:
                out = crop.copy()
            out[cell][glow] = expect[cell][glow].astype(np.uint8)
    return out


def _check_glow(img: np.ndarray, expect: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Which pixels are their square's colour mixed with red, and which of them strongly."""
    px = img.astype(np.float32)
    base = np.maximum(expect, 1.0)
    a_g = 1.0 - px[..., 1] / base[..., 1]
    a_b = 1.0 - px[..., 2] / base[..., 2]
    a = np.clip((a_g + a_b) / 2, 0.0, 1.0)
    # The red the square was mixed with, recovered from the red channel.
    red = (px[..., 0] - (1 - a) * expect[..., 0]) / np.maximum(a, 1e-3)
    red = np.clip(red, 140.0, 255.0)
    model = (1 - a)[..., None] * expect
    model[..., 0] += a * red
    glow = (np.linalg.norm(px - model, axis=2) < 14) & (a > 0.04)
    return glow, glow & (a > 0.3)


def remove_overlays(crop: np.ndarray, light: np.ndarray, dark: np.ndarray) -> np.ndarray:
    """Return the board crop with translucent arrows and circles blended back out."""
    crop = remove_check_glow(crop, light, dark)
    overlays = find_overlays(crop, light, dark)
    if not overlays:
        return crop
    n = crop.shape[0] // 8
    px = crop.astype(np.float32)
    expect, _ = _square_colors(n, light, dark)
    # A pixel showing its square's own colour (e.g. a last-move highlight) has nothing on
    # it. That colour is the median of a band along the square's edge: pieces stay clear
    # of it and an arrow only crosses a small part of it.
    band = np.zeros((n, n), bool)
    i, o = max(1, n // 32), max(2, n // 32) + max(2, n // 16)
    band[i:o, i:n - i] = band[n - o:n - i, i:n - i] = True
    band[i:n - i, i:o] = band[i:n - i, n - o:n - i] = True
    plain = np.zeros(crop.shape[:2], bool)
    for r in range(8):
        for c in range(8):
            cell = (slice(r * n, (r + 1) * n), slice(c * n, (c + 1) * n))
            own = np.median(px[cell][band], axis=0)
            plain[cell] = np.linalg.norm(px[cell] - own, axis=2) < 10
    out = px.copy()
    covered_all = np.zeros(crop.shape[:2], bool)
    for _ in range(2):  # where two drawings cross, the tint was applied twice
        covered_pass = np.zeros(crop.shape[:2], bool)
        for color, a in overlays:
            under = (out - a * color) / (1 - a)       # what the pixel was before the overlay
            tol = 3.0 / (1 - a) + 4
            covered = np.all((under > -tol) & (under < 255 + tol), axis=2) & ~plain
            # Keep only regions that touch the overlay's tint over a plain square, so a
            # piece that merely happens to have a fitting colour is left alone.
            seeds = np.linalg.norm(out - (a * color + (1 - a) * expect), axis=2) < 10
            count, labels = cv2.connectedComponents(covered.astype(np.uint8), connectivity=8)
            hit = np.zeros(count, bool)
            hit[np.unique(labels[seeds & covered])] = True
            hit[0] = False
            covered = hit[labels] & ~covered_pass
            out[covered] = np.clip(under[covered], 0, 255)
            covered_pass |= covered
        covered_all |= covered_pass
        if not covered_pass.any():
            break

    # Antialiased arrow edges are only partly tinted (on both sides of the edge, so
    # un-blending them at full opacity overshoots). Where the original pixel is a blend
    # of the overlay and the square's own colour, put the square's colour back.
    grow = np.ones((3, 3), np.uint8)
    cov = covered_all.astype(np.uint8)
    ring = cv2.dilate(cov, grow, iterations=2).astype(bool) & ~cv2.erode(cov, grow, iterations=2).astype(bool)
    for r in range(8):
        for c in range(8):
            cell = (slice(r * n, (r + 1) * n), slice(c * n, (c + 1) * n))
            edge = ring[cell]
            if not edge.any():
                continue
            bg, _ = _background(out[cell].astype(np.uint8))
            p = px[cell][edge]
            fixed = np.zeros(len(p), bool)
            for color, a in overlays:
                d = color - bg
                s = ((p - bg) @ d) / max(float(d @ d), 1.0)
                resid = np.linalg.norm(p - bg - s[:, None] * d[None, :], axis=1)
                fixed |= (s > -0.05) & (s < a + 0.1) & (resid < 12)
            block = out[cell]
            vals = block[edge]
            vals[fixed] = bg
            block[edge] = vals
    return out.round().astype(np.uint8)


MAX_CACHED_CELLS = 4096


def board_features(crop: np.ndarray, light: np.ndarray | None = None,
                   dark: np.ndarray | None = None,
                   cache: dict[bytes, CellFeature] | None = None) -> list[list[CellFeature]]:
    """The feature of every square, row by row.

    ``cache`` keeps the features between calls: a move changes only a few squares,
    so the others, being the same pixels as before, need not be worked out again.
    """
    n = crop.shape[0] // 8
    if cache is not None and len(cache) > MAX_CACHED_CELLS:
        cache.clear()
    out = []
    for r in range(8):
        row = []
        for c in range(8):
            other = None
            if light is not None and dark is not None:
                other = dark if (r + c) % 2 == 0 else light
            cell = crop[r * n:(r + 1) * n, c * n:(c + 1) * n]
            if cache is None:
                row.append(cell_feature(cell, other))
                continue
            key = hashlib.blake2b(cell.tobytes(), digest_size=16).digest() + \
                (b"" if other is None else np.asarray(other, np.float32).tobytes())
            feature = cache.get(key)
            if feature is None:
                feature = cache[key] = cell_feature(cell, other)
            row.append(feature)
        out.append(row)
    return out


class TemplateBank:
    """Silhouette templates, built-in plus any learned by calibration."""

    def __init__(self, path: Path = TEMPLATE_FILE, learned: Path | None = None):
        self.sil = np.zeros((0, SIL * SIL), np.float32)
        self.aspect = np.zeros(0, np.float32)
        self.relh = np.zeros(0, np.float32)
        self.types = np.zeros(0, np.int8)
        self.colors = np.zeros(0, np.int8)    # 1 white, 0 black, -1 unknown
        self.learned = np.zeros(0, bool)
        if path.exists():
            self._load(path, learned=False)
        self.learned_path = learned
        if learned is not None and learned.exists():
            self._load(learned, learned=True)

    def _load(self, path: Path, learned: bool) -> None:
        data = np.load(path)
        sil = data["sil"].astype(np.float32).reshape(len(data["types"]), -1)
        self.sil = np.concatenate([self.sil, sil])
        self.aspect = np.concatenate([self.aspect, data["aspect"].astype(np.float32)])
        self.relh = np.concatenate([self.relh, data["relh"].astype(np.float32)])
        self.types = np.concatenate([self.types, data["types"].astype(np.int8)])
        self.colors = np.concatenate([self.colors, data["colors"].astype(np.int8)])
        self.learned = np.concatenate([self.learned, np.full(len(sil), learned)])

    def type_distances(self, feats: list[CellFeature], relh: np.ndarray) -> np.ndarray:
        """Distance from each feature to the best template of each piece type, (n, 6).

        ``relh`` holds each piece's height relative to the tallest piece on the board.
        """
        d = self._sil_distances(feats)
        asp = np.log(np.maximum(np.array([f.aspect for f in feats], np.float32), 1e-3))
        d += 0.08 * np.abs(asp[:, None] - np.log(np.maximum(self.aspect, 1e-3))[None, :])
        d += 0.6 * np.abs(np.asarray(relh, np.float32)[:, None] - self.relh[None, :])
        # A match against the user's own (calibrated) piece set is trusted more.
        d = np.where(self.learned[None, :], d * 0.6, d)
        out = np.full((len(feats), 6), np.inf, np.float32)
        for t in range(6):
            sel = self.types == t
            if sel.any():
                out[:, t] = d[:, sel].min(axis=1)
        return out

    def _sil_distances(self, feats: list[CellFeature]) -> np.ndarray:
        """Distance of every silhouette to every template, (n, templates).

        By far the slowest part of reading a board, so each feature keeps its row: after
        a move only the pieces on changed squares are compared again.
        """
        new = [f for f in feats if f.matched is None or f.matched[0] is not self]
        if new:
            rows = _sil_distance(np.stack([f.sil.reshape(-1) for f in new]), self.sil)
            for f, row in zip(new, rows):
                f.matched = (self, row)
        return np.stack([f.matched[1] for f in feats])


def _sil_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Mean squared difference between silhouette rows of a and b, via a matmul.

    For the nearly binary silhouettes this is close to the fraction of pixels
    where the two shapes disagree.
    """
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    d = (a * a).sum(1)[:, None] + (b * b).sum(1)[None, :] - 2.0 * (a @ b.T)
    return np.maximum(d, 0.0) / a.shape[1]


def relative_heights(feats: list[CellFeature]) -> np.ndarray:
    tallest = max(f.height for f in feats)
    return np.array([f.height / tallest for f in feats], np.float32)


def save_templates(path: Path, feats: list[CellFeature], types: list[int], colors: list[int],
                   relh: np.ndarray) -> None:
    np.savez_compressed(
        path,
        sil=np.stack([f.sil for f in feats]).astype(np.float16),
        aspect=np.array([f.aspect for f in feats], np.float32),
        relh=np.asarray(relh, np.float32),
        types=np.array(types, np.int8),
        colors=np.array(colors, np.int8),
    )


@dataclass
class Recognition:
    board: chess.Board | None     # None when the position could not be read
    flipped: bool                 # True when black is shown at the bottom
    turn_known: bool              # side to move was inferred from a highlight
    occupied: int
    on_start_squares: bool = False   # exactly the squares of the initial position are occupied


# (row, column) of the pieces in the initial position, the same for both orientations
START_SQUARES = {(r, c) for r in (0, 1, 6, 7) for c in range(8)}


def _split_colors(lums: list[float]) -> float:
    """Pick a brightness threshold separating white from black pieces (1-D 2-means)."""
    v = np.sort(np.array(lums, np.float32))
    if len(v) < 2 or v[-1] - v[0] < 40:
        return 128.0
    best, best_cost = 128.0, np.inf
    for i in range(1, len(v)):
        lo, hi = v[:i], v[i:]
        cost = ((lo - lo.mean()) ** 2).sum() + ((hi - hi.mean()) ** 2).sum()
        if cost < best_cost:
            best_cost, best = cost, float((lo.mean() + hi.mean()) / 2)
    return best


def recognize(crop: np.ndarray, bank: TemplateBank, light: np.ndarray, dark: np.ndarray,
              orientation: str = "auto", default_turn: bool | None = None,
              cache: dict[bytes, CellFeature] | None = None) -> Recognition:
    """Read the position. ``default_turn`` is the side to move when no highlight shows it;
    None means the side at the bottom of the board (usually the one playing).
    ``cache`` speeds up reading the same board again, see :func:`board_features`."""
    crop = remove_overlays(crop, light, dark)
    feats = board_features(crop, light, dark, cache)
    occ = [(r, c) for r in range(8) for c in range(8) if feats[r][c].occupied]
    if not occ:
        return Recognition(None, False, False, 0)
    at_start = set(occ) == START_SQUARES

    thr = _split_colors([feats[r][c].luminance for r, c in occ])
    occ_feats = [feats[r][c] for r, c in occ]
    rel = relative_heights(occ_feats)
    table = bank.type_distances(occ_feats, rel)
    dists = {rc: table[i].copy() for i, rc in enumerate(occ)}
    color_of = {rc: chess.WHITE if f.luminance > thr else chess.BLACK
                for rc, f in zip(occ, occ_feats)}

    # Orientation: white normally plays up from the bottom of the screen.
    if orientation == "auto":
        wrows = [r for (r, c) in occ if color_of[(r, c)] == chess.WHITE]
        brows = [r for (r, c) in occ if color_of[(r, c)] == chess.BLACK]
        flipped = bool(wrows and brows and np.mean(wrows) < np.mean(brows))
    else:
        flipped = orientation == "black"

    def square(r, c):
        return chess.square(7 - c, r) if flipped else chess.square(c, 7 - r)

    for rc in occ:
        if chess.square_rank(square(*rc)) in (0, 7):
            dists[rc][0] = np.inf  # pawns never stand on the first or last rank

    clusters = _shape_clusters(occ_feats, rel)
    cluster_types = _assign_cluster_types(
        [[occ[i] for i in members] for members in clusters], dists, color_of)
    assigned = {}
    for members, t in zip(clusters, cluster_types):
        for i in members:
            assigned[occ[i]] = t

    cluster_of = {occ[i]: k for k, members in enumerate(clusters) for i in members}

    # Exactly one king per side: give the king to the most king-like piece.
    for color in (chess.WHITE, chess.BLACK):
        mine = [rc for rc in occ if color_of[rc] == color]
        kings = [rc for rc in mine if assigned[rc] == 5]
        if not mine or len(kings) == 1:
            continue
        pool = kings or mine
        king = min(pool, key=lambda rc: dists[rc][5] - np.min(np.delete(dists[rc], 5)))
        if not kings and any(rc != king and color_of[rc] == color and cluster_of[rc] == cluster_of[king]
                             for rc in occ):
            # No piece looks like this side's king, and the best stand-in has the same
            # artwork as another of its pieces (say, a pawn): the king was misread.
            # Better no reading than a made-up position with nonsense best moves.
            return Recognition(None, flipped, False, len(occ), at_start)
        for rc in kings:
            if rc != king:
                d = dists[rc].copy()
                d[5] = np.inf
                assigned[rc] = int(np.argmin(d))
        assigned[king] = 5

    board = chess.Board(None)
    for rc, t in assigned.items():
        board.set_piece_at(square(*rc), chess.Piece(t + 1, color_of[rc]))

    if default_turn is None:
        default_turn = chess.BLACK if flipped else chess.WHITE
    if board.board_fen() == chess.STARTING_BOARD_FEN:
        default_turn = chess.WHITE
    turn, turn_known = _side_to_move(feats, assigned, color_of, light, dark, default_turn)
    board.turn = turn
    board.castling_rights = _castling(board)
    if board.status() & chess.STATUS_OPPOSITE_CHECK:
        board.turn = not board.turn
        turn_known = True
    if not board.is_valid() or not plausible_material(board):
        return Recognition(None, flipped, turn_known, len(occ), at_start)
    return Recognition(board, flipped, turn_known, len(occ), at_start)


def plausible_material(board: chess.Board) -> bool:
    """False for material no game can reach, e.g. seven knights from a misread.

    Every piece beyond the starting set must be a promoted pawn.
    """
    for color in chess.COLORS:
        pawns = len(board.pieces(chess.PAWN, color))
        extra = sum(max(0, len(board.pieces(t, color)) - start)
                    for t, start in ((chess.KNIGHT, 2), (chess.BISHOP, 2), (chess.ROOK, 2), (chess.QUEEN, 1)))
        if pawns + extra > 8:
            return False
    return True


CLUSTER_THRESHOLD = 0.07
DUPLICATE_PENALTY = 0.05


def _shape_clusters(feats: list[CellFeature], rel: np.ndarray) -> list[list[int]]:
    """Group the pieces of one board that share the same artwork (average linkage)."""
    n = len(feats)
    x = np.stack([f.sil.reshape(-1) for f in feats])
    asp = np.log(np.maximum(np.array([f.aspect for f in feats], np.float32), 1e-3))
    d = (_sil_distance(x, x) + 0.6 * np.abs(rel[:, None] - rel[None, :])
         + 0.08 * np.abs(asp[:, None] - asp[None, :])).astype(np.float64)
    clusters = [[i] for i in range(n)]
    # Average linkage on the summed-distance matrix between clusters.
    sums = d.copy()
    sizes = np.ones(n)
    alive = list(range(n))
    while len(alive) > 1:
        sub = sums[np.ix_(alive, alive)] / np.outer(sizes[alive], sizes[alive])
        np.fill_diagonal(sub, np.inf)
        i, j = np.unravel_index(np.argmin(sub), sub.shape)
        if sub[i, j] >= CLUSTER_THRESHOLD:
            break
        a, b = alive[i], alive[j]
        sums[a, :] += sums[b, :]
        sums[:, a] += sums[:, b]
        sizes[a] += sizes[b]
        clusters[a] += clusters[b]
        alive.remove(b)
    return [clusters[k] for k in alive]


def _assign_cluster_types(clusters, dists, color_of) -> list[int]:
    """Give each shape cluster a piece type, preferring distinct types per cluster.

    Different artwork almost always means a different piece type, so clusters
    that share a type pay a penalty. Branch and bound over the type choices.
    """
    max_count = {0: 8, 5: 1}
    costs = []
    for members in clusters:
        c = np.sum([dists[rc] for rc in members], axis=0).astype(np.float64)
        for t, limit in max_count.items():
            per_color = max(sum(color_of[rc] == col for rc in members) for col in (True, False))
            if per_color > limit:
                c[t] += 0.3 * (per_color - limit)
        costs.append(c)
    order = sorted(range(len(clusters)), key=lambda k: -len(clusters[k]))
    sizes = [len(m) for m in clusters]
    floor = [float(np.min(c)) for c in costs]
    suffix = np.cumsum([floor[k] for k in order][::-1])[::-1].tolist() + [0.0]
    best = [np.inf, None]
    choice = [0] * len(clusters)
    budget = [20000]

    def dfs(pos: int, total: float, used: dict[int, list[int]]) -> None:
        budget[0] -= 1
        if budget[0] < 0 or total + suffix[pos] >= best[0]:
            return
        if pos == len(order):
            best[0], best[1] = total, list(choice)
            return
        k = order[pos]
        for t in np.argsort(costs[k]):
            t = int(t)
            if not np.isfinite(costs[k][t]):
                break
            dup = sum(min(sizes[k], sizes[o]) for o in used.get(t, ()))
            choice[k] = t
            used.setdefault(t, []).append(k)
            dfs(pos + 1, total + costs[k][t] + DUPLICATE_PENALTY * dup, used)
            used[t].pop()

    dfs(0, 0.0, {})
    if best[1] is None:
        return [int(np.argmin(c)) for c in costs]
    return best[1]


def _side_to_move(feats, assigned, color_of, light, dark, default):
    """Use the last-move highlight: the side that just moved is not to move."""
    contrast = float(np.linalg.norm(light - dark))
    moved_to = []
    highlighted = 0
    for r in range(8):
        for c in range(8):
            base = light if (r + c) % 2 == 0 else dark
            if np.linalg.norm(feats[r][c].bg - base) > max(14.0, 0.18 * contrast):
                highlighted += 1
                if (r, c) in assigned:
                    moved_to.append(color_of[(r, c)])
    if 1 <= highlighted <= 4 and moved_to and len(set(moved_to)) == 1:
        return (not moved_to[0]), True
    return default, False


def _castling(board: chess.Board) -> int:
    rights = 0
    for color, rank in ((chess.WHITE, 0), (chess.BLACK, 7)):
        king = chess.Piece(chess.KING, color)
        rook = chess.Piece(chess.ROOK, color)
        if board.piece_at(chess.square(4, rank)) == king:
            if board.piece_at(chess.square(7, rank)) == rook:
                rights |= chess.BB_SQUARES[chess.square(7, rank)]
            if board.piece_at(chess.square(0, rank)) == rook:
                rights |= chess.BB_SQUARES[chess.square(0, rank)]
    return rights


def learn_from_start_position(crop: np.ndarray, light=None, dark=None):
    """Learn templates from a board showing the initial position (either side up).

    Returns (features, types, colors, relative heights) or None.
    """
    if light is not None and dark is not None:
        crop = remove_overlays(crop, light, dark)
    feats = board_features(crop, light, dark)
    occupied = {(r, c) for r in range(8) for c in range(8) if feats[r][c].occupied}
    if occupied != START_SQUARES:
        return None
    top = np.mean([feats[r][c].luminance for r in (0, 1) for c in range(8)])
    bottom = np.mean([feats[r][c].luminance for r in (6, 7) for c in range(8)])
    if abs(top - bottom) < 25:
        return None
    flipped = top > bottom
    back = "RNBQKBNR" if not flipped else "RNBKQBNR"
    out_f, out_t, out_c = [], [], []
    for r in (0, 1, 6, 7):
        for c in range(8):
            out_f.append(feats[r][c])
            out_t.append(0 if r in (1, 6) else TYPES.index(back[c]))
            white_bottom = not flipped
            out_c.append(int((r >= 6) == white_bottom))
    return out_f, out_t, out_c, relative_heights(out_f)


def add_learned_templates(path: Path, learned, max_sets: int = 8) -> None:
    """Append one calibration (from learn_from_start_position) to the learned file.

    Several sets are kept so that switching between websites keeps working.
    """
    feats, types, colors, relh = learned
    new = {
        "sil": np.stack([f.sil for f in feats]).astype(np.float16),
        "aspect": np.array([f.aspect for f in feats], np.float32),
        "relh": np.asarray(relh, np.float32),
        "types": np.array(types, np.int8),
        "colors": np.array(colors, np.int8),
    }
    if path.exists():
        old = np.load(path)
        keep = max(0, (max_sets - 1) * len(feats))
        new = {k: np.concatenate([old[k][-keep:] if keep else old[k][:0], v])
               for k, v in new.items()}
    np.savez_compressed(path, **new)
