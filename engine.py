"""Stockfish im Hintergrund-Thread, damit die Oberflaeche fluessig bleibt."""
from __future__ import annotations

import queue
import subprocess
import sys
import threading

import chess
import chess.engine


class EngineWorker:
    def __init__(self, path: str, think_time: float = 0.5, skill: int = 20) -> None:
        kwargs = {}
        if sys.platform == "win32":
            # kein schwarzes Konsolenfenster fuer stockfish.exe in der .exe-Version
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self.path = path
        self.engine = chess.engine.SimpleEngine.popen_uci(path, **kwargs)
        self.name = self.engine.id.get("name", "UCI-Engine")
        self.think_time = think_time
        self._skill_pending: int | None = skill
        self._jobs: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_skill(self, skill: int) -> None:
        self._skill_pending = skill   # wird vor der naechsten Analyse im Thread gesetzt

    def request(self, board: chess.Board) -> None:
        while True:   # alte, noch nicht bearbeitete Auftraege verwerfen
            try:
                self._jobs.get_nowait()
            except queue.Empty:
                break
        self._jobs.put(board.copy())

    def _run(self) -> None:
        while True:
            board = self._jobs.get()
            if board is None:
                return
            try:
                if self._skill_pending is not None:
                    if "Skill Level" in self.engine.options:
                        self.engine.configure({"Skill Level": int(self._skill_pending)})
                    self._skill_pending = None
                info = self.engine.analyse(board, chess.engine.Limit(time=self.think_time))
            except (chess.engine.EngineError, chess.engine.EngineTerminatedError):
                continue
            pv = info.get("pv")
            if pv:
                # PovScore: .pov(farbe) bzw. .white(); pv = Hauptvariante
                self.results.put((board.fen(), pv[0], info["score"], list(pv[:6])))

    def close(self) -> None:
        self._jobs.put(None)
        try:
            self.engine.quit()
        except Exception:
            pass
