"""Windows-spezifische Hilfsfunktionen (ctypes)."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WDA_EXCLUDEFROMCAPTURE = 0x11
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetParent.restype = wintypes.HWND


def enable_dpi_awareness() -> None:
    """Sorgt dafuer, dass Bildschirmaufnahme und Fensterkoordinaten in echten Pixeln rechnen."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def virtual_screen() -> tuple[int, int, int, int]:
    """(x, y, breite, hoehe) ueber alle Monitore."""
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


def top_level_hwnd(tk_widget) -> int:
    hwnd = user32.GetParent(tk_widget.winfo_id())
    return hwnd or tk_widget.winfo_id()


def make_click_through(hwnd: int) -> None:
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                          style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW)


def make_tool_window(hwnd: int) -> None:
    """Kein Taskleisten-Eintrag (fuer das kleine Status-Overlay)."""
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW)


def exclude_from_capture(hwnd: int) -> bool:
    """Das Overlay taucht dadurch nicht in der eigenen Bildschirmaufnahme auf
    (Windows 10 2004+). Sonst wuerde das Gruen die Erkennung stoeren."""
    return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))


# ---------------------------------------------------------------------------
# Offline-Schutz: Hinweise nur fuer lokale Programme, nicht fuer Browser /
# Online-Schachseiten. So bleibt das Projekt ein Offline-Lernwerkzeug.
# ---------------------------------------------------------------------------
BLOCKED_PROCESSES = {
    "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "vivaldi.exe", "iexplore.exe", "arc.exe", "chromium.exe", "librewolf.exe",
    "waterfox.exe", "yandex.exe", "chess.com.exe",
}
BLOCKED_TITLE_PARTS = ("lichess", "chess24", "chesskid", "playok",
                       "chesstempo", "schach.de", "playchess")


def _window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _process_name(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def _is_cloaked(hwnd: int) -> bool:
    cloaked = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked),
                                                   ctypes.sizeof(cloaked))
    except Exception:
        return False
    return cloaked.value != 0


def window_at(x: int, y: int) -> tuple[str, str]:
    """(Prozessname, Fenstertitel) des obersten fremden Fensters an Punkt (x, y)."""
    own_pid = os.getpid()
    found: list[tuple[str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or _is_cloaked(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own_pid:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
            found.append((_process_name(pid.value), _window_title(hwnd)))
            return False   # EnumWindows liefert in Z-Reihenfolge -> erster Treffer ist oben
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else ("", "")


def online_block_reason(x: int, y: int) -> str | None:
    proc, title = window_at(x, y)
    if proc in BLOCKED_PROCESSES:
        return f"Browser erkannt ({proc})"
    low = title.lower()
    for part in BLOCKED_TITLE_PARTS:
        if part in low:
            return f"Online-Schachseite erkannt ({part})"
    return None
