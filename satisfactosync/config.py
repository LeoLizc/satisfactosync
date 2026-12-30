"""Configuración de este PC. Los tokens no se guardan aquí."""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .errors import SyncError
from .journal import replace_with_retry


def _home(variable: str) -> Path:
    if root := os.environ.get("SATISFACTOSYNC_HOME"):  # para pruebas
        return Path(root) / variable.lower()
    return Path(os.environ[variable]) / "SatisfactoSync"


def config_path() -> Path:
    return _home("APPDATA") / "config.json"


def data_dir() -> Path:
    return _home("LOCALAPPDATA")


def save_root() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "FactoryGame" / "Saved" / "SaveGames"


def account_dirs(root: Path | None = None) -> list[Path]:
    """Carpetas de cuenta, la usada más recientemente primero."""
    root = root or save_root()
    if not root.is_dir():
        return []
    skip = {"savegames_backup", "server", "common", "blueprints"}
    dirs = [p for p in root.iterdir() if p.is_dir() and p.name.lower() not in skip]
    return sorted(dirs, key=lambda p: max((f.stat().st_mtime for f in p.glob("*")),
                                          default=p.stat().st_mtime), reverse=True)


@dataclass
class Config:
    repo: str = ""
    member_id: str = ""
    save_dir: str = ""
    device: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def ready(self) -> bool:
        return bool(self.repo and self.member_id and self.save_dir)

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or config_path()
        if not path.exists():
            return cls()
        try:
            return cls(**json.loads(path.read_text("utf-8")))
        except (ValueError, TypeError) as e:
            raise SyncError(f"La configuración está dañada: {path}") from e

    def save(self, path: Path | None = None) -> None:
        path = path or config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), "utf-8")
        replace_with_retry(tmp, path)
