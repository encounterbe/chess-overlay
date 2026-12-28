# ♞ Chess Overlay

[![Build](https://github.com/encounterbe/chess-overlay/actions/workflows/build.yml/badge.svg)](https://github.com/encounterbe/chess-overlay/actions/workflows/build.yml)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6)
![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](LICENSE)

*A school computer science project*

Chess Overlay watches a chess board on your screen in real time, reconstructs the game
and shows Stockfish's suggestion as a **green highlight** right on top of the board:
the origin square gets a green frame, the target square is filled green, and an arrow
connects them. Everything is controlled from a dark mode window with a live preview,
an evaluation bar and a move list.

It is meant for **local/offline chess programs** (e.g. Arena, Lucas Chess or ChessX
against the computer). If the board is shown in a browser or on an online chess site,
the hints are paused (`winapi.online_block_reason`).

## Installation

<img src="docs/installer.png" width="560" alt="Installer">

1. Download `ChessOverlay-Setup-<version>.exe` from the **Releases** page and run it.
   The installer needs no administrator rights, installs to
   `%LOCALAPPDATA%\Programs\Chess Overlay`, can create desktop and Start menu shortcuts,
   and includes Stockfish. Uninstall it via *Settings → Apps*.
2. Launch Chess Overlay.

Upgrading from 1.1.0 or older (still called "Schach-Overlay"): the installer removes the old
version, and the app takes over your settings and calibration on first launch.

<details><summary>Without the installer (portable .exe)</summary>

Copy `ChessOverlay.exe` into a folder and unpack Stockfish from https://stockfishchess.org/download/
into the same folder; it is then found automatically. Alternatively pick the path in the app
with "…".
</details>

## Quick start

1. Show the **start position** in your chess program, pick the monitor in the app and click
   **"Select board & calibrate"**. Then drag a frame exactly around the board.
2. Click **Start** (or press **F8**).

### Joining a game in progress

The game no longer has to be followed from the start position:

- **Just start:** if the board does not show the known game when you start, the program
  reads the position automatically and continues from there.
- **"Take over position" (F10):** re-reads the current position at any time.
- **"Who is to move?"**: *Auto* detects a check; otherwise your side is assumed.
  Set it to White/Black if needed.
- **Load a FEN:** paste an exact position (including castling/en passant) and click "Load".
- **Re-read automatically:** if the position does not match the game for more than ~1 s
  (e.g. a move was taken back or a position was loaded in the program), it resyncs.
- **Calibrating without the start position:** if the FEN field holds a valid FEN, that
  position is used for calibration. Missing piece types are taken from the old calibration.

When reading a position, the program makes sure it makes sense:

- **Flipped board:** both orientations are checked (pawns move forward, pawns on their
  starting rank, kings on their own side). If the board is flipped in the program (you play
  Black), the orientation is switched automatically, also when a flipped start position appears.
- **Rules:** exactly one king per color, no pawns on a back rank, at most 8 pawns.
  Violations are fixed with the next best recognized piece type.
- **Color from brightness:** if light and dark pieces were clearly separated during
  calibration, brightness decides the color.
- The recognized position ends up in the **FEN field**, where you can fix it and load it again.

Castling rights are guessed from the position (king and rook on their home squares);
en passant is only known again after the next move.

Settings and calibration are stored in `%APPDATA%\ChessOverlay`.

## User interface

| Area | Function |
|---|---|
| Engine | Path to Stockfish, think time (0.1–5 s), skill level (0–20) |
| Screen | Monitor selection, select and calibrate the board (on a frozen screenshot) |
| Game in progress | Who is to move (Auto/White/Black), take over position, load FEN, re-read automatically |
| Display | Hints for Auto (side at the bottom) / White / Black / Both, opacity, status overlay, animations |
| Header | Status with a pulsing dot, traffic-light chips for Engine / Board / Sync / Offline |
| Right side | Live preview with arrow, animated evaluation bar, best move + line, move list, "Copy PGN" (with a FEN header after joining), "New game" |

### Status overlay (HUD)

A small, draggable window that stays on top (F9 or the "Show status overlay" switch):
state (Running / Paused / Desync / Stopped), best move with evaluation and bar,
whose turn it is, and six checks: Engine, Board, Recognition, Game, Offline guard,
Board overlay. The bottom line shows the time per analysed frame. ▶/■ starts/stops, ✕ hides it.
If you drag it onto the board, it slides next to it automatically (otherwise it would disturb
the recognition).

### Keyboard shortcuts (while the main window is active)

| Key | Function |
|---|---|
| F8 | Start / stop |
| F9 | Status overlay on/off |
| F10 | Take over the position from the screen |

## Running from source / building

```powershell
pip install -r requirements.txt
```

```powershell
python main.py
```

Tests (headless, with synthetically rendered boards):

```powershell
python test_vision.py
```

Build the app **and** the installer (result: `release\ChessOverlay-Setup-<version>.exe`).
Stockfish is taken from `dist\stockfish\` or `stockfish\`, or downloaded from GitHub with
`-DownloadStockfish`:

```powershell
.\build_installer.ps1
```

Portable app only (`dist\ChessOverlay.exe`): `build.bat`.

GitHub Actions builds the installer on every push (artifact "ChessOverlay-Setup").
A `v*` tag (e.g. `v1.2.0`) also creates a release with the installer.
The version number lives in `version.py`.

## Architecture

| File | Purpose |
|---|---|
| `vision.py` | Splits the board into 8×8 squares, estimates each square's background from its border (median), builds a piece mask and classifies squares by template matching (MSE); when joining a game it enforces the rules and checks the orientation (`read_position`) |
| `tracker.py` | Keeps a `chess.Board`. On every change it looks for the **legal move** that leads to the recognized position. That keeps side to move, castling and en passant right, and piece-type recognition errors do no harm. |
| `engine.py` | Stockfish over UCI (`python-chess`) in a background thread |
| `winapi.py` | DPI awareness, click-through overlay, tool window for the HUD, hiding the overlay from our own capture (`SetWindowDisplayAffinity`), offline check |
| `main.py` | Dark mode UI (customtkinter), board selection, overlay, joining games in progress, main loop (every 150 ms) |
| `hud.py` | Small status overlay, drawn entirely on one canvas |
| `anim.py` | Animation helpers: `tween()` with easing, color blending |
| `installer/setup_app.py` | Installer and uninstaller (customtkinter, animated, per user, listed in "Apps") |
| `version.py` | Name and version for the app, installer and build |
| `test_vision.py` | Headless test with synthetically rendered boards, including joining mid-game |

## Limitations

- Animated pieces are ignored: a position only counts once it is the same in two frames in a row.
- Arrows or highlights that the chess program itself draws on the board can interfere.
- When joining mid-game the program does not know the move number (counting starts at 1)
  and guesses castling rights; load a FEN for exact values.
- When reading a position, the piece types must be recognized correctly (pure tracking only needs
  light/dark). If recognition fails, the program shows the reason; then use a FEN or recalibrate.

## License

Chess Overlay is released under the [MIT License](LICENSE).

## Stockfish license notice

The installer includes [Stockfish](https://stockfishchess.org/), free software under the
GNU GPLv3. After installation the license is in `stockfish\Copying.txt`; the source code is
available at https://github.com/official-stockfish/Stockfish. Stockfish is not part of this repository.
