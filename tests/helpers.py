import copy
import hashlib
import json
import random
import struct
import tempfile
from pathlib import Path

from satisfactosync.backend import Document
from satisfactosync.engine import Engine
from satisfactosync.errors import NetworkError, NotFound, WriteConflict
from satisfactosync.journal import Journal
from satisfactosync.store import SaveStore


def fstring(s, wide=False):
    if not s:
        return struct.pack("<i", 0)
    if wide or not s.isascii():
        return struct.pack("<i", -(len(s) + 1)) + (s + "\0").encode("utf-16-le")
    return struct.pack("<i", len(s) + 1) + s.encode() + b"\0"


def make_save(session, play, ticks, body=b"mundo", version=14, bad_md5=False, build=418783):
    md5 = b"x" * 16 if bad_md5 else hashlib.md5(body).digest()
    return (struct.pack("<III", version, 52, build) + (fstring("archivo") if version >= 14 else b"")
            + fstring("Persistent_Level") + fstring("?startloc=x") + fstring(session)
            + struct.pack("<IQBI", play, ticks, 0, 40) + fstring("") + struct.pack("<I", 0)
            + fstring("guid") + struct.pack("<II", 1, 1) + md5 + struct.pack("<I", 0) + body)


def body_of(raw):
    return json.loads(raw[raw.index(b'{"lineage"'):])


class Crash(BaseException):
    """Corte de luz: ningún `except Exception` puede atraparlo."""


class Cloud:
    def __init__(self):
        self.docs, self.blobs, self.now, self.rev = {}, {}, 1_000_000.0, 0


class MemoryBackend:
    """Nube compartida; `hook(op, momento)` permite inyectar fallos antes o después."""

    def __init__(self, cloud):
        self.c, self.hook = cloud, lambda op, when: None

    def _do(self, op, fn):
        self.hook(op, "before")
        out = fn()
        self.hook(op, "after")
        return out

    def get_json(self, path):
        def f():
            if path not in self.c.docs:
                raise NotFound(path)
            token, raw = self.c.docs[path]
            return Document(json.loads(raw), token, self.c.now)
        return self._do("get", f)

    def put_json(self, path, data, token):
        def f():
            if self.c.docs.get(path, (None,))[0] != token:
                raise WriteConflict(path)
            self.c.rev += 1
            self.c.docs[path] = (str(self.c.rev), json.dumps(data))
        self._do("put", f)

    def put_blob(self, name, src):
        self._do("put_blob", lambda: self.c.blobs.__setitem__(name, Path(src).read_bytes()))

    def get_blob(self, name, dst):
        def f():
            if name not in self.c.blobs:
                raise NotFound(name)
            Path(dst).write_bytes(self.c.blobs[name])
        self._do("get_blob", f)

    def delete_blob(self, name):
        self._do("delete_blob", lambda: self.c.blobs.pop(name, None))

    def server_time(self):
        return self._do("time", lambda: self.c.now)


class PC:
    """Un jugador con su propio disco y reloj de guardados."""

    ticks = 638_000_000_000_000_000

    def __init__(self, cloud, name, root, skew=0, keep=10):
        self.cloud, self.name, self.skew, self.keep = cloud, name, skew, keep
        self.root = Path(root) / name
        self.saves = self.root / "SaveGames" / "123"
        self.backups = self.root / "SaveGames" / "SaveGames_backup"
        self.saves.mkdir(parents=True)
        self.backups.mkdir()
        self.n = 0
        self.boot()

    def boot(self):
        """Arranca la app de cero, como tras reiniciar el PC."""
        self.backend = MemoryBackend(self.cloud)
        self.engine = Engine(self.backend, SaveStore(self.saves, self.root / "vault", self.backups),
                             Journal(self.root / "journal.json"), self.name, self.name + "-pc",
                             settle_seconds=0, sleep=lambda s: None, keep=self.keep,
                             clock=lambda: 9e12)
        return self.engine

    def play(self, session="Fabrica", minutes=10, name=None, parent=None, **kw):
        """Imita un guardado del juego que continúa el archivo cargado."""
        PC.ticks += 10_000_000
        self.n += 1
        if parent is None:
            mine = [s for s in self.engine.store.session_saves(session)]
            parent = max(mine, key=lambda s: s.header.ticks + 0).path if mine else None
        lineage, seconds = [], 0
        if parent:
            raw = Path(parent).read_bytes()
            lineage = body_of(raw)["lineage"]
            seconds = next(s for s in self.engine.store.session_saves(session)
                           if s.path == Path(parent)).header.play_seconds
        node = f"{self.name}{self.n}"
        body = json.dumps({"lineage": lineage + [node]}).encode()
        path = self.saves / (name or f"{session}_autosave_{self.n % 3}.sav")
        path.write_bytes(make_save(session, seconds + minutes * 60,
                                   PC.ticks + self.skew * 10_000_000, body, **kw))
        return node

    def visible(self, session="Fabrica"):
        return self.engine.store.session_saves(session)


class Group:
    def __init__(self, *names, **kw):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.cloud = Cloud()
        self.pcs = [PC(self.cloud, n, self.tmp.name, **kw) for n in names]

    def share(self):
        self.first = self.pcs[0].play(name="Fabrica.sav")
        self.world = self.pcs[0].engine.share_world("Fabrica", "La fábrica").id
        return self.world

    def state(self):
        from satisfactosync.model import World
        return World.from_dict(json.loads(self.cloud.docs[f"worlds/{self.world}.json"][1]))

    def lineage(self, version):
        return body_of(self.cloud.blobs[version.asset])["lineage"]

    def check(self, test):
        """Invariantes: nada apunta a un archivo ausente o distinto."""
        w = self.state()
        for v in w.history + w.conflicts:
            test.assertIn(v.asset, self.cloud.blobs)
            test.assertEqual(hashlib.sha256(self.cloud.blobs[v.asset]).hexdigest(), v.sha256)
        nums = [v.version for v in w.history]
        test.assertEqual(nums, sorted(set(nums)))
        return w

    def close(self):
        self.tmp.cleanup()
