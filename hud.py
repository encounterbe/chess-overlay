"""Kleines Status-Overlay (HUD): immer im Vordergrund, verschiebbar, halbtransparent.

Zeigt auf einen Blick, ob alles laeuft: Engine, Brett, Erkennung, Synchronisation,
Offline-Schutz - dazu den aktuellen Vorschlag mit Bewertungsbalken.
Gezeichnet wird komplett auf einem tk.Canvas (schnell, abgerundete Ecken ueber
eine Transparenzfarbe).
"""
from __future__ import annotations

import math
import time
import tkinter as tk

import anim
import winapi

W, H = 290, 268
KEY = "#010203"            # Transparenzfarbe fuer die runden Ecken
BG = "#12151b"
BORDER = "#2a303c"
TEXT = "#e5e7eb"
MUTED = "#8b93a7"
GREEN = "#22c55e"
AMBER = "#f59e0b"
RED = "#ef4444"
LEVEL_COLOR = {"ok": GREEN, "warn": AMBER, "bad": RED, "off": "#4b5263"}
LEVEL_ICON = {"ok": "✓", "warn": "!", "bad": "✕", "off": "–"}
STATE_COLOR = {"running": GREEN, "paused": AMBER, "desync": AMBER, "stopped": "#6b7280",
               "error": RED}
FONT = "Segoe UI"


def rounded_rect(c: tk.Canvas, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


class StatusHUD:
    def __init__(self, master, on_toggle, on_hide, on_moved, alpha: float = 0.94) -> None:
        self.master = master
        self.on_toggle, self.on_hide, self.on_moved = on_toggle, on_hide, on_moved
        self.alpha = alpha
        self.state = "stopped"
        self.visible = False
        self._best = None
        self._eval_frac = 0.5
        self._drag = None
        self._dragged = False

        win = tk.Toplevel(master)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-transparentcolor", KEY)
        win.attributes("-alpha", 0.0)
        win.configure(bg=KEY)
        c = tk.Canvas(win, width=W, height=H, bg=KEY, highlightthickness=0)
        c.pack()
        self.win, self.c = win, c
        self._build()
        win.update_idletasks()
        try:
            winapi.make_tool_window(winapi.top_level_hwnd(win))
        except Exception:
            pass

        # ganzes Fenster verschiebbar (die Buttons reagieren zusaetzlich auf Loslassen)
        c.bind("<ButtonPress-1>", self._drag_start)
        c.bind("<B1-Motion>", self._drag_move)
        c.bind("<ButtonRelease-1>", self._drag_end)
        self._pulse()

    # ---------- Aufbau ----------
    def _build(self) -> None:
        c = self.c
        rounded_rect(c, 1, 1, W - 1, H - 1, 18, fill=BORDER, outline="", tags="bg")
        rounded_rect(c, 2, 2, W - 2, H - 2, 17, fill=BG, outline="", tags="bg")
        c.create_text(16, 20, text="♞  Schach-Overlay", anchor="w", fill=TEXT,
                      font=(FONT, 10, "bold"), tags="title")
        self.dot = c.create_oval(0, 0, 0, 0, fill=STATE_COLOR["stopped"], outline="")
        self.state_txt = c.create_text(W - 68, 20, text="GESTOPPT", anchor="e", fill=MUTED,
                                       font=(FONT, 8, "bold"), tags="state")
        # Buttons rechts oben
        self.toggle_txt = self._button(W - 50, 20, "▶", "toggle", self.on_toggle)
        self._button(W - 24, 20, "✕", "hide", self.on_hide)
        c.create_line(14, 38, W - 14, 38, fill=BORDER)

        # bester Zug + Bewertung
        c.create_text(16, 52, text="BESTER ZUG", anchor="w", fill=MUTED, font=(FONT, 7, "bold"))
        self.best_txt = c.create_text(16, 76, text="—", anchor="w", fill=GREEN,
                                      font=(FONT, 20, "bold"))
        self.eval_txt = c.create_text(W - 16, 76, text="", anchor="e", fill=TEXT,
                                      font=(FONT, 11, "bold"))
        self.turn_txt = c.create_text(16, 100, text="", anchor="w", fill=MUTED, font=(FONT, 8))
        rounded_rect(c, 16, 110, W - 16, 118, 4, fill="#0b0d11", outline="#2f3542")
        self.eval_fill = rounded_rect(c, 16, 110, W // 2, 118, 4, fill="#e5e7eb", outline="")
        c.create_line(W // 2, 108, W // 2, 120, fill="#4b5263")

        # Status-Checks
        self.check_items = []
        for i in range(6):
            y = 138 + i * 19
            icon_bg = c.create_oval(16, y - 7, 30, y + 7, fill=LEVEL_COLOR["off"], outline="")
            icon = c.create_text(23, y, text="–", fill=BG, font=(FONT, 7, "bold"))
            label = c.create_text(38, y, text="", anchor="w", fill=TEXT, font=(FONT, 9))
            detail = c.create_text(W - 16, y, text="", anchor="e", fill=MUTED, font=(FONT, 8))
            self.check_items.append((icon_bg, icon, label, detail))
        self.footer = c.create_text(W // 2, H - 12, text="", fill="#5b6375", font=(FONT, 7))

    def _button(self, x, y, text, tag, cmd) -> int:
        c = self.c
        bg = c.create_oval(x - 10, y - 10, x + 10, y + 10, fill=BG, outline="", tags=tag)
        txt = c.create_text(x, y, text=text, fill=MUTED, font=(FONT, 9), tags=tag)
        c.tag_bind(tag, "<Enter>", lambda e: c.itemconfigure(bg, fill="#232833"))
        c.tag_bind(tag, "<Leave>", lambda e: c.itemconfigure(bg, fill=BG))
        c.tag_bind(tag, "<ButtonRelease-1>", lambda e: None if self._dragged else cmd())
        return txt

    # ---------- Sichtbarkeit ----------
    def show(self, x: int, y: int) -> None:
        self.win.geometry(f"{W}x{H}+{int(x)}+{int(y)}")
        if self.visible:
            return
        self.visible = True
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        start = float(self.win.attributes("-alpha"))
        anim.tween(self.win, "hud-alpha", 260,
                   lambda e: self.win.attributes("-alpha", anim.lerp(start, self.alpha, e)))
        # kleiner "Slide" von unten
        anim.tween(self.win, "hud-slide", 320,
                   lambda e: self.win.geometry(f"+{int(x)}+{int(y + 14 * (1 - e))}"),
                   ease=anim.ease_out_back)

    def hide(self) -> None:
        if not self.visible:
            return
        self.visible = False
        start = float(self.win.attributes("-alpha"))
        anim.cancel(self.win, "hud-slide")
        anim.tween(self.win, "hud-alpha", 180,
                   lambda e: self.win.attributes("-alpha", anim.lerp(start, 0.0, e)),
                   done=self.win.withdraw)

    def position(self) -> tuple[int, int]:
        return self.win.winfo_x(), self.win.winfo_y()

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass

    # ---------- Verschieben ----------
    def _drag_start(self, e) -> None:
        self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())
        self._dragged = False

    def _drag_move(self, e) -> None:
        if self._drag:
            self._dragged = True
            self.win.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _drag_end(self, e) -> None:
        if self._drag:
            self._drag = None
            if self._dragged:
                self.on_moved(*self.position())

    def move_to(self, x: int, y: int) -> None:
        x0, y0 = self.position()
        anim.tween(self.win, "hud-move", 260,
                   lambda e: self.win.geometry(f"+{int(anim.lerp(x0, x, e))}+{int(anim.lerp(y0, y, e))}"))

    # ---------- Inhalt ----------
    def update(self, state: str, state_text: str, best: str | None, eval_text: str,
               eval_frac: float, turn_text: str, checks, footer: str) -> None:
        if not self.visible:
            self.state = state
            return
        c = self.c
        self.state = state
        col = STATE_COLOR.get(state, MUTED)
        c.itemconfigure(self.state_txt, text=state_text.upper(), fill=col)
        c.itemconfigure(self.toggle_txt, text="▶" if state == "stopped" else "■",
                        fill=GREEN if state == "stopped" else MUTED)

        best = best or "—"
        if best != self._best:
            self._best = best
            c.itemconfigure(self.best_txt, text=best)
            if best != "—":   # neuer Vorschlag: von unten einblenden
                anim.tween(c, "hud-best", 300, lambda e: (
                    c.coords(self.best_txt, 16, 76 + 10 * (1 - e)),
                    c.itemconfigure(self.best_txt, fill=anim.lerp_color(BG, GREEN, e))))
            else:
                c.itemconfigure(self.best_txt, fill=MUTED)
        c.itemconfigure(self.eval_txt, text=eval_text)
        c.itemconfigure(self.turn_txt, text=turn_text)

        if abs(eval_frac - self._eval_frac) > 0.002:
            f0 = self._eval_frac
            self._eval_frac = eval_frac

            def step(e):
                x = 16 + (W - 32) * anim.lerp(f0, eval_frac, e)
                r, x0, y0, y1 = 4, 16, 110, 118
                x = max(x, x0 + 2 * r)
                pts = [x0 + r, y0, x - r, y0, x, y0, x, y0 + r, x, y1 - r, x, y1,
                       x - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
                c.coords(self.eval_fill, *pts)
            anim.tween(c, "hud-eval", 400, step)

        for i, items in enumerate(self.check_items):
            icon_bg, icon, label, detail = items
            if i < len(checks):
                name, level, info = checks[i]
                c.itemconfigure(icon_bg, fill=LEVEL_COLOR.get(level, MUTED), state="normal")
                c.itemconfigure(icon, text=LEVEL_ICON.get(level, "?"), state="normal")
                c.itemconfigure(label, text=name, state="normal")
                c.itemconfigure(detail, text=info, fill=LEVEL_COLOR[level] if level in ("warn", "bad")
                                else MUTED, state="normal")
            else:
                for it in items:
                    c.itemconfigure(it, state="hidden")
        c.itemconfigure(self.footer, text=footer)

    def _pulse(self) -> None:
        """Statuspunkt pulsiert, solange das Programm laeuft."""
        try:
            t = time.perf_counter()
            col = STATE_COLOR.get(self.state, MUTED)
            if self.state in ("running", "desync", "paused"):
                k = 0.5 + 0.5 * math.sin(t * (5 if self.state != "running" else 3))
                r = 4 + 1.6 * k
                fill = anim.lerp_color(BG, col, 0.45 + 0.55 * k)
            else:
                r, fill = 4, col
            cx, cy = W - 78 - self._state_width(), 20
            self.c.coords(self.dot, cx - r, cy - r, cx + r, cy + r)
            self.c.itemconfigure(self.dot, fill=fill)
            self.win.after(50, self._pulse)
        except tk.TclError:
            pass

    def _state_width(self) -> int:
        bbox = self.c.bbox(self.state_txt)
        return (bbox[2] - bbox[0]) if bbox else 50
