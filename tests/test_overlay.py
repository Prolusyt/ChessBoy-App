import chessboy.chesscore as chess
import pytest

pytest.importorskip("PySide6")

from chessboy.overlay import BarState, arrow_polygon, square_center  # noqa: E402


def state(flipped: bool) -> BarState:
    return BarState(x=100, y=200, size=800, flipped=flipped, fen=chess.STARTING_FEN, turn_known=True)


def test_square_centres_follow_the_orientation():
    white = state(False)
    assert (square_center(white, chess.A1).x(), square_center(white, chess.A1).y()) == (150, 950)
    assert (square_center(white, chess.H8).x(), square_center(white, chess.H8).y()) == (850, 250)
    black = state(True)
    assert (square_center(black, chess.A1).x(), square_center(black, chess.A1).y()) == (850, 250)
    assert (square_center(black, chess.H8).x(), square_center(black, chess.H8).y()) == (150, 950)


@pytest.mark.parametrize("flipped", [False, True])
def test_arrow_runs_from_the_moving_piece_towards_its_target(flipped):
    st = state(flipped)
    poly = arrow_polygon(st, "e2e4")
    box = poly.boundingRect()
    e2, e4 = square_center(st, chess.E2), square_center(st, chess.E4)
    # starts at the centre of e2 and ends just short of the centre of e4
    assert box.contains(e2)
    assert min(abs(box.top() - e4.y()), abs(box.bottom() - e4.y())) < 0.2 * st.size / 8
    assert abs(box.center().x() - e2.x()) < 1   # a straight vertical arrow on the e-file
    assert box.width() < st.size / 8             # thinner than a square


def test_bad_moves_draw_nothing():
    assert arrow_polygon(state(False), "nonsense") is None
    assert arrow_polygon(state(False), "e2e2") is None
