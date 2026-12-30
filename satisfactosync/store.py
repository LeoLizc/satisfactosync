"""Archivos locales: carpeta de guardados del juego y almacén oculto de la app."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .errors import InvalidSave
from .journal import replace_with_retry
from .savefile import SaveHeader, read_header


@dataclass(frozen=True)
class LocalSave:
    path: Path
    sha256: str
    size: int
    mtime: float
    header: SaveHeader


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def copy_durable(src: Path, dst: Path) -> str:
    """Copia mediante un temporal; `dst` nunca queda a medias. Devuelve el SHA-256."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.{uuid.uuid4().hex[:8]}.part")
    h = hashlib.sha256()
    try:
        with open(src, "rb") as i, open(tmp, "wb") as o:
            while chunk := i.read(1 << 20):
                h.update(chunk)
                o.write(chunk)
            o.flush()
            os.fsync(o.fileno())
        replace_with_retry(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return h.hexdigest()


class SaveStore:
    """`save_dir` es SaveGames/<id de cuenta>; `backup_dir`, SaveGames/SaveGames_backup."""

    def __init__(self, save_dir: Path, vault: Path, backup_dir: Path | None = None,
                 keep_stashes: int = 5):
        self.save_dir = Path(save_dir)
        self.vault = Path(vault)
        self.backup_dir = Path(backup_dir) if backup_dir else None
        self.keep_stashes = keep_stashes
        self._cache: dict[tuple, LocalSave | None] = {}

    def _inspect(self, path: Path) -> LocalSave | None:
        """None si no es un guardado legible: esos archivos nunca se tocan."""
        try:
            st = path.stat()
            key = (str(path), st.st_size, st.st_mtime_ns)
            if key not in self._cache:
                try:
                    header = read_header(path)
                    self._cache[key] = LocalSave(path, sha256_of(path), st.st_size,
                                                 st.st_mtime, header)
                except InvalidSave:
                    self._cache[key] = None
            return self._cache[key]
        except OSError:
            return None  # el juego lo está escribiendo o acaba de rotarlo

    def _scan(self, folder: Path | None) -> list[LocalSave]:
        if not folder or not folder.is_dir():
            return []
        found = (self._inspect(p) for p in sorted(folder.rglob("*.sav")))
        return [s for s in found if s]

    def all_saves(self) -> list[LocalSave]:
        return self._scan(self.save_dir)

    def session_saves(self, session: str) -> list[LocalSave]:
        return [s for s in self.all_saves() if s.header.session_name == session]

    # --- almacén -------------------------------------------------------------
    def cached(self, world_id: str, sha: str) -> Path:
        return self.vault / world_id / "cache" / f"{sha}.sav"

    def has_cached(self, world_id: str, sha: str) -> bool:
        p = self.cached(world_id, sha)
        return p.exists() and sha256_of(p) == sha

    def trim_cache(self, world_id: str, keep: set[str]) -> None:
        for p in (self.vault / world_id / "cache").glob("*.sav"):
            if p.stem not in keep:
                try:
                    p.unlink()
                except OSError:
                    pass

    def snapshot(self, world_id: str, save: LocalSave) -> Path | None:
        """Copia inmutable para subir; None si el archivo cambió mientras tanto."""
        dst = self.cached(world_id, save.sha256)
        if self.has_cached(world_id, save.sha256):
            return dst
        try:
            sha = copy_durable(save.path, dst)
        except (FileNotFoundError, PermissionError):
            return None
        if sha != save.sha256:
            dst.unlink(missing_ok=True)
            return None
        return dst

    def place(self, world_id: str, sha: str, session: str, label: str) -> Path:
        """Pone una versión a la vista del juego."""
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", session).strip(" .") or "mundo"
        dst = self.save_dir / f"{safe}_{label}.sav"
        n = 1
        while dst.exists() and sha256_of(dst) != sha:  # nunca pisar otro archivo
            n += 1
            dst = self.save_dir / f"{safe}_{label}_{n}.sav"
        copy_durable(self.cached(world_id, sha), dst)
        return dst

    def hide(self, world_id: str, session: str, folder: str = "stash") -> list[LocalSave]:
        """Mueve al almacén los guardados de la sesión. Devuelve los que no pudo mover.

        `stash` se limpia solo; `aside` guarda progreso no publicado y no se borra nunca.
        """
        saves = self.session_saves(session)
        saves += [s for s in self._scan(self.backup_dir) if s.header.session_name == session]
        if not saves:
            return []
        root = self.vault / world_id / folder
        stash = root / f"{time.time_ns():020d}"
        failed = []
        for i, s in enumerate(saves):
            try:
                if copy_durable(s.path, stash / f"{i:03d}_{s.path.name}") != s.sha256:
                    raise OSError("el archivo cambió durante la copia")
                s.path.unlink()
            except OSError:
                failed.append(s)
        if folder == "stash":
            self._trim_stashes(root)
        return failed

    def _trim_stashes(self, root: Path) -> None:
        if not root.is_dir():
            return
        for old in sorted(p for p in root.iterdir() if p.is_dir())[:-self.keep_stashes]:
            shutil.rmtree(old, ignore_errors=True)
