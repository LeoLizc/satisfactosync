"""Almacenamiento compartido. El motor solo depende de estas operaciones."""
from __future__ import annotations

import base64
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any, Protocol

from .errors import AuthError, NetworkError, NotFound, SyncError, WriteConflict


@dataclass
class Document:
    data: Any
    token: str  # identifica la versión leída
    server_time: float


class Backend(Protocol):
    def get_json(self, path: str) -> Document: ...

    def put_json(self, path: str, data: Any, token: str | None) -> None:
        """Escribe solo si el documento sigue en `token` (None: no debe existir)."""

    def put_blob(self, name: str, src: Path) -> None:
        """Repetible: subir de nuevo el mismo nombre no es un error."""

    def get_blob(self, name: str, dst: Path) -> None: ...

    def delete_blob(self, name: str) -> None: ...

    def server_time(self) -> float: ...


def update_doc(backend: Backend, path: str, mutate, load=lambda d: d, dump=lambda d: d,
               default=None, sleep=time.sleep):
    """Leer, cambiar y escribir solo si nadie escribió entre medias.

    `mutate(obj, hora_servidor)` puede ejecutarse varias veces; False evita escribir.
    """
    for attempt in range(12):
        try:
            doc = backend.get_json(path)
            obj, token, now = load(doc.data), doc.token, doc.server_time
        except NotFound:
            if default is None:
                raise
            obj, token, now = default(), None, backend.server_time()
        if mutate(obj, now) is False:
            return obj
        try:
            backend.put_json(path, dump(obj), token)
            return obj
        except WriteConflict:
            sleep(random.uniform(0.05, 0.3) * (attempt + 1))
    raise NetworkError("Demasiados cambios simultáneos; inténtalo de nuevo")


class GitHubBackend:
    """Repo privado: JSON con la API de contenidos y .sav como assets de un release."""

    TAG = "saves"

    def __init__(self, repo: str, token: str, api: str = "https://api.github.com",
                 timeout: float = 60):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("El repo debe tener la forma dueño/nombre")
        self.api = f"{api.rstrip('/')}/repos/{repo}"
        self._token = token
        self.timeout = timeout
        self._release: dict | None = None

    # --- HTTP ------------------------------------------------------------------
    def _open(self, method: str, url: str, data=None, headers=None):
        req = urllib.request.Request(url, data=data, method=method)
        for k, v in {"Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "save-sync-client", **(headers or {})}.items():
            req.add_header(k, v)
        # "unredirected": el token no se reenvía al servidor de descargas.
        req.add_unredirected_header("Authorization", f"Bearer {self._token}")
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            with e:
                try:
                    msg = json.loads(e.read()).get("message", "")
                except (ValueError, OSError, HTTPException, AttributeError):
                    msg = ""
                h = e.headers
            limited = e.code == 429 or (e.code == 403 and (
                h.get("X-RateLimit-Remaining") == "0" or h.get("Retry-After")
                or "rate limit" in msg.lower()))
            if e.code >= 500 or e.code == 408 or limited:
                raise NetworkError(f"GitHub respondió {e.code}: {msg}") from None
            if e.code in (401, 403):
                raise AuthError(f"GitHub rechazó el acceso ({e.code}): {msg}") from None
            if e.code == 404:
                raise NotFound(f"No existe o no hay acceso: {method}") from None
            if e.code == 409:
                raise WriteConflict(msg) from None
            err = SyncError(f"GitHub respondió {e.code}: {msg}")
            err.status = e.code
            raise err from None
        except (OSError, HTTPException) as e:
            raise NetworkError(f"Sin conexión con GitHub: {e}") from e

    def _json(self, method: str, url: str, body=None) -> tuple[Any, float]:
        data = json.dumps(body).encode() if body is not None else None
        with self._open(method, url, data, {"Content-Type": "application/json"} if data else None) as r:
            try:
                raw = r.read()
                return (json.loads(raw) if raw else None), self._date(r)
            except (OSError, HTTPException, ValueError) as e:
                raise NetworkError(f"Respuesta incompleta de GitHub: {e}") from e

    @staticmethod
    def _date(response) -> float:
        try:
            return parsedate_to_datetime(response.headers["Date"]).timestamp()
        except (TypeError, ValueError) as e:
            raise NetworkError("GitHub no indicó la hora") from e

    # --- documentos --------------------------------------------------------------
    def _contents(self, path: str) -> str:
        return f"{self.api}/contents/{urllib.parse.quote(path)}"

    def get_json(self, path: str) -> Document:
        d, now = self._json("GET", self._contents(path))
        return Document(json.loads(base64.b64decode(d["content"])), d["sha"], now)

    def put_json(self, path: str, data: Any, token: str | None) -> None:
        raw = json.dumps(data, ensure_ascii=False, indent=1).encode()
        body = {"message": f"Actualiza {path}", "content": base64.b64encode(raw).decode()}
        if token:
            body["sha"] = token
        try:
            self._json("PUT", self._contents(path), body)
        except SyncError as e:
            # Crear un archivo que ya existe devuelve 422 por falta de sha.
            if token is None and getattr(e, "status", None) == 422:
                raise WriteConflict(str(e)) from e
            raise

    def server_time(self) -> float:
        return self._json("GET", self.api)[1]

    def set_token(self, token: str) -> None:
        self._token = token

    def is_private(self) -> bool:
        return bool(self._json("GET", self.api)[0].get("private"))

    # --- archivos ------------------------------------------------------------------
    def _get_release(self) -> dict:
        if self._release is None:
            url = f"{self.api}/releases/tags/{self.TAG}"
            try:
                self._release = self._json("GET", url)[0]
            except NotFound:
                try:
                    self._release = self._json("POST", f"{self.api}/releases", {
                        "tag_name": self.TAG, "name": "Mundos",
                        "body": "Gestionado por SatisfactoSync."})[0]
                except SyncError as e:
                    if getattr(e, "status", None) != 422:
                        raise
                    self._release = self._json("GET", url)[0]  # otro lo creó antes
        return self._release

    def _find_asset(self, name: str) -> dict | None:
        page = 1
        while True:
            items, _ = self._json(
                "GET", f"{self.api}/releases/{self._get_release()['id']}/assets?per_page=100&page={page}")
            for a in items:
                if a["name"] == name:
                    return a
            if len(items) < 100:
                return None
            page += 1

    def put_blob(self, name: str, src: Path) -> None:
        size = Path(src).stat().st_size
        old = self._find_asset(name)
        if old:
            if old["state"] == "uploaded" and old["size"] == size:
                return
            self._json("DELETE", f"{self.api}/releases/assets/{old['id']}")  # subida a medias
        base = self._get_release()["upload_url"].split("{")[0]
        with open(src, "rb") as f:
            with self._open("POST", f"{base}?name={urllib.parse.quote(name)}", f, {
                    "Content-Type": "application/octet-stream", "Content-Length": str(size)}) as r:
                try:
                    a = json.loads(r.read())
                except (OSError, HTTPException, ValueError) as e:
                    raise NetworkError("Subida sin confirmar") from e
        if a["state"] != "uploaded" or a["size"] != size:
            raise NetworkError("GitHub recibió el archivo incompleto")

    def get_blob(self, name: str, dst: Path) -> None:
        a = self._find_asset(name)
        if not a:
            raise NotFound(f"Falta el archivo {name}")
        with self._open("GET", f"{self.api}/releases/assets/{a['id']}",
                        headers={"Accept": "application/octet-stream"}) as r, open(dst, "wb") as f:
            while True:
                try:
                    chunk = r.read(1 << 20)
                except (OSError, HTTPException) as e:
                    raise NetworkError(f"Descarga interrumpida: {e}") from e
                if not chunk:
                    break
                f.write(chunk)

    def delete_blob(self, name: str) -> None:
        if a := self._find_asset(name):
            try:
                self._json("DELETE", f"{self.api}/releases/assets/{a['id']}")
            except NotFound:
                pass
