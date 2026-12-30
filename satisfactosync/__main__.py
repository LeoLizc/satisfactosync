import ctypes
import os
import sys
import tkinter as tk
from tkinter import messagebox

from satisfactosync import config as cfg
from satisfactosync import sysutil, ui
from satisfactosync.backend import GitHubBackend
from satisfactosync.errors import AuthError, SyncError
from satisfactosync.service import Service, invite_from_env, join_with_code


def self_check(out: str) -> int:
    """Diagnóstico del .exe: comprueba HTTPS y procesos sin abrir la ventana."""
    try:
        GitHubBackend("a/b", "invalido", timeout=15).get_json("x")
        result = "inesperado"
    except AuthError:
        result = "https correcto"  # GitHub respondió y rechazó el token falso
    except SyncError as e:
        result = f"error: {e}"
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"{result}\nprocesos: {len(sysutil.process_names())}\n"
                f"build: {sysutil.installed_build()}\n")
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--comprobar":
        return self_check(sys.argv[2])
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.title("SatisfactoSync")
    ui.style(root)
    instance = sysutil.claim_single_instance()
    if not instance:
        root.withdraw()
        messagebox.showinfo("SatisfactoSync", "La aplicación ya está abierta.")
        return 0
    notifier = None
    root.report_callback_exception = lambda kind, e, tb: messagebox.showerror(
        "SatisfactoSync", str(e) if isinstance(e, SyncError) else f"Error inesperado: {e!r}")

    def start():
        nonlocal notifier
        config = cfg.Config.load()
        token = sysutil.load_token(config.repo) if config.ready else None
        if not token and (code := invite_from_env()):
            # Configuración automática con el código guardado en el entorno.
            try:
                config = join_with_code(code, os.environ.get("SATISFACTOSYNC_SAVE_DIR") or None)
                token = sysutil.load_token(config.repo)
                if not token:
                    raise SyncError("No se pudo guardar el token")
            except (SyncError, OSError) as e:
                root.after(300, lambda e=e: messagebox.showwarning(
                    "SatisfactoSync", f"No pude usar el código de invitación guardado: {e}"))
                config = cfg.Config.load()
                token = sysutil.load_token(config.repo) if config.ready else None
        if not token:
            ui.Setup(root, config, start).pack(fill="both", expand=True)
            return
        service = Service(config, GitHubBackend(config.repo, token),
                          game_running=sysutil.game_running, launch_game=sysutil.launch_game)
        root.update_idletasks()
        try:  # en Windows es el HWND; en Linux no se necesita
            frame = int(root.wm_frame(), 16)
        except (ValueError, TypeError):
            frame = None
        notifier = notifier or sysutil.Notifier(frame)
        ui.Main(root, service, notifier.show, sysutil.installed_build())
        service.run()

    try:
        start()
        root.mainloop()
    except SyncError as e:
        messagebox.showerror("SatisfactoSync", str(e))
        return 1
    finally:
        if notifier:
            notifier.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
