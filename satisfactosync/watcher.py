"""Sigue la partida: renueva el bloqueo, sube autoguardados y cierra al salir del juego.

No usa hilos ni ventanas: la app llama a tick() y renew_tick() cada pocos segundos.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from .engine import Engine, Result
from .errors import AuthError, LockLost, RegressionNeedsConfirmation, SyncError


class Watcher:
    def __init__(self, engine: Engine, game_running: Callable[[], bool],
                 emit: Callable[[str, object], None], *, clock: Callable[[], float] = time.monotonic,
                 renew_every: float = 300, publish_every: float = 300, retry: float = 30,
                 close_grace: float = 60, launch_timeout: float = 600):
        self.engine, self.game_running, self.emit, self.clock = engine, game_running, emit, clock
        self.renew_every, self.publish_every, self.retry = renew_every, publish_every, retry
        self.close_grace, self.launch_timeout = close_grace, launch_timeout
        self._reset()
        if engine.journal.active:  # quedó una partida a medias
            self.seen, self.gone_since = True, float("-inf")
            self.next_renew = float("-inf")

    def _reset(self) -> None:
        now = self.clock()
        self.started = now
        self.seen = False  # se ha visto el juego abierto en esta partida
        self.gone_since: float | None = None
        self.next_renew = now + self.renew_every
        self.next_publish = now + self.retry
        self.next_close = float("-inf")
        self.lost = False
        self.awaiting_answer = False
        self._last_problem = ""

    # --- acciones del usuario --------------------------------------------------------
    def start(self, world_id: str, *, force: bool = False, offline: bool = False) -> Path:
        # Sin el mutex, tick() podría tomar un inicio a medias por una partida interrumpida.
        with self.engine.mutex:
            path = (self.engine.start_offline(world_id) if offline
                    else self.engine.start(world_id, force=force))
            self._reset()
            return path

    def close_now(self) -> None:
        """El usuario indica que terminó, sin esperar el margen por reinicio."""
        if self.game_running():
            raise SyncError("Cierra Satisfactory antes de terminar la partida")
        with self.engine.mutex:
            if self.engine.journal.active and not self.awaiting_answer:
                self._close()

    def answer_regression(self, publish: bool) -> None:
        with self.engine.mutex:
            if self.engine.journal.active:
                self._close("publish" if publish else "discard")

    # --- ciclos ------------------------------------------------------------------------
    def tick(self) -> None:
        if self.engine.journal.active:
            with self.engine.mutex:
                self._tick()

    def _tick(self) -> None:
        a = self.engine.journal.active
        if not a or self.awaiting_answer:
            return
        now = self.clock()
        if a.phase != "playing":
            if now >= self.next_close:
                self._close()
            return
        if self.game_running():
            self.seen, self.gone_since = True, None
            if now >= self.next_publish:
                self._publish(now)
        elif not self.seen:
            if now - self.started >= self.launch_timeout:
                self.emit("notice", "El juego no llegó a abrirse; se liberó el mundo")
                self._close()
        else:
            if self.gone_since is None:
                self.gone_since = now
                self.emit("closing", self.close_grace)
            if now - self.gone_since >= self.close_grace and now >= self.next_close:
                self._close()

    def renew_tick(self) -> None:
        """Se llama desde otro hilo para no caducar durante una subida larga."""
        now = self.clock()
        if not self.engine.journal.active or now < self.next_renew:
            return
        self.next_renew = now + self.renew_every
        try:
            self.engine.renew()
        except LockLost:
            if not self.lost:
                self.lost = True
                self.emit("lock_lost", None)
        except SyncError as e:
            self.next_renew = now + self.retry
            self._problem(e)
        else:
            self._last_problem = ""
            if self.lost:
                self.lost = False
                self.emit("lock_back", None)

    # --- interno ----------------------------------------------------------------------------
    def _problem(self, e: Exception) -> None:
        kind = "auth" if isinstance(e, AuthError) else "problem"
        if str(e) != self._last_problem:  # no repetir el mismo aviso cada 30 s
            self._last_problem = str(e)
            self.emit(kind, str(e))

    def _publish(self, now: float) -> None:
        self.next_publish = now + self.retry
        try:
            r = self.engine.publish_progress()
        except (SyncError, OSError) as e:
            self._problem(e)
            return
        if r.outcome in ("published", "conflict"):
            self.next_publish = self.clock() + self.publish_every
            self._last_problem = ""
            self.emit("progress", r)

    def _close(self, regression: str | None = None) -> None:
        try:
            r: Result = (self.engine.finish(regression) if regression
                         else self.engine.recover(False))
        except RegressionNeedsConfirmation as e:
            self.awaiting_answer = True
            self.emit("regression", (e.base_seconds, e.new_seconds))
        except (SyncError, OSError) as e:
            self.awaiting_answer = False
            self.next_close = self.clock() + self.retry
            self._problem(e)
        else:
            self._reset()
            self.emit("finished", r)
