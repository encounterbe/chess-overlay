"""Installer / uninstaller for Chess Overlay (dark mode, animated).

Built with PyInstaller into "ChessOverlay-Setup-<version>.exe"; the program files
are embedded as payload.zip (see build_installer.ps1).

  Setup.exe                     -> installation wizard
  Setup.exe --silent [--dir D]  -> install without a UI
  Uninstall.exe --uninstall     -> uninstall (lives in the program folder)

Installs per user to %LOCALAPPDATA%\\Programs\\Chess Overlay - no administrator
rights needed. Registered under "Apps & features" (HKCU).
"""
from __future__ import annotations

import argparse
import ctypes
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import winreg
import zipfile
from tkinter import filedialog

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))          # version.py lives in the project folder

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from version import APP_NAME, APP_VERSION, PUBLISHER

APP_EXE = "ChessOverlay.exe"
UNINST_EXE = "Uninstall.exe"
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
REG_KEY = UNINSTALL_ROOT + r"\ChessOverlay"
DEFAULT_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP_NAME)
DATA_DIR = os.path.join(os.environ.get("APPDATA", ""), "ChessOverlay")
LINK_NAME = f"{APP_NAME}.lnk"
MANIFEST = "install_manifest.txt"     # list of all installed files (used when uninstalling)

# version 1.1.0 and older were installed under the German name "Schach-Overlay"
LEGACY_REG_KEY = UNINSTALL_ROOT + r"\SchachOverlay"
LEGACY_APP_EXE = "SchachOverlay.exe"
LEGACY_LINK_NAME = "Schach-Overlay.lnk"
LEGACY_DATA_DIR = os.path.join(os.environ.get("APPDATA", ""), "SchachOverlay")
NO_WINDOW = 0x08000000

FROZEN = getattr(sys, "frozen", False)
RES = getattr(sys, "_MEIPASS", HERE)

BG = "#0f1115"
PANEL = "#151820"
CARD = "#1c2029"
BORDER = "#2a303c"
GREEN = "#22c55e"
GREEN_DARK = "#16a34a"
RED = "#ef4444"
AMBER = "#f59e0b"
TEXT = "#e5e7eb"
MUTED = "#8b93a7"
WIN_W, WIN_H = 860, 540
HERO_W = 290


# ---------------------------------------------------------------------------
# Windows helpers
# ---------------------------------------------------------------------------
def shell_folder(csidl: int) -> str:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return buf.value


def desktop_dir() -> str:
    return shell_folder(0x10)        # CSIDL_DESKTOPDIRECTORY


def programs_dir() -> str:
    return shell_folder(0x02)        # CSIDL_PROGRAMS (Start menu\Programs)


def create_shortcuts(target: str, links: list[str]) -> None:
    """Shortcuts via WScript.Shell (PowerShell); paths are passed as environment
    variables so spaces and special characters cause no trouble."""
    if not links:
        return
    script = ("$ws = New-Object -ComObject WScript.Shell; "
              "foreach ($p in $env:SO_LINKS.Split('|')) { $s = $ws.CreateShortcut($p); "
              "$s.TargetPath = $env:SO_TARGET; $s.WorkingDirectory = $env:SO_DIR; "
              "$s.IconLocation = $env:SO_TARGET + ',0'; $s.Description = $env:SO_DESC; $s.Save() }")
    env = dict(os.environ, SO_LINKS="|".join(links), SO_TARGET=target,
               SO_DIR=os.path.dirname(target), SO_DESC=f"{APP_NAME} – offline analysis with Stockfish")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-Command", script], env=env, check=True, creationflags=NO_WINDOW,
                   capture_output=True, timeout=60)


def write_uninstall_key(install_dir: str, size_kb: int) -> None:
    uninst = os.path.join(install_dir, UNINST_EXE)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, os.path.join(install_dir, APP_EXE))
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, install_dir)
        winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'"{uninst}" --uninstall')
        winreg.SetValueEx(k, "QuietUninstallString", 0, winreg.REG_SZ, f'"{uninst}" --uninstall --silent')
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def read_install_dir(key: str = REG_KEY) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "InstallLocation")[0]
    except OSError:
        return None


def file_in_use(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r+b"):
            return False
    except PermissionError:
        return True


# ---------------------------------------------------------------------------
# Install / uninstall (runs in a background thread)
# ---------------------------------------------------------------------------
class AppRunning(Exception):
    pass


def install(target: str, desktop: bool, startmenu: bool, stockfish: bool, report) -> None:
    """report(progress 0..1, text)"""
    report(0.02, "Checking the target folder …")
    exe = os.path.join(target, APP_EXE)
    if file_in_use(exe):
        raise AppRunning(f"{APP_NAME} is still running. Please close it and try again.")
    os.makedirs(target, exist_ok=True)

    payload = os.path.join(RES, "payload.zip")
    with zipfile.ZipFile(payload) as z:
        members = [m for m in z.infolist() if not m.is_dir()
                   and (stockfish or not m.filename.lower().startswith("stockfish/"))]
        total = sum(m.file_size for m in members) or 1
        done = 0
        for m in members:
            report(0.05 + 0.8 * done / total, f"Extracting {m.filename}")
            dest = os.path.join(target, *m.filename.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(m) as src, open(dest, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
                    done += len(chunk)
                    report(0.05 + 0.8 * done / total, f"Extracting {m.filename}")

    report(0.88, "Setting up the uninstaller …")
    installed = [m.filename.replace("/", os.sep) for m in members]
    if UNINST_EXE not in installed and FROZEN:   # fallback: use the setup itself as the uninstaller
        shutil.copy2(sys.executable, os.path.join(target, UNINST_EXE))
        installed.append(UNINST_EXE)
    installed.append(MANIFEST)
    with open(os.path.join(target, MANIFEST), "w", encoding="utf-8") as f:
        f.write("\n".join(installed))

    report(0.92, "Creating shortcuts …")
    links = []
    if desktop:
        links.append(os.path.join(desktop_dir(), LINK_NAME))
    if startmenu:
        links.append(os.path.join(programs_dir(), LINK_NAME))
    try:
        create_shortcuts(exe, links)
    except Exception:
        pass   # shortcuts are no reason to abort the installation

    report(0.95, "Registering in “Apps & features” …")
    size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(target) for f in fs)
    write_uninstall_key(target, size // 1024)
    report(0.98, "Cleaning up older versions …")
    remove_legacy_install(target)
    report(1.0, "Done")


def remove_legacy_install(new_target: str) -> None:
    """Removes an installation of 1.1.0 or older (German name "Schach-Overlay").
    Its settings stay: the app copies them over on first start."""
    old = read_install_dir(LEGACY_REG_KEY)
    if old and os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new_target)):
        if file_in_use(os.path.join(old, LEGACY_APP_EXE)):
            return   # still running - leave it alone, it can be uninstalled later
        remove_installed_files(old, [LEGACY_APP_EXE, UNINST_EXE, "README.md", "LICENSE"])
    for folder in (desktop_dir(), programs_dir()):
        try:
            os.remove(os.path.join(folder, LEGACY_LINK_NAME))
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, LEGACY_REG_KEY)
    except OSError:
        pass


def remove_installed_files(target: str, known: list[str] | None = None) -> None:
    """Deletes only what the manifest lists as installed, then empty folders.
    Anything the user put into the folder themselves is kept."""
    manifest = os.path.join(target, MANIFEST)
    if os.path.isfile(manifest):
        with open(manifest, encoding="utf-8") as f:
            files = [line.strip() for line in f if line.strip()]
    else:   # older installation without a manifest: only the known files
        files = known or [APP_EXE, UNINST_EXE, "README.md", "LICENSE"]
    root = os.path.normcase(os.path.abspath(target))
    for rel in files:
        path = os.path.abspath(os.path.join(target, rel))
        if not os.path.normcase(path).startswith(root + os.sep):
            continue   # never delete anything outside the program folder
        try:
            os.remove(path)
        except OSError:
            pass
    for dp, _, _ in sorted(os.walk(target), key=lambda x: -len(x[0])):
        try:
            os.rmdir(dp)        # empty folders only
        except OSError:
            pass


def uninstall(target: str, keep_settings: bool, report) -> None:
    report(0.05, f"Checking whether {APP_NAME} is running …")
    if file_in_use(os.path.join(target, APP_EXE)):
        raise AppRunning(f"{APP_NAME} is still running. Please close it and try again.")
    report(0.2, "Removing shortcuts …")
    for folder in (desktop_dir(), programs_dir()):
        try:
            os.remove(os.path.join(folder, LINK_NAME))
        except OSError:
            pass
    report(0.4, "Removing program files …")
    remove_installed_files(target)
    if not keep_settings:
        report(0.75, "Removing settings & calibration …")
        for d in (DATA_DIR, LEGACY_DATA_DIR):
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)
    report(0.9, "Removing the “Apps & features” entry …")
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except OSError:
        pass
    report(1.0, "Done")


# ---------------------------------------------------------------------------
# Graphics: side panel with gradient, board pattern and a floating knight
# ---------------------------------------------------------------------------
def _font(name: str, size: int):
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        return ImageFont.load_default()


def hero_background(w: int, h: int, s: float) -> Image.Image:
    img = Image.new("RGB", (w, h))
    top, bottom = (16, 58, 34), (11, 13, 17)
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    # board pattern at the bottom that fades out
    board = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(board)
    sq = int(34 * s)
    for r in range(h // sq + 2):
        for c in range(w // sq + 2):
            if (r + c) % 2 == 0:
                y0 = h - (r + 1) * sq
                alpha = max(0, 34 - r * 6)
                bd.rectangle([c * sq, y0, (c + 1) * sq - 1, y0 + sq - 1], fill=(255, 255, 255, alpha))
    img = Image.alpha_composite(img.convert("RGBA"), board)
    d = ImageDraw.Draw(img)
    d.text((int(28 * s), int(250 * s)), APP_NAME, font=_font("segoeuib.ttf", int(26 * s)), fill=TEXT)
    d.text((int(28 * s), int(288 * s)), "Offline analysis with Stockfish", font=_font("segoeui.ttf", int(13 * s)),
           fill=(167, 176, 192))
    d.rounded_rectangle([int(28 * s), int(318 * s), int(98 * s), int(342 * s)], radius=int(12 * s),
                        fill=(22, 163, 74))
    d.text((int(63 * s), int(330 * s)), f"v{APP_VERSION}", font=_font("segoeuib.ttf", int(11 * s)),
           fill="white", anchor="mm")
    return img.convert("RGB")


def knight_sprite(s: float) -> Image.Image:
    size = int(150 * s)
    glyph = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glyph).text((size // 2, size // 2), "♞", font=_font("seguisym.ttf", int(104 * s)),
                               fill=(34, 197, 94, 255), anchor="mm")
    glow = glyph.copy().filter(ImageFilter.GaussianBlur(int(14 * s)))
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out = Image.alpha_composite(out, glow)
    out = Image.alpha_composite(out, glow)
    return Image.alpha_composite(out, glyph)


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


# ---------------------------------------------------------------------------
# User interface
# ---------------------------------------------------------------------------
class Wizard(ctk.CTk):
    def __init__(self, mode: str, target: str | None) -> None:
        super().__init__(fg_color=BG)
        self.mode = mode
        title = "Setup" if mode == "install" else "Uninstall"
        self.title(f"{APP_NAME} {APP_VERSION} – {title}")
        self.geometry(f"{WIN_W}x{WIN_H}")
        self.resizable(False, False)
        icon = os.path.join(RES, "icon.ico")
        if os.path.exists(icon):
            try:
                self.iconbitmap(icon)
            except tk.TclError:
                pass
        self.target = ctk.StringVar(value=target or read_install_dir() or DEFAULT_DIR)
        self.opt_desktop = ctk.BooleanVar(value=True)
        self.opt_start = ctk.BooleanVar(value=True)
        self.opt_sf = ctk.BooleanVar(value=True)
        self.opt_launch = ctk.BooleanVar(value=True)
        self.opt_keep = ctk.BooleanVar(value=True)
        self.events: queue.Queue = queue.Queue()
        self.progress_shown = 0.0
        self.progress_target = 0.0
        self.busy = False
        self.finished_ok = False
        self.page = None

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_hero()
        self._build_right()
        self.show_page(self.page_welcome() if mode == "install" else self.page_uninstall(), animate=False)
        self.protocol("WM_DELETE_WINDOW", self.on_cancel)
        self.attributes("-alpha", 0.0)
        self._fade_in(0)

    # ---------- Skeleton ----------
    def scale(self) -> float:
        try:
            return ctk.ScalingTracker.get_window_scaling(self)
        except Exception:
            return 1.0

    def _build_hero(self) -> None:
        s = self.scale()
        w, h = int(HERO_W * s), int(WIN_H * s)
        self.hero = tk.Canvas(self, width=w, height=h, highlightthickness=0, bg=BG)
        self.hero.grid(row=0, column=0, sticky="ns")
        self._hero_bg = ImageTk.PhotoImage(hero_background(w, h, s))
        self.hero.create_image(0, 0, image=self._hero_bg, anchor="nw")
        self._knight = ImageTk.PhotoImage(knight_sprite(s))
        self.knight_y = int(140 * s)
        self.knight = self.hero.create_image(int(28 * s) - int(20 * s), self.knight_y,
                                             image=self._knight, anchor="w")
        self._t0 = time.perf_counter()
        self._float()

    def _float(self) -> None:
        """The knight floats gently up and down."""
        t = time.perf_counter() - self._t0
        y = self.knight_y + math.sin(t * 1.6) * 6 * self.scale()
        self.hero.coords(self.knight, int(8 * self.scale()), y)
        self.after(33, self._float)

    def _build_right(self) -> None:
        right = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        self.steps_bar = ctk.CTkFrame(right, fg_color="transparent")
        self.steps_bar.grid(row=0, column=0, sticky="ew", padx=34, pady=(26, 0))
        names = ["Welcome", "Options", "Install", "Done"] if self.mode == "install" \
            else ["Confirm", "Remove", "Done"]
        self.step_labels = []
        for i, n in enumerate(names):
            lbl = ctk.CTkLabel(self.steps_bar, text=f"{i + 1}  {n}", text_color="#4b5263",
                               font=ctk.CTkFont(size=12, weight="bold"))
            lbl.pack(side="left", padx=(0, 18))
            self.step_labels.append(lbl)
        self.step_line = ctk.CTkProgressBar(right, height=3, progress_color=GREEN, fg_color="#22262f",
                                            corner_radius=2)
        self.step_line.set(0)
        self.step_line.grid(row=0, column=0, sticky="sew", padx=34, pady=(0, 0))

        self.host = ctk.CTkFrame(right, fg_color=BG, corner_radius=0)
        self.host.grid(row=1, column=0, sticky="nsew", padx=34, pady=(18, 0))

        foot = ctk.CTkFrame(right, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=34, pady=22)
        self.btn_cancel = ctk.CTkButton(foot, text="Cancel", width=110, height=38, corner_radius=10,
                                        fg_color="transparent", hover_color=CARD, border_width=1,
                                        border_color=BORDER, text_color=MUTED, command=self.on_cancel)
        self.btn_cancel.pack(side="left")
        self.btn_next = ctk.CTkButton(foot, text="Next", width=150, height=38, corner_radius=10,
                                      fg_color=GREEN_DARK, hover_color="#15803d",
                                      font=ctk.CTkFont(size=14, weight="bold"))
        self.btn_next.pack(side="right")
        self.btn_back = ctk.CTkButton(foot, text="Back", width=100, height=38, corner_radius=10,
                                      fg_color=CARD, hover_color="#262b36")

    def set_step(self, idx: int) -> None:
        n = len(self.step_labels)
        for i, lbl in enumerate(self.step_labels):
            lbl.configure(text_color=GREEN if i == idx else (TEXT if i < idx else "#4b5263"))
        start = self.step_line.get()
        target = (idx + 1) / n
        self._tween(260, lambda e: self.step_line.set(start + (target - start) * e))

    def _tween(self, ms: int, step, done=None) -> None:
        t0 = time.perf_counter()

        def frame():
            t = min(1.0, (time.perf_counter() - t0) * 1000 / ms)
            try:
                step(ease_out(t))
            except tk.TclError:
                return
            if t < 1:
                self.after(16, frame)
            elif done:
                done()
        frame()

    def _fade_in(self, i: int) -> None:
        a = min(1.0, i / 12)
        self.attributes("-alpha", ease_out(a))
        if a < 1:
            self.after(16, lambda: self._fade_in(i + 1))

    def show_page(self, frame, animate: bool = True) -> None:
        """The new page slides in from the right, the old one out to the left."""
        old, self.page = self.page, frame
        if not animate or old is None:
            if old is not None:
                old.destroy()
            frame.place(relx=0, rely=0, relwidth=1, relheight=1)
            return

        def step(e):
            old.place(relx=-0.35 * e, rely=0, relwidth=1, relheight=1)
            frame.place(relx=0.35 * (1 - e), rely=0, relwidth=1, relheight=1)
        frame.lift()
        self._tween(280, step, done=old.destroy)

    def _title(self, parent, text: str, sub: str) -> None:
        ctk.CTkLabel(parent, text=text, font=ctk.CTkFont(size=26, weight="bold"),
                     text_color=TEXT, anchor="w").pack(fill="x")
        ctk.CTkLabel(parent, text=sub, font=ctk.CTkFont(size=13), text_color=MUTED, anchor="w",
                     justify="left", wraplength=480).pack(fill="x", pady=(4, 16))

    def _nav(self, next_text: str, next_cmd, back_cmd=None, next_color=GREEN_DARK) -> None:
        self.btn_next.configure(text=next_text, command=next_cmd, state="normal", fg_color=next_color,
                                hover_color="#15803d" if next_color == GREEN_DARK else "#b91c1c")
        if back_cmd:
            self.btn_back.configure(command=back_cmd)
            self.btn_back.pack(side="right", padx=(0, 10))
        else:
            self.btn_back.pack_forget()

    # ---------- Pages: install ----------
    def page_welcome(self):
        self.set_step(0)
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._title(f, f"Welcome to {APP_NAME}",
                    f"This wizard installs {APP_NAME} on this computer. "
                    "No administrator rights are needed.")
        for icon, head, text in (
                ("♟", "Board recognition", "Reads the board of your offline chess program from the screen."),
                ("⚡", "Stockfish analysis", "Best move as a green highlight, evaluation and main line."),
                ("⏱", "Works mid-game too", "Take over a running position, flipped boards, status overlay.")):
            card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
            card.pack(fill="x", pady=5)
            ctk.CTkLabel(card, text=icon, font=ctk.CTkFont(size=22), text_color=GREEN, width=44
                         ).pack(side="left", padx=(12, 4), pady=10)
            col = ctk.CTkFrame(card, fg_color="transparent")
            col.pack(side="left", fill="x", expand=True, pady=8)
            ctk.CTkLabel(col, text=head, font=ctk.CTkFont(size=13, weight="bold"), anchor="w").pack(fill="x")
            ctk.CTkLabel(col, text=text, font=ctk.CTkFont(size=12), text_color=MUTED, anchor="w").pack(fill="x")
        self._nav("Next  →", lambda: self.show_page(self.page_options()))
        return f

    def page_options(self):
        self.set_step(1)
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._title(f, "Options", "Choose the target folder and what should be set up.")
        ctk.CTkLabel(f, text="TARGET FOLDER", text_color=MUTED, font=ctk.CTkFont(size=11, weight="bold"),
                     anchor="w").pack(fill="x")
        row = ctk.CTkFrame(f, fg_color="transparent")
        row.pack(fill="x", pady=(4, 14))
        ctk.CTkEntry(row, textvariable=self.target, height=36, border_color=BORDER, fg_color=CARD
                     ).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="Change …", width=90, height=36, fg_color=CARD, hover_color="#262b36",
                      command=self.browse).pack(side="left", padx=(8, 0))
        card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        card.pack(fill="x")
        for var, text in ((self.opt_desktop, "Desktop shortcut"),
                          (self.opt_start, "Start menu entry"),
                          (self.opt_sf, "Install the Stockfish engine (recommended, GPLv3)"),
                          (self.opt_launch, f"Launch {APP_NAME} after installing")):
            ctk.CTkCheckBox(card, text=text, variable=var, fg_color=GREEN_DARK, hover_color="#15803d",
                            border_color="#4b5263", font=ctk.CTkFont(size=13)
                            ).pack(anchor="w", padx=16, pady=7)
        size_mb = self.payload_size() / 1e6
        ctk.CTkLabel(f, text=f"Disk space required: about {size_mb:.0f} MB", text_color=MUTED,
                     font=ctk.CTkFont(size=12), anchor="w").pack(fill="x", pady=(10, 0))
        self._nav("Install", self.start_install, back_cmd=lambda: self.show_page(self.page_welcome()))
        return f

    def payload_size(self) -> int:
        try:
            with zipfile.ZipFile(os.path.join(RES, "payload.zip")) as z:
                return sum(m.file_size for m in z.infolist()
                           if self.opt_sf.get() or not m.filename.lower().startswith("stockfish/"))
        except OSError:
            return 0

    def browse(self) -> None:
        d = filedialog.askdirectory(title="Choose the target folder", initialdir=os.path.dirname(self.target.get()))
        if d:
            d = os.path.normpath(d)
            if os.path.basename(d) != APP_NAME:
                d = os.path.join(d, APP_NAME)
            self.target.set(d)

    def page_progress(self, title: str, sub: str):
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._title(f, title, sub)
        self.bar = ctk.CTkProgressBar(f, height=12, corner_radius=6, progress_color=GREEN, fg_color=CARD)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(10, 6))
        row = ctk.CTkFrame(f, fg_color="transparent")
        row.pack(fill="x")
        self.prog_text = ctk.CTkLabel(row, text="Starting …", text_color=MUTED, font=ctk.CTkFont(size=12),
                                      anchor="w")
        self.prog_text.pack(side="left", fill="x", expand=True)
        self.prog_pct = ctk.CTkLabel(row, text="0 %", text_color=TEXT, font=ctk.CTkFont(size=12, weight="bold"))
        self.prog_pct.pack(side="right")
        self.shimmer = tk.Canvas(f, height=6, highlightthickness=0, bg=BG)
        self.shimmer.pack(fill="x", pady=(18, 0))
        self.btn_back.pack_forget()
        self.btn_next.configure(state="disabled", text="Please wait …")
        return f

    def start_install(self) -> None:
        target = os.path.normpath(self.target.get().strip())
        self.set_step(2)
        self.show_page(self.page_progress("Installing", f"{APP_NAME} is being installed to\n{target}"))
        args = (target, self.opt_desktop.get(), self.opt_start.get(), self.opt_sf.get())
        self._run(lambda rep: install(*args, rep), self.page_install_done)

    def page_install_done(self):
        self.set_step(3)
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._check_anim(f)
        self._title(f, "Installation complete",
                    f"{APP_NAME} is ready. On first launch, calibrate the board of your chess "
                    "program – after that you can start any time, even in the middle of a game.")
        self._nav("Finish", self.finish)
        self.btn_cancel.pack_forget()
        return f

    def finish(self) -> None:
        if self.mode == "install" and self.opt_launch.get():
            exe = os.path.join(os.path.normpath(self.target.get().strip()), APP_EXE)
            if os.path.exists(exe):
                subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True)
        self.close()

    # ---------- Pages: uninstall ----------
    def page_uninstall(self):
        self.set_step(0)
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._title(f, f"Remove {APP_NAME}", f"The program will be removed from\n{self.target.get()}")
        card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        card.pack(fill="x")
        ctk.CTkCheckBox(card, text="Keep settings and calibration", variable=self.opt_keep,
                        fg_color=GREEN_DARK, hover_color="#15803d", border_color="#4b5263",
                        font=ctk.CTkFont(size=13)).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkLabel(card, text=f"stored in {DATA_DIR}", text_color=MUTED, font=ctk.CTkFont(size=11)
                     ).pack(anchor="w", padx=46, pady=(0, 12))
        self._nav("Uninstall", self.start_uninstall, next_color="#dc2626")
        return f

    def start_uninstall(self) -> None:
        self.set_step(1)
        self.show_page(self.page_progress("Removing", "One moment …"))
        args = (os.path.normpath(self.target.get()), self.opt_keep.get())
        self._run(lambda rep: uninstall(*args, rep), self.page_uninstall_done)

    def page_uninstall_done(self):
        self.set_step(2)
        f = ctk.CTkFrame(self.host, fg_color=BG, corner_radius=0)
        self._check_anim(f)
        self._title(f, "Uninstall complete", f"{APP_NAME} has been removed. Thanks for trying it!")
        self._nav("Close", self.close)
        self.btn_cancel.pack_forget()
        return f

    # ---------- Background work ----------
    def _run(self, job, done_page) -> None:
        self.busy = True
        self.progress_shown = self.progress_target = 0.0

        def worker():
            try:
                job(lambda p, t: self.events.put(("p", p, t)))
                self.events.put(("ok",))
            except AppRunning as e:
                self.events.put(("retry", str(e)))
            except Exception as e:   # noqa: BLE001 - show it to the user
                self.events.put(("err", f"{type(e).__name__}: {e}"))
        self._done_page = done_page
        self._job = job
        threading.Thread(target=worker, daemon=True).start()
        self._pump()

    def _pump(self) -> None:
        last_text = None
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "p":
                    self.progress_target = max(self.progress_target, ev[1])
                    last_text = ev[2]
                elif ev[0] == "ok":
                    self.progress_target = 1.0
                    self._finish_when_full()
                    return
                elif ev[0] in ("retry", "err"):
                    self.busy = False
                    self.prog_text.configure(text=ev[1], text_color=AMBER if ev[0] == "retry" else RED)
                    self.bar.configure(progress_color=AMBER if ev[0] == "retry" else RED)
                    self.btn_next.configure(state="normal", text="Try again",
                                            command=lambda: self._retry())
                    return
        except queue.Empty:
            pass
        if last_text:
            self.prog_text.configure(text=last_text if len(last_text) < 60 else "…" + last_text[-58:])
        self._animate_bar()
        self.after(30, self._pump)

    def _animate_bar(self) -> None:
        self.progress_shown += (self.progress_target - self.progress_shown) * 0.18
        self.bar.set(self.progress_shown)
        self.prog_pct.configure(text=f"{int(self.progress_shown * 100 + 0.5)} %")
        # moving light streak below the bar
        c = self.shimmer
        w = max(1, c.winfo_width())
        x = (time.perf_counter() * 260) % (w + 160) - 80
        c.delete("all")
        for i in range(12):
            a = 1 - abs(i - 6) / 6
            col = "#%02x%02x%02x" % (int(15 + 19 * a), int(17 + 180 * a * 0.6), int(21 + 73 * a * 0.6))
            c.create_rectangle(x + i * 8, 2, x + i * 8 + 8, 4, fill=col, outline="")

    def _finish_when_full(self) -> None:
        self._animate_bar()
        if self.progress_shown < 0.995:
            self.after(16, self._finish_when_full)
            return
        self.bar.set(1)
        self.prog_pct.configure(text="100 %")
        self.busy = False
        self.finished_ok = True
        self.after(250, lambda: self.show_page(self._done_page()))

    def _retry(self) -> None:
        self.bar.configure(progress_color=GREEN)
        self.prog_text.configure(text_color=MUTED)
        self.btn_next.configure(state="disabled", text="Please wait …")
        self._run(self._job, self._done_page)

    def _check_anim(self, parent) -> None:
        """Green circle into which a check mark is drawn."""
        s = self.scale()
        size = int(72 * s)
        c = tk.Canvas(parent, width=size, height=size, highlightthickness=0, bg=BG)
        c.pack(anchor="w", pady=(0, 14))
        ring = c.create_arc(4 * s, 4 * s, size - 4 * s, size - 4 * s, start=90, extent=0, style="arc",
                            outline=GREEN, width=int(4 * s))
        pts = [(0.28, 0.52), (0.44, 0.67), (0.73, 0.36)]
        line = c.create_line(0, 0, 0, 0, fill=GREEN, width=int(5 * s), capstyle="round", joinstyle="round")

        def step(e):
            c.itemconfigure(ring, extent=-359.9 * min(1, e * 1.6))
            k = max(0.0, (e - 0.45) / 0.55)
            if k <= 0:
                return
            (x0, y0), (x1, y1), (x2, y2) = [(px * size, py * size) for px, py in pts]
            if k < 0.4:
                t = k / 0.4
                c.coords(line, x0, y0, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            else:
                t = (k - 0.4) / 0.6
                c.coords(line, x0, y0, x1, y1, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
        self._tween(900, step)

    # ---------- Closing ----------
    def on_cancel(self) -> None:
        if self.busy:
            return
        self.close()

    def close(self) -> None:
        def step(e):
            self.attributes("-alpha", 1 - e)
        self._tween(160, step, done=self.destroy)


# ---------------------------------------------------------------------------
def relaunch_from_temp(args: list[str]) -> bool:
    """The uninstaller cannot delete itself while it runs, so it starts a
    copy from %TEMP% and exits."""
    if not FROZEN:
        return False
    copy = os.path.join(tempfile.gettempdir(), f"ChessOverlay-Uninstall-{os.getpid()}.exe")
    shutil.copy2(sys.executable, copy)
    subprocess.Popen([copy, *args, "--from-temp", sys.executable], close_fds=True)
    return True


def schedule_self_delete() -> None:
    if FROZEN and "--from-temp" in sys.argv:
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 >nul & del /f /q "{sys.executable}"',
                         creationflags=NO_WINDOW, close_fds=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--dir")
    ap.add_argument("--from-temp")
    ap.add_argument("--no-shortcuts", action="store_true", help="only with --silent")
    a = ap.parse_args()
    uninstall_mode = a.uninstall or os.path.basename(sys.executable).lower() == UNINST_EXE.lower()

    if uninstall_mode:
        target = a.dir or read_install_dir() or (os.path.dirname(sys.executable) if FROZEN else DEFAULT_DIR)
        if not a.from_temp and relaunch_from_temp(["--uninstall", "--dir", target] + (["--silent"] if a.silent else [])):
            return 0
        if a.silent:
            try:
                uninstall(target, True, lambda p, t: None)
            except AppRunning:
                return 2
            finally:
                schedule_self_delete()
            return 0
        ctk.set_appearance_mode("dark")
        Wizard("uninstall", target).mainloop()
        schedule_self_delete()
        return 0

    if a.silent:
        sc = not a.no_shortcuts
        try:
            install(os.path.normpath(a.dir or DEFAULT_DIR), sc, sc, True, lambda p, t: None)
        except AppRunning:
            return 2
        return 0
    ctk.set_appearance_mode("dark")
    Wizard("install", a.dir).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
