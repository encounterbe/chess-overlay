"""Verfolgt die Partie: aus erkannten Stellungen werden legale Zuege rekonstruiert.

Warum nicht einfach jedes Bild in eine FEN umwandeln? Weil man am Bild nicht
sieht, wer am Zug ist, ob noch rochiert werden darf oder ob en passant
moeglich ist. Deshalb wird intern ein chess.Board mitgefuehrt und bei jeder
Aenderung der legale Zug gesucht, der zur neuen Stellung passt.

Verglichen wird nur "leer / weiss / schwarz" pro Feld - das ist sehr robust.
Der Figurentyp wird nur bei Umwandlungen (Dame/Turm/...) zum Unterscheiden genutzt.

Einstieg in eine laufende Partie: board_from_observed() baut aus einer erkannten
Stellung ein Brett. Zugrecht kommt vom Benutzer (oder aus einem Schach),
Rochaderechte werden aus der Stellung von Koenig und Tuermen geschaetzt.
"""
from __future__ import annotations

import chess

START_PLACEMENT = {sq: p.symbol() for sq, p in chess.Board().piece_map().items()}


def placement(board: chess.Board) -> dict[int, str]:
    return {sq: p.symbol() for sq, p in board.piece_map().items()}


def color_mismatch(a: dict[int, str], b: dict[int, str]) -> int:
    diff = 0
    for sq in set(a) | set(b):
        pa, pb = a.get(sq), b.get(sq)
        if pa is None or pb is None:
            diff += pa is not pb
        elif pa.isupper() != pb.isupper():
            diff += 1
    return diff


def type_mismatch(a: dict[int, str], b: dict[int, str]) -> int:
    return sum(1 for sq in a if sq in b and a[sq].lower() != b[sq].lower())


def guess_castling(board: chess.Board) -> None:
    """Rochaderechte: nur wenn Koenig und Turm noch auf ihren Grundfeldern stehen."""
    rights = ""
    for color, k_sq, (r_k, r_q), (fk, fq) in (
            (chess.WHITE, chess.E1, (chess.H1, chess.A1), ("K", "Q")),
            (chess.BLACK, chess.E8, (chess.H8, chess.A8), ("k", "q"))):
        if board.piece_at(k_sq) != chess.Piece(chess.KING, color):
            continue
        if board.piece_at(r_k) == chess.Piece(chess.ROOK, color):
            rights += fk
        if board.piece_at(r_q) == chess.Piece(chess.ROOK, color):
            rights += fq
    board.set_castling_fen(rights or "-")


def guess_turn(observed: dict[int, str]) -> bool | None:
    """Steht genau eine Seite im Schach, ist sie am Zug. Sonst: unbekannt (None)."""
    in_check = []
    for color in (chess.WHITE, chess.BLACK):
        b = board_from_observed(observed, color, castling=False)
        if b is not None and b.is_check():
            in_check.append(color)
    return in_check[0] if len(in_check) == 1 else None


def board_from_observed(observed: dict[int, str], turn: bool,
                        castling: bool = True) -> chess.Board | None:
    board = chess.Board(None)
    for sq, sym in observed.items():
        board.set_piece_at(sq, chess.Piece.from_symbol(sym))
    board.turn = turn
    if castling:
        guess_castling(board)
    return board


def explain_invalid(board: chess.Board) -> str:
    st = board.status()
    if st & chess.STATUS_NO_WHITE_KING or st & chess.STATUS_TOO_MANY_KINGS or st & chess.STATUS_NO_BLACK_KING:
        return "Könige nicht eindeutig erkannt"
    if st & chess.STATUS_OPPOSITE_CHECK:
        return "Die Seite, die nicht am Zug ist, steht im Schach – Zugrecht falsch?"
    if st & chess.STATUS_PAWNS_ON_BACKRANK:
        return "Bauer auf der Grundreihe erkannt"
    if st & (chess.STATUS_TOO_MANY_WHITE_PIECES | chess.STATUS_TOO_MANY_BLACK_PIECES
             | chess.STATUS_TOO_MANY_WHITE_PAWNS | chess.STATUS_TOO_MANY_BLACK_PAWNS):
        return "Zu viele Figuren erkannt"
    return "Stellung ist ungültig"


class GameTracker:
    def __init__(self) -> None:
        self.board = chess.Board()
        self.joined_midgame = False   # Partie nicht aus der Grundstellung verfolgt

    def reset(self) -> None:
        self.board = chess.Board()
        self.joined_midgame = False

    def set_board(self, board: chess.Board) -> None:
        """Laufende Partie uebernehmen (aus Erkennung oder FEN)."""
        self.board = board.copy(stack=False)
        self.joined_midgame = self.board.fen() != chess.STARTING_FEN

    def start_board(self) -> chess.Board:
        """Ausgangsstellung fuer Zugliste / PGN."""
        return self.board.root()

    def update(self, observed: dict[int, str]) -> str:
        """Gleicht die beobachtete Stellung ab.
        Rueckgabe: 'same', 'move', 'reset' oder 'desync'."""
        current = placement(self.board)
        if color_mismatch(current, observed) == 0:
            return "same"

        if color_mismatch(START_PLACEMENT, observed) == 0:
            self.reset()
            return "reset"

        # 1 Halbzug
        best = self._best_match(self.board, observed)
        if best is not None:
            self.board.push(best)
            return "move"

        # 2 Halbzuege (falls ein Bild verpasst wurde)
        for m1 in list(self.board.legal_moves):
            self.board.push(m1)
            m2 = self._best_match(self.board, observed)
            if m2 is not None:
                self.board.push(m2)
                return "move"
            self.board.pop()
        return "desync"

    def resync(self, observed: dict[int, str], prefer_turn: bool | None = None) -> chess.Board | None:
        """Nach 'desync': Stellung neu aus dem Bild aufbauen. Das Zugrecht wird
        aus einem Schach geraten, sonst gilt prefer_turn (z. B. die eigene Seite),
        sonst wechselt es gegenueber dem letzten bekannten Stand."""
        turn = guess_turn(observed)
        if turn is None:
            turn = prefer_turn if prefer_turn is not None else not self.board.turn
        for t in (turn, not turn):
            b = board_from_observed(observed, t)
            if b is not None and b.is_valid():
                self.set_board(b)
                return self.board
        return None

    @staticmethod
    def _best_match(board: chess.Board, observed: dict[int, str]) -> chess.Move | None:
        best, best_score = None, None
        for move in board.legal_moves:
            board.push(move)
            after = placement(board)
            board.pop()
            if color_mismatch(after, observed) == 0:
                score = type_mismatch(after, observed)
                if best_score is None or score < best_score:
                    best, best_score = move, score
        return best
