"""Estado compartido de un mundo (worlds/<id>.json)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Version:
    version: int  # en un conflicto: versión de la que partió
    asset: str
    sha256: str
    size: int
    build: int
    play_seconds: int
    ticks: int
    modded: bool
    member: str
    device: str
    lock_id: str  # partida en la que se creó
    saved_at: float  # hora del servidor
    final: bool = False


@dataclass
class Lock:
    id: str
    member: str
    device: str
    acquired_at: float
    expires_at: float
    session_id: str = ""


@dataclass
class World:
    id: str
    display_name: str
    session_name: str
    shared_by: str
    archived: bool = False
    lock: Lock | None = None
    history: list[Version] = field(default_factory=list)  # la última es la actual
    conflicts: list[Version] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    @property
    def current(self) -> Version:
        return self.history[-1]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "World":
        d = dict(d)
        d["lock"] = Lock(**d["lock"]) if d.get("lock") else None
        d["history"] = [Version(**v) for v in d["history"]]
        d["conflicts"] = [Version(**v) for v in d["conflicts"]]
        return cls(**d)

    def assets(self) -> set[str]:
        return {v.asset for v in self.history + self.conflicts}

    def log(self, now: float, member: str, action: str) -> None:
        self.events = (self.events + [{"at": now, "member": member, "action": action}])[-50:]

    def prune(self, keep: int) -> None:
        """Conserva las últimas `keep` versiones y la final de las últimas `keep` partidas."""
        retained = {v.version for v in self.history[-keep:]}
        sessions: set[str] = set()
        for v in reversed(self.history):
            if v.lock_id not in sessions and len(sessions) < keep:
                sessions.add(v.lock_id)
                retained.add(v.version)
        self.history = [v for v in self.history if v.version in retained]
