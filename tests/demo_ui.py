"""Ventana con datos de ejemplo, sin GitHub ni juego: python -m tests.demo_ui [captura.png]"""
import json
import sys
import tkinter as tk
from pathlib import Path

from satisfactosync import group as grp
from satisfactosync import ui
from satisfactosync.config import Config
from satisfactosync.service import Service
from tests.helpers import Group, MemoryBackend


def build():
    import time
    g = Group("ana", "leo", "sam")
    g.cloud.now = time.time() - 7200
    ana, leo, sam = g.pcs
    ids = {}
    for s, title in (("Fabrica", "La fábrica de todos"), ("Norte", "Bosque del norte"),
                     ("Dunas", "Desierto de dunas"), ("Pruebas", "Mundo de pruebas")):
        ana.play(s, minutes=2700, name=f"{s}.sav")
        ids[s] = ana.engine.share_world(s, title).id
    b = MemoryBackend(g.cloud)
    grp.create_group(b, "Pioneros del viernes", "Leo")
    d = json.loads(g.cloud.docs["group.json"][1])
    d["members"] = {n: {"name": n.capitalize(), "active": n != "eva"} for n in ("ana", "leo", "sam", "eva")}
    d["admin"] = "leo"
    g.cloud.docs["group.json"] = ("g", json.dumps(d))
    sam.engine.start(ids["Norte"])
    sam.play("Norte", minutes=95)
    g.cloud.now += 1800
    ana.engine.start(ids["Norte"])
    ana.play("Norte", minutes=60)
    ana.engine.finish()
    sam.engine.finish()
    g.cloud.now += 4000
    ana.engine.start(ids["Dunas"])
    ana.engine.set_archived(ids["Pruebas"], True)
    leo.play("Mi mundo privado", name="p.sav")
    game = [False]
    sv = Service(Config("o/r", "leo", str(leo.saves), "leo-pc"), b, game_running=lambda: game[0],
                 launch_game=lambda: game.__setitem__(0, True), data=leo.root / "app")
    return g, ids, sv


def shot(win, path):
    """Captura solo esta ventana, aunque otra la tape (solo Windows)."""
    import ctypes
    from PIL import Image
    win.update()
    u, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    for f in (u.GetDC, gdi.CreateCompatibleDC, gdi.CreateCompatibleBitmap, gdi.SelectObject):
        f.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(int(win.wm_frame(), 16))
    r = (ctypes.c_long * 4)()
    u.GetWindowRect(hwnd, r)
    w, h = r[2] - r[0], r[3] - r[1]
    dc = ctypes.c_void_p(u.GetDC(None))
    mem = ctypes.c_void_p(gdi.CreateCompatibleDC(dc))
    bmp = ctypes.c_void_p(gdi.CreateCompatibleBitmap(dc, w, h))
    gdi.SelectObject(mem, bmp)
    u.PrintWindow(hwnd, mem, 2)
    head = (ctypes.c_uint32 * 10)(40, w, -h & 0xFFFFFFFF, 1 | 32 << 16)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(mem, bmp, 0, h, buf, head, 0)
    Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(path)


def main():
    if len(sys.argv) > 1 and sys.platform != "win32":
        print("Las capturas de demostración (con argumento) solo están implementadas en Windows.")
        sys.exit(2)
    root = tk.Tk()
    root.title("SatisfactoSync (demostración)")
    ui.style(root)
    g, ids, sv = build()
    m = ui.Main(root, sv, lambda *a: None)
    sv.run()
    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
        errors = []
        root.report_callback_exception = lambda *e: (errors.append(e), sys.__excepthook__(*e))
        name = lambda n: str(out.with_name(f"{out.stem}_{n}.png"))

        def one():
            shot(root, name("mundos"))
            p = ui.People(m)
            p.form("", None)
            shot(p, name("personas"))
            p.destroy()
            d = ui.Share(m, ["Mi mundo privado"], {"Mi mundo privado": 1.7e9})
            shot(d, name("compartir"))
            d.destroy()
            w = next(w for w, _ in m.snap.worlds if w.id == ids["Fabrica"])
            m.play(w)
            root.after(2500, two)

        def two():
            shot(root, name("jugando"))
            sv.stop()
            for c in root.winfo_children():
                c.destroy()
            ui.Setup(root, Config(), lambda: None).pack(fill="both", expand=True)
            s = root.winfo_children()[0]
            s.folder.set(r"C:\Users\ejemplo\AppData\Local\FactoryGame\Saved\SaveGames\123")
            s.mode.set("create")
            s._fields()
            shot(root, name("inicio"))
            root.destroy()
        root.after(2500, one)
        root.mainloop()
        g.close()
        sys.exit(bool(errors))
    root.mainloop()
    g.close()


if __name__ == "__main__":
    main()
