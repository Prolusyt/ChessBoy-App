"""Render synthetic chessboard screenshots for tests and template building.

Development-only helper: renders the piece SVGs with ``cairosvg`` when it
works, otherwise with Qt's SVG renderer (PySide6), which needs no system
Cairo library (handy on Windows).
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

PIECE_DIR = Path(__file__).resolve().parent.parent / "assets" / "pieces"

BOARD_THEMES = {
    "lichess-brown": ((240, 217, 181), (181, 136, 99)),
    "chesscom-green": ((235, 236, 208), (115, 149, 82)),
    "blue": ((222, 227, 230), (140, 162, 173)),
    "grey": ((220, 220, 220), (160, 160, 160)),
    "purple": ((240, 241, 240), (132, 118, 186)),
}

HIGHLIGHT_RGBA = (155, 199, 0, 105)  # lichess last-move tint


def piece_sets() -> list[str]:
    return sorted(p.name for p in PIECE_DIR.iterdir() if p.is_dir())


def _render_cairo(svg: bytes, size: int) -> np.ndarray:
    import cairosvg
    from PIL import Image

    png = cairosvg.svg2png(bytestring=svg, output_width=size, output_height=size)
    return np.array(Image.open(io.BytesIO(png)).convert("RGBA"))


def _render_qt(svg: bytes, size: int) -> np.ndarray:
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    if QGuiApplication.instance() is None:
        _render_qt.app = QGuiApplication(["synth", "-platform", "offscreen"])
    image = QImage(size, size, QImage.Format_RGBA8888)  # straight (not premultiplied) alpha
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    out = np.frombuffer(image.constBits(), np.uint8).reshape(size, image.bytesPerLine() // 4, 4)
    return out[:, :size].copy()


def renderer():
    """The SVG renderer that works on this machine, or None."""
    try:
        import cairosvg  # noqa: F401
        return _render_cairo
    except (ImportError, OSError):
        pass
    try:
        from PySide6.QtSvg import QSvgRenderer  # noqa: F401
        return _render_qt
    except ImportError:
        return None


@lru_cache(maxsize=4096)
def render_piece(piece_set: str, code: str, size: int) -> np.ndarray:
    """Return an RGBA uint8 image of piece ``code`` (e.g. 'wK') at ``size`` px."""
    svg = (PIECE_DIR / piece_set / f"{code}.svg").read_bytes()
    return renderer()(svg, size)


def _blend(dst: np.ndarray, rgba: np.ndarray) -> None:
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    dst[:] = (dst * (1 - alpha) + rgba[..., :3] * alpha).astype(np.uint8)


def render_board(
    fen: str,
    cell: int,
    piece_set: str = "cburnett",
    theme: str = "lichess-brown",
    flipped: bool = False,
    highlight: tuple[str, ...] = (),
    piece_scale: float = 1.0,
    coords: bool = False,
    check: bool = False,
) -> np.ndarray:
    """Render the placement part of ``fen`` as an RGB image of 8*cell px.

    With ``check``, the king of the side to move gets lichess's red check glow under it.
    """
    import chessboy.chesscore as chess

    board = chess.Board(fen)
    light, dark = BOARD_THEMES[theme]
    img = np.zeros((8 * cell, 8 * cell, 3), np.uint8)
    hl = {chess.parse_square(s) for s in highlight}
    checked = board.king(board.turn) if check else None
    psize = max(4, int(round(cell * piece_scale)))
    off = (cell - psize) // 2
    for r in range(8):
        for c in range(8):
            sq = chess.square(7 - c, r) if flipped else chess.square(c, 7 - r)
            is_light = (r + c) % 2 == 0
            tile = img[r * cell:(r + 1) * cell, c * cell:(c + 1) * cell]
            tile[:] = light if is_light else dark
            if sq in hl:
                overlay = np.zeros((cell, cell, 4), np.uint8)
                overlay[:] = HIGHLIGHT_RGBA
                _blend(tile, overlay)
            if sq == checked:
                _check_glow(tile)
            if coords and (c == 0 or r == 7):
                color = dark if is_light else light
                scale = cell / 90
                if c == 0:
                    cv2.putText(tile, str(chess.square_rank(sq) + 1), (2, int(cell * 0.22)),
                                cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)
                if r == 7:
                    cv2.putText(tile, chess.FILE_NAMES[chess.square_file(sq)],
                                (int(cell * 0.78), cell - 3),
                                cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)
            piece = board.piece_at(sq)
            if piece:
                code = ("w" if piece.color else "b") + piece.symbol().upper()
                _blend(tile[off:off + psize, off:off + psize], render_piece(piece_set, code, psize))
    return img


def _check_glow(tile: np.ndarray) -> None:
    """lichess's check marker: a red radial gradient, opaque in the middle, gone at 89%."""
    n = tile.shape[0]
    yy, xx = np.mgrid[0:n, 0:n]
    d = np.hypot(xx - n / 2 + 0.5, yy - n / 2 + 0.5) / (n / np.sqrt(2))
    a = np.interp(d, [0, 0.25, 0.89, 1], [1, 1, 0, 0])[..., None]
    color = np.where(d[..., None] < 0.25, np.array([255, 0, 0]), np.array([231, 0, 0]))
    tile[:] = (tile * (1 - a) + color * a).astype(np.uint8)


ARROW_STYLES = {
    # colour, opacity, shaft width and head width in squares
    "lichess-green": ((21, 120, 27), 0.6, 0.16, 0.42),
    "lichess-red": ((136, 32, 32), 0.6, 0.16, 0.42),
    "lichess-blue": ((0, 48, 136), 0.6, 0.16, 0.42),
    "lichess-yellow": ((230, 143, 0), 0.6, 0.16, 0.42),
    "chesscom-orange": ((255, 170, 0), 0.8, 0.27, 0.55),
    "chesscom-green": ((159, 207, 63), 0.8, 0.27, 0.55),
}


def draw_arrow(img: np.ndarray, cell: int, frm: str, to: str, style: str = "lichess-green",
               flipped: bool = False, knight_l: bool = False, circle: bool = False) -> None:
    """Draw a semi-transparent arrow (or a circle on ``frm``) like the sites do, over the pieces.

    ``img`` is a rendered board (8*cell px). ``knight_l`` draws chess.com's L-shaped knight arrow.
    """
    import chessboy.chesscore as chess

    color, alpha, shaft, head = ARROW_STYLES[style]

    def center(name):
        sq = chess.parse_square(name)
        f, r = chess.square_file(sq), chess.square_rank(sq)
        c, row = (7 - f, r) if flipped else (f, 7 - r)
        return np.array([(c + 0.5) * cell, (row + 0.5) * cell])

    ss = 4  # supersample for antialiased edges
    mask = np.zeros((img.shape[0] * ss, img.shape[1] * ss), np.uint8)
    if circle:
        p = center(frm) * ss
        cv2.circle(mask, (int(p[0]), int(p[1])), int(cell * 0.45 * ss), 255,
                   max(1, int(cell * 0.07 * ss)), cv2.LINE_AA)
    else:
        a, b = center(frm), center(to)
        pts = [a]
        d = b - a
        if knight_l and sorted(np.abs(np.round(d / cell))) == [1, 2]:
            corner = np.array([b[0], a[1]]) if abs(d[0]) > abs(d[1]) else np.array([a[0], b[1]])
            pts = [a, corner]
        pts.append(b)
        last = pts[-1] - pts[-2]
        u = last / np.linalg.norm(last)
        tip = pts[-1] + u * cell * 0.3
        base = tip - u * head * cell * 1.1
        for p, q in zip(pts[:-1], pts[1:-1] + [base]):
            cv2.line(mask, tuple(int(v) for v in p * ss), tuple(int(v) for v in q * ss), 255,
                     int(shaft * cell * ss), cv2.LINE_AA)
        n = np.array([-u[1], u[0]])
        tri = np.array([tip, base + n * head * cell / 2, base - n * head * cell / 2]) * ss
        cv2.fillPoly(mask, [tri.astype(np.int32)], 255, cv2.LINE_AA)
    mask = cv2.resize(mask, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_AREA)
    a = (mask.astype(np.float32) / 255.0 * alpha)[..., None]
    img[:] = (img * (1 - a) + np.array(color, np.float32) * a).round().astype(np.uint8)


def page(width: int = 1600, height: int = 1000, color=(250, 250, 250)) -> np.ndarray:
    """A fake web page background with some text-like clutter."""
    rng = np.random.default_rng(0)
    img = np.zeros((height, width, 3), np.uint8)
    img[:] = color
    for y in range(20, height, 28):
        x = 20
        while x < width - 60:
            w = int(rng.integers(20, 90))
            cv2.rectangle(img, (x, y), (x + w, y + 10), (90, 90, 90), -1)
            x += w + 14
    return img


def paste(dst: np.ndarray, src: np.ndarray, x: int, y: int) -> None:
    dst[y:y + src.shape[0], x:x + src.shape[1]] = src
