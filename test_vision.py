"""Test ohne Bildschirm: rendert kuenstliche Brettbilder und prueft, ob
Erkennung + Partie-Tracking die Zuege korrekt nachvollziehen.

    python test_vision.py
"""
from __future__ import annotations

import chess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from tracker import GameTracker, board_from_observed, guess_turn, placement
import random

from vision import PieceClassifier, solve_constraints, square_to_screen

SQ = 80
LIGHT, DARK, HIGHLIGHT = (238, 238, 210), (118, 150, 86), (246, 246, 105)
GLYPH = {"k": "\u265a", "q": "\u265b", "r": "\u265c", "b": "\u265d", "n": "\u265e", "p": "\u265f"}
FONT = ImageFont.truetype("seguisym.ttf", int(SQ * 0.8))


def render(board: chess.Board, white_bottom: bool, highlight: tuple[int, ...] = ()) -> np.ndarray:
    img = Image.new("RGB", (8 * SQ, 8 * SQ))
    d = ImageDraw.Draw(img)
    for sq in chess.SQUARES:
        r, c = square_to_screen(sq, white_bottom)
        light = (chess.square_file(sq) + chess.square_rank(sq)) % 2 == 1
        color = HIGHLIGHT if sq in highlight else (LIGHT if light else DARK)
        d.rectangle([c * SQ, r * SQ, (c + 1) * SQ - 1, (r + 1) * SQ - 1], fill=color)
        p = board.piece_at(sq)
        if p:
            fill, stroke = ((255, 255, 255), (0, 0, 0)) if p.color else ((20, 20, 20), (0, 0, 0))
            d.text((c * SQ + SQ / 2, r * SQ + SQ / 2), GLYPH[p.symbol().lower()], font=FONT,
                   anchor="mm", fill=fill, stroke_width=2, stroke_fill=stroke)
    return np.array(img)[:, :, ::-1].copy()   # RGB -> BGR wie bei mss


# Partie mit Rochade, en passant und Unterverwandlung
MOVES = ("e2e4 d7d5 e4e5 f7f5 e5f6 g8f6 g1f3 e7e6 f1e2 f8e7 e1g1 e8g8 "
         "d2d4 b7b5 c2c4 b5c4 a2a3 c4c3 a3a4 c3b2 a4a5 b2a1n").split()


def run(white_bottom: bool) -> None:
    clf = PieceClassifier.from_start_position(render(chess.Board(), white_bottom))
    assert clf.white_bottom == white_bottom, "Orientierung falsch erkannt"

    truth, tracker = chess.Board(), GameTracker()
    for uci in MOVES:
        move = chess.Move.from_uci(uci)
        truth.push(move)
        img = render(truth, white_bottom, highlight=(move.from_square, move.to_square))
        observed = clf.classify_board(img)
        types_ok = observed == placement(truth)
        status = tracker.update(observed)
        assert status == "move", f"{uci}: Status {status}"
        assert tracker.board.fen() == truth.fen(), f"{uci}: {tracker.board.fen()} != {truth.fen()}"
        if not types_ok:
            print(f"  Hinweis: Figurentyp nach {uci} teilweise falsch erkannt (Tracking trotzdem korrekt)")
    # Zurueck zur Grundstellung -> automatischer Reset
    assert tracker.update(clf.classify_board(render(chess.Board(), white_bottom))) == "reset"
    print(f"OK  (Weiss {'unten' if white_bottom else 'oben'}): {len(MOVES)} Zuege korrekt verfolgt, "
          f"Endstellung {truth.fen()}")


def run_midgame(white_bottom: bool) -> None:
    """Einstieg in eine laufende Partie: Stellung uebernehmen und weiter verfolgen."""
    clf = PieceClassifier.from_start_position(render(chess.Board(), white_bottom))
    truth = chess.Board()
    for uci in MOVES[:10]:
        truth.push_uci(uci)
    observed = clf.classify_board(render(truth, white_bottom))
    board = board_from_observed(observed, truth.turn)
    assert board.is_valid(), board.status()
    assert board.board_fen() == truth.board_fen(), "Stellung falsch erkannt"
    assert board.castling_xfen() == truth.castling_xfen(), (board.castling_xfen(), truth.castling_xfen())

    tracker = GameTracker()
    assert tracker.update(observed) == "desync"     # passt nicht zur Grundstellung ...
    tracker.set_board(board)                        # ... also uebernehmen
    for uci in MOVES[10:]:
        move = chess.Move.from_uci(uci)
        truth.push(move)
        assert tracker.update(clf.classify_board(render(truth, white_bottom))) == "move", uci
        assert tracker.board.board_fen() == truth.board_fen(), uci
    assert tracker.joined_midgame and tracker.start_board().board_fen() == board.board_fen()

    # Schach -> Zugrecht wird erkannt
    check = chess.Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    assert guess_turn(placement(check)) == chess.WHITE

    # Desync -> resync aus dem Bild
    tracker2 = GameTracker()
    assert tracker2.resync(observed) is not None and tracker2.board.board_fen() == board.board_fen()

    # Kalibrierung direkt aus einer Stellung mitten in der Partie (FEN)
    clf2 = PieceClassifier.from_position(render(board, white_bottom), board, fallback=clf)
    assert clf2.white_bottom == white_bottom, "Orientierung (FEN) falsch erkannt"
    assert color_ok(clf2.classify_board(render(board, white_bottom)), placement(board))
    print(f"OK  (Weiss {'unten' if white_bottom else 'oben'}): Einstieg bei Zug 6, Rest korrekt verfolgt")


def color_ok(a, b) -> bool:
    return set(a) == set(b) and all(a[k].isupper() == b[k].isupper() for k in a)


def run_flipped() -> None:
    """Kalibriert mit Weiss unten, das Programm zeigt das Brett aber gedreht
    (man spielt Schwarz). Frueher: gespiegelte Stellung -> 'Bauer zieht rueckwaerts'."""
    clf = PieceClassifier.from_start_position(render(chess.Board(), True))
    truth = chess.Board()
    for uci in MOVES[:10]:
        truth.push_uci(uci)
    reading = clf.read_position(render(truth, False))
    assert reading.white_bottom is False, "gedrehtes Brett nicht erkannt"
    assert reading.placement == placement(truth), "Stellung nach Drehung falsch"
    print("OK  gedrehtes Brett beim Einstieg erkannt")


def run_constraints() -> None:
    """Regeln: zwei weisse Koenige -> der unsicherere wird zur naechstbesten Figur,
    Bauer auf der Grundreihe -> naechstbeste Figur, fehlender Koenig wird ergaenzt."""
    placed = {
        chess.E1: [(0.10, "K"), (0.30, "Q")],
        chess.D1: [(0.20, "K"), (0.25, "Q")],      # zweiter Koenig -> Dame
        chess.A8: [(0.10, "p"), (0.40, "r")],      # Bauer auf Grundreihe -> Turm
        chess.E8: [(0.15, "q"), (0.18, "k")],      # kein schwarzer Koenig -> hier
        chess.E2: [(0.05, "P"), (0.50, "B")],
    }
    placement_, fixes = solve_constraints(placed)
    assert placement_ == {chess.E1: "K", chess.D1: "Q", chess.A8: "r", chess.E8: "k", chess.E2: "P"}, placement_
    assert fixes == 3
    print("OK  Regelkorrektur (Koenige, Grundreihe)")


def run_random(n_games: int = 25, seed: int = 7) -> None:
    """Viele zufaellige Mittelspielstellungen in beiden Ausrichtungen einlesen."""
    rng = random.Random(seed)
    clf = PieceClassifier.from_start_position(render(chess.Board(), True))
    ok = total = 0
    for _ in range(n_games):
        b = chess.Board()
        for _ in range(rng.randint(12, 50)):
            moves = list(b.legal_moves)
            if not moves:
                break
            b.push(rng.choice(moves))
        for wb in (True, False):
            r = clf.read_position(render(b, wb))
            total += 1
            ok += r.white_bottom == wb and r.placement == placement(b)
    assert ok == total, f"nur {ok}/{total} Stellungen korrekt eingelesen"
    print(f"OK  {ok}/{total} zufaellige Stellungen (beide Ausrichtungen) korrekt eingelesen")


if __name__ == "__main__":
    run(True)
    run(False)
    run_midgame(True)
    run_midgame(False)
    run_flipped()
    run_constraints()
    run_random()
    print("Alle Tests bestanden.")
