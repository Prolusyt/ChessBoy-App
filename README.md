# ChessBoy

**An evaluation bar, best-move arrows and a chess coach for every chessboard
on your screen.**

ChessBoy sits in the system tray and watches your screen. Whenever it sees a
chessboard, on lichess, chess.com, a study site, a PDF or a video, it reads
the position straight from the pixels, has a chess engine analyse it, and
draws a lichess-style evaluation bar next to the board. It only looks at the
screen; it never touches the website or app.

![Learn mode: best move in blue, second best in red, the opponent's threat in orange, and the explanation panel](docs/learn-mode.png)

## Features

- **Evaluation bar beside every board**, even several boards at once (for
  example a study page with side variations). Each one is analysed in parallel.
- **Best move in blue, second best in red**, drawn as arrows on the board.
- **Knows whose turn it is.** It follows the game move by move, so the bar
  doesn't flip around when you click a piece or a site shows no highlights.
- **Learn mode** explains *why* the best move is good ("forks the king and
  rook", "stops the threat …Qxf7#"), shows what your opponent threatens, marks
  pieces that can be won, and lets you step through the engine's line on a
  small board of its own.
- **Several engines:** [Stockfish](https://stockfishchess.org), downloaded
  automatically on first start, or [Leela Chess Zero](https://lczero.org) on
  your graphics card. Switch between them from the tray menu.
- **Aggressive engines that love sacrifices:** Patricia, Rebel Maniac and
  Absurd suggest attacking, sacrificial moves instead of the safest ones. Each
  downloads itself the first time you pick it. See
  [Aggressive engines](#aggressive-engines).
- **A play board that can start anywhere:** take the position from a picture, a
  video or a page where you can't move the pieces, and play on from there against
  the engine or for both sides. See [Play board](#play-board).
- **Adjustable strength:** suggestions at full strength or like a 1320–2800
  Elo player.
- **Hints in steps:** first only the piece to move, then the whole move when you
  ask for it.
- **Names the opening** ("Italian Game: Giuoco Piano") and tells you when, and
  by which move, the game leaves known theory.
- **Hotkeys** that work while you are in the browser, and a **settings window**
  for engine effort, colours and the bar.
- **Reads any 2D board style.** Point it at a starting position once and it
  learns a site's piece set for near-perfect reading.

## Fair play

ChessBoy is meant for **analysis, studying, puzzles, watching games and
reviewing your own games**. Using engine help in games against other people
breaks the fair-play rules of every chess site (lichess, chess.com and others)
and gets accounts closed. Please don't.

## Install

### Windows

**Option A, ready-made program:** download
[`ChessBoy-windows.zip`](https://github.com/Prolusyt/ChessBoy-App/releases/latest/download/ChessBoy-windows.zip)
from the [Releases](https://github.com/Prolusyt/ChessBoy-App/releases) page, unzip
it and start `ChessBoy.exe`. No Python needed. The program is not signed, so
Windows may warn you on the first start: *More info → Run anyway*.

**Option B, from source:**

1. Install Python 3.10 or newer from [python.org](https://www.python.org/downloads/)
   (tick "Add python.exe to PATH").
2. Download or clone this repository and double-click **`start-windows.bat`**.
   The first start sets everything up, which takes a minute; later starts are
   instant.

### macOS / Linux

```sh
./start.sh
```

- **macOS:** allow the Terminal (or the app) under *System Settings → Privacy
  & Security → Screen Recording*.
- **Linux:** needs an X11 session; Wayland does not let apps read the screen.

On first start ChessBoy downloads the newest official Stockfish release from
GitHub. A small black-and-white icon appears in the tray, and bars show up
next to boards automatically.

## Using it

Left-click the tray icon to turn ChessBoy on or off. Right-click it for the menu:

| Menu item | What it does |
| --- | --- |
| Play board… | Opens ChessBoy's own board, see [Play board](#play-board). |
| Play on from the position on the screen | Takes the position on the screen over to the play board. |
| Show evaluation bars | On/off switch (same as left-clicking the icon). |
| Show best move as an arrow | The engine's best move as a blue arrow. Off also hides learn mode's arrows and rings; its panel stays. |
| Also show the second-best move | The engine's second choice as a red arrow. |
| Hints in steps | First only a ring around the piece to move. |
| Next hint | With *Hints in steps*: shows the whole move, or hides it again. |
| Show the opening's name above the board | The opening of the game on the biggest board. In learn mode it is in the panel instead. |
| Think ahead | While nothing else is to do, the engine works out the likeliest next positions, so their best move is there at once. Turn it off to save processor time. |
| Learn mode: explain moves and threats | See [Learn mode](#learn-mode). |
| Best move for | Only your moves (the side at the bottom, default), or whoever is to move. |
| Engine | Stockfish (processor), Leela Chess Zero (graphics card), or one of the [aggressive engines](#aggressive-engines). |
| Best-move strength | Full strength, or suggestions like a 2800 … 1320 Elo player (Stockfish only). The bar always stays at full strength. |
| Learn piece set | Show a board in the **starting position**, then click this: ChessBoy learns that site's piece artwork. It also does this by itself when it sees a starting position it can't read. |
| Side to move if it can't be seen | Who is to move before any move has been seen. |
| Board orientation | Detected automatically; force it if a site confuses it. |
| Start when I log in | Start ChessBoy with your computer. |
| Update Stockfish to the newest release | Downloads a newer Stockfish if one is out. |
| Settings… | Time, depth, threads, memory, colours, the bar and the hotkeys (see [Settings](#settings)). |
| Open settings file | Opens `config.json`, which has a few more. |

**Reading the bar.** White fills from White's side, like on lichess. The
number at the leading side's end is the advantage in pawns (`M3` = mate in 3).
A `*` after the number means the side to move is still a guess. A grey bar
with `?` means a board was found but its position couldn't be read.

**Whose turn it is.** A screenshot doesn't say whose turn it is, so ChessBoy
follows the game: every move it sees tells it who moved. Before the first
move, it uses the site's last-move highlight, and if there is none, it assumes
the side at the bottom is to move.

**Castling and en passant** can't be seen on a screenshot either. Castling stays
ruled out once a king or rook was seen to move, and en passant is suggested when
ChessBoy saw the pawn go two squares just before.

### Hotkeys

On Windows these work in every program. Change or remove them under *Settings…*.

| Hotkey | What it does |
| --- | --- |
| `Alt+Shift+A` | Show or hide the arrows |
| `Alt+Shift+H` | Next hint (with *Hints in steps*) |
| `Alt+Shift+E` | Switch to the next engine that is installed |
| `Alt+Shift+L` | Learn mode on or off |
| `Alt+Shift+B` | ChessBoy on or off |
| `Alt+Shift+P` | Play on from the position on the screen |

### Play board

A board of ChessBoy's own to play on: a new game, or the position that is on your
screen right now, for example in a picture, a video or a book.

- **Take position from the screen** (or `Alt+Shift+P` in any program) reads the biggest
  board on the screen, also one behind the play board. Press it again for the next
  board. It works while ChessBoy is switched off, too.
- **A picture doesn't show everything.** If the wrong side is to move, change it under
  *To move* before your first move. If a piece was read wrongly, right-click its square.
- **Opponent:** the engine chosen in the tray menu, Stockfish at 1320 Elo up to full
  strength, or nobody, to move both sides yourself. You play the side at the bottom;
  *Switch sides* turns the board around.
- **Help:** the bar, the arrows, hints and learn mode work on this board as on any other.
  Untick *Show the evaluation bar and arrows on this board* to play without help.
- *Take back* (`Ctrl+Z`) goes back to your last move.

### Learn mode

Learn mode works on the play board if it is open, else on the biggest board on screen.

- **On the board:** your best move in blue, the second best in red, and the
  opponent's threat in orange (what they would play if it were their move
  again). On the opponent's turn the orange arrow shows the move they will
  most likely play. Rings mark pieces that can be won: red around yours, green
  around theirs.
- **In the panel beside the board:** the opening, the best move and the reasons it works
  (wins a piece for free, forks, attacks an undefended piece, stops a threat,
  develops a piece, …), the opponent's threat, and a small board where ◀ ▶
  step through the engine's line. Drag the panel wherever you like; ✕ turns
  learn mode off.

The reasons are worked out with chess rules applied to the engine's move, so
they name concrete ideas. For deeper plans, step through the line.

### Leela Chess Zero

[Leela Chess Zero (Lc0)](https://lczero.org) is a neural-network engine that
runs on the graphics card and is known for long-term positional sacrifices.
ChessBoy does not download it; to use it, put two things into the `lc0`
folder inside ChessBoy's data folder (see [Settings](#settings) for where that
is):

1. **The Lc0 program**, unpacked, from the
   [Lc0 releases](https://github.com/LeelaChessZero/lc0/releases). For NVIDIA
   graphics cards take the `gpu-nvidia-cuda12` build.
2. **A network file** (`*.pb.gz`) from the
   [best networks](https://lczero.org/play/networks/bestnets/) list. Bigger
   networks are stronger per position but slower: on a laptop GPU, T82 is a
   good balance; BT4-it332 is the strongest and needs about 4 GB of graphics
   memory.

Then choose **Engine → Leela Chess Zero** in the tray menu. ChessBoy uses the
newest Lc0 version and the biggest network it finds. The first analysis takes
a few seconds while the network loads onto the card.

### Aggressive engines

For an attacking, sacrificial style, pick one of these under **Engine →
Aggressive, loves sacrifices**. The first time you pick one, ChessBoy downloads
it (the menu shows the size) and checks that the file is exactly the one it was
tested with; after that it starts straight away.

| Engine | Style | Strength | Download |
| --- | --- | --- | --- |
| [Patricia 5.1](https://github.com/Adam-Kulju/Patricia) | Aggressive, but plays sacrifices it believes in. Open source. | the strongest of the three | 5 MB, Windows and Linux |
| [Rebel Maniac](https://rebel7775.wixsite.com/rebel) | Very aggressive: second on Ed Schröder's playing-style list. | about 3300 Elo | 57 MB, Windows (AVX2) |
| [Absurd 1.0](https://rebel7775.wixsite.com/rebel/absurd-1-0) | Sacrifices the most of any engine and attacks like mad, even when it isn't sound. | about 2700–2800 Elo | 135 MB, Windows |

With one of these engines, the bar shows *its* evaluation, which can be more
optimistic about an attack than Stockfish would be. Rebel Maniac and Absurd are
freeware without source code, downloaded from their author's Google Drive.
Some antivirus programs flag chess engines; if one does not start, ChessBoy says
so and uses Stockfish instead.

### Settings

Most of these are in the settings window (tray menu → *Settings…*) and apply at
once. All of them are in `config.json` (tray menu → *Open settings file*), which is
read when ChessBoy starts:

| Key | Default | Meaning |
| --- | --- | --- |
| `depth` / `max_time` | 22 / 4.0 | Stockfish search depth and the time limit per position in seconds (Leela uses only the time). |
| `engines` / `engine_threads` | 2 / 1 | Stockfish processes running in parallel (positions analysed at once) and CPU threads for each. More threads = deeper and faster analysis. |
| `hash_mb` | 64 | Memory per Stockfish process. |
| `engine` | `"stockfish"` | `stockfish` or `lc0`. |
| `engine_path` | `""` | Use your own Stockfish instead of the downloaded one. |
| `lc0_path` / `lc0_weights` | `""` | Lc0 program and network file; empty = found in the `lc0` folder. |
| `lc0_engines` | 1 | Lc0 processes sharing the graphics card. |
| `lc0_backend` | `""` | Force an Lc0 backend such as `cuda-fp16`; empty lets Lc0 choose. |
| `engine_elo` | 0 | Strength of the suggested moves in Elo (about 1320–3190); 0 = full strength. |
| `show_best_move` / `show_second_move` | true / true | Blue and red arrows. |
| `hint_steps` | false | First mark only the piece to move, then show the move. |
| `show_opening` | true | Write the opening's name above the board. |
| `colors` | | Colours of the arrows and rings as `#aarrggbb` (`aa` is how opaque they are). |
| `hotkeys` | | See [Hotkeys](#hotkeys); `""` turns one off. |
| `think_ahead` | true | Work out the likeliest next positions in idle time. |
| `best_move_for` | `"bottom"` | `bottom` (your side) or `to_move`. |
| `learn_mode` | false | Learn mode on or off. |
| `play_engine` / `play_elo` | true / 1500 | The play board: whether the engine is your opponent, and its Elo (0 = full strength). |
| `play_help` | true | Show the bar and arrows on the play board. |
| `scan_interval_ms` | 350 | How often the screen is scanned. Moves on a board that was found are noticed in between. |
| `min_board_px` | 96 | Ignore boards smaller than this. |
| `bar_width` | 0 | Bar width in pixels; 0 scales it with the board. |

The data folder holds the settings, the downloaded Stockfish, the downloaded
aggressive engines (`engines`), the `lc0` folder, learned piece sets and a log
file:

- Windows: `%APPDATA%\ChessBoy`
- macOS: `~/Library/Application Support/ChessBoy`
- Linux: `~/.config/chessboy`

### Troubleshooting

Save a screenshot of the board and run:

```sh
python -m chessboy --image screenshot.png --annotate found.png
```

It prints every board it found, the position it read (as FEN), the evaluation
and the best move, and writes `found.png` with the boards marked.

## Privacy

- Everything happens **on your computer**. Screenshots are analysed in memory
  and never saved or sent anywhere. When ChessBoy learns a piece set, it keeps
  only the shapes of the pieces it learned.
- The only internet access is downloading engines: Stockfish from its official
  GitHub page (on first start and when you ask for an update), and an
  aggressive engine the first time you pick it (Patricia from GitHub, Rebel
  Maniac and Absurd from their author's Google Drive).
- The log file (`chessboy.log` in the data folder) contains no account names:
  your home folder is written as `~` and other user folders as `<user>`.

## How it works

1. **Capture.** Every monitor is grabbed with `mss`. On Windows, ChessBoy's own
   bars, arrows and panel are excluded from capture.
2. **Board detection** (`chessboy/detector.py`). Edges outline the squares;
   squares on a common lattice are grouped, and a group counts as a board only
   if its 64 cells alternate between two colours. This also finds small boards
   and boards without a border.
3. **Piece recognition** (`chessboy/recognizer.py`). Arrows and circles drawn
   on the board, and the red glow under a king in check, are blended back out
   first. Each square becomes a silhouette that is matched against templates
   of ten piece sets; pieces with the same artwork are given types together,
   and impossible positions are rejected.
4. **Following the game** (`chessboy/stability.py`). A reading that follows
   from the shown position by a legal move is shown at once, and that move
   settles whose turn it is. Anything else must be read the same way for about
   a second, so drags, animations and misreads don't make the bar jump.
5. **Analysis** (`chessboy/engine.py`, `chessboy/uci.py`). A pool of engine
   processes analyses the positions on screen over the UCI protocol; results
   are cached per position.
6. **Overlay** (`chessboy/overlay.py`). Bars and arrows are small
   always-on-top windows that mouse clicks pass through.
7. **Learn mode** (`chessboy/teacher.py`, `chessboy/learn_panel.py`). The
   threat is the engine's best move with the opponent to move. The reasons
   come from chess rules applied to the move: material won, forks, discovered
   attacks, pieces saved or defended, threats stopped, castling, development.
8. **Play board** (`chessboy/play.py`, `chessboy/play_window.py`). The scan finds it
   like any other board, but its position comes straight from the game.
9. **Openings** (`chessboy/openings.py`). Each position is looked up in a list of
   about 8000 positions that 3865 named openings go through.

The chess rules (moves, FEN, notation, check and mate) are implemented in
`chessboy/chesscore.py` and checked against the standard perft move counts.

## Development

```sh
pip install -r requirements-dev.txt
pytest                                   # tests (set STOCKFISH=/path/to/stockfish for the engine tests)
python tools/evaluate.py --holdout       # reading accuracy on piece sets left out of the templates
python tools/build_templates.py          # rebuild chessboy/templates.npz from assets/pieces
python tools/build_openings.py           # rebuild chessboy/openings.tsv.gz from the lichess opening list
build-windows.bat                        # Windows program via PyInstaller (output in dist/)
```

To publish a version, push a tag such as `v1.0.0`: GitHub Actions runs the tests,
builds the Windows program and puts it on the Releases page.

## License

ChessBoy is made by **[Prolusyt](https://github.com/Prolusyt)** and released
under the **[PolyForm Noncommercial License 1.0.0](LICENSE.md)**.

- ✅ You may use, study, change and share ChessBoy, and publish your own
  forks, for any **non-commercial** purpose.
- ✅ Keep the `Required Notice` line from [LICENSE.md](LICENSE.md) and credit
  **Prolusyt** as the original author in your copy or fork.
- ❌ No commercial use: you may not sell ChessBoy or a modified version, or
  use it in a paid product or service.

### Third-party software and artwork

- **Stockfish** and **Leela Chess Zero** are separate programs under the
  GPL-3.0. ChessBoy does not include them; it downloads Stockfish from the
  official release page and talks to either engine as a separate process.
- **Patricia** (Adam Kulju, MIT), **Rebel Maniac** and **Absurd** (Ed Schröder
  and Chris Whittington, freeware) are separate programs. ChessBoy does not
  include them; it downloads them from their authors' pages when you first
  pick one.
- The piece artwork in `assets/pieces` and the recognition templates built from
  it keep their own licenses, credited in
  [assets/pieces/LICENSES.md](assets/pieces/LICENSES.md).
- The opening names come from
  [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings)
  (public domain, CC0).
- ChessBoy uses [PySide6](https://doc.qt.io/qtforpython/) (Qt for Python,
  LGPL-3.0), [OpenCV](https://opencv.org) (Apache 2.0),
  [NumPy](https://numpy.org) (BSD) and
  [python-mss](https://github.com/BoboTiG/python-mss) (MIT).
