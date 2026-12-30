"""Diario local: permite retomar una partida tras cualquier corte."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .errors import SyncError


@dataclass
class Pending:
    path: str
    sha256: str
    size: int
    asset: str
    build: int
    play_seconds: int
    ticks: int
    modded: bool


@dataclass
class Active:
    world_id: str
    session_name: str
    lock_id: str
    phase: str  # acquiring | playing | uploading
    base_version: int
    base_play_seconds: int = 0
    last_ticks: int | None = None  # último guardado publicado en esta partida
    checksum_reliable: bool = False
    known: list[str] = field(default_factory=list)
    pending: Pending | None = None
    releasing: bool = False


@dataclass
class LocalWorld:
    session_name: str
    base_version: int
    base_sha256: str
    base_play_seconds: int = 0
    known: list[str] = field(default_factory=list)


def replace_with_retry(src: Path, dst: Path) -> None:
    """os.replace; en Windows un antivirus puede retener el archivo un instante."""
    for attempt in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._mutex = threading.RLock()
        self.active: Active | None = None
        self.worlds: dict[str, LocalWorld] = {}
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text("utf-8"))
                if a := d["active"]:
                    a["pending"] = Pending(**a["pending"]) if a["pending"] else None
                    self.active = Active(**a)
                self.worlds = {k: LocalWorld(**v) for k, v in d["worlds"].items()}
            except (ValueError, KeyError, TypeError) as e:
                raise SyncError(f"El diario local está dañado: {self.path}") from e

    def save(self) -> None:
        with self._mutex:
            data = {
                "active": asdict(self.active) if self.active else None,
                "worlds": {k: asdict(v) for k, v in self.worlds.items()},
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(tmp, self.path)
