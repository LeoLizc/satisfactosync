"""Lo específico de Windows: procesos, credenciales, instancia única y avisos."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as w

from .errors import SyncError

GAME_PREFIX = "factorygame"  # FactoryGameSteam-Win64-Shipping.exe y variantes
STEAM_URL = "steam://rungameid/526870"

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_shell = ctypes.WinDLL("shell32", use_last_error=True)
_user = ctypes.WinDLL("user32", use_last_error=True)


# --- procesos ------------------------------------------------------------------
class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("pid", w.DWORD),
                ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                ("exe", w.WCHAR * 260)]


_k32.CreateToolhelp32Snapshot.restype = w.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_ProcessEntry)]
_k32.CloseHandle.argtypes = [w.HANDLE]


def process_names() -> list[str]:
    snap = _k32.CreateToolhelp32Snapshot(2, 0)
    if snap == w.HANDLE(-1).value:
        raise SyncError("Windows no permitió consultar los procesos")
    try:
        e, names = _ProcessEntry(), []
        e.dwSize = ctypes.sizeof(e)
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            names.append(e.exe)
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
        return names
    finally:
        _k32.CloseHandle(snap)


def game_running() -> bool:
    return any(n.lower().startswith(GAME_PREFIX) for n in process_names())


def launch_game() -> None:
    try:
        os.startfile(STEAM_URL)
    except OSError as e:
        raise SyncError("No se pudo abrir Steam; ábrelo y lanza Satisfactory a mano") from e


# --- Administrador de credenciales ------------------------------------------------
class _Credential(ctypes.Structure):
    _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
                ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("BlobSize", w.DWORD),
                ("Blob", ctypes.POINTER(ctypes.c_char)), ("Persist", w.DWORD),
                ("AttributeCount", w.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)]


_adv.CredWriteW.argtypes = [ctypes.POINTER(_Credential), w.DWORD]
_adv.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.POINTER(_Credential))]
_adv.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
_adv.CredFree.argtypes = [ctypes.c_void_p]


def _target(repo: str) -> str:
    return f"SatisfactoSync:{repo}"


def save_token(repo: str, token: str) -> None:
    raw = token.encode()
    buf = ctypes.create_string_buffer(raw, len(raw))
    c = _Credential(Type=1, TargetName=_target(repo), BlobSize=len(raw), Persist=2,
                    Blob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)), UserName="SatisfactoSync")
    if not _adv.CredWriteW(ctypes.byref(c), 0):
        raise SyncError("Windows no permitió guardar el token")


def load_token(repo: str) -> str | None:
    p = ctypes.POINTER(_Credential)()
    if not _adv.CredReadW(_target(repo), 1, 0, ctypes.byref(p)):
        return None
    try:
        return ctypes.string_at(p.contents.Blob, p.contents.BlobSize).decode()
    finally:
        _adv.CredFree(p)


def delete_token(repo: str) -> None:
    _adv.CredDeleteW(_target(repo), 1, 0)


# --- instancia única ----------------------------------------------------------------
_k32.CreateMutexW.restype = w.HANDLE
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]


def claim_single_instance(name: str = "SatisfactoSync"):
    """Devuelve algo que conservar mientras viva la app, o None si ya hay otra abierta."""
    h = _k32.CreateMutexW(None, False, f"Local\\{name}")
    if not h:
        raise SyncError("Windows no permitió iniciar la aplicación")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        _k32.CloseHandle(h)
        return None
    return h


# --- avisos ------------------------------------------------------------------------------
class _NotifyIcon(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HANDLE), ("szTip", w.WCHAR * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guid", ctypes.c_byte * 16), ("hBalloonIcon", w.HANDLE)]


_shell.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(_NotifyIcon)]
_user.LoadIconW.restype = w.HANDLE
_user.LoadIconW.argtypes = [w.HINSTANCE, ctypes.c_void_p]


class Notifier:
    def __init__(self, hwnd: int):
        self.d = _NotifyIcon(hWnd=hwnd, uID=1, uFlags=2 | 4, szTip="SatisfactoSync",
                             hIcon=_user.LoadIconW(None, 32512))
        self.d.cbSize = ctypes.sizeof(self.d)
        self.ok = bool(_shell.Shell_NotifyIconW(0, ctypes.byref(self.d)))

    def show(self, title: str, text: str) -> None:
        if self.ok:
            self.d.uFlags = 2 | 4 | 0x10
            self.d.szInfoTitle, self.d.szInfo, self.d.dwInfoFlags = title[:63], text[:255], 1
            _shell.Shell_NotifyIconW(1, ctypes.byref(self.d))

    def close(self) -> None:
        if self.ok:
            _shell.Shell_NotifyIconW(2, ctypes.byref(self.d))
            self.ok = False


# --- versión instalada del juego ----------------------------------------------------------
def installed_build() -> int | None:
    """Build de la instalación de Steam; None si no se encuentra."""
    import json
    import re
    import winreg
    from pathlib import Path
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = Path(winreg.QueryValueEx(k, "SteamPath")[0])
        libs = [steam]
        vdf = steam / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            libs += [Path(p.replace("\\\\", "\\")) for p in
                     re.findall(r'"path"\s+"([^"]+)"', vdf.read_text("utf-8", "replace"))]
        for lib in libs:
            for f in (lib / "steamapps/common/Satisfactory/Engine/Binaries/Win64").glob(
                    "FactoryGame*-Shipping.version"):
                return int(json.loads(f.read_text("utf-8-sig"))["Changelist"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None
