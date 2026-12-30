"""Une motor, grupo y vigilancia, y ejecuta todo fuera del hilo de la ventana."""
from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config as cfg
from . import group as grp
from .backend import Backend, GitHubBackend
from .engine import Engine
from .errors import SyncError
from .journal import Journal
from .model import Lock, World
from .store import SaveStore
from .watcher import Watcher


@dataclass
class Snapshot:
    group: grp.Group
    worlds: list[tuple[World, Lock | None]]


class Service:
    """`events` recibe (tipo, dato); la ventana la vacía desde su propio hilo."""

    def __init__(self, config: cfg.Config, backend: Backend, *, game_running, launch_game,
                 data: Path | None = None, tick: float = 3, refresh: float = 60, **watcher_options):
        self.config, self.backend, self.launch_game = config, backend, launch_game
        self.game_running = game_running
        self.events: queue.Queue = queue.Queue()
        data = data or cfg.data_dir()
        saves = Path(config.save_dir)
        self.store = SaveStore(saves, data / "worlds", saves.parent / "SaveGames_backup")
        self.journal = Journal(data / "journal.json")
        self.engine = Engine(backend, self.store, self.journal, config.member_id, config.device)
        self.watcher = Watcher(self.engine, game_running, self._emit, **watcher_options)
        self.watching: set[str] = set()  # mundos de los que se pidió aviso al quedar libres
        self._tick, self._refresh_every = tick, refresh
        self._jobs: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=f, daemon=True)
                         for f in (self._watch, self._renew, self._work, self._poll)]

    def run(self) -> None:
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self._jobs.put(None)

    def _emit(self, kind: str, data: object = None) -> None:
        self.events.put((kind, data))

    # --- hilos ---------------------------------------------------------------------
    def _loop(self, fn, every: float) -> None:
        while not self._stop.is_set():
            try:
                fn()
            except Exception as e:  # un fallo no debe detener la vigilancia
                self._emit("problem", f"Error inesperado: {e!r}")
            self._stop.wait(every)

    def _watch(self) -> None:
        self._loop(self.watcher.tick, self._tick)

    def _renew(self) -> None:
        self._loop(self.watcher.renew_tick, self._tick)

    def _poll(self) -> None:
        self._loop(self.refresh, self._refresh_every)

    def _work(self) -> None:
        while (job := self._jobs.get()) is not None:
            fn, done, failed = job
            try:
                result = fn()
            except (SyncError, OSError) as e:
                self._emit("call", (failed, e))
            except Exception as e:
                self._emit("call", (failed, SyncError(f"Error inesperado: {e!r}")))
            else:
                self._emit("call", (done, result))

    def submit(self, fn: Callable, done: Callable, failed: Callable) -> None:
        """Ejecuta fn en segundo plano; done/failed se invocan en el hilo de la ventana."""
        self._jobs.put((fn, done, failed))

    # --- operaciones -------------------------------------------------------------------
    def refresh(self) -> None:
        try:
            group = grp.load_group(self.backend)
            grp.check_member(group, self.config.member_id)
            snap = Snapshot(group, self.engine.overview())
        except SyncError as e:
            self._emit("offline", e)
            return
        for w, lock in snap.worlds:
            if w.id in self.watching and not lock:
                self.watching.discard(w.id)
                self._emit("free", w)
        self._emit("snapshot", snap)

    def play(self, world_id: str, force: bool = False, offline: bool = False) -> Path:
        path = self.watcher.start(world_id, force=force, offline=offline)
        self.watching.discard(world_id)
        if not self.game_running():
            self.launch_game()
        return path

    def join(self, world_id: str) -> None:
        self.watching.add(world_id)
        if not self.game_running():
            self.launch_game()

    def local_sessions(self) -> dict[str, float]:
        """Sesiones locales que aún no son mundos del grupo, con su último guardado."""
        shared = {w.session_name for w, _ in self.engine.overview()}
        out: dict[str, float] = {}
        for s in self.store.all_saves():
            name = s.header.session_name
            if name not in shared:
                out[name] = max(out.get(name, 0), s.mtime)
        return out

    def invite(self, name: str, token: str, member_id: str | None = None) -> str:
        backend = self.make_backend(self.config.repo, token)
        member_id = grp.add_member(backend, name, member_id)
        return grp.Invite(self.config.repo, token, member_id).encode()

    def renew_access(self, code: str) -> None:
        """Sustituye el token sin perder la partida ni las subidas pendientes."""
        inv = grp.Invite.decode(code)
        if inv.repo != self.config.repo:
            raise SyncError("Ese código es de otro grupo")
        if inv.member_id != self.config.member_id:
            raise SyncError("Ese código es de otra persona; pide que renueven el tuyo")
        grp.check_member(grp.load_group(self.make_backend(inv.repo, inv.token)), inv.member_id)
        self.save_token(inv.repo, inv.token)
        self.backend.set_token(inv.token)

    @staticmethod
    def save_token(repo: str, token: str) -> None:
        from . import winutil
        winutil.save_token(repo, token)

    make_backend = staticmethod(GitHubBackend)
