"""Kleine Animationshilfen fuer tkinter (ohne Zusatzpakete).

tween() ruft eine Funktion mit t = 0..1 auf, verteilt ueber `ms` Millisekunden
(ca. 60 Bilder pro Sekunde). Laeuft fuer denselben Schluessel schon eine
Animation, wird sie abgebrochen - so ueberlagern sich keine Animationen.
"""
from __future__ import annotations

import math
import time

FRAME_MS = 16
_running: dict[str, str] = {}   # Schluessel -> after-id


def ease_out_cubic(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * t)


def ease_out_back(t: float) -> float:
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def lerp_color(a: str, b: str, t: float) -> str:
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return "#%02x%02x%02x" % (round(lerp(ra, rb, t)), round(lerp(ga, gb, t)),
                              round(lerp(ba, bb, t)))


def cancel(widget, key: str) -> None:
    aid = _running.pop(key, None)
    if aid is not None:
        try:
            widget.after_cancel(aid)
        except Exception:
            pass


def tween(widget, key: str, ms: int, step, ease=ease_out_cubic, done=None) -> None:
    """step(e) wird mit dem geglaetteten Fortschritt e aufgerufen."""
    cancel(widget, key)
    t0 = time.perf_counter()

    def frame():
        t = min(1.0, (time.perf_counter() - t0) * 1000 / ms)
        try:
            step(ease(t))
        except Exception:      # Widget wurde inzwischen zerstoert
            _running.pop(key, None)
            return
        if t < 1.0:
            _running[key] = widget.after(FRAME_MS, frame)
        else:
            _running.pop(key, None)
            if done:
                done()

    frame()
