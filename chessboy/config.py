"""User settings, stored as JSON in the platform's app-data folder."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


# Colours as "#aarrggbb": the first two digits are how opaque it is.
DEFAULT_COLORS = {
    "best": "#c8003088",          # lichess's engine-arrow blue
    "second": "#aaaa1919",
    "threat": "#afe67800",        # learn mode: what the opponent threatens / will play
    "ring_mine": "#d7cd2323",     # learn mode: your piece can be won
    "ring_theirs": "#d715781b",   # learn mode: you can win this piece
}
# Not Ctrl+Alt: that is AltGr, which types characters like € and @ on many keyboards.
DEFAULT_HOTKEYS = {
    "arrows": "Alt+Shift+A",
    "hint": "Alt+Shift+H",
    "engine": "Alt+Shift+E",
    "learn": "Alt+Shift+L",
    "bars": "Alt+Shift+B",
    "play": "Alt+Shift+P",
}


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        path = base / "ChessBoy"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "ChessBoy"
    else:
        path = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "chessboy"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Config:
    # Which engine analyses: "stockfish" (CPU) or "lc0" (Leela Chess Zero, graphics card).
    engine: str = "stockfish"
    # Path to a Stockfish binary; empty means "use the downloaded one".
    engine_path: str = ""
    # Lc0 program and network file; empty means "the ones in the lc0 folder next to
    # this file". lc0_engines is how many Lc0 processes share the graphics card, and
    # lc0_backend can force a backend (e.g. "cuda-fp16"); empty lets Lc0 choose.
    lc0_path: str = ""
    lc0_weights: str = ""
    lc0_engines: int = 1
    lc0_backend: str = ""
    # Search limits per position. Results are shown live while the search deepens.
    depth: int = 22
    max_time: float = 4.0
    # Number of Stockfish processes evaluating boards in parallel, and threads each.
    engines: int = 2
    engine_threads: int = 1
    hash_mb: int = 64
    # How often the screen is scanned for boards.
    scan_interval_ms: int = 350
    # Boards smaller than this (in screen pixels) are ignored.
    min_board_px: int = 96
    # Who is to move when neither the moves seen nor a last-move highlight tell:
    # "auto" (the side at the bottom), "white" or "black".
    default_turn: str = "auto"
    # "auto" detects which side is at the bottom; "white" / "black" force it.
    orientation: str = "auto"
    # Bar width in pixels; 0 scales it with the board.
    bar_width: int = 0
    show_numbers: bool = True
    # Draw an arrow on each board for Stockfish's best move.
    show_best_move: bool = True
    # Whose best move the arrow shows: "bottom" (the side at the bottom, i.e. you)
    # or "to_move" (whoever is to move).
    best_move_for: str = "bottom"
    # Also draw the engine's second-best move, as a red arrow (searches two lines).
    show_second_move: bool = True
    # Give hints in steps: first only mark the piece to move, the arrow comes when asked for.
    hint_steps: bool = False
    # Write the opening's name above the biggest board (learn mode shows it in its panel).
    show_opening: bool = True
    colors: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS))
    # Hotkeys that work in every program (Windows only); "" turns one off.
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    # Learn mode: explain the best move, show the opponent's threat and loose pieces,
    # and step through the engine's line in a panel beside the biggest board.
    learn_mode: bool = False
    # While nothing else is to do, let the engines work out the likeliest next positions,
    # so that their best move is there at once. Uses more processor time.
    think_ahead: bool = True
    # Strength (Elo) of the suggested move; 0 = full strength. Stockfish accepts
    # roughly 1320..3190. The evaluation bar always uses full strength.
    engine_elo: int = 0
    # The play board: whether an engine is the opponent, its strength (Elo; 0 = full strength),
    # and whether the bar and the arrows are shown there too.
    play_engine: bool = True
    play_elo: int = 1500
    play_help: bool = True
    enabled_on_start: bool = True
    # Format of this file; older files are upgraded on load.
    config_version: int = 2

    @classmethod
    def path(cls) -> Path:
        return data_dir() / "config.json"

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        try:
            raw = json.loads(cls.path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        names = {f.name for f in fields(cls)}
        for key, value in raw.items():
            if key in ("colors", "hotkeys"):
                known = getattr(cfg, key)     # only the entries written there are changed
                if isinstance(value, dict):
                    known.update({k: v for k, v in value.items() if k in known and isinstance(v, str)})
            elif key in names:
                setattr(cfg, key, value)
        if raw and raw.get("config_version", 1) < 2:
            # Version 1 saved its defaults, so these values can't be told from choices:
            # move to the new defaults (turn from the bottom side, best-move arrow on).
            if raw.get("default_turn") == "white":
                cfg.default_turn = "auto"
            cfg.show_best_move = True
            cfg.config_version = 2
        cfg.save()  # writes defaults for any missing keys, so they are easy to edit
        return cfg

    def save(self) -> None:
        self.path().write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
