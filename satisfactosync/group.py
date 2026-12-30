"""Personas del grupo (group.json) e invitaciones."""
from __future__ import annotations

import base64
import binascii
import json
import uuid
import zlib
from dataclasses import dataclass

from .backend import Backend, update_doc
from .errors import AuthError, NotFound, SyncError

GROUP = "group.json"
_PREFIX = "SSYNC1"


@dataclass(frozen=True)
class Invite:
    repo: str
    token: str
    member_id: str

    def encode(self) -> str:
        raw = json.dumps([self.repo, self.token, self.member_id]).encode()
        return f"{_PREFIX}.{base64.urlsafe_b64encode(raw).decode().rstrip('=')}.{zlib.crc32(raw):08x}"

    @classmethod
    def decode(cls, code: str) -> "Invite":
        try:
            prefix, body, crc = "".join(code.split()).split(".")
            raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            if prefix != _PREFIX or int(crc, 16) != zlib.crc32(raw):
                raise ValueError
            return cls(*json.loads(raw))
        except (ValueError, TypeError, binascii.Error):
            raise SyncError("El código de invitación está incompleto o mal copiado") from None


@dataclass
class Group:
    name: str
    admin: str
    members: dict[str, dict]

    def name_of(self, member_id: str) -> str:
        return self.members.get(member_id, {}).get("name", "Alguien")


def load_group(backend: Backend) -> Group:
    d = backend.get_json(GROUP).data
    return Group(d["name"], d["admin"], d["members"])


def _clean(name: str, members: dict, ignore: str = "") -> str:
    name = " ".join(name.split())[:40]
    if not name:
        raise SyncError("Escribe un nombre")
    if any(m["name"].casefold() == name.casefold() for i, m in members.items()
           if i != ignore and m["active"]):
        raise SyncError(f"Ya hay alguien llamado «{name}» en el grupo")
    return name


def create_group(backend: Backend, name: str, admin_name: str) -> str:
    """Crea el grupo en un repo vacío y devuelve el id del administrador."""
    if hasattr(backend, "is_private") and not backend.is_private():
        raise SyncError("El repositorio es público: cualquiera podría ver los mundos. Hazlo privado")
    try:
        backend.get_json(GROUP)
    except NotFound:
        pass
    else:
        raise SyncError("Ese repositorio ya tiene un grupo; entra con una invitación")
    admin = uuid.uuid4().hex
    backend.put_json(GROUP, {
        "format": 1, "name": " ".join(name.split()) or "Mi grupo", "admin": admin,
        "members": {admin: {"name": _clean(admin_name, {}), "active": True}}}, None)
    return admin


def add_member(member_backend: Backend, name: str, member_id: str | None = None) -> str:
    """Añade o reactiva a alguien usando SU token: así se comprueba que puede escribir."""
    member_id = member_id or uuid.uuid4().hex

    def m(d, _now):
        d["members"][member_id] = {"name": _clean(name, d["members"], member_id), "active": True,
                                   "check": uuid.uuid4().hex[:8]}
    update_doc(member_backend, GROUP, m)
    return member_id


def edit_member(backend: Backend, member_id: str, *, name: str | None = None,
                active: bool | None = None) -> None:
    def m(d, _now):
        person = d["members"][member_id]
        if name is not None:
            person["name"] = _clean(name, d["members"], member_id)
        if active is not None:
            if member_id == d["admin"] and not active:
                raise SyncError("El administrador no se puede desactivar")
            person["active"] = active
    update_doc(backend, GROUP, m)


def check_member(group: Group, member_id: str) -> None:
    if not group.members.get(member_id, {}).get("active"):
        raise AuthError("Ya no formas parte de este grupo; pide una invitación nueva")
