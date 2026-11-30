import chessboy.chesscore as chess

from chessboy.teacher import explain, is_loose, loose_pieces, move_reasons, threat_fen

SCHOLAR_THREAT = "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3"


def reasons(fen, uci):
    return move_reasons(chess.Board(fen), chess.Move.from_uci(uci))


def test_free_piece():
    assert reasons("4k3/8/8/3n4/8/1B6/8/4K3 w - - 0 1", "b3d5") == ["Takes the knight on d5 for free."]
    # the knights attack each other: taking also gets the attacked knight out of danger
    assert reasons("4k3/8/8/4n3/8/5N2/8/4K3 w - - 0 1", "f3e5") == [
        "Takes the knight on e5 for free.", "Gets the attacked knight to safety."]


def test_winning_trade_and_even_trade():
    # pawn takes a defended knight
    assert "Wins material" in reasons("4k3/8/5p2/4n3/3P4/8/8/4K3 w - - 0 1", "d4e5")[0]
    assert reasons("4k3/8/5p2/4n3/8/5N2/8/4K3 w - - 0 1", "f3e5")[0] == "Trades on e5."


def test_knight_fork():
    got = reasons("r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1", "b5c7")
    assert got[0] == "Forks the king and rook on a8."


def test_checkmate():
    assert reasons("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
                   "h5f7") == ["Checkmate!"]


def test_threat_is_found_and_stopping_it_is_explained():
    null = threat_fen(SCHOLAR_THREAT)
    assert null is not None and chess.Board(null).turn == chess.WHITE
    ex = explain(SCHOLAR_THREAT, "d8e7", pv=("d8e7", "g1f3"), cp=-20, mate=None,
                 threat_uci="h5f7", threat_cp=None, threat_mate=1)
    assert ex.threat_text == "White threatens Qxf7#, checkmate!"
    assert ex.threat_uci == "h5f7"
    assert any(r.startswith("Stops the threat") for r in ex.reasons)
    assert [m.san for m in ex.line] == ["3... Qe7", "4. Nf3"]


def test_small_threats_are_not_reported():
    ex = explain(chess.STARTING_FEN, "e2e4", pv=("e2e4", "e7e5"), cp=30,
                 threat_uci="e7e5", threat_cp=20)
    assert ex.threat_uci is None and "no direct threat" in ex.threat_text
    assert ex.reasons == ("Takes space in the centre.",)


def test_no_threat_position_while_in_check():
    assert threat_fen("4k3/8/8/8/8/8/8/4K2r w - - 0 1") is None


def test_loose_pieces():
    board = chess.Board("4k3/8/8/3n4/8/1B6/8/4K3 w - - 0 1")
    assert is_loose(board, chess.D5) and not is_loose(board, chess.B3)
    assert loose_pieces(board) == ((chess.D5, chess.BLACK),)
    # defended, but attacked by something cheaper: still loose
    assert is_loose(chess.Board("4k3/8/2p5/3r4/4P3/8/8/4K3 w - - 0 1"), chess.D5)


def test_illegal_move_gives_no_explanation():
    assert explain(chess.STARTING_FEN, "e2e5") is None
