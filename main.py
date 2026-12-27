"""Chess Overlay - dark mode UI.

Detects a chess board on the screen, follows the game and shows Stockfish's
suggestion as a green highlight right on top of the board.
Only for local/offline chess programs (see winapi.online_block_reason).

Also: joining a game in progress (position from the screen or a FEN),
automatic resync, animations and a small status overlay (HUD).

    python main.py
"""
from __future__ import annotations

import glob
import json
import math
import os
import queue
import shutil
import sys
import time
import tkinter as tk
from tkinter import filedialog

import winapi

winapi.enable_dpi_awareness()   # before the first window!

import chess
import chess.pgn
import customtkinter as ctk
import cv2
import mss
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageTk

import anim
from engine import EngineWorker
from version import APP_NAME, APP_VERSION
from hud import StatusHUD
from hud import H as HUD_H
from hud import W as HUD_W
from tracker import (START_PLACEMENT, GameTracker, board_from_observed, color_mismatch,
                     explain_invalid, guess_turn)
from vision import PieceClassifier, square_to_screen

POLL_MS = 150
PREVIEW = 440
DESYNC_FRAMES = 8          # this many stable desync frames -> resync automatically
TRANSPARENT = "#ff00ff"
GREEN = "#22c55e"
GREEN_DARK = "#16a34a"
RED = "#ef4444"
RED_DARK = "#dc2626"
AMBER = "#f59e0b"
BG = "#0f1115"
PANEL = "#171a21"
CARD = "#1f232c"
CARD_HI = "#262b36"
BTN = "#2b303b"
BTN_HI = "#363c49"
MUTED = "#8b93a7"
TEXT = "#e5e7eb"

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)
DATA_DIR = os.path.join(os.environ.get("APPDATA", APP_DIR), "ChessOverlay")
LEGACY_DATA_DIR = os.path.join(os.environ.get("APPDATA", APP_DIR), "SchachOverlay")   # up to 1.1.0
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
CALIB_FILE = os.path.join(DATA_DIR, "calibration.npz")

SIDE_OPTIONS = ["Auto", "White", "Black", "Both"]
TURN_OPTIONS = ["Auto", "White", "Black"]

# settings files written by version 1.1.0 and older used German keys/values
LEGACY_KEYS = {"zeit": "think_time", "staerke": "skill", "seite": "side",
               "deckkraft": "opacity", "am_zug": "to_move", "animationen": "animations"}
LEGACY_VALUES = {"Weiß": "White", "Schwarz": "Black", "Beide": "Both"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def find_stockfish() -> str:
    for pattern in ("stockfish*.exe", "stockfish*/stockfish*.exe", "stockfish*/*/stockfish*.exe"):
        hits = sorted(glob.glob(os.path.join(APP_DIR, pattern)))
        if hits:
            return hits[0]
    from shutil import which
    return which("stockfish") or ""


def migrate_legacy_data() -> None:
    """Copy settings and calibration from the old German-named folder once."""
    if os.path.isdir(DATA_DIR) or not os.path.isdir(LEGACY_DATA_DIR):
        return
    try:
        shutil.copytree(LEGACY_DATA_DIR, DATA_DIR)
    except OSError:
        pass


def load_config() -> dict:
    cfg = {"stockfish": "", "monitor": 1, "think_time": 0.5, "skill": 20,
           "side": "Auto", "opacity": 0.6, "to_move": "Auto", "auto_sync": True,
           "hud": True, "hud_pos": None, "animations": True}
    migrate_legacy_data()
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            stored = json.load(f)
    except (OSError, ValueError):
        stored = {}
    for old, new in LEGACY_KEYS.items():
        if old in stored:
            value = stored.pop(old)
            stored.setdefault(new, LEGACY_VALUES.get(value, value) if isinstance(value, str) else value)
    cfg.update(stored)
    if not cfg["stockfish"] or not os.path.isfile(cfg["stockfish"]):
        cfg["stockfish"] = find_stockfish()
    return cfg


def save_config(cfg: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def grab(sct, region) -> np.ndarray:
    x, y, w, h = region
    shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
    return np.ascontiguousarray(np.array(shot)[:, :, :3])   # BGRA -> BGR


def _font(size: int):
    try:
        return ImageFont.truetype("segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default()


def placeholder(text: str, sub: str = "") -> Image.Image:
    img = Image.new("RGB", (PREVIEW, PREVIEW), CARD)
    d = ImageDraw.Draw(img)
    sq = PREVIEW // 8
    for r in range(8):
        for c in range(8):
            if (r + c) % 2:
                d.rectangle([c * sq, r * sq, (c + 1) * sq, (r + 1) * sq], fill="#252a35")
    h = 64 if sub else 56
    d.rounded_rectangle([36, PREVIEW // 2 - h // 2, PREVIEW - 36, PREVIEW // 2 + h // 2],
                        radius=14, fill=BG, outline="#2f3542")
    if sub:
        d.text((PREVIEW // 2, PREVIEW // 2 - 10), text, font=_font(18), fill=TEXT, anchor="mm")
        d.text((PREVIEW // 2, PREVIEW // 2 + 14), sub, font=_font(13), fill=MUTED, anchor="mm")
    else:
        d.text((PREVIEW // 2, PREVIEW // 2), text, font=_font(18), fill=MUTED, anchor="mm")
    return img


def eval_info(score, turn: bool) -> tuple[str, str, float]:
    """(short text, long text, White's share 0..1)"""
    pov, white = score.pov(turn), score.white()
    if pov.is_mate():
        m = pov.mate()
        short = f"#{'' if white.mate() > 0 else '-'}{abs(m)}"
        long = f"Mate in {abs(m)}" if m > 0 else f"Gets mated in {abs(m)}"
        return short, long, 1.0 if white.mate() > 0 else 0.0
    cp = white.score()
    return f"{cp / 100:+.2f}", f"{cp / 100:+.2f} (from White's view)", 1 / (1 + math.exp(-cp / 250))


def select_region(root, monitor: dict, screenshot: np.ndarray, hint: str):
    """Full-screen window on the chosen monitor showing a frozen screenshot.
    Returns ((x, y, w, h) in absolute pixels, crop as BGR) or None."""
    L, T, W, H = monitor["left"], monitor["top"], monitor["width"], monitor["height"]
    rgb = Image.fromarray(screenshot[:, :, ::-1])
    dark = ImageEnhance.Brightness(rgb).enhance(0.4)

    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.geometry(f"{W}x{H}+{L}+{T}")
    win.attributes("-topmost", True)
    win.attributes("-alpha", 0.0)
    canvas = tk.Canvas(win, width=W, height=H, highlightthickness=0, cursor="crosshair", bg="black")
    canvas.pack()
    bg_img = ImageTk.PhotoImage(dark)
    canvas.create_image(0, 0, image=bg_img, anchor="nw")
    canvas.create_rectangle(W // 2 - 380, 30, W // 2 + 380, 104, fill=BG, outline=GREEN, width=2)
    canvas.create_text(W // 2, 54, fill="white", font=("Segoe UI", 16, "bold"),
                       text="Drag a frame exactly around the chess board")
    canvas.create_text(W // 2, 84, fill=MUTED, font=("Segoe UI", 11), text=hint + "  ·  Esc = cancel")
    size_txt = canvas.create_text(0, 0, text="", fill=GREEN, font=("Segoe UI", 10, "bold"), anchor="sw")
    st = {"start": None, "rect": None, "bright": None, "img": None, "result": None}
    anim.tween(win, "select-fade", 180, lambda e: win.attributes("-alpha", e))

    def down(e):
        st["start"] = (e.x, e.y)
        st["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline=GREEN, width=3)

    def move(e):
        if not st["start"]:
            return
        x0, y0 = st["start"]
        x, y, x1, y1 = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        canvas.coords(st["rect"], x0, y0, e.x, e.y)
        canvas.coords(size_txt, x, y - 6)
        canvas.itemconfigure(size_txt, text=f"{x1 - x} × {y1 - y} px")
        if x1 - x > 4 and y1 - y > 4:   # show the selection brightly
            st["img"] = ImageTk.PhotoImage(rgb.crop((x, y, x1, y1)))
            if st["bright"]:
                canvas.delete(st["bright"])
            st["bright"] = canvas.create_image(x, y, image=st["img"], anchor="nw")
            canvas.tag_raise(st["rect"])
            canvas.tag_raise(size_txt)

    def up(e):
        if not st["start"]:
            return
        x0, y0 = st["start"]
        x, y = min(x0, e.x), min(y0, e.y)
        w, h = abs(e.x - x0), abs(e.y - y0)
        if w > 80 and h > 80:
            st["result"] = ((x + L, y + T, w, h), screenshot[y:y + h, x:x + w].copy())
        win.destroy()

    canvas.bind("<ButtonPress-1>", down)
    canvas.bind("<B1-Motion>", move)
    canvas.bind("<ButtonRelease-1>", up)
    win.bind("<Escape>", lambda e: win.destroy())
    win.focus_force()
    win.grab_set()
    root.wait_window(win)
    return st["result"]


# ---------------------------------------------------------------------------
# User interface
# ---------------------------------------------------------------------------
class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__(fg_color=BG)
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1340x840")
        self.minsize(1260, 800)
        icon = os.path.join(RES_DIR, "icon.ico")
        if os.path.exists(icon):
            self.iconbitmap(icon)

        self.cfg = load_config()
        self.sct = mss.mss()
        self.monitors = self.sct.monitors[1:]
        self.engine: EngineWorker | None = None
        self.tracker = GameTracker()
        self.clf: PieceClassifier | None = None
        self.region = None
        if os.path.exists(CALIB_FILE):
            try:
                self.clf, self.region = PieceClassifier.load(CALIB_FILE)
            except Exception:
                pass
        self.overlay = self.ov_canvas = None
        self.capture_excluded = False
        self.running = False
        self.last_obs, self.stable = None, 0
        self.hint = None            # (fen, move)
        self.need_join = False      # on the first stable frame, take over a running game if needed
        self.sync = "ok"            # ok | joined | desync
        self.block_reason = None
        self.loop_ms = 0.0
        self.status_color = MUTED
        self.eval_short, self.eval_frac = "", 0.5
        self._bar_value = 0.5
        self._chip_cache: dict[str, tuple] = {}
        self._toast_id = None

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()
        self._refresh_region_label()
        self.set_preview(placeholder("No board selected", "Click “Select board” on the left")
                         if not self.clf else placeholder("Ready", "Click Start – works mid-game too"))
        self.update_moves()

        self.hud = StatusHUD(self, on_toggle=self.toggle, on_hide=lambda: self.set_hud(False),
                             on_moved=self.on_hud_moved)
        if self.cfg["hud"]:
            self.after(400, lambda: self.set_hud(True))

        self.bind_all("<F8>", lambda e: self.toggle())
        self.bind_all("<F9>", lambda e: self.set_hud(not self.cfg["hud"]))
        self.bind_all("<F10>", lambda e: self.join_from_screen())
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(POLL_MS, self.poll)
        self._pulse_status()

    # ---------- Animation helper ----------
    def tween(self, key, ms, step, **kw) -> None:
        anim.tween(self, key, ms if self.cfg["animations"] else 1, step, **kw)

    # ---------- Layout ----------
    def _section(self, parent, title: str, icon: str = ""):
        ctk.CTkLabel(parent, text=f"{icon}  {title.upper()}" if icon else title.upper(),
                     text_color=MUTED, font=ctk.CTkFont(size=11, weight="bold")
                     ).pack(anchor="w", padx=20, pady=(18, 6))
        card = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=12, border_width=1,
                            border_color="#272c37")
        card.pack(fill="x", padx=16)
        return card

    def _button(self, parent, text, cmd, **kw):
        opts = dict(fg_color=BTN, hover_color=BTN_HI, height=34, corner_radius=9)
        opts.update(kw)
        return ctk.CTkButton(parent, text=text, command=cmd, **opts)

    def _slider(self, parent, frm, to, steps, cmd):
        return ctk.CTkSlider(parent, from_=frm, to=to, number_of_steps=steps, command=cmd,
                             progress_color=GREEN, button_color=GREEN,
                             button_hover_color=GREEN_DARK)

    def _build_sidebar(self) -> None:
        side = ctk.CTkScrollableFrame(self, width=330, fg_color=PANEL, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsew")

        head = ctk.CTkFrame(side, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(20, 0))
        self.logo = ctk.CTkLabel(head, text="♞", font=ctk.CTkFont(size=36), text_color=GREEN)
        self.logo.pack(side="left")
        t = ctk.CTkFrame(head, fg_color="transparent")
        t.pack(side="left", padx=10)
        ctk.CTkLabel(t, text=APP_NAME, font=ctk.CTkFont(size=20, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(t, text=f"Offline analysis with Stockfish · v{APP_VERSION}", text_color=MUTED,
                     font=ctk.CTkFont(size=12)).pack(anchor="w")

        # Engine
        card = self._section(side, "Engine", "⚙")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(12, 4))
        self.sf_entry = ctk.CTkEntry(row, placeholder_text="Path to stockfish.exe", border_color="#2f3542")
        self.sf_entry.pack(side="left", fill="x", expand=True)
        if self.cfg["stockfish"]:
            self.sf_entry.insert(0, self.cfg["stockfish"])
        self._button(row, "…", self.browse_stockfish, width=36).pack(side="left", padx=(6, 0))
        self.engine_label = ctk.CTkLabel(card, text="Not started yet", text_color=MUTED,
                                         font=ctk.CTkFont(size=11))
        self.engine_label.pack(anchor="w", padx=14)
        self.time_label = ctk.CTkLabel(card, text="")
        self.time_label.pack(anchor="w", padx=14, pady=(6, 0))
        self.time_slider = self._slider(card, 0.1, 5.0, 49, self.on_time)
        self.time_slider.set(self.cfg["think_time"])
        self.time_slider.pack(fill="x", padx=12)
        self.skill_label = ctk.CTkLabel(card, text="")
        self.skill_label.pack(anchor="w", padx=14, pady=(8, 0))
        self.skill_slider = self._slider(card, 0, 20, 20, self.on_skill)
        self.skill_slider.set(self.cfg["skill"])
        self.skill_slider.pack(fill="x", padx=12, pady=(0, 14))
        self.on_time(self.cfg["think_time"], save=False)
        self.on_skill(self.cfg["skill"], save=False)

        # Screen
        card = self._section(side, "Screen", "🖥")
        names = [f"Monitor {i + 1}  ·  {m['width']}×{m['height']}" for i, m in enumerate(self.monitors)]
        self.monitor_names = names
        idx = min(max(int(self.cfg["monitor"]), 1), len(names)) - 1
        self.monitor_menu = ctk.CTkOptionMenu(card, values=names, command=self.on_monitor,
                                              fg_color=BTN, button_color=BTN_HI,
                                              button_hover_color="#414857")
        self.monitor_menu.set(names[idx])
        self.monitor_menu.pack(fill="x", padx=12, pady=(12, 8))
        self._button(card, "⬚  Select board & calibrate", self.calibrate).pack(fill="x", padx=12)
        self.region_label = ctk.CTkLabel(card, text="", text_color=MUTED, font=ctk.CTkFont(size=11),
                                         justify="left")
        self.region_label.pack(anchor="w", padx=14, pady=(4, 12))

        # Game in progress
        card = self._section(side, "Game in progress", "⏱")
        ctk.CTkLabel(card, text="Who is to move?", font=ctk.CTkFont(size=12)
                     ).pack(anchor="w", padx=14, pady=(10, 4))
        self.turn_seg = ctk.CTkSegmentedButton(card, values=TURN_OPTIONS, command=self.on_turn_opt,
                                               selected_color=GREEN_DARK, selected_hover_color=GREEN_DARK)
        self.turn_seg.set(self.cfg["to_move"] if self.cfg["to_move"] in TURN_OPTIONS else "Auto")
        self.turn_seg.pack(fill="x", padx=12)
        ctk.CTkLabel(card, text="Auto: detect a check, otherwise your side",
                     text_color=MUTED, font=ctk.CTkFont(size=10)).pack(anchor="w", padx=14)
        self._button(card, "📷  Take over position  (F10)", self.join_from_screen,
                     fg_color=GREEN_DARK, hover_color="#15803d").pack(fill="x", padx=12, pady=(8, 8))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=12)
        self.fen_entry = ctk.CTkEntry(row, placeholder_text="Paste a FEN (optional)",
                                      border_color="#2f3542", font=ctk.CTkFont(size=11))
        self.fen_entry.pack(side="left", fill="x", expand=True)
        self.fen_entry.bind("<Return>", lambda e: self.load_fen())
        self._button(row, "Load", self.load_fen, width=58).pack(side="left", padx=(6, 0))
        self.sync_switch = ctk.CTkSwitch(card, text="Re-read automatically on desync",
                                         command=self.on_auto_sync, progress_color=GREEN_DARK,
                                         font=ctk.CTkFont(size=12))
        if self.cfg["auto_sync"]:
            self.sync_switch.select()
        self.sync_switch.pack(anchor="w", padx=14, pady=(10, 14))

        # Display
        card = self._section(side, "Display", "◐")
        ctk.CTkLabel(card, text="Hints for", font=ctk.CTkFont(size=12)).pack(anchor="w", padx=14, pady=(10, 4))
        self.side_seg = ctk.CTkSegmentedButton(card, values=SIDE_OPTIONS, command=self.on_side,
                                               selected_color=GREEN_DARK,
                                               selected_hover_color=GREEN_DARK)
        self.side_seg.set(self.cfg["side"] if self.cfg["side"] in SIDE_OPTIONS else "Auto")
        self.side_seg.pack(fill="x", padx=12)
        self.alpha_label = ctk.CTkLabel(card, text="")
        self.alpha_label.pack(anchor="w", padx=14, pady=(8, 0))
        self.alpha_slider = self._slider(card, 0.2, 0.9, 14, self.on_alpha)
        self.alpha_slider.set(self.cfg["opacity"])
        self.alpha_slider.pack(fill="x", padx=12, pady=(0, 6))
        self.on_alpha(self.cfg["opacity"], save=False)
        self.hud_switch = ctk.CTkSwitch(card, text="Show status overlay  (F9)",
                                        command=lambda: self.set_hud(bool(self.hud_switch.get())),
                                        progress_color=GREEN_DARK, font=ctk.CTkFont(size=12))
        if self.cfg["hud"]:
            self.hud_switch.select()
        self.hud_switch.pack(anchor="w", padx=14, pady=(6, 4))
        self.anim_switch = ctk.CTkSwitch(card, text="Animations", command=self.on_anim,
                                         progress_color=GREEN_DARK, font=ctk.CTkFont(size=12))
        if self.cfg["animations"]:
            self.anim_switch.select()
        self.anim_switch.pack(anchor="w", padx=14, pady=(4, 14))

        self.start_btn = ctk.CTkButton(side, text="▶  Start  (F8)", height=48, corner_radius=12,
                                       font=ctk.CTkFont(size=16, weight="bold"),
                                       fg_color=GREEN_DARK, hover_color="#15803d",
                                       command=self.toggle)
        self.start_btn.pack(fill="x", padx=16, pady=(22, 20))

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew", padx=24, pady=20)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)
        self.main = main

        # header: status pill on the left, check chips on the right
        top = ctk.CTkFrame(main, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        pill = ctk.CTkFrame(top, fg_color=CARD, corner_radius=18, border_width=1, border_color="#272c37")
        pill.pack(side="left")
        self.status_dot = ctk.CTkLabel(pill, text="●", text_color=MUTED, font=ctk.CTkFont(size=16))
        self.status_dot.pack(side="left", padx=(14, 0), pady=4)
        self.status = ctk.CTkLabel(pill, text="Ready", font=ctk.CTkFont(size=14))
        self.status.pack(side="left", padx=(8, 16), pady=4)
        chips = ctk.CTkFrame(top, fg_color="transparent")
        chips.pack(side="right")
        self.chips = {}
        for key in ("Engine", "Board", "Sync", "Offline"):
            lbl = ctk.CTkLabel(chips, text=f"● {key}", fg_color=CARD, corner_radius=12,
                               text_color=MUTED, font=ctk.CTkFont(size=12), width=84, height=28)
            lbl.pack(side="left", padx=(6, 0))
            self.chips[key] = lbl

        body = ctk.CTkFrame(main, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", pady=(16, 0))

        # preview + evaluation bar
        board_card = ctk.CTkFrame(body, fg_color=CARD, corner_radius=16, border_width=1,
                                  border_color="#272c37")
        board_card.pack(side="left", anchor="n")
        bar_col = ctk.CTkFrame(board_card, fg_color="transparent")
        bar_col.pack(side="left", padx=(14, 8), pady=14, fill="y")
        self.eval_bar = ctk.CTkProgressBar(bar_col, orientation="vertical", width=16,
                                           height=PREVIEW - 26, progress_color="#e5e7eb",
                                           fg_color="#111318", corner_radius=6)
        self.eval_bar.set(0.5)
        self.eval_bar.pack(side="top")
        self.eval_num = ctk.CTkLabel(bar_col, text="0.0", text_color=MUTED, width=16,
                                     font=ctk.CTkFont(size=10, weight="bold"))
        self.eval_num.pack(side="top", pady=(4, 0))
        self.preview = ctk.CTkLabel(board_card, text="")
        self.preview.pack(side="left", padx=(0, 14), pady=14)

        # right column
        info = ctk.CTkFrame(body, fg_color="transparent")
        info.pack(side="left", fill="both", expand=True, padx=(18, 0))

        sug = ctk.CTkFrame(info, fg_color=CARD, corner_radius=16, border_width=1, border_color="#272c37")
        sug.pack(fill="x")
        self.sug_card = sug
        hdr = ctk.CTkFrame(sug, fg_color="transparent")
        hdr.pack(fill="x", padx=16, pady=(14, 0))
        ctk.CTkLabel(hdr, text="BEST MOVE", text_color=MUTED,
                     font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        self.turn_label = ctk.CTkLabel(hdr, text="", text_color=MUTED, font=ctk.CTkFont(size=11))
        self.turn_label.pack(side="right")
        self.best_label = ctk.CTkLabel(sug, text="—", text_color=MUTED,
                                       font=ctk.CTkFont(size=44, weight="bold"))
        self.best_label.pack(anchor="w", padx=16)
        self.eval_label = ctk.CTkLabel(sug, text="Evaluation: —", text_color=MUTED,
                                       font=ctk.CTkFont(size=13))
        self.eval_label.pack(anchor="w", padx=16)
        self.pv_label = ctk.CTkLabel(sug, text="", text_color="#6b7385", wraplength=330, justify="left",
                                     font=ctk.CTkFont(family="Consolas", size=12))
        self.pv_label.pack(anchor="w", padx=16, pady=(2, 14))

        btns = ctk.CTkFrame(info, fg_color="transparent")
        btns.pack(fill="x", pady=12)
        self._button(btns, "↺  New game", self.new_game).pack(side="left", fill="x", expand=True)
        self._button(btns, "⧉  Copy PGN", self.copy_pgn).pack(side="left", fill="x", expand=True, padx=(8, 0))

        mh = ctk.CTkFrame(info, fg_color="transparent")
        mh.pack(fill="x", pady=(2, 4))
        ctk.CTkLabel(mh, text="MOVES", text_color=MUTED, font=ctk.CTkFont(size=11, weight="bold")).pack(side="left")
        self.moves_info = ctk.CTkLabel(mh, text="", text_color=MUTED, font=ctk.CTkFont(size=11))
        self.moves_info.pack(side="right")
        self.moves_box = ctk.CTkTextbox(info, fg_color=CARD, corner_radius=16, border_width=1,
                                        border_color="#272c37",
                                        font=ctk.CTkFont(family="Consolas", size=13), wrap="none")
        self.moves_box.pack(fill="both", expand=True)
        self.moves_box.tag_config("num", foreground="#5b6375")
        self.moves_box.tag_config("last", foreground=GREEN)
        self.moves_box.tag_config("note", foreground=AMBER)
        self.moves_box.configure(state="disabled")

        # toast (bottom right, slides in)
        self.toast = ctk.CTkFrame(main, fg_color=CARD_HI, corner_radius=12, border_width=1,
                                  border_color="#343a47")
        self.toast_dot = ctk.CTkLabel(self.toast, text="●", text_color=GREEN, font=ctk.CTkFont(size=14))
        self.toast_dot.pack(side="left", padx=(14, 6), pady=8)
        self.toast_lbl = ctk.CTkLabel(self.toast, text="", font=ctk.CTkFont(size=13))
        self.toast_lbl.pack(side="left", padx=(0, 16), pady=8)

    # ---------- Settings ----------
    def browse_stockfish(self) -> None:
        path = filedialog.askopenfilename(title="Select stockfish.exe",
                                          filetypes=[("Programs", "*.exe"), ("All files", "*.*")])
        if path:
            self.sf_entry.delete(0, "end")
            self.sf_entry.insert(0, path)
            self.cfg["stockfish"] = path
            save_config(self.cfg)

    def on_time(self, v, save=True) -> None:
        v = round(float(v), 1)
        self.time_label.configure(text=f"Think time: {v:.1f} s")
        self.cfg["think_time"] = v
        if self.engine:
            self.engine.think_time = v
        if save:
            save_config(self.cfg)

    def on_skill(self, v, save=True) -> None:
        v = int(round(float(v)))
        self.skill_label.configure(text=f"Skill level: {v} / 20" + ("  (maximum)" if v == 20 else ""))
        self.cfg["skill"] = v
        if self.engine:
            self.engine.set_skill(v)
        if save:
            save_config(self.cfg)

    def on_alpha(self, v, save=True) -> None:
        v = round(float(v), 2)
        self.alpha_label.configure(text=f"Overlay opacity: {int(v * 100)} %")
        self.cfg["opacity"] = v
        if self.overlay is not None and self.hint:
            self.overlay.attributes("-alpha", v)
        if save:
            save_config(self.cfg)

    def on_side(self, v) -> None:
        self.cfg["side"] = v
        save_config(self.cfg)
        self.clear_hint()
        self.request_if_my_turn()

    def on_turn_opt(self, v) -> None:
        self.cfg["to_move"] = v
        save_config(self.cfg)

    def on_auto_sync(self) -> None:
        self.cfg["auto_sync"] = bool(self.sync_switch.get())
        save_config(self.cfg)

    def on_anim(self) -> None:
        self.cfg["animations"] = bool(self.anim_switch.get())
        save_config(self.cfg)

    def on_monitor(self, name) -> None:
        self.cfg["monitor"] = self.monitor_names.index(name) + 1
        save_config(self.cfg)

    def _refresh_region_label(self) -> None:
        if self.clf and self.region:
            x, y, w, h = self.region
            side = "White" if self.clf.white_bottom else "Black"
            self.region_label.configure(text=f"✓ Board {w}×{h} px at ({x}, {y})\n   Bottom: {side}",
                                        text_color=GREEN)
        else:
            self.region_label.configure(text="No board calibrated yet", text_color=MUTED)

    # ---------- Status / display ----------
    def set_status(self, text: str, color: str = MUTED) -> None:
        self.status.configure(text=text)
        self.status_color = color
        self.status_dot.configure(text_color=color)

    def _pulse_status(self) -> None:
        """The status dot 'breathes' while the program is running."""
        if self.running and self.cfg["animations"]:
            k = 0.5 + 0.5 * math.sin(time.perf_counter() * 3)
            self.status_dot.configure(text_color=anim.lerp_color(CARD, self.status_color, 0.35 + 0.65 * k))
        self.after(60, self._pulse_status)

    def notify(self, text: str, color: str = GREEN) -> None:
        """Short notification in the bottom right corner."""
        self.toast_lbl.configure(text=text)
        self.toast_dot.configure(text_color=color)
        if self._toast_id:
            self.after_cancel(self._toast_id)
        self.toast.lift()
        self.tween("toast", 320, lambda e: self.toast.place(relx=1.0, rely=1.0, anchor="se",
                                                            x=0, y=int(60 * (1 - e)) - 4),
                   ease=anim.ease_out_back)

        def hide():
            self._toast_id = None
            self.tween("toast", 260, lambda e: self.toast.place(relx=1.0, rely=1.0, anchor="se",
                                                                x=0, y=int(70 * e) - 4),
                       ease=anim.ease_in_out, done=self.toast.place_forget)
        self._toast_id = self.after(2600, hide)

    def set_preview(self, pil: Image.Image) -> None:
        self._preview_img = ctk.CTkImage(light_image=pil, dark_image=pil, size=(PREVIEW, PREVIEW))
        self.preview.configure(image=self._preview_img)

    def animate_eval(self, frac: float, short: str) -> None:
        """The evaluation bar glides to the new value."""
        target = frac if (not self.clf or self.clf.white_bottom) else 1 - frac
        start = self._bar_value
        self._bar_value = target

        def step(e):
            self.eval_bar.set(anim.lerp(start, target, e))
        self.tween("evalbar", 450, step)
        self.eval_num.configure(text=short.replace("+", "") if short else "")

    def update_moves(self) -> None:
        b = self.tracker.board
        root = self.tracker.start_board()
        box = self.moves_box
        box.configure(state="normal")
        box.delete("1.0", "end")
        if self.tracker.joined_midgame:
            box.insert("end", f"Joined at move {root.fullmove_number} "
                              f"({'White' if root.turn else 'Black'} to move)\n\n", "note")
        if not b.move_stack:
            box.insert("end", "No moves yet.", "num")
        else:
            tmp = root.copy(stack=False)
            n = len(b.move_stack)
            for i, mv in enumerate(b.move_stack):
                tag = "last" if i == n - 1 else ""
                if tmp.turn == chess.WHITE:
                    box.insert("end", f"{tmp.fullmove_number:>3}.  ", "num")
                    box.insert("end", f"{tmp.san(mv):<9}", tag)
                else:
                    if i == 0:
                        box.insert("end", f"{tmp.fullmove_number:>3}.  ", "num")
                        box.insert("end", f"{'…':<9}", "num")
                    box.insert("end", f"{tmp.san(mv)}\n", tag)
                tmp.push(mv)
        box.see("end")
        box.configure(state="disabled")
        self.moves_info.configure(text=f"{len(b.move_stack)} plies" if b.move_stack else "")

    def pgn_text(self) -> str:
        game = chess.pgn.Game.from_board(self.tracker.board)
        game.headers["Event"] = APP_NAME
        return str(game)

    def copy_pgn(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.pgn_text())
        self.notify("PGN copied to the clipboard")

    # ---------- HUD ----------
    def hud_default_pos(self) -> tuple[int, int]:
        if self.region:
            x, y, w, h = self.region
            vx, vy, vw, vh = winapi.virtual_screen()
            if x + w + 16 + HUD_W <= vx + vw:
                return x + w + 16, y
            return max(vx, x - HUD_W - 16), y
        return self.winfo_x() + self.winfo_width() - HUD_W - 30, self.winfo_y() + 90

    def set_hud(self, on: bool) -> None:
        self.cfg["hud"] = on
        save_config(self.cfg)
        if on:
            self.hud_switch.select()
            pos = self.cfg.get("hud_pos") or self.hud_default_pos()
            self.hud.show(*pos)
            self.refresh_hud()
        else:
            self.hud_switch.deselect()
            self.hud.hide()

    def on_hud_moved(self, x: int, y: int) -> None:
        # keep the HUD off the board, otherwise it disturbs the recognition
        if self.region:
            rx, ry, rw, rh = self.region
            if x < rx + rw and x + HUD_W > rx and y < ry + rh and y + HUD_H > ry:
                x, y = self.hud_default_pos()
                self.hud.move_to(x, y)
                self.notify("Status overlay moved next to the board", AMBER)
        self.cfg["hud_pos"] = [int(x), int(y)]
        save_config(self.cfg)

    def checks(self) -> list[tuple[str, str, str]]:
        path = self.sf_entry.get().strip().strip('"')
        if self.engine:
            eng = ("ok", self.engine.name[:20])
        elif path and os.path.isfile(path):
            eng = ("off", "ready")
        else:
            eng = ("bad", "not found")
        board = ("ok", f"{self.region[2]}×{self.region[3]} px") if self.clf else ("bad", "not calibrated")
        if not self.running:
            det = sync = off = ("off", "—")
        else:
            if self.block_reason:
                off = ("warn", "paused")
                det = ("off", "—")
            else:
                off = ("ok", "local program")
                n = len(self.last_obs) if self.last_obs else 0
                det = ("ok", f"stable · {n} pieces") if self.stable >= 1 else ("warn", "moving …")
            sync = {"ok": ("ok", "in sync"), "joined": ("ok", "joined"),
                    "desync": ("warn", "out of sync")}[self.sync]
        ovl = ("off", "—")
        if self.overlay is not None:
            ovl = ("ok", "active") if self.capture_excluded else ("warn", "fallback mode")
        return [("Engine", *eng), ("Board", *board), ("Recognition", *det),
                ("Game", *sync), ("Offline guard", *off), ("Board overlay", *ovl)]

    def refresh_hud(self) -> None:
        checks = self.checks()
        # chips in the header
        chip_map = {"Engine": checks[0], "Board": checks[1], "Sync": checks[3], "Offline": checks[4]}
        colors = {"ok": GREEN, "warn": AMBER, "bad": RED, "off": MUTED}
        for key, (_, level, _) in chip_map.items():
            if self._chip_cache.get(key) != level:
                self._chip_cache[key] = level
                self.chips[key].configure(text_color=colors[level])

        if not self.hud.visible:
            return
        b = self.tracker.board
        if not self.running:
            state, text = "stopped", "Stopped"
        elif self.block_reason:
            state, text = "paused", "Paused"
        elif self.sync == "desync":
            state, text = "desync", "Desync"
        elif b.is_game_over():
            state, text = "running", "Game over"
        else:
            state, text = "running", "Running"
        turn = f"Move {b.fullmove_number} · {'White' if b.turn else 'Black'} to move"
        if self.running and self.my_turn():
            turn += " · you"
        best = b.san(self.hint[1]) if self.hint else None
        footer = (f"{self.loop_ms:.0f} ms/frame · {self.cfg['think_time']:.1f} s · skill {self.cfg['skill']}"
                  "  ·  F8 Start · F9 HUD")
        self.hud.update(state, text, best, self.eval_short if self.hint else "", self.eval_frac,
                        turn, checks, footer)

    # ---------- Calibration ----------
    def calibrate(self) -> None:
        was_running = self.running
        self.stop()
        fen_board = self._fen_from_entry(quiet=True)
        mon = self.monitors[self.monitor_names.index(self.monitor_menu.get())]
        hud_was = self.hud.visible
        if hud_was:
            self.hud.win.withdraw()
        self.withdraw()
        self.update()
        self.after(250)   # wait until the window is really gone
        shot = grab(self.sct, (mon["left"], mon["top"], mon["width"], mon["height"]))
        hint = ("The position from the FEN field must be visible" if fen_board
                else "The start position must be visible (for games in progress: enter a FEN)")
        result = select_region(self, mon, shot, hint)
        self.deiconify()
        if hud_was:
            self.hud.win.deiconify()
        if result is None:
            self.set_status("Calibration cancelled")
            return
        region, crop = result
        try:
            if fen_board:
                clf = PieceClassifier.from_position(crop, fen_board, fallback=self.clf)
            else:
                clf = PieceClassifier.from_start_position(crop)
        except ValueError as e:
            self.set_status("Calibration failed – is the position visible?", RED)
            self.notify("Calibration failed", RED)
            self.set_preview(Image.fromarray(cv2.resize(crop, (PREVIEW, PREVIEW))[:, :, ::-1]))
            print(e)
            return
        os.makedirs(DATA_DIR, exist_ok=True)
        clf.save(CALIB_FILE, region)
        self.clf, self.region = clf, region
        if fen_board:
            self.tracker.set_board(fen_board)
            self.sync = "joined"
            self.update_moves()
        self._refresh_region_label()
        self.set_preview(Image.fromarray(cv2.resize(crop, (PREVIEW, PREVIEW))[:, :, ::-1]))
        self.set_status("Calibration successful", GREEN)
        self.notify("Board calibrated ✓")
        if self.hud.visible and not self.cfg.get("hud_pos"):
            self.hud.move_to(*self.hud_default_pos())
        if was_running:
            self.start()

    # ---------- Joining a game in progress ----------
    def my_color(self) -> bool:
        side = self.cfg["side"]
        if side in ("White", "Black"):
            return side == "White"
        return bool(self.clf.white_bottom) if self.clf else chess.WHITE

    def join_board(self, board: chess.Board, source: str) -> None:
        self.tracker.set_board(board)
        self.sync = "joined"
        self.clear_hint()
        self.update_moves()
        turn = "White" if board.turn else "Black"
        self.set_status(f"Game joined ({source}) · {turn} to move", GREEN if self.running else MUTED)
        self.notify(f"Joined the game in progress · {turn} to move")
        self.request_if_my_turn()

    def set_orientation(self, white_bottom: bool) -> None:
        """The board is flipped in the chess program -> switch orientation and save it."""
        if not self.clf or self.clf.white_bottom == white_bottom:
            return
        self.clf.white_bottom = white_bottom
        try:
            self.clf.save(CALIB_FILE, self.region)
        except OSError:
            pass
        self._refresh_region_label()
        self.clear_hint()
        self.notify(f"Flipped board detected – {'White' if white_bottom else 'Black'} is now at the bottom", AMBER)

    def _turn_candidates(self, placement: dict[int, str]) -> list[bool]:
        opt = self.cfg["to_move"]
        if opt == "White":
            return [chess.WHITE]
        if opt == "Black":
            return [chess.BLACK]
        guess = guess_turn(placement)
        first = guess if guess is not None else self.my_color()
        return [first, not first]

    def join_from_image(self, img: np.ndarray, auto: bool = False) -> bool:
        """Take over the position from an image: enforce the rules, check the
        orientation, decide the side to move. auto=True: quiet re-read after a desync."""
        reading = self.clf.read_position(img)
        if not reading.placement:
            self.set_status("Cannot take over: no pieces detected", AMBER)
            return False
        self.set_orientation(reading.white_bottom)
        board = None
        turns = self._turn_candidates(reading.placement)
        for t in turns:
            b = board_from_observed(reading.placement, t)
            if b is not None and b.is_valid():
                board = b
                break
        # restart recognition (the orientation may have changed)
        self.last_obs, self.stable = self.clf.classify_board(img), 1
        if board is None:
            b = board_from_observed(reading.placement, turns[0])
            why = explain_invalid(b) if b is not None else "no pieces detected"
            self.sync = "desync"
            self.fen_entry.delete(0, "end")
            self.fen_entry.insert(0, b.fen() if b is not None else "")
            self.set_status(f"Cannot take over: {why} – check the FEN on the left and load it", AMBER)
            self.notify("Position uncertain – check the FEN", AMBER)
            return False
        # recognized position goes into the FEN field, where it can be fixed and reloaded
        self.fen_entry.delete(0, "end")
        self.fen_entry.insert(0, board.fen())
        if auto:
            self.tracker.set_board(board)
            self.sync = "joined"
            self.notify("Re-read automatically")
            self._after_position_change()
        else:
            self.join_board(board, "screen")
        if reading.fixes:
            self.notify(f"Position taken over · {reading.fixes} square(s) fixed by the rules – check the FEN",
                        AMBER)
        return True

    def join_from_screen(self) -> None:
        if not self.clf or not self.region:
            self.set_status("Please select and calibrate the board first", RED)
            return
        x, y, w, h = self.region
        reason = winapi.online_block_reason(x + w // 2, y + h // 2)
        if reason:
            self.set_status(f"Paused: {reason} – offline programs only", AMBER)
            return
        self.join_from_image(self.capture())

    def _fen_from_entry(self, quiet: bool = False) -> chess.Board | None:
        fen = self.fen_entry.get().strip()
        if not fen:
            return None
        try:
            board = chess.Board(fen)
        except ValueError:
            if not quiet:
                self.set_status("FEN is invalid", RED)
            return None
        if not board.is_valid():
            if not quiet:
                self.set_status(f"FEN: {explain_invalid(board)}", RED)
            return None
        return board

    def load_fen(self) -> None:
        board = self._fen_from_entry()
        if board is not None:
            self.join_board(board, "FEN")
            self.last_obs, self.stable = None, 0

    # ---------- Start / stop ----------
    def toggle(self) -> None:
        self.stop() if self.running else self.start()

    def start(self) -> None:
        if not self.clf:
            self.set_status("Please select and calibrate the board first", RED)
            self.notify("Calibrate the board first", RED)
            return
        path = self.sf_entry.get().strip().strip('"')
        if not os.path.isfile(path):
            self.set_status("stockfish.exe not found – choose its path", RED)
            self.notify("Stockfish not found", RED)
            return
        if self.engine is None or self.engine.path != path:
            if self.engine:
                self.engine.close()
            try:
                self.engine = EngineWorker(path, self.cfg["think_time"], self.cfg["skill"])
            except Exception as e:
                self.engine = None
                self.set_status(f"Engine failed to start: {e}", RED)
                return
            self.cfg["stockfish"] = path
            save_config(self.cfg)
        self.engine_label.configure(text=f"✓ {self.engine.name}", text_color=GREEN)
        self.create_overlay()
        # Do NOT reset the game: the first stable frame decides whether the known
        # game continues, a new one starts, or the position has to be taken over.
        self.need_join = True
        self.last_obs, self.stable = None, 0
        self.running = True
        self.start_btn.configure(text="■  Stop  (F8)", fg_color=RED_DARK, hover_color="#b91c1c")
        self.set_status("Running – reading the position …", GREEN)
        self.notify("Started")

    def stop(self) -> None:
        was = self.running
        self.running = False
        self.destroy_overlay()
        self.clear_hint()
        self.block_reason = None
        self.start_btn.configure(text="▶  Start  (F8)", fg_color=GREEN_DARK, hover_color="#15803d")
        self.set_status("Stopped")
        if was:
            self.notify("Stopped", MUTED)

    def new_game(self) -> None:
        self.tracker.reset()
        self.sync = "ok"
        self.clear_hint()
        self.last_obs, self.stable = None, 0
        self.update_moves()
        self.set_status("New game – start position assumed", GREEN if self.running else MUTED)
        self.notify("New game")
        self.request_if_my_turn()

    def on_close(self) -> None:
        self.stop()
        if self.engine:
            self.engine.close()
        self.hud.destroy()
        self.destroy()

    # ---------- Overlay ----------
    def create_overlay(self) -> None:
        self.destroy_overlay()
        x, y, w, h = self.region
        ov = tk.Toplevel(self)
        ov.overrideredirect(True)
        ov.geometry(f"{w}x{h}+{x}+{y}")
        ov.attributes("-topmost", True)
        ov.attributes("-transparentcolor", TRANSPARENT)
        ov.attributes("-alpha", self.cfg["opacity"])
        ov.configure(bg=TRANSPARENT)
        canvas = tk.Canvas(ov, width=w, height=h, bg=TRANSPARENT, highlightthickness=0)
        canvas.pack()
        ov.update_idletasks()
        hwnd = winapi.top_level_hwnd(ov)
        winapi.make_click_through(hwnd)
        self.capture_excluded = winapi.exclude_from_capture(hwnd)
        self.overlay, self.ov_canvas = ov, canvas

    def destroy_overlay(self) -> None:
        anim.cancel(self, "hint-grow")
        anim.cancel(self, "hint-fade")
        if self.overlay is not None:
            self.overlay.destroy()
        self.overlay = self.ov_canvas = None

    def clear_hint(self) -> None:
        anim.cancel(self, "hint-grow")
        anim.cancel(self, "hint-fade")
        if self.ov_canvas is not None:
            self.ov_canvas.delete("hint")
        had = self.hint is not None
        self.hint = None
        if had or self.best_label.cget("text") != "—":
            self.best_label.configure(text="—", text_color=MUTED)
            self.eval_label.configure(text="Evaluation: —")
            self.pv_label.configure(text="")

    def _square_rects(self, move: chess.Move, w: float, h: float):
        sw, sh = w / 8, h / 8
        out = []
        for sq in (move.from_square, move.to_square):
            r, c = square_to_screen(sq, self.clf.white_bottom)
            out.append((c * sw, r * sh, (c + 1) * sw, (r + 1) * sh))
        return out

    def draw_hint(self, move: chess.Move, score, pv) -> None:
        self.clear_hint()
        board = self.tracker.board
        _, _, w, h = self.region
        (fx0, fy0, fx1, fy1), (tx0, ty0, tx1, ty1) = self._square_rects(move, w, h)
        lw = max(3, int(w / 96))
        c = self.ov_canvas
        fcx, fcy = (fx0 + fx1) / 2, (fy0 + fy1) / 2
        tcx, tcy = (tx0 + tx1) / 2, (ty0 + ty1) / 2
        c.create_rectangle(fx0 + lw / 2, fy0 + lw / 2, fx1 - lw / 2, fy1 - lw / 2,
                           outline="#00e000", width=lw, tags="hint")
        to_rect = c.create_rectangle(tcx, tcy, tcx, tcy, fill="#00c000", outline="", tags="hint")
        arrow = c.create_line(fcx, fcy, fcx, fcy, fill="#007a00", width=lw * 2, arrow="last",
                              arrowshape=(lw * 5, lw * 6, lw * 2), capstyle="round", tags="hint")

        # animation: the target square grows, the arrow shoots from origin to target
        def grow(e):
            hw, hh = (tx1 - tx0) / 2 * e, (ty1 - ty0) / 2 * e
            c.coords(to_rect, tcx - hw, tcy - hh, tcx + hw, tcy + hh)
            c.coords(arrow, fcx, fcy, anim.lerp(fcx, tcx, e), anim.lerp(fcy, tcy, e))
        self.tween("hint-grow", 320, grow, ease=anim.ease_out_cubic)
        target = self.cfg["opacity"]
        ov = self.overlay
        self.tween("hint-fade", 220, lambda e: ov.attributes("-alpha", target * e))

        short, long, frac = eval_info(score, board.turn)
        san = board.san(move)
        self.best_label.configure(text=san)
        self.tween("best-color", 380, lambda e: self.best_label.configure(
            text_color=anim.lerp_color(CARD, GREEN, e)))
        self.tween("sug-border", 700, lambda e: self.sug_card.configure(
            border_color=anim.lerp_color(GREEN_DARK, "#272c37", e)), ease=anim.ease_in_out)
        self.eval_label.configure(text=f"Evaluation: {long}")
        if pv and len(pv) > 1:
            try:
                self.pv_label.configure(text="Line: " + board.variation_san(pv))
            except ValueError:
                self.pv_label.configure(text="")
        self.eval_short, self.eval_frac = short, frac
        self.animate_eval(frac, short)
        self.hint = (board.fen(), move)

    # ---------- Main loop ----------
    def my_turn(self) -> bool:
        if self.cfg["side"] == "Both":
            return True
        return self.tracker.board.turn == self.my_color()

    def request_if_my_turn(self) -> None:
        if self.running and self.engine and self.my_turn() and not self.tracker.board.is_game_over():
            self.engine.request(self.tracker.board)

    def capture(self) -> np.ndarray:
        if self.capture_excluded or self.overlay is None:
            return grab(self.sct, self.region)
        self.overlay.withdraw()          # fallback for older Windows versions
        self.update_idletasks()
        img = grab(self.sct, self.region)
        self.overlay.deiconify()
        return img

    def poll(self) -> None:
        t0 = time.perf_counter()
        try:
            if self.running:
                self._poll()
        except Exception as e:   # keep the UI alive on errors
            self.set_status(f"Error: {e}", RED)
        finally:
            if self.running:
                self.loop_ms = 0.8 * self.loop_ms + 0.2 * (time.perf_counter() - t0) * 1000
            try:
                self.refresh_hud()
            except Exception:
                pass
            self.after(POLL_MS, self.poll)

    def _after_position_change(self) -> None:
        self.clear_hint()
        self.update_moves()
        b = self.tracker.board
        if b.is_game_over():
            self.set_status(f"Game over: {b.result()}", GREEN)
            self.notify(f"Game over: {b.result()}")
        else:
            turn = "White" if b.turn else "Black"
            self.set_status(f"Move {b.fullmove_number} · {turn} to move", GREEN)
        self.request_if_my_turn()

    def _poll(self) -> None:
        x, y, w, h = self.region
        reason = winapi.online_block_reason(x + w // 2, y + h // 2)
        if reason:
            if reason != self.block_reason:
                self.clear_hint()
                self.set_status(f"Paused: {reason} – offline programs only", AMBER)
                self.set_preview(placeholder("Paused", "Browser / online chess detected"))
                self.notify("Paused – offline programs only", AMBER)
            self.block_reason = reason
            self.last_obs, self.stable = None, 0
            return
        if self.block_reason:
            self.block_reason = None
            self.set_status("Running", GREEN)
            self.request_if_my_turn()

        img = self.capture()
        observed = self.clf.classify_board(img)
        if observed == self.last_obs:
            self.stable += 1
        else:
            self.last_obs, self.stable = observed, 0

        if self.stable == 1:   # two identical frames in a row -> position is stable
            result = self.tracker.update(observed)
            if result == "desync":
                # start position, but flipped? (e.g. a new game playing Black)
                flipped = {63 - sq: sym for sq, sym in observed.items()}
                if color_mismatch(START_PLACEMENT, flipped) == 0:
                    self.set_orientation(not self.clf.white_bottom)
                    self.tracker.reset()
                    self.last_obs, self.stable = self.clf.classify_board(img), 1
                    result = "reset"
            if self.need_join:
                self.need_join = False
                if result == "desync":
                    # started in the middle of a game -> take the position over right away
                    if self.join_from_image(img):
                        result = "joined"
                elif result == "same":
                    turn = "White" if self.tracker.board.turn else "Black"
                    self.set_status(f"Running · {turn} to move", GREEN)
                    self.request_if_my_turn()
            if result in ("move", "reset"):
                if result == "reset":
                    self.sync = "ok"
                    self.notify("Start position detected – new game")
                elif self.sync == "desync":
                    self.sync = "ok"
                self._after_position_change()
            elif result == "desync":
                self.clear_hint()
                if self.sync != "desync":
                    self.notify("Position does not match the game", AMBER)
                self.sync = "desync"
                self.set_status("Cannot follow the position – “Take over position” (F10)"
                                + (" or wait a moment" if self.cfg["auto_sync"] else ""), AMBER)

        # automatic resync when the image stays "wrong" for a while
        if (self.sync == "desync" and self.cfg["auto_sync"] and self.stable == DESYNC_FRAMES):
            self.join_from_image(img, auto=True)

        if self.engine:
            try:
                while True:
                    fen, move, score, pv = self.engine.results.get_nowait()
                    if fen == self.tracker.board.fen() and self.my_turn():
                        self.draw_hint(move, score, pv)
            except queue.Empty:
                pass
        if self.hint and self.hint[0] != self.tracker.board.fen():
            self.clear_hint()

        # preview with the hint drawn in
        prev = cv2.resize(img, (PREVIEW, PREVIEW), interpolation=cv2.INTER_AREA)
        if self.hint:
            rects = self._square_rects(self.hint[1], PREVIEW, PREVIEW)
            for i, (x0, y0, x1, y1) in enumerate(rects):
                p0, p1 = (int(x0), int(y0)), (int(x1) - 1, int(y1) - 1)
                if i == 1:
                    layer = prev.copy()
                    cv2.rectangle(layer, p0, p1, (0, 192, 0), -1)
                    prev = cv2.addWeighted(layer, 0.55, prev, 0.45, 0)
                else:
                    cv2.rectangle(prev, p0, p1, (0, 224, 0), 3)
            (a0, b0, a1, b1), (c0, d0, c1, d1) = rects
            cv2.arrowedLine(prev, (int((a0 + a1) / 2), int((b0 + b1) / 2)),
                            (int((c0 + c1) / 2), int((d0 + d1) / 2)), (0, 140, 0), 4,
                            line_type=cv2.LINE_AA, tipLength=0.22)
        elif self.sync == "desync":
            cv2.rectangle(prev, (1, 1), (PREVIEW - 2, PREVIEW - 2), (11, 158, 245), 3)
        self.set_preview(Image.fromarray(prev[:, :, ::-1]))


def main() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("green")
    App().mainloop()


if __name__ == "__main__":
    main()
