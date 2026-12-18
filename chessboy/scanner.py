"""Screen capture plus board reading, independent of the GUI.

``Scanner.scan()`` grabs every monitor, finds the boards and reads their
positions. Coordinates are returned in the GUI's logical (DPI-scaled) space
using the monitor geometries handed in by the GUI.

Reading all of a big screen several times a second is slow, so once boards are
found only the part of the screen around them is captured. The whole screen is
looked at again every ``FULL_SCAN_S`` seconds for new boards, and at once when a
known board is no longer where it was.

Between scans, ``Scanner.peek()`` only checks whether the pixels of the known boards
changed, and reads them as soon as a move has come to rest.
"""

from __future__ import annotations

import hashlib
import logging
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, replace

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
MOVE_S = 0.4        # a move takes no longer than this; what keeps changing is being dragged or a video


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
    area: dict                   # what was captured, for capturing it again
    raw: np.ndarray              # the picture as captured (``img`` is its RGB version)

    def place(self, region: BoardRegion) -> tuple[float, float, float]:
        """(x, y, size) on the screen, in units."""
        return (self.left + region.x / self.px_per_unit, self.top + region.y / self.px_per_unit,
                region.size / self.px_per_unit)

    def places(self) -> list[tuple[float, float, float]]:
        return [self.place(r) for r in self.regions]

    def closer(self) -> "_View":
        """The same boards without what is around them, which is quicker to capture again."""
        margin = 4
        left, top = (max(0, int(min(v) / self.px_per_unit) - margin)
                     for v in ([r.x for r in self.regions], [r.y for r in self.regions]))
        right, bottom = (min(end, int(max(v) / self.px_per_unit) + 1 + margin)
                         for v, end in (([r.x + r.size for r in self.regions], self.area["width"]),
                                        ([r.y + r.size for r in self.regions], self.area["height"])))
        px, py = round(left * self.px_per_unit), round(top * self.px_per_unit)
        part = np.s_[py:round(bottom * self.px_per_unit), px:round(right * self.px_per_unit)]
        return replace(self, img=self.img[part], raw=self.raw[part],
                       left=self.left + left, top=self.top + top,
                       regions=[replace(r, x=r.x - px, y=r.y - py) for r in self.regions],
                       area={"left": self.area["left"] + left, "top": self.area["top"] + top,
                             "width": right - left, "height": bottom - top})

    def cutout(self, raw: np.ndarray, region: BoardRegion) -> np.ndarray:
        """The part of a capture of ``area`` that shows one of the boards."""
        return raw[max(0, int(region.y)):int(region.y + region.size) + 1,
                   max(0, int(region.x)):int(region.x + region.size) + 1].copy()   # lets go of the rest


@dataclass
class _Watched:
    """A known board between two scans."""
    region: BoardRegion
    found: FoundBoard                   # as it was last reported
    shown: np.ndarray                   # its picture then
    moving: np.ndarray | None = None    # its picture in the last look, if that was another one
    moving_since: float | None = None   # kept over a scan, until it is seen at rest
    reading: FoundBoard | None = None   # what ``moving`` reads as, if that was worked out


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


def _found(screen: ScreenGeometry, view: _View, region: BoardRegion, rec: Recognition) -> FoundBoard:
    x, y, size = view.place(region)
    return FoundBoard(screen.x + x * view.scale, screen.y + y * view.scale, size * view.scale,
                      rec.board.fen() if rec.board else None, rec.flipped, rec.turn_known)


def _is_unfamiliar_start(rec: Recognition) -> bool:
    return rec.on_start_squares and not _reads_as_start(rec)


def _rgb(raw: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(raw, cv2.COLOR_BGRA2RGB)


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
        # The boards of the last scan, per screen, for ``peek``.
        self._watched: list[tuple[ScreenGeometry, _View, list[_Watched]]] = []
        self.orientation = "auto"
        self.default_turn: bool | None = None   # None: the side at the bottom

    # -- capture -----------------------------------------------------------
    def _monitor(self, screen: ScreenGeometry) -> dict:
        """The capture area of a whole screen."""
        import mss
        if self._sct is None:
            if sys.platform == "win32":
                # This flag can make the mouse pointer flicker with every capture. It is for
                # Windows without a compositor; since Windows 8 all windows are captured anyway.
                try:
                    import mss.windows.gdi
                    mss.windows.gdi.CAPTUREBLT = 0
                except ImportError:
                    pass                  # another version of the library: keep its default
            self._sct = mss.mss()
        # On Windows/X11 the native top-left equals Qt's logical top-left;
        # on macOS both are in points. Match monitors by their top-left corner.
        return min(self._sct.monitors[1:],
                   key=lambda m: abs(m["left"] - screen.x) + abs(m["top"] - screen.y)
                   + abs(m["width"] / max(1, m["height"]) - screen.width / max(1, screen.height)) * 50)

    def _capture(self, area: dict) -> np.ndarray:
        return np.asarray(self._sct.grab(area))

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

    def _read(self, img: np.ndarray, regions: list[BoardRegion], settled: bool = True):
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
                if settled or not _is_unfamiliar_start(rec):   # else the next scan may learn from it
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
        restless = [(w.found, w.moving_since) for _, _, ws in self._watched for w in ws
                    if w.moving_since is not None]
        self._watched = []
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
        watched = []
        learned = 0
        for view, screen in zip(views, screens):
            if view is None or not view.regions:
                continue
            here: list[FoundBoard] = []
            for region, rec, crop, fresh in self._read(view.img, view.regions):
                # A starting position we did not read correctly means an unfamiliar
                # piece set: learn it automatically.
                if learn or (fresh and _is_unfamiliar_start(rec)):
                    if self.learn(crop, region):
                        learned += 1
                        rec = recognize(crop, self.bank, region.light, region.dark,
                                        self.orientation, self.default_turn)
                here.append(_found(screen, view, region, rec))
            boards += here
            near = view.closer()
            watched.append((screen, near, [
                _Watched(r, b, near.cutout(near.raw, r), moving_since=next(
                    (since for old, since in restless
                     if _same_board((old.x, old.y, old.size), (b.x, b.y, b.size))), None))
                for r, b in zip(near.regions, here)]))
        self._watched = watched
        return boards, learned

    def look_once(self, screens: list[ScreenGeometry]) -> list[FoundBoard]:
        """Every board on the screens right now. What ``scan`` follows stays as it is."""
        boards = []
        for screen in screens:
            view = self._look(screen)
            boards += [_found(screen, view, region, rec)
                       for region, rec, _, _ in self._read(view.img, view.regions, settled=False)]
        return boards

    @property
    def unsettled(self) -> bool:
        """The last peek saw a move that may not have come to rest yet."""
        now = time.monotonic()
        return any(w.moving is not None and w.moving_since is not None and now - w.moving_since < MOVE_S
                   for _, _, boards in self._watched for w in boards)

    def peek(self, screens: list[ScreenGeometry]) -> list[FoundBoard] | None:
        """A quick look at the known boards: all of them if one changed, else None.

        A change is only reported when the next peek sees the same picture. While a piece
        slides or is dragged, it stands on squares it only passes.
        """
        if not self._watched or screens != self._known_screens:
            return None
        changed = False
        for screen, view, boards in self._watched:
            raw = self._capture(view.area)
            now = time.monotonic()
            for w in boards:
                picture = view.cutout(raw, w.region)
                if w.moving is not None and np.array_equal(picture, w.moving):
                    reading = w.reading or self._read_again(screen, view, raw, w.region)
                    w.shown, w.moving, w.moving_since, w.reading = picture, None, None, None
                    # One that can't be read any more may have gone: that is for the next scan.
                    if reading.fen:
                        w.found, changed = reading, True
                elif np.array_equal(picture, w.shown):
                    w.moving = w.moving_since = w.reading = None
                else:
                    if w.moving_since is None:
                        w.moving_since = now
                    w.moving = picture
                    # Reading it right away saves time if this is where it comes to rest. What
                    # has been moving for long is not worth the effort before it does.
                    w.reading = self._read_again(screen, view, raw, w.region) \
                        if now - w.moving_since < MOVE_S else None
        return [w.found for _, _, boards in self._watched for w in boards] if changed else None

    def _read_again(self, screen: ScreenGeometry, view: _View, raw: np.ndarray,
                    region: BoardRegion) -> FoundBoard:
        # Never learns a piece set: the picture may show a piece on its way.
        _, rec, _, _ = next(self._read(_rgb(raw), [region], settled=False))
        return _found(screen, view, region, rec)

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
        area = {"left": mon["left"] + left, "top": mon["top"] + top,
                "width": right - left, "height": bottom - top}
        raw = self._capture(area)
        img = _rgb(raw)
        return _View(img, self._find(img), left, top,
                     px_per_unit=img.shape[1] / (right - left), scale=screen.width / mon["width"],
                     area=area, raw=raw)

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
