"""Screen capture plus board reading, independent of the GUI.

``Scanner.scan()`` grabs every monitor, finds the boards and reads their
positions. Coordinates are returned in the GUI's logical (DPI-scaled) space
using the monitor geometries handed in by the GUI.
"""

from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from dataclasses import dataclass

from . import chesscore as chess
import cv2
import numpy as np

from .config import data_dir
from .detector import BoardRegion, crop_board, detect_boards
from .recognizer import (Recognition, TemplateBank, add_learned_templates,
                         learn_from_start_position, recognize)

log = logging.getLogger(__name__)

LEARNED_FILE = "learned_pieces.npz"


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


class Scanner:
    def __init__(self, min_board_px: int = 96):
        self.min_board_px = min_board_px
        self.learned_path = data_dir() / LEARNED_FILE
        self.bank = TemplateBank(learned=self.learned_path)
        self._cache: OrderedDict[bytes, Recognition] = OrderedDict()
        self._sct = None
        self.orientation = "auto"
        self.default_turn: bool | None = None   # None: the side at the bottom

    # -- capture -----------------------------------------------------------
    def _grab(self, screens: list[ScreenGeometry]):
        """Yield (RGB image, screen) for every monitor."""
        import mss
        if self._sct is None:
            self._sct = mss.mss()
        monitors = self._sct.monitors[1:]
        for screen in screens:
            # On Windows/X11 the native top-left equals Qt's logical top-left;
            # on macOS both are in points. Match monitors by their top-left corner.
            mon = min(monitors, key=lambda m: abs(m["left"] - screen.x) + abs(m["top"] - screen.y)
                      + abs(m["width"] / max(1, m["height"]) - screen.width / max(1, screen.height)) * 50)
            shot = self._sct.grab(mon)
            img = np.asarray(shot)[:, :, :3][:, :, ::-1]  # BGRA -> RGB
            yield np.ascontiguousarray(img), screen

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
            self._sct = None

    # -- reading -------------------------------------------------------------
    def read_image(self, img: np.ndarray):
        """Yield (region, recognition, crop, fresh) for every board in an RGB image.

        ``fresh`` is False when the board looked exactly the same last time.
        """
        for region in detect_boards(img):
            if region.size < self.min_board_px:
                continue
            crop = crop_board(img, region)
            small = cv2.resize(crop, (64, 64), interpolation=cv2.INTER_AREA)
            key = hashlib.blake2b(small.tobytes(), digest_size=16).digest() + \
                bytes([self.orientation == "auto", self.orientation == "white",
                       2 if self.default_turn is None else int(self.default_turn)])
            rec = self._cache.get(key)
            fresh = rec is None
            if fresh:
                rec = recognize(crop, self.bank, region.light, region.dark,
                                self.orientation, self.default_turn)
                self._cache[key] = rec
                while len(self._cache) > 512:
                    self._cache.popitem(last=False)
            yield region, rec, crop, fresh

    def scan(self, screens: list[ScreenGeometry], learn: bool = False) -> tuple[list[FoundBoard], int]:
        """Read every board on screen. With ``learn``, calibrate on start positions.

        Returns the boards and how many piece sets were learned.
        """
        boards: list[FoundBoard] = []
        learned = 0
        for img, screen in self._grab(screens):
            scale = screen.width / img.shape[1]
            for region, rec, crop, fresh in self.read_image(img):
                # A starting position we did not read correctly means an unfamiliar
                # piece set: learn it automatically.
                if learn or (fresh and rec.occupied == 32 and not _reads_as_start(rec)):
                    if self.learn(crop, region):
                        learned += 1
                        rec = recognize(crop, self.bank, region.light, region.dark,
                                        self.orientation, self.default_turn)
                boards.append(FoundBoard(
                    screen.x + region.x * scale, screen.y + region.y * scale, region.size * scale,
                    rec.board.fen() if rec.board else None, rec.flipped, rec.turn_known))
        return boards, learned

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
