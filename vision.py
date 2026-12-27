"""Bilderkennung: Brettbild -> Figurenstellung.

Idee:
  * Das Brett wird in 8x8 Felder zerlegt.
  * Pro Feld wird die Hintergrundfarbe aus dem Rand des Feldes geschaetzt
    (Median). Damit stoeren farbige "letzter Zug"-Markierungen nicht.
  * Alle Pixel, die deutlich von dieser Hintergrundfarbe abweichen, gehoeren
    zur Figur (Maske).
  * Aus Maske + Helligkeit entsteht ein Merkmalsvektor, der mit Vorlagen
    verglichen wird. Die Vorlagen werden einmalig aus der Grundstellung
    gelernt (Kalibrierung) - das funktioniert dadurch mit jedem Brett-/Figurendesign.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess
import cv2
import numpy as np

S = 48                 # Feldgroesse nach dem Skalieren
MARGIN = S // 10       # Randbreite fuer die Hintergrundschaetzung
DIFF_THRESHOLD = 60    # Summe |B|+|G|+|R| ab der ein Pixel als "Figur" zaehlt


def split_squares(board_img: np.ndarray) -> list[list[np.ndarray]]:
    """Zerlegt das Brettbild (BGR) in 8x8 Felder, Index [zeile_oben][spalte_links]."""
    h, w = board_img.shape[:2]
    rows = []
    for r in range(8):
        y0, y1 = round(r * h / 8), round((r + 1) * h / 8)
        row = []
        for c in range(8):
            x0, x1 = round(c * w / 8), round((c + 1) * w / 8)
            row.append(board_img[y0:y1, x0:x1])
        rows.append(row)
    return rows


@dataclass
class SquareInfo:
    occupancy: float        # Anteil Figurenpixel im Feldinneren
    brightness: float       # mittlere Helligkeit der Figurenpixel (0..1)
    feature: np.ndarray     # Merkmalsvektor fuer den Vorlagenvergleich


def analyse_square(sq: np.ndarray) -> SquareInfo:
    sq = cv2.resize(sq, (S, S), interpolation=cv2.INTER_AREA)
    m = MARGIN
    ring = np.concatenate([
        sq[:m].reshape(-1, 3), sq[-m:].reshape(-1, 3),
        sq[:, :m].reshape(-1, 3), sq[:, -m:].reshape(-1, 3),
    ])
    bg = np.median(ring, axis=0)
    diff = np.abs(sq.astype(np.int16) - bg.astype(np.int16)).sum(axis=2)
    mask = diff > DIFF_THRESHOLD
    mask[:m, :] = mask[-m:, :] = False
    mask[:, :m] = mask[:, -m:] = False
    gray = cv2.cvtColor(sq, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

    occupancy = float(mask[m:-m, m:-m].mean())
    brightness = float(gray[mask].mean()) if mask.any() else 0.0
    maskf = mask.astype(np.float32)
    # leicht weichzeichnen -> toleranter gegen ein paar Pixel Versatz
    maskf = cv2.GaussianBlur(maskf, (5, 5), 0)
    grayf = cv2.GaussianBlur(gray * mask, (5, 5), 0)
    feature = np.concatenate([maskf.ravel(), grayf.ravel()])
    return SquareInfo(occupancy, brightness, feature)


def screen_to_square(row: int, col: int, white_bottom: bool) -> int:
    """Bildschirmposition (Zeile von oben, Spalte von links) -> chess.Square."""
    if white_bottom:
        return chess.square(col, 7 - row)
    return chess.square(7 - col, row)


def square_to_screen(square: int, white_bottom: bool) -> tuple[int, int]:
    f, r = chess.square_file(square), chess.square_rank(square)
    if white_bottom:
        return 7 - r, f
    return r, 7 - f


@dataclass
class PieceClassifier:
    templates: dict[str, list[np.ndarray]] = field(default_factory=dict)
    occupancy_threshold: float = 0.05
    white_bottom: bool = True
    bright_thr: float = -1.0     # Helligkeitsschwelle hell/dunkel (-1 = nicht verwenden)

    # ---------- Kalibrierung ----------
    @classmethod
    def from_start_position(cls, board_img: np.ndarray) -> "PieceClassifier":
        """Lernt Vorlagen aus einem Bild der Grundstellung."""
        return cls.from_position(board_img, chess.Board())

    @classmethod
    def from_position(cls, board_img: np.ndarray, start: chess.Board,
                      fallback: "PieceClassifier | None" = None) -> "PieceClassifier":
        """Lernt Vorlagen aus einem Bild einer bekannten Stellung (z. B. FEN einer
        laufenden Partie). Erkennt dabei automatisch, ob Weiss unten oder oben steht:
        Es wird die Ausrichtung genommen, bei der hellere Figuren auf den weissen
        Feldern stehen. Fehlende Figurentypen werden aus `fallback` uebernommen."""
        squares = split_squares(board_img)
        infos = [[analyse_square(squares[r][c]) for c in range(8)] for r in range(8)]

        def orientation_score(wb: bool) -> float:
            w, b = [], []
            for r in range(8):
                for c in range(8):
                    p = start.piece_at(screen_to_square(r, c, wb))
                    if p is not None:
                        (w if p.color else b).append(infos[r][c].brightness)
            if not w or not b:
                return 0.0
            return float(np.mean(w) - np.mean(b))

        white_bottom = bool(orientation_score(True) >= orientation_score(False))

        templates: dict[str, list[np.ndarray]] = {}
        piece_occ, empty_occ = [], []
        for r in range(8):
            for c in range(8):
                sq = screen_to_square(r, c, white_bottom)
                piece = start.piece_at(sq)
                info = infos[r][c]
                if piece is None:
                    empty_occ.append(info.occupancy)
                else:
                    piece_occ.append(info.occupancy)
                    templates.setdefault(piece.symbol(), []).append(info.feature)

        if not empty_occ or not piece_occ:
            raise ValueError("Kalibrierung fehlgeschlagen: Stellung ohne leere oder besetzte Felder.")
        lo, hi = max(empty_occ), min(piece_occ)
        if hi <= lo:
            raise ValueError(
                "Kalibrierung fehlgeschlagen: leere und besetzte Felder sind nicht "
                "unterscheidbar. Steht die Grundstellung auf dem Brett und ist der "
                "Ausschnitt genau gewaehlt?")
        # Farbe ueber die Helligkeit: nur nutzen, wenn helle und dunkle Figuren
        # in der Kalibrierung sauber getrennt sind (bei fast allen Figurensaetzen).
        wb = [infos[r][c].brightness for r in range(8) for c in range(8)
              if (p := start.piece_at(screen_to_square(r, c, white_bottom))) and p.color]
        bb = [infos[r][c].brightness for r in range(8) for c in range(8)
              if (p := start.piece_at(screen_to_square(r, c, white_bottom))) and not p.color]
        bright_thr = -1.0
        if wb and bb and min(wb) - max(bb) > 0.08:
            bright_thr = (min(wb) + max(bb)) / 2
        if fallback is not None:
            for sym, feats in fallback.templates.items():
                templates.setdefault(sym, list(feats))
        return cls(templates, (lo + hi) / 2, white_bottom, bright_thr)

    # ---------- Erkennung ----------
    def _candidates(self, board_img: np.ndarray) -> dict[tuple[int, int], list[tuple[float, str]]]:
        """Pro besetztem Bildschirmfeld (zeile, spalte): Liste (Abstand, Symbol), bester zuerst.
        Ist die Farbe ueber die Helligkeit eindeutig, bleiben nur Figuren dieser Farbe."""
        out = {}
        squares = split_squares(board_img)
        for r in range(8):
            for c in range(8):
                info = analyse_square(squares[r][c])
                if info.occupancy < self.occupancy_threshold:
                    continue
                cands = []
                for symbol, feats in self.templates.items():
                    d = min(float(np.mean((info.feature - f) ** 2)) for f in feats)
                    cands.append((d, symbol))
                cands.sort()
                if self.bright_thr >= 0:
                    white = info.brightness >= self.bright_thr
                    same = [x for x in cands if x[1].isupper() == white]
                    if same:
                        cands = same
                out[(r, c)] = cands
        return out

    def classify_board(self, board_img: np.ndarray) -> dict[int, str]:
        """Liefert {chess.Square: Figurensymbol} fuer alle besetzten Felder."""
        return {screen_to_square(r, c, self.white_bottom): cands[0][1]
                for (r, c), cands in self._candidates(board_img).items()}

    def read_position(self, board_img: np.ndarray) -> "Reading":
        """Liest eine unbekannte Stellung (Einstieg mitten in der Partie).

        Anders als beim Verfolgen muss hier jeder Figurentyp stimmen. Deshalb:
          1. Regeln erzwingen: genau ein Koenig pro Farbe, keine Bauern auf der
             Grundreihe, hoechstens 8 Bauern. Verstoesse werden mit dem
             naechstbesten Kandidaten desselben Feldes korrigiert.
          2. Beide Ausrichtungen pruefen (Brett im Programm gedreht?) und die
             plausiblere nehmen: Bauern ziehen "nach vorn", Koenige stehen eher
             auf der eigenen Seite, Bauern auf ihrer Startreihe.
        """
        cands = self._candidates(board_img)
        best = None
        for wb in (self.white_bottom, not self.white_bottom):
            placed = {screen_to_square(r, c, wb): lst for (r, c), lst in cands.items()}
            placement, fixes = solve_constraints(placed)
            score = plausibility(placement) - 1.5 * fixes
            if best is None or score > best.score + 1e-9:
                best = Reading(wb, placement, fixes, score)
        return best

    # ---------- Speichern / Laden ----------
    def save(self, path: str, region: tuple[int, int, int, int]) -> None:
        data = {"region": np.array(region), "occ": np.array(self.occupancy_threshold),
                "white_bottom": np.array(self.white_bottom),
                "bright_thr": np.array(self.bright_thr)}
        for sym, feats in self.templates.items():
            data[f"t_{'w' if sym.isupper() else 'b'}{sym.lower()}"] = np.stack(feats)
        np.savez_compressed(path, **data)

    @classmethod
    def load(cls, path: str) -> tuple["PieceClassifier", tuple[int, int, int, int]]:
        d = np.load(path)
        templates = {}
        for key in d.files:
            if key.startswith("t_"):
                color, p = key[2], key[3]
                sym = p.upper() if color == "w" else p
                templates[sym] = list(d[key])
        thr = float(d["bright_thr"]) if "bright_thr" in d.files else -1.0
        clf = cls(templates, float(d["occ"]), bool(d["white_bottom"]), thr)
        return clf, tuple(int(v) for v in d["region"])


@dataclass
class Reading:
    white_bottom: bool
    placement: dict[int, str]
    fixes: int          # wie viele Felder per Regel korrigiert wurden
    score: float


def solve_constraints(placed: dict[int, list[tuple[float, str]]]) -> tuple[dict[int, str], int]:
    """Waehlt pro Feld ein Symbol, sodass die Grundregeln einer Stellung gelten.
    Die Farbe eines Feldes bleibt dabei die des besten Kandidaten."""
    choice = {sq: 0 for sq in placed}
    fixes = 0

    def sym(sq):
        return placed[sq][choice[sq]][1]

    def cost(sq, i):
        return placed[sq][i][0]

    def next_option(sq, allowed) -> bool:
        """Naechstbesten Kandidaten derselben Farbe waehlen, der `allowed` erfuellt."""
        color = sym(sq).isupper()
        for i, (_, s) in enumerate(placed[sq]):
            if s.isupper() == color and allowed(s) and i != choice[sq]:
                choice[sq] = i
                return True
        return False

    # Bauern auf der Grundreihe sind unmoeglich
    for sq in placed:
        if sym(sq).lower() == "p" and chess.square_rank(sq) in (0, 7):
            fixes += next_option(sq, lambda s: s.lower() != "p")

    for color in (True, False):
        king = "K" if color else "k"
        mine = [sq for sq in placed if sym(sq).isupper() == color]
        kings = [sq for sq in mine if sym(sq) == king]
        if len(kings) > 1:      # bester Koenig bleibt, Rest -> naechstbester Typ
            kings.sort(key=lambda sq: cost(sq, choice[sq]))
            for sq in kings[1:]:
                fixes += next_option(sq, lambda s: s.lower() != "k" and
                                     not (s.lower() == "p" and chess.square_rank(sq) in (0, 7)))
        elif not kings and mine:   # Feld, auf dem "Koenig" am wenigsten Aufpreis kostet
            def extra(sq):
                ks = [d for d, s in placed[sq] if s == king]
                return (ks[0] - cost(sq, choice[sq])) if ks else float("inf")
            sq = min(mine, key=extra)
            if extra(sq) < float("inf"):
                choice[sq] = next(i for i, (_, s) in enumerate(placed[sq]) if s == king)
                fixes += 1
        pawn = "P" if color else "p"
        pawns = [sq for sq in placed if sym(sq) == pawn]
        if len(pawns) > 8:
            pawns.sort(key=lambda sq: cost(sq, choice[sq]))
            for sq in pawns[8:]:
                fixes += next_option(sq, lambda s: s.lower() not in ("p", "k"))
    return {sq: sym(sq) for sq in placed}, fixes


def plausibility(placement: dict[int, str]) -> float:
    """Je hoeher, desto eher ist die Ausrichtung richtig (Weiss zieht 'nach oben')."""
    score = 0.0
    wp = [chess.square_rank(s) for s, p in placement.items() if p == "P"]
    bp = [chess.square_rank(s) for s, p in placement.items() if p == "p"]
    if wp and bp:
        score += 1.5 * (np.mean(bp) - np.mean(wp))
    score += 0.8 * (sum(r == 1 for r in wp) + sum(r == 6 for r in bp))
    score -= 0.8 * (sum(r == 6 for r in wp) + sum(r == 1 for r in bp))
    score -= 4.0 * (sum(r in (0, 7) for r in wp) + sum(r in (0, 7) for r in bp))
    for s, p in placement.items():
        if p == "K":
            score += 1.0 - chess.square_rank(s) / 3.5
        elif p == "k":
            score += chess.square_rank(s) / 3.5 - 1.0
    return float(score)
