"""Motor: bloqueo con caducidad, relevo, publicación y recuperación.

Reglas que sostienen todo lo demás:
 1. El estado de un mundo solo cambia con escritura condicional (`_update`).
 2. El archivo se sube antes de publicar el estado que lo señala.
 3. Lo que se va a hacer se anota en el diario antes de hacerlo.
 4. Se publica solo si nadie más tiene el mundo y la versión actual es la que
    este PC tomó como base. En otro caso el guardado va a conflictos.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .backend import Backend, update_doc
from .errors import (CorruptDownload, DuplicateSession, LocalChanges, LockLost,
                     NotFound, RecoveryNeeded, RegressionNeedsConfirmation, SyncError, WorldArchived,
                     WorldBusy)
from .journal import Active, Journal, LocalWorld, Pending
from .model import Lock, Version, World
from .store import LocalSave, SaveStore, sha256_of

INDEX = "index.json"


@dataclass
class Result:
    outcome: str  # published | conflict | nothing | regressed | resumed
    version: int | None = None
    corrupt: list[Path] = field(default_factory=list)  # guardados dañados, puestos aparte
    not_hidden: list[Path] = field(default_factory=list)


class Engine:
    def __init__(self, backend: Backend, store: SaveStore, journal: Journal, member: str,
                 device: str, *, lock_ttl: float = 20 * 60, keep: int = 10,
                 settle_seconds: float = 5, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.time):
        self.backend, self.store, self.journal = backend, store, journal
        self.member, self.device = member, device
        self.lock_ttl, self.keep, self.settle_seconds = lock_ttl, keep, settle_seconds
        self.sleep, self.clock = sleep, clock
        self.mutex = threading.RLock()  # todo salvo renew(), que corre durante las subidas

    # --- estado compartido ---------------------------------------------------------
    @staticmethod
    def _path(world_id: str) -> str:
        return f"worlds/{world_id}.json"

    def _update_doc(self, path: str, mutate, load=lambda d: d, dump=lambda d: d, default=None):
        return update_doc(self.backend, path, mutate, load, dump, default, self.sleep)

    def _update(self, world_id: str, mutate) -> World:
        return self._update_doc(self._path(world_id), mutate, World.from_dict, World.to_dict)

    def get_world(self, world_id: str) -> World:
        return World.from_dict(self.backend.get_json(self._path(world_id)).data)

    def list_worlds(self) -> list[World]:
        try:
            ids = self.backend.get_json(INDEX).data["worlds"]
        except NotFound:
            return []
        return [self.get_world(i) for i in ids]

    def overview(self) -> list[tuple[World, Lock | None]]:
        """Mundos del grupo con su bloqueo, si está vigente."""
        try:
            ids = self.backend.get_json(INDEX).data["worlds"]
        except NotFound:
            return []
        out = []
        for i in ids:
            doc = self.backend.get_json(self._path(i))
            w = World.from_dict(doc.data)
            out.append((w, w.lock if w.lock and w.lock.expires_at > doc.server_time else None))
        return out

    def _foreign_lock(self, world: World, now: float) -> Lock | None:
        """Bloqueo vigente de otro PC. Uno propio sin diario se puede retomar."""
        k = world.lock
        return k if k and k.device != self.device and k.expires_at > now else None

    def _can_publish(self, world: World, a: Active, now: float) -> bool:
        # Lo publicado en esta misma partida es base válida aunque se perdiera la respuesta.
        base_ok = world.current.version == a.base_version or world.current.lock_id == a.lock_id
        return base_ok and not self._foreign_lock(world, now)

    def _my_lock(self, a: Active, now: float, old: Lock | None = None) -> Lock:
        same = old if old and old.id == a.lock_id else None
        return Lock(a.lock_id, self.member, self.device, same.acquired_at if same else now,
                    now + self.lock_ttl, same.session_id if same else "")

    # --- catálogo ----------------------------------------------------------------------
    def share_world(self, session_name: str, display_name: str) -> World:
        """Publica como v1 el guardado local más reciente de una sesión."""
        with self.mutex:
            self._require_idle()
            if any(w.session_name == session_name for w in self.list_worlds()):
                raise DuplicateSession(f"Ya hay un mundo compartido con la sesión «{session_name}»")
            save = self._newest(self.store.session_saves(session_name))
            if not save:
                raise NotFound(f"No hay guardados locales de «{session_name}»")
            world_id = uuid.uuid4().hex
            snap = self.store.snapshot(world_id, save)
            if not snap:
                raise SyncError("El guardado está cambiando; cierra la partida e inténtalo de nuevo")
            origin = uuid.uuid4().hex
            p = self._pending(save, snap, origin)
            self.backend.put_blob(p.asset, snap)
            now = self.backend.server_time()
            world = World(world_id, display_name, session_name, self.member,
                          history=[self._version(p, 1, origin, now, True)])
            world.log(now, self.member, "compartió el mundo")
            self.backend.put_json(self._path(world_id), world.to_dict(), None)
            known = [s.sha256 for s in self.store.session_saves(session_name)]
            self.journal.worlds[world_id] = LocalWorld(session_name, 1, p.sha256,
                                                       p.play_seconds, known)
            self.journal.save()

            def add(index, _now):
                if session_name in index["sessions"]:
                    if index["sessions"][session_name] == world_id:
                        return False
                    raise DuplicateSession(f"Ya hay un mundo compartido con la sesión «{session_name}»")
                index["sessions"][session_name] = world_id
                index["worlds"].append(world_id)

            # El mundo existe para el grupo solo cuando entra en el índice.
            try:
                self._update_doc(INDEX, add, default=lambda: {"worlds": [], "sessions": {}})
            except DuplicateSession:
                del self.journal.worlds[world_id]
                self.journal.save()
                raise
            self._hide(world_id, session_name)
            return world

    def rename_world(self, world_id: str, display_name: str) -> World:
        def m(w, now):
            w.display_name = display_name
            w.log(now, self.member, f"renombró el mundo a «{display_name}»")
        return self._update(world_id, m)

    def set_archived(self, world_id: str, archived: bool) -> World:
        def m(w, now):
            if archived and w.lock and w.lock.expires_at > now:
                raise WorldBusy(w.lock)
            w.archived = archived
            w.log(now, self.member, "archivó el mundo" if archived else "recuperó el mundo")
        return self._update(world_id, m)

    # --- jugar ---------------------------------------------------------------------------
    def _require_idle(self) -> None:
        if self.journal.active:
            raise RecoveryNeeded("Hay una partida anterior sin cerrar")

    def start(self, world_id: str, *, force: bool = False) -> Path:
        """Toma el mundo y lo deja listo para cargar. Devuelve el archivo que verá el juego.

        WorldBusy: alguien lo hostea. LocalChanges: resolver antes con resolve_local().
        """
        with self.mutex:
            self._require_idle()
            doc = self.backend.get_json(self._path(world_id))
            world = World.from_dict(doc.data)
            if world.archived:
                raise WorldArchived("El mundo está archivado")
            if (k := self._foreign_lock(world, doc.server_time)) and not force:
                raise WorldBusy(k)
            self._check_local(world)
            lock_id = uuid.uuid4().hex

            def take(w, now):
                if w.archived:
                    raise WorldArchived("El mundo está archivado")
                k = self._foreign_lock(w, now)
                if k and not force:
                    raise WorldBusy(k)
                self.journal.active = Active(
                    world_id, w.session_name, lock_id, "acquiring", w.current.version,
                    w.current.play_seconds, known=[w.current.sha256])
                self.journal.save()
                if k:
                    w.log(now, self.member, f"forzó el bloqueo de {k.member}")
                w.lock = self._my_lock(self.journal.active, now)

            try:
                world = self._update(world_id, take)
            except (WorldBusy, WorldArchived):
                self._clear_active()
                raise
            try:
                self._fetch(world, world.current)
                return self._place(world_id, world.session_name, world.current.sha256,
                                   world.current.version, world.current.play_seconds)
            except (SyncError, OSError):
                try:
                    self._abort()
                except (SyncError, OSError):
                    pass  # recover() lo liberará
                raise

    def start_offline(self, world_id: str) -> Path:
        """Juega la última copia local sin bloqueo; la interfaz debe advertir del riesgo."""
        with self.mutex:
            self._require_idle()
            lw = self.journal.worlds.get(world_id)
            if not lw or not self.store.has_cached(world_id, lw.base_sha256):
                raise NotFound("Este PC no tiene una copia del mundo")
            self._check_local_files(world_id, lw.session_name, {lw.base_sha256})
            self.journal.active = Active(world_id, lw.session_name, uuid.uuid4().hex, "acquiring",
                                         lw.base_version, lw.base_play_seconds,
                                         known=[lw.base_sha256])
            self.journal.save()
            return self._place(world_id, lw.session_name, lw.base_sha256, lw.base_version,
                               lw.base_play_seconds)

    def _fetch(self, world: World, v: Version) -> None:
        if self.store.has_cached(world.id, v.sha256):
            return
        dst = self.store.cached(world.id, v.sha256)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".part")
        try:
            for _ in range(2):
                self.backend.get_blob(v.asset, tmp)
                if sha256_of(tmp) == v.sha256:
                    tmp.replace(dst)
                    return
            raise CorruptDownload("La descarga no coincide con el archivo publicado")
        finally:
            tmp.unlink(missing_ok=True)

    def _place(self, world_id, session, sha, version, play_seconds) -> Path:
        path = self.store.place(world_id, sha, session, f"SYNC_v{version}")
        mine = [s for s in self.store.session_saves(session) if s.sha256 == sha]
        a = self.journal.active
        a.checksum_reliable = bool(mine) and mine[0].header.checksum_ok
        a.phase = "playing"
        lw = self.journal.worlds.get(world_id)
        self.journal.worlds[world_id] = LocalWorld(session, version, sha, play_seconds,
                                                   lw.known if lw else [])
        self.journal.save()
        return path

    # --- guardados hechos sin la app --------------------------------------------------------
    def _check_local(self, world: World) -> None:
        self._check_local_files(world.id, world.session_name,
                                {v.sha256 for v in world.history + world.conflicts})

    def _check_local_files(self, world_id: str, session: str, known: set[str]) -> None:
        if lw := self.journal.worlds.get(world_id):
            known = known | set(lw.known)
        saves = self.store.session_saves(session)
        if unknown := [s for s in saves if s.sha256 not in known]:
            raise LocalChanges(unknown)
        if saves:
            self._hide(world_id, session)

    def resolve_local(self, world_id: str, action: str) -> Result:
        """`publish`: tratarlos como progreso del grupo. `aside`: apartarlos sin borrarlos."""
        if action not in ("publish", "aside"):
            raise ValueError(action)
        with self.mutex:
            self._require_idle()
            world = self.get_world(world_id)
            session = world.session_name
            if action == "aside":
                return Result("nothing", not_hidden=self._hide(world_id, session, "aside"))
            lw = self.journal.worlds.get(world_id)
            known = {v.sha256 for v in world.history + world.conflicts} | set(lw.known if lw else [])
            save = self._newest([s for s in self.store.session_saves(session)
                                 if s.sha256 not in known])
            if not save:
                return Result("nothing", not_hidden=self._hide(world_id, session))
            snap = self.store.snapshot(world_id, save)
            if not snap:
                raise SyncError("El guardado está cambiando; cierra el juego e inténtalo de nuevo")
            # Sin versión de partida conocida (-1) siempre será un conflicto.
            a = Active(world_id, session, uuid.uuid4().hex, "uploading",
                       lw.base_version if lw else -1)
            a.pending = self._pending(save, snap, a.lock_id)
            self.journal.active = a
            self.journal.save()
            hidden = self._hide(world_id, session)
            result = self._complete()
            result.not_hidden = hidden
            return result

    def export_copy(self, world_id: str) -> Path:
        """Devuelve la versión actual a la carpeta del juego para usarla sin la app."""
        with self.mutex:
            self._require_idle()
            world = self.get_world(world_id)
            self._check_local(world)
            v = world.current
            self._fetch(world, v)
            lw = self.journal.worlds.get(world_id)
            self.journal.worlds[world_id] = LocalWorld(
                world.session_name, v.version, v.sha256, v.play_seconds, lw.known if lw else [])
            self.journal.save()
            return self.store.place(world_id, v.sha256, world.session_name, f"COPIA_v{v.version}")

    # --- durante la partida --------------------------------------------------------------------
    def renew(self) -> None:
        """Renueva el bloqueo. Se puede llamar desde otro hilo durante una subida."""
        a = self.journal.active
        if not a:
            return

        def m(w, now):
            if self.journal.active is not a or a.releasing:
                return False  # la partida se cerró mientras tanto
            if not self._can_publish(w, a, now):
                raise LockLost("Otra persona tomó el mundo")
            w.lock = self._my_lock(a, now, w.lock)

        self._update(a.world_id, m)

    def set_session_id(self, session_id: str) -> None:
        """Comparte el Session ID del juego para que los demás se unan."""
        a = self.journal.active
        if not a:
            return

        def m(w, _now):
            if not w.lock or w.lock.id != a.lock_id:
                raise LockLost("El mundo ya no está a tu nombre")
            w.lock.session_id = session_id
        self._update(a.world_id, m)

    def publish_progress(self) -> Result:
        """Sube el último autoguardado, si hay uno nuevo y ya terminó de escribirse."""
        with self.mutex:
            a = self.journal.active
            if not a or a.phase != "playing":
                return Result("nothing")
            save, _ = self._candidate(a)
            if not save or self.clock() - save.mtime < self.settle_seconds:
                return Result("nothing")
            if save.header.play_seconds < a.base_play_seconds:
                return Result("regressed")  # se preguntará al cerrar
            snap = self.store.snapshot(a.world_id, save)
            if not snap:
                return Result("nothing")
            a.pending = self._pending(save, snap, a.lock_id)
            self.journal.save()
            return self._upload(final=False)

    def finish(self, regression: str | None = None) -> Result:
        """Cierra la partida: guarda en el almacén, oculta, sube y libera.

        Si lanza NetworkError, el progreso está a salvo: reintentar con recover().
        `regression`: "publish" o "discard", tras RegressionNeedsConfirmation.
        """
        with self.mutex:
            a = self.journal.active
            if not a:
                return Result("nothing")
            corrupt: list[LocalSave] = []
            hidden: list[Path] = []
            if a.phase != "uploading":
                save, corrupt = self._candidate(a)
                folder = "stash"
                if save and save.header.play_seconds < a.base_play_seconds:
                    if regression is None:
                        raise RegressionNeedsConfirmation(a.base_play_seconds,
                                                          save.header.play_seconds)
                    if regression == "discard":
                        save, a.pending, folder = None, None, "aside"
                if save:
                    snap = self.store.snapshot(a.world_id, save)
                    if not snap:
                        raise SyncError("El guardado sigue cambiando; ¿está abierto el juego?")
                    a.pending = self._pending(save, snap, a.lock_id)
                a.phase = "uploading"
                self.journal.save()
                hidden = self._hide(a.world_id, a.session_name, "aside" if corrupt else folder)
            result = self._complete()
            result.corrupt = [s.path for s in corrupt]
            result.not_hidden = hidden
            return result

    def recover(self, game_running: bool) -> Result:
        """Retoma lo que quedara a medias. Llamar al abrir la app y tras un NetworkError."""
        with self.mutex:
            a = self.journal.active
            if not a:
                return Result("nothing")
            a.releasing = False
            if a.phase == "acquiring":
                # El juego se abre después de esta fase: que esté abierto no indica nada.
                if not self._candidate(a)[0]:
                    self._abort()
                    return Result("nothing")
                a.phase = "playing"
                self.journal.save()
            if a.phase == "playing" and game_running:
                self.renew()
                return Result("resumed")
            hidden = self._hide(a.world_id, a.session_name) if a.phase == "uploading" else None
            result = self.finish()
            if hidden:
                result.not_hidden = hidden
            return result

    # --- conflictos ------------------------------------------------------------------------------
    def resolve_conflict(self, world_id: str, asset: str, accept: bool) -> World:
        """Aceptar publica la rama como versión nueva; la línea anterior queda en el historial."""
        dropped: set[str] = set()

        def m(w, now):
            if w.lock and w.lock.expires_at > now:
                raise WorldBusy(w.lock)
            before = w.assets()
            v = next((c for c in w.conflicts if c.asset == asset), None)
            if not v:
                raise NotFound("Ese conflicto ya se resolvió")
            w.conflicts.remove(v)
            if accept:
                v.version, v.final = w.current.version + 1, True
                v.lock_id = uuid.uuid4().hex  # quien siga en esa partida ya no es la base
                w.history.append(v)
                w.prune(self.keep)
            w.log(now, self.member, ("aceptó" if accept else "descartó")
                  + f" la copia en conflicto de {v.member}")
            dropped.clear()
            dropped.update(before - w.assets())

        world = self._update(world_id, m)
        self._delete_blobs(dropped)
        return world

    # --- piezas internas ---------------------------------------------------------------------------
    @staticmethod
    def _newest(saves: list[LocalSave]) -> LocalSave | None:
        return max(saves, key=lambda s: (s.header.ticks, s.mtime), default=None)

    def _candidate(self, a: Active) -> tuple[LocalSave | None, list[LocalSave]]:
        """Guardado más nuevo de esta partida aún sin publicar, y los que están dañados.

        Al empezar, la carpeta no tenía guardados de la sesión: todo lo desconocido es de ahora.
        """
        lw = self.journal.worlds.get(a.world_id)
        known = set(a.known) | set(lw.known if lw else [])
        new = [s for s in self.store.session_saves(a.session_name)
               if s.sha256 not in known
               and (a.last_ticks is None or s.header.ticks > a.last_ticks)]
        # Solo se confía en el MD5 si dio correcto con el archivo que descargamos.
        bad = [s for s in new if a.checksum_reliable and not s.header.checksum_ok]
        return self._newest([s for s in new if s not in bad]), bad

    @staticmethod
    def _pending(save: LocalSave, snap: Path, lock_id: str) -> Pending:
        h = save.header
        # El nombre depende del contenido y la partida: reintentar no crea duplicados.
        return Pending(str(snap), save.sha256, save.size, f"{save.sha256[:24]}-{lock_id[:8]}.sav",
                       h.build, h.play_seconds, h.ticks, h.modded)

    def _version(self, p: Pending, number: int, lock_id: str, now: float, final: bool) -> Version:
        return Version(number, p.asset, p.sha256, p.size, p.build, p.play_seconds, p.ticks,
                       p.modded, self.member, self.device, lock_id, now, final)

    def _hide(self, world_id: str, session: str, folder: str = "stash") -> list[Path]:
        failed = self.store.hide(world_id, session, folder)
        lw = self.journal.worlds.get(world_id)
        known = [s.sha256 for s in failed]
        if lw and lw.known != known:
            lw.known = known  # los que siguen a la vista no son progreso nuevo
            self.journal.save()
        return [s.path for s in failed]

    def _clear_active(self) -> None:
        self.journal.active = None
        self.journal.save()

    def _delete_blobs(self, names: set[str]) -> None:
        for n in names:
            try:
                self.backend.delete_blob(n)
            except SyncError:
                pass  # un archivo huérfano no afecta a nadie

    def _abort(self) -> None:
        a = self.journal.active
        self._hide(a.world_id, a.session_name)
        self._release(a)
        self._clear_active()

    def _release(self, a: Active) -> None:
        def m(w, _now):
            if not w.lock or w.lock.id != a.lock_id:
                return False
            w.lock = None
        a.releasing = True  # impide que una renovación en curso vuelva a tomarlo
        try:
            self._update(a.world_id, m)
        except SyncError:
            a.releasing = False
            raise

    def _complete(self) -> Result:
        a = self.journal.active
        if a.pending:
            result = self._upload(final=True)
        else:
            self._release(a)
            result = Result("nothing")
        self._clear_active()
        if lw := self.journal.worlds.get(a.world_id):
            self.store.trim_cache(a.world_id, {lw.base_sha256})
        return result

    def _upload(self, final: bool) -> Result:
        a, p = self.journal.active, self.journal.active.pending
        self.backend.put_blob(p.asset, Path(p.path))
        dropped: set[str] = set()
        outcome = Result("conflict")

        def m(w, now):
            before = w.assets()
            mine = w.lock is not None and w.lock.id == a.lock_id
            # Ya publicado pero se perdió la respuesta; puede que otro haya seguido desde ahí.
            if done := next((v for v in w.history if v.asset == p.asset), None):
                outcome.outcome, outcome.version = "published", done.version
                if not final or (done.final and not mine):
                    return False
                done.final = True
                if mine:
                    w.lock = None
            elif self._can_publish(w, a, now):
                v = self._version(p, w.current.version + 1, a.lock_id, now, final)
                outcome.outcome, outcome.version = "published", v.version
                w.history.append(v)
                w.conflicts = [c for c in w.conflicts if c.lock_id != a.lock_id]
                w.prune(self.keep)
                w.lock = None if final else self._my_lock(a, now, w.lock)
            else:
                outcome.outcome, outcome.version = "conflict", None
                if any(c.asset == p.asset for c in w.conflicts) and not mine:
                    return False
                # Una sola copia en conflicto por partida: la más reciente.
                w.conflicts = [c for c in w.conflicts if c.lock_id != a.lock_id]
                w.conflicts.append(self._version(p, a.base_version, a.lock_id, now, final))
                if mine:
                    w.lock = None
            dropped.clear()
            dropped.update(before - w.assets())

        a.releasing = final
        try:
            self._update(a.world_id, m)
        except SyncError:
            a.releasing = False
            raise
        a.known.append(p.sha256)
        a.last_ticks, a.pending = p.ticks, None
        a.base_play_seconds = p.play_seconds
        if outcome.outcome == "published":
            a.base_version = outcome.version
            lw = self.journal.worlds.get(a.world_id)
            self.journal.worlds[a.world_id] = LocalWorld(
                a.session_name, outcome.version, p.sha256, p.play_seconds, lw.known if lw else [])
        self.journal.save()
        self.store.trim_cache(a.world_id, {p.sha256, self.journal.worlds[a.world_id].base_sha256}
                              if a.world_id in self.journal.worlds else {p.sha256})
        self._delete_blobs(dropped)
        return outcome
