"""Screen capture plus board reading, independent of the GUI.

``Scanner.scan()`` grabs every monitor, finds the boards and reads their
positions. Coordinates are returned in the GUI's logical (DPI-scaled) space
using the monitor geometries handed in by the GUI.

Reading all of a big screen several times a second is slow, so once boards are
found only the part of the screen around them is captured. The whole screen is
looked at again every ``FULL_SCAN_S`` seconds for new boards, and at once when a
known board is no longer where it was.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass

from . import chesscore as chess
import cv2
import numpy as np

from .config import data_dir
from .detector import BoardRegion, crop_board, detect_boards
from .recognizer import (CellFeature, Recognition, TemplateBank, add_learned_templates,
                         learn_from_start_position, recognize)

log = logging.getLogger(__name__)

LEARNED_FILE = "learned_pieces.npz"
FULL_SCAN_S = 1.5   # while boards are followed, look for new ones this often
IMAGE_THREADS = 8   # more only burn processor time: the pictures are too small to share out further
SEARCH_S = 1.0      # after losing one of them, look everywhere for this long


@dataclass
class ScreenGeometry:
    x: int          # logical top-left of the screen
    y: int
    width: int      # logical size
    height: int


@dataclass
class FoundBoard:
    x: float        # logical coordinates of the board's top-left corner
    y: float
    size: float
    fen: str | None
    flipped: bool
    turn_known: bool

    def key(self) -> tuple[int, int, int]:
        return round(self.x / 6), round(self.y / 6), round(self.size / 6)


@dataclass
class _View:
    """A captured part of a screen and the boards in it.

    Captures are asked for in the capture library's units, which are pixels except on
    macOS Retina screens, where a capture has two pixels per unit.
    """
    img: np.ndarray
    regions: list[BoardRegion]   # in pixels of ``img``
    left: int                    # where the part starts on its screen, in units
    top: int
    px_per_unit: float
    scale: float                 # the GUI's logical size of one unit

    def place(self, region: BoardRegion) -> tuple[float, float, float]:
        """(x, y, size) on the screen, in units."""
        return (self.left + region.x / self.px_per_unit, self.top + region.y / self.px_per_unit,
                region.size / self.px_per_unit)

    def places(self) -> list[tuple[float, float, float]]:
        return [self.place(r) for r in self.regions]


def _same_board(old: tuple[float, float, float], new: tuple[float, float, float]) -> bool:
    cell = old[2] / 8
    return abs(old[0] - new[0]) < cell and abs(old[1] - new[1]) < cell and abs(old[2] - new[2]) < cell


def _all_found(known: list[list[tuple[float, float, float]]], views: list[_View | None]) -> bool:
    """Is every known board still (about) where it was?"""
    for places, view in zip(known, views):
        found = view.places() if view else []
        if not all(any(_same_board(old, new) for new in found) for old in places):
            return False
    return True


class Scanner:
    def __init__(self, min_board_px: int = 96):
        self.min_board_px = min_board_px
        cv2.setNumThreads(min(IMAGE_THREADS, cv2.getNumberOfCPUs()))
        self.learned_path = data_dir() / LEARNED_FILE
        self.bank = TemplateBank(learned=self.learned_path)
        self._cache: OrderedDict[bytes, Recognition] = OrderedDict()
        self._cells: dict[bytes, CellFeature] = {}
        self._sct = None
        # Where the last scan found boards on every screen: (x, y, size) in capture units.
        self._known: list[list[tuple[float, float, float]]] = []
        self._known_screens: list[ScreenGeometry] = []
        self._full_scan_at = 0.0
        self._search_until = 0.0
        self.orientation = "auto"
        self.default_turn: bool | None = None   # None: the side at the bottom

    # -- capture -----------------------------------------------------------
    def _monitor(self, screen: ScreenGeometry) -> dict:
        """The capture area of a whole screen."""
        import mss
        if self._sct is None:
            self._sct = mss.mss()
        # On Windows/X11 the native top-left equals Qt's logical top-left;
        # on macOS both are in points. Match monitors by their top-left corner.
        return min(self._sct.monitors[1:],
                   key=lambda m: abs(m["left"] - screen.x) + abs(m["top"] - screen.y)
                   + abs(m["width"] / max(1, m["height"]) - screen.width / max(1, screen.height)) * 50)

    def _capture(self, area: dict) -> np.ndarray:
        return cv2.cvtColor(np.asarray(self._sct.grab(area)), cv2.COLOR_BGRA2RGB)

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
            self._sct = None

    # -- reading -------------------------------------------------------------
    def read_image(self, img: np.ndarray):
        """Yield (region, recognition, crop, fresh) for every board in an RGB image.

        ``fresh`` is False when the board looked exactly the same last time.
        """
        yield from self._read(img, self._find(img))

    def _find(self, img: np.ndarray) -> list[BoardRegion]:
        return [r for r in detect_boards(img) if r.size >= self.min_board_px]

    def _read(self, img: np.ndarray, regions: list[BoardRegion]):
        for region in regions:
            crop = crop_board(img, region)
            small = cv2.resize(crop, (64, 64), interpolation=cv2.INTER_AREA)
            key = hashlib.blake2b(small.tobytes(), digest_size=16).digest() + \
                bytes([self.orientation == "auto", self.orientation == "white",
                       2 if self.default_turn is None else int(self.default_turn)])
            rec = self._cache.get(key)
            fresh = rec is None
            if fresh:
                rec = recognize(crop, self.bank, region.light, region.dark,
                                self.orientation, self.default_turn, self._cells)
                self._cache[key] = rec
                while len(self._cache) > 512:
                    self._cache.popitem(last=False)
            yield region, rec, crop, fresh

    def scan(self, screens: list[ScreenGeometry], learn: bool = False) -> tuple[list[FoundBoard], int]:
        """Read every board on screen. With ``learn``, calibrate on start positions.

        Returns the boards and how many piece sets were learned.
        """
        now = time.monotonic()
        views = None
        if not learn and any(self._known) and screens == self._known_screens \
                and now >= self._search_until and now - self._full_scan_at < FULL_SCAN_S:
            views = self._look_at_known(screens)
        if views is None:
            views = [self._look(screen) for screen in screens]
            self._full_scan_at = now
            if not _all_found(self._known, views):
                # Often it is only hidden for a frame (an arrow being drawn, an animation).
                # Following just the others would leave it unseen until the next full look.
                self._search_until = now + SEARCH_S
        self._known_screens = list(screens)
        self._known = [view.places() if view else [] for view in views]

        boards: list[FoundBoard] = []
        learned = 0
        for view, screen in zip(views, screens):
            if view is None:
                continue
            for region, rec, crop, fresh in self._read(view.img, view.regions):
                # A starting position we did not read correctly means an unfamiliar
                # piece set: learn it automatically.
                if learn or (fresh and rec.on_start_squares and not _reads_as_start(rec)):
                    if self.learn(crop, region):
                        learned += 1
                        rec = recognize(crop, self.bank, region.light, region.dark,
                                        self.orientation, self.default_turn)
                x, y, size = view.place(region)
                boards.append(FoundBoard(
                    screen.x + x * view.scale, screen.y + y * view.scale, size * view.scale,
                    rec.board.fen() if rec.board else None, rec.flipped, rec.turn_known))
        return boards, learned

    def _look(self, screen: ScreenGeometry, known: list[tuple[float, float, float]] = ()) -> _View:
        """Capture a screen, or only the part around its ``known`` boards, and find the boards."""
        mon = self._monitor(screen)
        left, top, right, bottom = 0, 0, mon["width"], mon["height"]
        if known:
            # One square of margin: the outer squares need their edges, and a board that
            # is scrolled a little stays in view.
            left = max(left, int(min(x - size / 8 for x, _, size in known)))
            top = max(top, int(min(y - size / 8 for _, y, size in known)))
            right = min(right, int(max(x + size * 9 / 8 for x, _, size in known)) + 1)
            bottom = min(bottom, int(max(y + size * 9 / 8 for _, y, size in known)) + 1)
        img = self._capture({"left": mon["left"] + left, "top": mon["top"] + top,
                             "width": right - left, "height": bottom - top})
        return _View(img, self._find(img), left, top,
                     px_per_unit=img.shape[1] / (right - left), scale=screen.width / mon["width"])

    def _look_at_known(self, screens: list[ScreenGeometry]) -> list[_View | None] | None:
        """Look only around the boards of the last scan. None if one is not there any more."""
        views: list[_View | None] = []
        for screen, known in zip(screens, self._known):
            view = self._look(screen, known) if known else None
            if not _all_found([known], [view]):
                return None
            views.append(view)
        return views

    def learn(self, crop: np.ndarray, region: BoardRegion) -> bool:
        result = learn_from_start_position(crop, region.light, region.dark)
        if result is None:
            return False
        add_learned_templates(self.learned_path, result)
        self.bank = TemplateBank(learned=self.learned_path)
        self._cache.clear()
        log.info("learned a piece set from a starting position")
        return True

    def forget_learned(self) -> None:
        self.learned_path.unlink(missing_ok=True)
        self.bank = TemplateBank(learned=self.learned_path)
        self._cache.clear()


def _reads_as_start(rec: Recognition) -> bool:
    # The recognizer already turns flipped boards around, so one comparison suffices.
    return rec.board is not None and rec.board.board_fen() == chess.STARTING_BOARD_FEN
