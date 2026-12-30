"""Lectura de la cabecera de un .sav (https://satisfactory.wiki.gg/wiki/Save_files)."""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from .errors import InvalidSave

_MAX_STRING = 1 << 20


@dataclass(frozen=True)
class SaveHeader:
    header_version: int
    save_version: int
    build: int
    session_name: str
    play_seconds: int
    ticks: int  # .NET ticks
    modded: bool
    checksum_ok: bool


class _Reader:
    def __init__(self, f):
        self.f = f

    def raw(self, n: int) -> bytes:
        data = self.f.read(n)
        if len(data) != n:
            raise InvalidSave("Cabecera incompleta")
        return data

    def num(self, fmt: str) -> int:
        return struct.unpack("<" + fmt, self.raw(struct.calcsize("<" + fmt)))[0]

    def string(self) -> str:
        n = self.num("i")
        if n == 0:
            return ""
        if abs(n) > _MAX_STRING:
            raise InvalidSave("Cadena de longitud imposible")
        try:
            if n > 0:
                return self.raw(n)[:-1].decode("utf-8")
            return self.raw(-n * 2)[:-2].decode("utf-16-le")
        except UnicodeDecodeError as e:
            raise InvalidSave("Cadena ilegible") from e


def read_header(path: Path) -> SaveHeader:
    with open(path, "rb") as f:
        r = _Reader(f)
        header_version = r.num("I")
        if not 5 <= header_version <= 100:
            raise InvalidSave("No parece un guardado de Satisfactory")
        save_version, build = r.num("I"), r.num("I")
        if header_version >= 14:
            r.string()  # nombre del archivo
        r.string()  # mapa
        r.string()  # opciones del mapa
        session = r.string()
        played, ticks = r.num("I"), r.num("Q")
        modded = False
        checksum_ok = False
        # Lo que sigue varía más entre versiones y no es imprescindible.
        try:
            r.num("B")
            r.num("I")
            r.string()
            modded = r.num("I") != 0
            r.string()
            r.num("I")
            has_hash = r.num("I")
            expected = r.raw(16)
            r.num("I")
            if has_hash == 1:
                md5 = hashlib.md5()
                while chunk := f.read(1 << 20):
                    md5.update(chunk)
                checksum_ok = md5.digest() == expected
        except InvalidSave:
            pass
    if not session:
        raise InvalidSave("Guardado sin nombre de sesión")
    return SaveHeader(header_version, save_version, build, session, played,
                      ticks, modded, checksum_ok)
