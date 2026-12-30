"""Lo específico de Linux: procesos, credenciales, instancia única, avisos y Steam.

Satisfactory no tiene versión nativa: corre con Steam + Proton, así que los
guardados viven dentro del prefijo de Proton (compatdata/526870) y el juego se
lanza con `steam steam://rungameid/526870`.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config as cfg
from .errors import SyncError

GAME_PREFIX = "factorygame"  # FactoryGameSteam-Win64-Shipping.exe y variantes
STEAM_URL = "steam://rungameid/526870"
STEAM_APPID = "526870"
SAVE_SUBPATH = Path(
    "steamapps/compatdata/526870/pfx/drive_c/users/steamuser"
    "/AppData/Local/FactoryGame/Saved/SaveGames"
)
_TOKEN_SERVICE = "SatisfactoSync"
_TOKEN_ATTR = "satisfactosync-repo"


# --- procesos ------------------------------------------------------------------
def _is_game_name(name: str) -> bool:
    """True si `name` (ruta de Windows/Unix o nombre de proceso) es el juego."""
    base = re.split(r"[/\\]", name.rstrip("\0"))[-1].lower()
    if not base.startswith(GAME_PREFIX):
        return False
    # comm de /proc no lleva extensión; los ejecutables de Wine terminan en .exe
    return base.endswith(".exe") or "." not in base


def process_names() -> list[str]:
    """Nombres de los procesos en ejecución, incluidos los de Wine/Proton."""
    names: list[str] = []
    try:
        entries = os.listdir("/proc")
    except OSError as e:
        raise SyncError("El sistema no permitió consultar los procesos") from e
    for entry in entries:
        if not entry.isdigit():
            continue
        base = f"/proc/{entry}"
        try:
            with open(f"{base}/comm", "r", encoding="utf-8", errors="replace") as f:
                comm = f.read().strip()
        except OSError:
            continue
        if comm:
            names.append(comm)
        try:
            with open(f"{base}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        for raw in args:
            if raw:
                try:
                    names.append(raw.decode("utf-8", "replace"))
                except Exception:
                    pass
    return names


def game_running() -> bool:
    return any(_is_game_name(n) for n in process_names())


def launch_game() -> None:
    steam = shutil.which("steam")
    cmd = [steam, STEAM_URL] if steam else [shutil.which("xdg-open") or "xdg-open", STEAM_URL]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        raise SyncError("No se pudo abrir Steam; ábrelo y lanza Satisfactory a mano") from e


# --- token (llavero del sistema o archivo 0600) ---------------------------------
def _token_backend() -> str:
    forced = os.environ.get("SATISFACTOSYNC_TOKEN_STORAGE", "auto")
    if forced in ("keyring", "file"):
        return forced
    if os.environ.get("SATISFACTOSYNC_HOME"):  # pruebas: sin tocar el llavero real
        return "file"
    if shutil.which("secret-tool") and (os.environ.get("DBUS_SESSION_BUS_ADDRESS")
                                        or os.environ.get("XDG_RUNTIME_DIR")):
        return "keyring"
    return "file"


def _keyring_run(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["secret-tool", *args], input=stdin, text=True,
                              capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def _keyring_store(repo: str, token: str) -> bool:
    r = _keyring_run("store", f"--label={_TOKEN_SERVICE}:{repo}", "service", _TOKEN_SERVICE,
                     "repo", repo, stdin=token)
    return bool(r and r.returncode == 0)


def _keyring_load(repo: str) -> str | None:
    r = _keyring_run("lookup", "service", _TOKEN_SERVICE, "repo", repo)
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    return None


def _keyring_delete(repo: str) -> None:
    _keyring_run("clear", "service", _TOKEN_SERVICE, "repo", repo)


def _token_file(repo: str) -> Path:
    return cfg.secrets_dir() / (hashlib.sha256(repo.encode()).hexdigest()[:32] + ".token")


def save_token(repo: str, token: str) -> None:
    if _token_backend() == "keyring" and _keyring_store(repo, token):
        return
    path = _token_file(repo)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token)
        os.replace(tmp, path)
    except OSError as e:
        raise SyncError("El sistema no permitió guardar el token") from e


def load_token(repo: str) -> str | None:
    if _token_backend() == "keyring":
        token = _keyring_load(repo)
        if token:
            return token
    try:
        return _token_file(repo).read_text("utf-8").strip() or None
    except OSError:
        return None


def delete_token(repo: str) -> None:
    _keyring_delete(repo)
    try:
        _token_file(repo).unlink(missing_ok=True)
    except OSError:
        pass


# --- instancia única ----------------------------------------------------------------
def claim_single_instance(name: str = "SatisfactoSync"):
    """Devuelve el archivo con el bloqueo mientras viva la app, o None si ya hay otra."""
    lock_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    path = lock_dir / f"{name}.lock"
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError as e:
        raise SyncError("El sistema no permitió iniciar la aplicación") from e
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as e:
        os.close(fd)
        raise SyncError("El sistema no permitió iniciar la aplicación") from e
    f = os.fdopen(fd, "w")
    try:
        f.write(str(os.getpid()))
        f.flush()
    except OSError:
        pass
    return f


# --- avisos ------------------------------------------------------------------------------
class Notifier:
    def __init__(self, hwnd: int | None = None):
        self._cmd = shutil.which("notify-send")
        self._enabled = bool(self._cmd) and not os.environ.get("SATISFACTOSYNC_NO_NOTIFY")
        self.ok = self._enabled

    def show(self, title: str, text: str) -> None:
        if not self._enabled:
            return
        try:
            subprocess.run([self._cmd, "--app-name=SatisfactoSync", "--expire-time=6000",
                            str(title)[:200], str(text)[:600]], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    def close(self) -> None:
        self._enabled = False


# --- version instalada del juego ----------------------------------------------------------
def steam_libraries() -> list[Path]:
    """Carpetas de biblioteca de Steam (la raíz y las de libraryfolders.vdf)."""
    roots: list[Path] = []
    for cand in (os.environ.get("STEAM_DIR"), Path.home() / ".local/share/Steam",
                 Path.home() / ".steam/steam", Path.home() / ".steam/root"):
        if not cand:
            continue
        p = Path(cand)
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if p.is_dir() and rp not in roots:
            roots.append(rp)
    libs: list[Path] = []
    for root in list(roots):
        try:
            text = (root / "steamapps" / "libraryfolders.vdf").read_text("utf-8", "replace")
        except OSError:
            continue
        for m in re.findall(r'"path"\s+"([^"]+)"', text):
            p = Path(m.replace("\\\\", "\\"))
            try:
                rp = p.resolve()
            except OSError:
                rp = p
            if p.is_dir() and rp not in roots and rp not in libs:
                libs.append(rp)
    return roots + libs


def steam_save_root() -> Path:
    """SaveGames de la cuenta dentro del prefijo de Proton de Satisfactory."""
    libs = steam_libraries()
    for lib in libs:
        c = lib / SAVE_SUBPATH
        if c.is_dir():
            return c
    if libs:
        return libs[0] / SAVE_SUBPATH
    return Path.home() / ".local/share/Steam" / SAVE_SUBPATH


def installed_build() -> int | None:
    """Build de la instalación de Steam; None si no se encuentra."""
    for lib in steam_libraries():
        base = lib / "steamapps/common/Satisfactory/Engine/Binaries/Win64"
        try:
            files = list(base.glob("FactoryGame*-Shipping.version"))
        except OSError:
            continue
        for f in files:
            try:
                return int(json.loads(f.read_text("utf-8-sig"))["Changelist"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return None
