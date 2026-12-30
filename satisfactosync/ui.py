"""Ventana de la aplicación (tkinter)."""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import config as cfg
from . import group as grp
from .backend import GitHubBackend
from .engine import Result
from .errors import (AuthError, LocalChanges, NetworkError, RecoveryNeeded, SyncError, WorldBusy)
from .service import Service, Snapshot

BG, CARD, INK, MUTED = "#f4f3f0", "#ffffff", "#26241f", "#6b675e"
ACCENT, OK, WARN, LINE = "#b4540a", "#2f6f3e", "#9a3412", "#dedbd3"
FONT = "Segoe UI" if sys.platform == "win32" else "Noto Sans"
_scale = 1.0


def px(n: int) -> int:
    """Ajusta una medida a la escala de pantalla."""
    return round(n * _scale)


def ago(t: float) -> str:
    s = max(0, time.time() - t)
    for size, one, many in ((86400, "día", "días"), (3600, "hora", "horas"), (60, "minuto", "minutos")):
        if s >= size:
            n = int(s // size)
            return f"hace {n} {one if n == 1 else many}"
    return "hace un momento"


def hours(seconds: int) -> str:
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def style(root: tk.Tk) -> None:
    global _scale
    _scale = root.winfo_fpixels("1i") / 96
    root.geometry(f"{px(760)}x{px(640)}")
    root.minsize(px(640), px(480))
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=INK, font=(FONT, 10))
    s.configure("TButton", padding=(12, 6), background=CARD, bordercolor="#c9c5ba", relief="solid", borderwidth=1)
    s.map("TButton", background=[("active", "#ece9e2")], foreground=[("disabled", "#a5a197")])
    s.configure("Main.TButton", background=ACCENT, foreground="white", bordercolor=ACCENT,
                font=(FONT, 10, "bold"))
    s.map("Main.TButton", background=[("disabled", "#d8cfc6"), ("active", "#8f4207")],
          foreground=[("disabled", "#ffffff")])
    s.configure("TEntry", padding=6, fieldbackground=CARD, bordercolor=LINE)
    s.configure("TCombobox", padding=6, fieldbackground=CARD)
    s.configure("TRadiobutton", background=BG)


def label(parent, text="", size=10, color=INK, bold=False, **kw) -> tk.Label:
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w", justify="left",
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


class Setup(tk.Frame):
    """Primer uso: entrar con una invitación o crear el grupo."""

    def __init__(self, root: tk.Tk, config: cfg.Config, on_ready):
        super().__init__(root, bg=BG, padx=32, pady=24)
        self.config_, self.on_ready = config, on_ready
        label(self, "SatisfactoSync", 20, bold=True).pack(fill="x")
        label(self, "Mundos de Satisfactory que cualquiera del grupo puede continuar.",
              color=MUTED).pack(fill="x", pady=(0, 16))
        self.mode = tk.StringVar(value="join")
        for value, text in (("join", "Tengo un código de invitación"),
                            ("create", "Voy a crear el grupo")):
            ttk.Radiobutton(self, text=text, value=value, variable=self.mode,
                            command=self._fields).pack(fill="x", pady=2)
        self.form = tk.Frame(self, bg=BG)
        self.form.pack(fill="x", pady=12)
        label(self, "Carpeta de guardados de tu cuenta", bold=True).pack(fill="x")
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", pady=(2, 0))
        self.folder = ttk.Combobox(row, values=[str(p) for p in cfg.account_dirs()])
        if self.folder["values"]:
            self.folder.current(0)
        self.folder.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Buscar…", command=self._browse).pack(side="left", padx=(8, 0))
        if not self.folder["values"]:
            label(self, "No la encontré. Abre Satisfactory una vez y vuelve a esta ventana.",
                  color=WARN).pack(fill="x")
        self.error = label(self, color=WARN, wraplength=px(560))
        self.error.pack(fill="x", pady=8)
        self.go = ttk.Button(self, text="Continuar", style="Main.TButton", command=self._submit)
        self.go.pack(anchor="e")
        self._fields()

    def _browse(self):
        if d := filedialog.askdirectory(parent=self, initialdir=str(cfg.save_root())):
            self.folder.set(str(Path(d)))

    def _fields(self):
        for c in self.form.winfo_children():
            c.destroy()
        self.entries = {}
        fields = ([("code", "Código de invitación", "•")] if self.mode.get() == "join" else
                  [("repo", "Repositorio privado de GitHub (dueño/nombre)", ""),
                   ("token", "Token de ese repositorio", "•"),
                   ("group", "Nombre del grupo", ""), ("name", "Tu nombre", "")])
        for key, text, show in fields:
            label(self.form, text, bold=True).pack(fill="x", pady=(6, 2))
            e = ttk.Entry(self.form, show=show)
            e.pack(fill="x")
            self.entries[key] = e

    def _submit(self):
        v = {k: e.get().strip() for k, e in self.entries.items()}
        folder = Path(self.folder.get().strip() or "?")
        self.error["text"] = "Comprobando…"
        self.go.state(["disabled"])
        self.update_idletasks()
        try:
            if not folder.is_dir():
                raise SyncError("Elige la carpeta de guardados de tu cuenta")
            if self.mode.get() == "join":
                inv = grp.Invite.decode(v["code"])
                repo, token, member = inv.repo, inv.token, inv.member_id
                grp.check_member(grp.load_group(GitHubBackend(repo, token)), member)
            else:
                repo = v["repo"].removeprefix("https://github.com/").strip("/").removesuffix(".git")
                token = v["token"]
                try:
                    backend = GitHubBackend(repo, token)
                except ValueError as e:
                    raise SyncError(str(e)) from e
                member = grp.create_group(backend, v["group"], v["name"])
            from . import sysutil
            sysutil.save_token(repo, token)
            self.config_.repo, self.config_.member_id = repo, member
            self.config_.save_dir = str(folder)
            self.config_.save()
        except (SyncError, OSError) as e:
            self.error["text"] = str(e)
            self.go.state(["!disabled"])
            return
        self.destroy()
        self.on_ready()


class Main(tk.Frame):
    def __init__(self, root: tk.Tk, service: Service, notify, build: int | None = None):
        super().__init__(root, bg=BG)
        self.root, self.sv, self.notify, self.build = root, service, notify, build
        self.snap: Snapshot | None = None
        self.busy = False
        self.dialog_open = False
        head = tk.Frame(self, bg=BG, padx=24, pady=16)
        head.pack(fill="x")
        self.title = label(head, "Conectando…", 18, bold=True)
        self.title.pack(side="left")
        self.people_btn = ttk.Button(head, text="Personas", command=self.people)
        self.people_btn.pack(side="right")
        ttk.Button(head, text="Compartir un mundo", command=self.share).pack(side="right", padx=8)
        self.banner = tk.Frame(self, bg=INK, padx=24, pady=12)
        self.banner_text = label(self.banner, color="white", wraplength=px(520))
        self.banner_text.pack(side="left", fill="x", expand=True)
        self.banner_btns = tk.Frame(self.banner, bg=INK)
        self.banner_btns.pack(side="right")
        foot = tk.Frame(self, bg=BG, padx=24, pady=10)
        foot.pack(side="bottom", fill="x")
        self.message = label(foot, color=MUTED, wraplength=px(520))
        self.message.pack(side="left", fill="x", expand=True)
        self.access_btn = ttk.Button(foot, text="Introducir código nuevo", command=self.new_access)
        outer = tk.Frame(self, bg=BG)
        outer.pack(fill="both", expand=True, padx=(24, 8))
        self.canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(outer, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list = tk.Frame(self.canvas, bg=BG)
        win = self.canvas.create_window(0, 0, window=self.list, anchor="nw")
        self.list.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(win, width=e.width))
        self.canvas.bind_all("<MouseWheel>", self._wheel)
        self.canvas.bind_all("<Button-4>", lambda e: self._scroll(-1))  # rueda en X11/Linux
        self.canvas.bind_all("<Button-5>", lambda e: self._scroll(1))
        self.pack(fill="both", expand=True)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self._draw()
        self._pump()

    def _scroll(self, units: int):
        if self.list.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(units, "units")

    def _wheel(self, e):
        self._scroll(-1 if e.delta > 0 else 1)

    # --- eventos del servicio -------------------------------------------------------
    def _pump(self):
        while not self.sv.events.empty():
            kind, data = self.sv.events.get()
            if kind == "call":
                data[0](data[1])
            else:
                getattr(self, f"on_{kind}")(data)
        self._draw_banner()
        self.after(200, self._pump)

    def say(self, text: str, color: str = MUTED, alert: bool = False):
        self.message.configure(text=text, fg=color)
        if alert:
            self.notify("SatisfactoSync", text)

    def on_snapshot(self, snap: Snapshot):
        self.snap = snap
        self.access_btn.pack_forget()
        self.title["text"] = snap.group.name
        self._draw()

    def on_offline(self, e):
        self.say(str(e), WARN)
        if isinstance(e, AuthError):
            self.access_btn.pack(side="right")
        if not self.snap:
            self.title["text"] = "Sin conexión"
            self._draw()

    def on_problem(self, text):
        self.say(f"{text}. Tu progreso sigue en este PC; se reintentará.", WARN, True)

    def on_auth(self, text):
        self.say(f"{text}. Tu progreso sigue en este PC. Pide al administrador que renueve tu acceso.",
                 WARN, True)
        self.access_btn.pack(side="right")

    def new_access(self):
        code = simpledialog.askstring("Renovar acceso", "Código que te envió el administrador:",
                                      show="•", parent=self.root)
        if code:
            self.run(lambda: self.sv.renew_access(code), lambda r: self.say("Acceso renovado.", OK))

    def on_notice(self, text):
        self.say(text, alert=True)

    def on_closing(self, _grace):
        self.say("Satisfactory se cerró. Subiré el mundo en un minuto; no apagues el PC.")

    def on_lock_lost(self, _):
        self.say("Otra persona tomó el mundo. Lo que juegues desde ahora quedará como copia "
                 "en conflicto.", WARN, True)

    def on_lock_back(self, _):
        self.say("El mundo vuelve a estar a tu nombre.", OK, True)

    def on_progress(self, r: Result):
        if r.outcome == "published":
            self.say(f"Autoguardado subido (v{r.version}).", OK)
        else:
            self.say("Autoguardado subido como copia en conflicto.", WARN)
        self.refresh()

    def on_finished(self, r: Result):
        text, color = {
            "published": (f"Mundo subido (v{r.version}). Ya puedes apagar el PC.", OK),
            "conflict": ("Otra persona continuó el mundo. Tu partida se guardó como copia en "
                         "conflicto.", WARN),
        }.get(r.outcome, ("Partida cerrada. No había progreso nuevo que subir.", MUTED))
        if r.corrupt:
            text += " Había un guardado dañado; lo aparté y usé el anterior."
            color = WARN
        if r.not_hidden:
            text += " Algún archivo estaba en uso y sigue visible en el juego."
        self.say(text, color, True)
        self.refresh()

    def on_regression(self, data):
        base, new = data
        self.notify("SatisfactoSync", "Necesito que confirmes qué guardado conservar.")
        publish = messagebox.askyesno(
            "Guardado más antiguo",
            f"El mundo tenía {hours(base)} jugadas y tu guardado tiene {hours(new)}.\n\n"
            "¿Volvieron atrás a propósito y quieres que el grupo continúe desde aquí?\n\n"
            "Si eliges No, el mundo queda como estaba y tu guardado se aparta en este PC.",
            parent=self.root)
        self.run(lambda: self.sv.watcher.answer_regression(publish))

    def on_free(self, world):
        self.say(f"«{world.display_name}» quedó libre: ya puedes continuarlo.", OK, True)

    # --- acciones ----------------------------------------------------------------------
    def run(self, fn, done=None, failed=None, doing=""):
        self.busy = True
        if doing:
            self.say(doing)
        self._draw()

        def ok(result):
            self.busy = False
            (done or (lambda r: None))(result)
            self.refresh()
            self._draw()

        def bad(e):
            self.busy = False
            self._draw()
            (failed or self.show_error)(e)
        self.sv.submit(fn, ok, bad)

    def refresh(self):
        self.sv.submit(self.sv.refresh, lambda r: None, self.show_error)

    def show_error(self, e):
        if isinstance(e, RecoveryNeeded):
            e = "Estoy terminando de cerrar la partida anterior. Espera un momento"
        if isinstance(e, WorldBusy):
            e = f"{self.name(e.lock.member)} está usando este mundo"
        self.say(str(e), WARN)

    def name(self, member: str) -> str:
        return self.snap.group.name_of(member) if self.snap else "Alguien"

    def play(self, w, force=False):
        v = w.current
        if self.build and v.build > self.build and not messagebox.askyesno(
                "Versión distinta", "Este mundo se guardó con una versión más nueva de Satisfactory "
                "que la tuya y puede que no abra. Conviene actualizar antes.\n\n¿Continuar igualmente?",
                parent=self.root):
            return
        if v.modded and not messagebox.askyesno(
                "Mundo con mods", "Este mundo usa mods y la app no los instala. "
                "¿Tienes los mismos que el resto del grupo?", parent=self.root):
            return
        self.run(lambda: self.sv.play(w.id, force),
                 lambda path: self.say(f"Listo. En el juego, carga «{Path(path).stem}» de la sesión "
                                       f"«{w.session_name}».", OK),
                 lambda e: self.play_failed(w, e, force), "Preparando el mundo…")

    def play_failed(self, w, e, force):
        if isinstance(e, LocalChanges):
            newest = max(e.files, key=lambda s: s.mtime)
            answer = messagebox.askyesnocancel(
                "Guardados que no conozco",
                f"Hay {len(e.files)} guardado(s) de «{w.session_name}» en este PC hechos sin la app; "
                f"el último, {ago(newest.mtime)}.\n\n"
                "Sí: subirlos como progreso del grupo.\n"
                "No: apartarlos en la carpeta de la app, sin borrarlos.\n"
                "Cancelar: no tocar nada. Elige esto si es un mundo privado con el mismo nombre.",
                parent=self.root)
            if answer is None:
                self.say("No cambié nada.")
                return
            self.run(lambda: self.sv.engine.resolve_local(w.id, "publish" if answer else "aside"),
                     self.local_done, doing="Guardando…")
        elif isinstance(e, NetworkError):
            self.offer_offline(w.id, w.display_name, e)
        else:
            self.show_error(e)

    def local_done(self, r: Result):
        self.say({"published": "Subí esos guardados como progreso del grupo. Ya puedes jugar.",
                  "conflict": "El grupo había avanzado: los subí como copia en conflicto."}.get(
                      r.outcome, "Aparté esos guardados. Ya puedes jugar."),
                 WARN if r.outcome == "conflict" else OK)

    def offer_offline(self, world_id, name, e):
        if self.sv.journal.active:  # el inicio quedó a medias; se cierra solo
            self.show_error(e)
            return
        if messagebox.askyesno(
                "Sin conexión", f"{e}\n\nNo puedo saber si alguien está jugando «{name}» ni si tu copia "
                "es la última. Si el grupo avanza mientras tanto, tu partida quedará como copia en "
                "conflicto.\n\n¿Jugar igualmente con la copia de este PC?", parent=self.root):
            self.run(lambda: self.sv.play(world_id, offline=True),
                     lambda p: self.say(f"En el juego, carga «{Path(p).stem}».", OK))

    def join(self, w, lock):
        if lock.session_id:
            self.root.clipboard_clear()
            self.root.clipboard_append(lock.session_id)
        how = ("Copié su Session ID: pégalo en Unirse a partida." if lock.session_id
               else "Búscalo en Unirse a partida, entre tus amigos.")
        self.run(lambda: self.sv.join(w.id),
                 lambda r: self.say(f"{self.name(lock.member)} hostea «{w.display_name}». {how} "
                                    "Te avisaré cuando quede libre."))

    def force(self, w, lock):
        if messagebox.askyesno(
                "Tomar el mundo", f"Hazlo solo si sabes que {self.name(lock.member)} ya no está jugando.\n\n"
                f"Empezarás desde la última versión subida (v{w.current.version}, "
                f"{ago(w.current.saved_at)}). Lo que no haya subido quedará como copia en conflicto.\n\n"
                "¿Tomar el mundo?", icon="warning", parent=self.root):
            self.play(w, True)

    def share(self):
        def choose(sessions):
            if not sessions:
                self.say("No encontré mundos por compartir en tu carpeta de guardados. "
                         "Crea uno en el juego y guárdalo.", WARN)
                return
            Share(self, sorted(sessions, key=sessions.get, reverse=True), sessions)
        self.run(self.sv.local_sessions, choose, doing="Leyendo tus mundos…")

    def people(self):
        if self.snap:
            People(self)

    def manages(self, w) -> bool:
        me = self.sv.config.member_id
        return me in (w.shared_by, self.snap.group.admin)

    def menu(self, w, lock, widget):
        m = tk.Menu(self, tearoff=False, font=(FONT, 10))
        e = self.sv.engine
        idle = "disabled" if self.sv.journal.active else "normal"
        m.add_command(label="Cambiar nombre…", command=lambda: self.rename(w))
        m.add_command(label="Exportar copia para jugar sin la app", state=idle,
                      command=lambda: self.export(w))
        if lock and lock.device != self.sv.config.device:
            m.add_command(label="Tomar el mundo…", state=idle, command=lambda: self.force(w, lock))
        if self.manages(w):
            m.add_separator()
            m.add_command(label="Recuperar" if w.archived else "Archivar",
                          command=lambda: self.run(lambda: e.set_archived(w.id, not w.archived)))
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def rename(self, w):
        name = simpledialog.askstring("Cambiar nombre", "Nombre para el grupo:",
                                      initialvalue=w.display_name, parent=self.root)
        if name and name.strip():
            self.run(lambda: self.sv.engine.rename_world(w.id, name.strip()))

    def export(self, w):
        if messagebox.askyesno(
                "Exportar copia", "La copia aparecerá en el juego. Lo que juegues con ella no se "
                "sincroniza solo: la app preguntará qué hacer la próxima vez.\n\n¿Exportar?",
                parent=self.root):
            self.run(lambda: self.sv.engine.export_copy(w.id),
                     lambda p: self.say(f"Copia lista: «{Path(p).stem}».", OK))

    def resolve(self, w, c):
        answer = messagebox.askyesnocancel(
            "Copia en conflicto",
            f"{self.name(c.member)} jugó por separado desde la v{c.version}: {hours(c.play_seconds)} "
            f"de partida, guardada {ago(c.saved_at)}.\n"
            f"La versión actual (v{w.current.version}) tiene {hours(w.current.play_seconds)}.\n\n"
            "Sí: el grupo continúa desde esta copia; la actual queda en el historial.\n"
            "No: borrar esta copia de GitHub. No se puede deshacer.\n"
            "Cancelar: decidir más tarde.", icon="warning", parent=self.root)
        if answer is not None:
            self.run(lambda: self.sv.engine.resolve_conflict(w.id, c.asset, answer),
                     lambda r: self.say("Conflicto resuelto.", OK))

    def session_id(self):
        sid = simpledialog.askstring(
            "Session ID", "En el juego: Esc, Manage Session, Session Settings.\n"
            "Pega aquí el Session ID:", parent=self.root)
        if sid and sid.strip():
            self.run(lambda: self.sv.engine.set_session_id(sid.strip()[:200]),
                     lambda r: self.say("Los demás ya pueden usar tu Session ID.", OK))

    def quit(self):
        if self.sv.journal.active and not messagebox.askyesno(
                "Hay una partida sin cerrar", "Si cierras la app, nadie subirá tu progreso y el mundo se "
                "liberará solo en unos 20 minutos. Al volver a abrirla se retomará.\n\n"
                "Puedes minimizarla en su lugar. ¿Cerrar de todos modos?", icon="warning",
                parent=self.root):
            return
        self.sv.stop()
        self.root.destroy()

    # --- dibujo ----------------------------------------------------------------------------
    def _draw_banner(self):
        a = self.sv.journal.active
        w = next((w for w, _ in self.snap.worlds if a and w.id == a.world_id), None) if self.snap else None
        key = (a and a.phase, a and a.world_id, w and w.display_name, self.sv.watcher.lost,
               self.sv.watcher.gone_since is None)
        if key == getattr(self, "_banner_key", None):
            return
        self._banner_key = key
        for c in self.banner_btns.winfo_children():
            c.destroy()
        if not a:
            self.banner.pack_forget()
            return
        name = w.display_name if w else a.session_name
        if a.phase == "playing":
            text = f"Estás hosteando «{name}»"
            if self.sv.watcher.lost:
                text = f"Juegas una copia en conflicto de «{name}»"
            ttk.Button(self.banner_btns, text="Session ID", command=self.session_id).pack(side="left", padx=4)
            ttk.Button(self.banner_btns, text="Ya terminé",
                       command=lambda: self.run(self.sv.watcher.close_now)).pack(side="left")
        elif a.phase == "uploading":
            text = f"Subiendo «{name}». No apagues el PC"
        else:
            text = f"Preparando «{name}»"
        self.banner_text["text"] = text
        self.banner.pack(fill="x", after=self.winfo_children()[0])
        self._draw()

    def _draw(self):
        for c in self.list.winfo_children():
            c.destroy()
        if not self.snap:
            for wid, lw in self.sv.journal.worlds.items():
                card = self._card()
                label(card, lw.session_name, 13, bold=True).pack(side="left", fill="x", expand=True)
                ttk.Button(card, text="Jugar sin conexión",
                           state="disabled" if self.busy or self.sv.journal.active else "normal",
                           command=lambda i=wid, n=lw.session_name: self.offer_offline(
                               i, n, "No hay conexión con GitHub.")).pack(side="right")
            return
        me = self.snap.group.members.get(self.sv.config.member_id, {})
        admin = self.snap.group.admin == self.sv.config.member_id
        self.people_btn["text"] = "Personas" if admin else f"Eres {me.get('name', '')}"
        if not self.snap.worlds:
            label(self.list, "Aún no hay mundos compartidos.", 13, bold=True).pack(fill="x", pady=(24, 4))
            label(self.list, "Crea uno en Satisfactory, guárdalo, cierra el juego y pulsa "
                  "«Compartir un mundo».", color=MUTED).pack(fill="x")
        for w, lock in sorted(self.snap.worlds, key=lambda x: (x[0].archived, -x[0].current.saved_at)):
            self._world(w, lock)

    def _card(self):
        card = tk.Frame(self.list, bg=CARD, padx=16, pady=12, highlightbackground=LINE,
                        highlightthickness=1)
        card.pack(fill="x", pady=(0, 10), padx=(0, 8))
        return card

    def _world(self, w, lock):
        card = self._card()
        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x")
        v = w.current
        mine = lock and lock.device == self.sv.config.device
        info = tk.Frame(top, bg=CARD)
        info.pack(side="left", fill="x", expand=True)
        label(info, w.display_name, 13, bold=True, wraplength=px(420)).pack(fill="x")
        if w.archived:
            state, color = "Archivado", MUTED
        elif mine:
            state, color = "Lo tienes tú", OK
        elif lock:
            state, color = f"{self.name(lock.member)} está hosteando, desde {ago(lock.acquired_at)}", ACCENT
        else:
            state, color = "Libre", OK
        label(info, state, color=color, bold=True).pack(fill="x")
        label(info, f"v{v.version} · {self.name(v.member)}, {ago(v.saved_at)} · "
              f"{hours(v.play_seconds)} de partida", 9, MUTED).pack(fill="x")
        off = self.busy or bool(self.sv.journal.active)
        more = ttk.Button(top, text="Más", state="disabled" if self.busy else "normal")
        more.configure(command=lambda: self.menu(w, lock, more))
        more.pack(side="right")
        if not w.archived and not mine:
            ttk.Button(top, text="Unirme" if lock else "Jugar", style="Main.TButton",
                       state="disabled" if off else "normal",
                       command=(lambda: self.join(w, lock)) if lock else (lambda: self.play(w))
                       ).pack(side="right", padx=8)
        for c in w.conflicts:
            row = tk.Frame(card, bg=CARD)
            row.pack(fill="x", pady=(8, 0))
            label(row, f"Copia en conflicto de {self.name(c.member)}, {ago(c.saved_at)}",
                  color=WARN).pack(side="left")
            if self.manages(w):
                ttk.Button(row, text="Resolver", state="disabled" if off or lock else "normal",
                           command=lambda c=c: self.resolve(w, c)).pack(side="right")


class Dialog(tk.Toplevel):
    def __init__(self, main: Main, title: str):
        super().__init__(main.root, bg=BG, padx=24, pady=20)
        self.main = main
        self.title(title)
        self.transient(main.root)
        self.resizable(False, False)
        self.geometry(f"+{main.root.winfo_rootx() + 60}+{main.root.winfo_rooty() + 60}")
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())


class Share(Dialog):
    def __init__(self, main, names, dates):
        super().__init__(main, "Compartir un mundo")
        label(self, "Mundo de este PC", bold=True).pack(fill="x")
        box = tk.Listbox(self, height=min(8, len(names)), width=52, font=(FONT, 10), relief="flat",
                         highlightthickness=1, highlightbackground=LINE, exportselection=False,
                         selectbackground=ACCENT)
        for n in names:
            box.insert("end", f"{n}   ({ago(dates[n])})")
        box.pack(fill="x", pady=(2, 10))
        label(self, "Nombre para el grupo", bold=True).pack(fill="x")
        name = ttk.Entry(self)
        name.pack(fill="x", pady=(2, 10))
        label(self, "Todos los guardados de este mundo pasarán a la carpeta de la app y dejarán de verse "
              "en el juego hasta que pulses Jugar.", 9, MUTED, wraplength=px(400)).pack(fill="x")

        def pick(_=None):
            name.delete(0, "end")
            name.insert(0, names[box.curselection()[0]])
        box.bind("<<ListboxSelect>>", pick)
        box.selection_set(0)
        pick()

        def go():
            session, display = names[box.curselection()[0]], name.get().strip()
            if not display:
                return
            self.destroy()

            def share():
                if main.sv.game_running():
                    raise SyncError("Cierra Satisfactory antes de compartir un mundo")
                return main.sv.engine.share_world(session, display)
            main.run(share, lambda w: main.say(f"«{display}» ya está compartido con el grupo.", OK),
                     doing="Subiendo el mundo…")
        ttk.Button(self, text="Compartir", style="Main.TButton", command=go).pack(anchor="e", pady=(12, 0))


class People(Dialog):
    def __init__(self, main):
        super().__init__(main, "Personas del grupo")
        g, me = main.snap.group, main.sv.config.member_id
        admin = g.admin == me
        for i, m in sorted(g.members.items(), key=lambda x: (not x[1]["active"], x[1]["name"].casefold())):
            row = tk.Frame(self, bg=BG)
            row.pack(fill="x", pady=3)
            note = " (administra)" if i == g.admin else "" if m["active"] else " (sin acceso)"
            label(row, m["name"] + note, color=INK if m["active"] else MUTED).pack(side="left", padx=(0, 24))
            if admin and i != g.admin:
                if m["active"]:
                    ttk.Button(row, text="Quitar", command=lambda i=i, m=m: self.remove(i, m)).pack(side="right")
                ttk.Button(row, text="Renovar acceso",
                           command=lambda i=i, m=m: self.form(m["name"], i)).pack(side="right", padx=6)
            if i == me:
                ttk.Button(row, text="Cambiar nombre",
                           command=lambda i=i, m=m: self.rename(i, m)).pack(side="right", padx=6)
        self.area = tk.Frame(self, bg=BG)
        self.area.pack(fill="x", pady=(12, 0))
        if admin:
            ttk.Button(self.area, text="Invitar a alguien", style="Main.TButton",
                       command=lambda: self.form("", None)).pack(anchor="w")

    def form(self, name, member_id):
        for c in self.area.winfo_children():
            c.destroy()
        label(self.area, "Nombre", bold=True).pack(fill="x")
        who = ttk.Entry(self.area, width=48)
        who.insert(0, name)
        who.pack(fill="x", pady=(2, 8))
        label(self.area, "Token nuevo, solo para esta persona", bold=True).pack(fill="x")
        token = ttk.Entry(self.area, show="•")
        token.pack(fill="x", pady=(2, 4))
        label(self.area, "Créalo en GitHub limitado a este repositorio, con permiso Contents: "
              "Read and write.", 9, MUTED, wraplength=px(400)).pack(fill="x")

        def go():
            n, t = who.get().strip(), token.get().strip()
            if n and t:
                self.main.run(lambda: self.main.sv.invite(n, t, member_id),
                              lambda code: self.copied(n, code), self.failed, "Creando la invitación…")
        ttk.Button(self.area, text="Crear código", style="Main.TButton", command=go).pack(anchor="e", pady=8)
        self.note = label(self.area, color=WARN, wraplength=px(400))
        self.note.pack(fill="x")

    def failed(self, e):
        if self.winfo_exists():
            self.note["text"] = str(e)
        self.main.show_error(e)

    def copied(self, name, code):
        self.main.root.clipboard_clear()
        self.main.root.clipboard_append(code)
        self.main.say(f"Copié el código de {name}. Envíaselo por privado: da acceso a los mundos.", OK)
        if self.winfo_exists():
            self.destroy()

    def remove(self, i, m):
        if messagebox.askyesno("Quitar acceso", f"¿Quitar a {m['name']} del grupo?\n\nPara que sea efectivo, "
                               "revoca también su token en GitHub.", parent=self):
            self.destroy()
            self.main.run(lambda: grp.edit_member(self.main.sv.backend, i, active=False))

    def rename(self, i, m):
        name = simpledialog.askstring("Cambiar nombre", "Tu nombre:", initialvalue=m["name"], parent=self)
        if name:
            self.destroy()
            self.main.run(lambda: grp.edit_member(self.main.sv.backend, i, name=name))
