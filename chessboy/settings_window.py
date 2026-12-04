"""The settings window: engine effort, colours, bar and hotkeys. Everything applies at once."""

from __future__ import annotations

import os
from typing import Any, Callable

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

from .config import DEFAULT_COLORS, DEFAULT_HOTKEYS, Config
from .hotkeys import ACTIONS, Hotkeys
from .overlay import palette

COLOR_NAMES = {
    "best": "Best move, first hint",
    "second": "Second-best move",
    "threat": "Opponent's threat or move",
    "ring_mine": "Ring: your piece can be won",
    "ring_theirs": "Ring: their piece can be won",
}
HASH_SIZES = [16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192]


class Slider(QSlider):
    def wheelEvent(self, event):  # noqa: N802 - Qt naming
        event.ignore()     # the wheel scrolls the window, it must not change settings on the way


class Choice(QWidget):
    """A slider over a list of values, with the chosen value written beside it."""

    def __init__(self, values: list, current, text: Callable[[Any], str], changed: Callable[[Any], None]):
        super().__init__()
        if current not in values:     # set by hand in the settings file
            values = sorted([*values, current])
        self.values, self._text, self._changed = values, text, changed
        self.slider = Slider(Qt.Horizontal)
        self.slider.setRange(0, len(values) - 1)
        self.slider.setValue(values.index(current))
        self.slider.setMinimumWidth(220)
        self.label = QLabel(text(current))
        self.label.setMinimumWidth(80)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider, 1)
        row.addWidget(self.label)
        self.slider.valueChanged.connect(self._moved)

    def value(self):
        return self.values[self.slider.value()]

    def _moved(self, _index: int) -> None:
        self.label.setText(self._text(self.value()))
        self._changed(self.value())


def swatch(color: QColor) -> QIcon:
    pix = QPixmap(36, 16)
    pix.fill(QColor(240, 217, 181))       # how it looks on a board
    p = QPainter(pix)
    p.fillRect(18, 0, 18, 16, QColor(181, 136, 99))
    p.fillRect(4, 4, 28, 8, color)
    p.end()
    return QIcon(pix)


class SettingsWindow(QWidget):
    """``changed(key, value)`` is called for every change of a :class:`Config` field.

    While a hotkey is typed in, ``typing_hotkey(True)`` asks to let go of all hotkeys.
    """

    def __init__(self, cfg: Config, changed: Callable[[str, Any], None],
                 typing_hotkey: Callable[[bool], None] = lambda on: None):
        super().__init__(None)
        self.cfg = cfg
        self._changed = changed
        self._typing_hotkey = typing_hotkey
        self.setWindowTitle("ChessBoy settings")
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.addWidget(self._engine_box())
        lay.addWidget(self._look_box())
        lay.addWidget(self._hotkey_box())
        note = QLabel("Changes apply at once. Everything else is in the menu of the tray icon.")
        note.setStyleSheet("color: gray;")
        lay.addWidget(note)
        lay.addStretch(1)
        self.scroll = QScrollArea()      # it may be higher than the screen
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)
        size = content.sizeHint()
        width = size.width() + self.scroll.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(width)
        room = self.screen().availableGeometry().height() - 50      # the window's title bar
        self.resize(width, min(size.height() + 2, room))

    # -- analysis ------------------------------------------------------------
    def _engine_box(self) -> QGroupBox:
        cfg, cpus = self.cfg, os.cpu_count() or 4
        box = QGroupBox("Analysis")
        form = QFormLayout(box)
        self.choices: dict[str, Choice] = {}

        def add(key: str, title: str, values: list, text: Callable[[Any], str], tip: str) -> None:
            self.choices[key] = Choice(values, getattr(cfg, key), text, lambda v: self._set_engine(key, v))
            self.choices[key].setToolTip(tip)
            form.addRow(title, self.choices[key])

        add("max_time", "Time per position", [n / 2 for n in range(1, 61)], lambda v: f"{v:g} s",
            "The engine stops after this long. Results are shown from the start and get better.")
        add("depth", "Depth", list(range(8, 61)), lambda v: f"{v} half-moves",
            "The engine also stops once it has looked this many half-moves ahead.")
        add("engine_threads", "Threads per engine", list(range(1, cpus + 1)), str,
            "More threads: deeper in the same time, but more processor use.")
        add("engines", "Engines at once", list(range(1, 9)), str,
            "How many positions can be analysed at the same time.")
        add("hash_mb", "Memory per engine", HASH_SIZES, lambda v: f"{v} MB" if v < 1024 else f"{v / 1024:g} GB",
            "More memory helps with many threads and long times.")
        self.load_label = QLabel()
        self.load_label.setWordWrap(True)
        form.addRow(self.load_label)
        add("scan_interval_ms", "Look for boards every", list(range(100, 2001, 50)), lambda v: f"{v} ms",
            "Moves on a board that was found are noticed in between.")
        self._show_load()
        return box

    def _set_engine(self, key: str, value) -> None:
        self._changed(key, value)
        self._show_load()

    def _show_load(self) -> None:
        cpus = os.cpu_count() or 4
        used = self.cfg.engines * self.cfg.engine_threads
        memory = self.cfg.engines * self.cfg.hash_mb
        size = f"{memory} MB" if memory < 1024 else f"{memory / 1024:.3g} GB"
        text = f"Together up to {used} of your processor's {cpus} threads and {size} of memory."
        if used > cpus:
            text += " That is too many: the engines slow each other down."
        self.load_label.setText(text)
        self.load_label.setStyleSheet("color: #d0661a;" if used > cpus else "color: gray;")

    # -- colours and bar -----------------------------------------------------
    def _look_box(self) -> QGroupBox:
        box = QGroupBox("Arrows and bar")
        grid = QGridLayout(box)
        self.color_buttons: dict[str, QPushButton] = {}
        for row, (name, title) in enumerate(COLOR_NAMES.items()):
            button = QPushButton("Change…")
            button.clicked.connect(lambda _c=False, n=name: self._pick_color(n))
            self.color_buttons[name] = button
            grid.addWidget(QLabel(title), row, 0)
            grid.addWidget(button, row, 1)
        reset = QPushButton("Original colours")
        reset.clicked.connect(lambda: self.set_colors(dict(DEFAULT_COLORS)))
        grid.addWidget(reset, len(COLOR_NAMES), 1)
        self.bar_width = Choice([0, *range(8, 41, 2)], self.cfg.bar_width,
                                lambda v: f"{v} pixels" if v else "automatic",
                                lambda v: self._changed("bar_width", v))
        grid.addWidget(QLabel("Width of the bar"), len(COLOR_NAMES) + 1, 0)
        grid.addWidget(self.bar_width, len(COLOR_NAMES) + 1, 1)
        self.numbers = QCheckBox("Show the evaluation as a number on the bar")
        self.numbers.setChecked(self.cfg.show_numbers)
        self.numbers.toggled.connect(lambda on: self._changed("show_numbers", on))
        grid.addWidget(self.numbers, len(COLOR_NAMES) + 2, 0, 1, 2)
        self._show_colors()
        return box

    def _show_colors(self) -> None:
        for name, color in palette(self.cfg.colors).items():
            self.color_buttons[name].setIcon(swatch(color))
            self.color_buttons[name].setIconSize(QSize(36, 16))

    def _pick_color(self, name: str) -> None:
        color = QColorDialog.getColor(palette(self.cfg.colors)[name], self, COLOR_NAMES[name],
                                      QColorDialog.ShowAlphaChannel)
        if color.isValid():
            self.set_colors({**self.cfg.colors, name: color.name(QColor.HexArgb)})

    def set_colors(self, colors: dict[str, str]) -> None:
        self._changed("colors", colors)
        self._show_colors()

    # -- hotkeys -------------------------------------------------------------
    def _hotkey_box(self) -> QGroupBox:
        box = QGroupBox("Hotkeys (work in every program)")
        grid = QGridLayout(box)
        self.key_edits: dict[str, QKeySequenceEdit] = {}
        self.key_problems: dict[str, QLabel] = {}
        for row, (action, title) in enumerate(ACTIONS.items()):
            edit = QKeySequenceEdit(QKeySequence(self.cfg.hotkeys.get(action, "")))
            edit.setMaximumSequenceLength(1)
            remove = QPushButton("Remove")
            remove.setFocusPolicy(Qt.NoFocus)
            remove.clicked.connect(lambda _c=False, a=action: self.remove_hotkey(a))
            edit.keySequenceChanged.connect(lambda seq, a=action: self._set_hotkey(a, seq))
            edit.installEventFilter(self)
            problem = QLabel()
            problem.setStyleSheet("color: #d0661a;")
            self.key_edits[action], self.key_problems[action] = edit, problem
            problem.setWordWrap(True)
            problem.hide()
            grid.addWidget(QLabel(title), 2 * row, 0)
            grid.addWidget(edit, 2 * row, 1)
            grid.addWidget(remove, 2 * row, 2)
            grid.addWidget(problem, 2 * row + 1, 1, 1, 2)
        reset = QPushButton("Original hotkeys")
        reset.clicked.connect(self._reset_hotkeys)
        grid.addWidget(reset, 2 * len(ACTIONS), 1)
        if not Hotkeys.available:
            box.setTitle("Hotkeys (only on Windows)")
            box.setEnabled(False)
        return box

    def _set_hotkey(self, action: str, sequence: QKeySequence) -> None:
        text = sequence.toString(QKeySequence.PortableText)
        # The field empties itself when only Shift or Alt goes down: that is not a choice yet.
        if text and text != self.cfg.hotkeys.get(action, ""):
            self._changed("hotkeys", {**self.cfg.hotkeys, action: text})

    def remove_hotkey(self, action: str) -> None:
        self._changed("hotkeys", {**self.cfg.hotkeys, action: ""})
        self._show_hotkey(action)

    def _show_hotkey(self, action: str) -> None:
        self.key_edits[action].setKeySequence(QKeySequence(self.cfg.hotkeys.get(action, "")))

    def _reset_hotkeys(self) -> None:
        self._changed("hotkeys", dict(DEFAULT_HOTKEYS))
        for action in DEFAULT_HOTKEYS:
            self._show_hotkey(action)

    def show_hotkey_problems(self, problems: dict[str, str]) -> None:
        for action, label in self.key_problems.items():
            label.setText(problems.get(action, ""))
            label.setVisible(action in problems)

    def eventFilter(self, obj, event):  # noqa: N802 - Qt naming
        # A hotkey that is registered never reaches the field it is typed into.
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._typing_hotkey(event.type() == QEvent.FocusIn)
            if event.type() == QEvent.FocusOut:
                for action, edit in self.key_edits.items():
                    if edit is obj and edit.keySequence().isEmpty():
                        self._show_hotkey(action)         # nothing was chosen: it stays
        return super().eventFilter(obj, event)

    def hideEvent(self, event):  # noqa: N802
        self._typing_hotkey(False)
        super().hideEvent(event)
