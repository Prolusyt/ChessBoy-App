"""Detection and recognition on synthetic screenshots (needs cairosvg or PySide6 to render pieces)."""

import sys
from pathlib import Path

import chessboy.chesscore as chess
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from synth import draw_arrow, page, paste, render_board, renderer  # noqa: E402

if renderer() is None:
    pytest.skip("no SVG renderer (cairosvg or PySide6)", allow_module_level=True)

from chessboy.detector import crop_board, detect_boards  # noqa: E402
from chessboy.recognizer import (TemplateBank, add_learned_templates,  # noqa: E402
                                 learn_from_start_position, recognize)

ITALIAN = "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"
ENDGAME = "8/5pk1/6p1/3R4/8/6PP/r4PK1/8 w - - 0 40"


@pytest.fixture(scope="module")
def bank():
    return TemplateBank()


def read_single(img, bank, **kw):
    boards = detect_boards(img)
    assert len(boards) == 1
    b = boards[0]
    return b, recognize(crop_board(img, b), bank, b.light, b.dark, **kw)


def test_finds_several_boards_of_different_sizes():
    img = page()
    spots = [(60, 80, 70), (700, 90, 26), (700, 400, 22), (1000, 90, 18), (1000, 400, 12)]
    for x, y, cell in spots:
        paste(img, render_board(ITALIAN, cell), x, y)
    found = sorted((round(b.x), round(b.y), round(b.size)) for b in detect_boards(img))
    expected = sorted((x, y, 8 * cell) for x, y, cell in spots)
    assert len(found) == len(expected)
    for (fx, fy, fs), (ex, ey, es) in zip(found, expected):
        assert abs(fx - ex) <= 1 and abs(fy - ey) <= 1 and abs(fs - es) <= 2


def test_no_boards_on_plain_page():
    assert detect_boards(page()) == []


def test_ignores_non_checkerboard_grid():
    img = page()
    for i in range(9):  # a table-like grid of equal squares, all one colour
        img[100 + i * 40, 100:420] = (80, 80, 80)
        img[100:420, 100 + i * 40] = (80, 80, 80)
    assert detect_boards(img) == []


@pytest.mark.parametrize("piece_set,theme", [("cburnett", "lichess-brown"),
                                             ("merida", "chesscom-green"),
                                             ("chessnut", "blue")])
def test_reads_position_and_side_to_move(bank, piece_set, theme):
    img = page()
    # Black just played ...Nf6, highlighted like lichess does: white to move.
    paste(img, render_board(ITALIAN, 60, piece_set, theme, highlight=("g8", "f6"), coords=True), 100, 60)
    _, rec = read_single(img, bank)
    assert rec.board is not None
    assert rec.board.board_fen() == chess.Board(ITALIAN).board_fen()
    assert rec.board.turn == chess.WHITE and rec.turn_known
    assert rec.board.castling_rights == chess.Board(ITALIAN).castling_rights


def test_flipped_board(bank):
    img = page()
    paste(img, render_board(ITALIAN, 50, flipped=True, highlight=("c1", "e3")), 300, 100)
    _, rec = read_single(img, bank)
    assert rec.flipped
    assert rec.board.board_fen() == chess.Board(ITALIAN).board_fen()


def test_highlighted_white_move_means_black_to_move(bank):
    img = page()
    paste(img, render_board(ENDGAME, 50, highlight=("d1", "d5")), 300, 100)
    _, rec = read_single(img, bank)
    assert rec.board.board_fen() == chess.Board(ENDGAME).board_fen()
    assert rec.board.turn == chess.BLACK and rec.turn_known


def test_default_turn_without_highlight(bank):
    img = page()
    paste(img, render_board(ENDGAME, 50), 300, 100)
    _, rec = read_single(img, bank, default_turn=chess.BLACK)
    assert rec.board.turn == chess.BLACK and not rec.turn_known


MIDDLEGAME = "r2q1rk1/pp2bppp/2n1bn2/3p4/3P4/2NBBN2/PP3PPP/R2Q1RK1 b - - 0 11"


@pytest.mark.parametrize("fen,piece_set,theme,style,arrows", [
    (ITALIAN, "cburnett", "lichess-brown", "lichess-green", [("c4", "f7"), ("f3", "g5"), ("d2", "d4")]),
    (ITALIAN, "cburnett", "lichess-brown", "lichess-red", [("a1", "h8"), ("h1", "a8")]),
    (ENDGAME, "chessnut", "blue", "lichess-yellow", [("g1", "f3"), ("d1", "h5")]),
    (MIDDLEGAME, "merida", "chesscom-green", "chesscom-orange", [("a1", "h8"), ("h1", "a8"), ("f3", "g5")]),
    (ENDGAME, "cburnett", "lichess-brown", "lichess-green", [("e4", "e4"), ("d5", "d8")]),  # circle
])
def test_arrows_drawn_on_the_board_are_ignored(bank, fen, piece_set, theme, style, arrows):
    cell = 60
    board = render_board(fen, cell, piece_set, theme, highlight=("a7", "a2"), coords=True)
    for frm, to in arrows:
        draw_arrow(board, cell, frm, to, style, knight_l=style.startswith("chesscom"), circle=frm == to)
    img = page()
    paste(img, board, 100, 60)
    b, rec = read_single(img, bank)
    assert abs(b.x - 100) <= 1 and abs(b.y - 60) <= 1 and abs(b.size - 8 * cell) <= 2
    assert rec.board is not None
    assert rec.board.board_fen() == chess.Board(fen).board_fen()


def test_learning_from_start_position(tmp_path):
    img = page()
    paste(img, render_board(chess.STARTING_FEN, 48, "papercut", "purple"), 200, 100)
    b = detect_boards(img)[0]
    learned = learn_from_start_position(crop_board(img, b), b.light, b.dark)
    assert learned is not None
    path = tmp_path / "learned.npz"
    add_learned_templates(path, learned)
    add_learned_templates(path, learned)
    data = np.load(path)
    assert len(data["types"]) == 64

    bank = TemplateBank(learned=path)
    pos = "r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 6 5"
    img = page()
    paste(img, render_board(pos, 48, "papercut", "purple"), 200, 100)
    _, rec = read_single(img, bank)
    assert rec.board.board_fen() == chess.Board(pos).board_fen()


def test_learning_rejects_other_positions():
    img = page()
    paste(img, render_board(ITALIAN, 48), 200, 100)
    b = detect_boards(img)[0]
    assert learn_from_start_position(crop_board(img, b), b.light, b.dark) is None


@pytest.mark.parametrize("fen,last_move,flipped", [
    ("4r1k1/pp3ppp/8/8/8/8/PP3PPP/R3K2R w KQ - 0 20", ("a8", "e8"), False),
    ("4r1k1/pp3ppp/8/8/8/8/PP3PPP/R3K2R w KQ - 0 20", ("a8", "e8"), True),
    ("r1bqkbnr/pppp1Qpp/2n5/4p3/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 0 4", ("h5", "f7"), False),
])
@pytest.mark.parametrize("piece_set,theme", [("cburnett", "lichess-brown"), ("merida", "blue"),
                                             ("chessnut", "chesscom-green")])
def test_king_in_check_is_read_through_the_red_glow(bank, fen, last_move, flipped, piece_set, theme):
    # The glow used to turn the king into a black "queen", and a pawn was made king:
    # the best move then had a rook "capture" its own king.
    img = page()
    paste(img, render_board(fen, 64, piece_set, theme, flipped=flipped, highlight=last_move,
                            check=True), 100, 100)
    _, rec = read_single(img, bank)
    assert rec.board is not None
    assert rec.board.board_fen() == chess.Board(fen).board_fen()
    assert rec.board.turn == chess.Board(fen).turn
