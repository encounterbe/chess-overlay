"""Image recognition: board image -> piece placement.

Idea:
  * The board is split into 8x8 squares.
  * For each square the background color is estimated from the square's
    border (median), so colored "last move" highlights do not get in the way.
  * Every pixel that differs clearly from that background belongs to the
    piece (mask).
  * Mask + brightness form a feature vector that is compared with templates.
    The templates are learned once from the start position (calibration),
    so this works with any board and piece design.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess
import cv2
import numpy as np

S = 48                 # square size after scaling
MARGIN = S // 10       # border width used for the background estimate
DIFF_THRESHOLD = 60    # sum |B|+|G|+|R| from which a pixel counts as "piece"


def split_squares(board_img: np.ndarray) -> list[list[np.ndarray]]:
    """Splits the board image (BGR) into 8x8 squares, indexed [row_from_top][col_from_left]."""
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
    occupancy: float        # share of piece pixels inside the square
    brightness: float       # mean brightness of the piece pixels (0..1)
    feature: np.ndarray     # feature vector for template matching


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
    # slight blur -> tolerant to a few pixels of offset
    maskf = cv2.GaussianBlur(maskf, (5, 5), 0)
    grayf = cv2.GaussianBlur(gray * mask, (5, 5), 0)
    feature = np.concatenate([maskf.ravel(), grayf.ravel()])
    return SquareInfo(occupancy, brightness, feature)


def screen_to_square(row: int, col: int, white_bottom: bool) -> int:
    """Screen position (row from top, column from left) -> chess.Square."""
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
    bright_thr: float = -1.0     # light/dark brightness threshold (-1 = do not use)

    # ---------- Calibration ----------
    @classmethod
    def from_start_position(cls, board_img: np.ndarray) -> "PieceClassifier":
        """Learns templates from an image of the start position."""
        return cls.from_position(board_img, chess.Board())

    @classmethod
    def from_position(cls, board_img: np.ndarray, start: chess.Board,
                      fallback: "PieceClassifier | None" = None) -> "PieceClassifier":
        """Learns templates from an image of a known position (e.g. the FEN of a
        game in progress). Detects automatically whether White is at the bottom
        or the top: the orientation in which the brighter pieces stand on the
        white pieces' squares wins. Missing piece types are taken from `fallback`."""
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
            raise ValueError("Calibration failed: position has no empty or no occupied squares.")
        lo, hi = max(empty_occ), min(piece_occ)
        if hi <= lo:
            raise ValueError(
                "Calibration failed: empty and occupied squares cannot be told "
                "apart. Is the start position on the board and was the area "
                "selected precisely?")
        # Color from brightness: only used if light and dark pieces are cleanly
        # separated in the calibration (true for almost every piece set).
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

    # ---------- Recognition ----------
    def _candidates(self, board_img: np.ndarray) -> dict[tuple[int, int], list[tuple[float, str]]]:
        """For each occupied screen square (row, col): list of (distance, symbol), best first.
        If the brightness decides the color clearly, only pieces of that color remain."""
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
        """Returns {chess.Square: piece symbol} for all occupied squares."""
        return {screen_to_square(r, c, self.white_bottom): cands[0][1]
                for (r, c), cands in self._candidates(board_img).items()}

    def read_position(self, board_img: np.ndarray) -> "Reading":
        """Reads an unknown position (joining a game in progress).

        Unlike tracking, every piece type has to be right here. Therefore:
          1. Enforce the rules: exactly one king per color, no pawns on a back
             rank, at most 8 pawns. Violations are fixed with the next best
             candidate for the same square.
          2. Try both orientations (board flipped in the chess program?) and
             take the more plausible one: pawns move "forward", kings tend to
             stand on their own side, pawns on their starting rank.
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

    # ---------- Save / load ----------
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
    fixes: int          # how many squares were corrected by the rules
    score: float


def solve_constraints(placed: dict[int, list[tuple[float, str]]]) -> tuple[dict[int, str], int]:
    """Picks one symbol per square so that the basic rules of a position hold.
    The color of a square stays that of its best candidate."""
    choice = {sq: 0 for sq in placed}
    fixes = 0

    def sym(sq):
        return placed[sq][choice[sq]][1]

    def cost(sq, i):
        return placed[sq][i][0]

    def next_option(sq, allowed) -> bool:
        """Switch to the next best candidate of the same color that satisfies `allowed`."""
        color = sym(sq).isupper()
        for i, (_, s) in enumerate(placed[sq]):
            if s.isupper() == color and allowed(s) and i != choice[sq]:
                choice[sq] = i
                return True
        return False

    # pawns on a back rank are impossible
    for sq in placed:
        if sym(sq).lower() == "p" and chess.square_rank(sq) in (0, 7):
            fixes += next_option(sq, lambda s: s.lower() != "p")

    for color in (True, False):
        king = "K" if color else "k"
        mine = [sq for sq in placed if sym(sq).isupper() == color]
        kings = [sq for sq in mine if sym(sq) == king]
        if len(kings) > 1:      # best king stays, the rest -> next best type
            kings.sort(key=lambda sq: cost(sq, choice[sq]))
            for sq in kings[1:]:
                fixes += next_option(sq, lambda s: s.lower() != "k" and
                                     not (s.lower() == "p" and chess.square_rank(sq) in (0, 7)))
        elif not kings and mine:   # the square where "king" costs the least extra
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
    """The higher, the more likely the orientation is right (White moves 'up')."""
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
