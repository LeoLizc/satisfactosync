import tempfile
import threading
import time
import unittest
from pathlib import Path

from satisfactosync import group as grp
from satisfactosync.config import Config, account_dirs
from satisfactosync.errors import *  # noqa: F403
from satisfactosync.service import Service
from satisfactosync.watcher import Watcher
from tests.helpers import Cloud, Group, MemoryBackend


class WatcherTest(unittest.TestCase):
    def setUp(self):
        self.g = Group("ana", "leo")
        self.addCleanup(self.g.close)
        self.w = self.g.share()
        self.ana, self.leo = self.g.pcs
        self.now, self.game, self.events = 0.0, False, []
        self.new()

    def new(self):
        self.wa = Watcher(self.ana.engine, lambda: self.game,
                          lambda k, d: self.events.append((k, d)), clock=lambda: self.now)

    def go(self, seconds):
        for _ in range(int(seconds // 5)):
            self.now += 5
            self.g.cloud.now += 5
            self.wa.tick()
            self.wa.renew_tick()

    def kinds(self):
        return [k for k, _ in self.events]

    def begin(self):
        self.wa.start(self.w)
        self.go(30)
        self.game = True
        self.go(10)

    def test_whole_session(self):
        self.begin()
        self.ana.play()
        self.go(60)
        self.assertEqual(self.g.state().current.version, 2)
        self.go(3600)  # el bloqueo sigue vivo mucho después de su caducidad inicial
        with self.assertRaises(WorldBusy):
            self.leo.engine.start(self.w)
        self.ana.play()
        self.game = False
        self.go(30)
        self.assertIsNotNone(self.g.state().lock)
        self.go(60)
        self.assertEqual(self.g.state().current.version, 3)
        self.assertIsNone(self.g.state().lock)
        self.assertEqual(self.events[-1][0], "finished")

    def test_autosaves_respect_interval(self):
        self.begin()
        for _ in range(12):
            self.ana.play()
            self.go(60)
        self.assertLessEqual(self.kinds().count("progress"), 3)

    def test_game_restart_is_not_a_close(self):
        self.begin()
        self.game = False
        self.go(40)
        self.game = True
        self.go(300)
        self.assertNotIn("finished", self.kinds())

    def test_game_never_opened(self):
        self.wa.start(self.w)
        self.go(700)
        self.assertIsNone(self.g.state().lock)
        self.assertIn("notice", self.kinds())

    def test_offline_while_playing_and_closing(self):
        self.begin()
        self.ana.play()

        def down(op, when):
            raise NetworkError("sin red")
        self.ana.backend.hook = down
        self.go(600)
        self.game = False
        self.go(200)
        self.assertEqual(self.kinds().count("problem"), 1)
        self.assertEqual(self.ana.visible(), [])
        self.ana.backend.hook = lambda *a: None
        self.go(60)
        self.assertEqual(self.events[-1][1].outcome, "published")

    def test_lost_lock_warns_once(self):
        self.begin()
        self.leo.engine.start(self.w, force=True)
        self.go(1200)
        self.assertEqual(self.kinds().count("lock_lost"), 1)
        self.leo.engine.finish()
        self.go(400)
        self.assertIn("lock_back", self.kinds())

    def test_regression_waits_for_answer(self):
        self.begin()
        self.ana.play(minutes=-5)
        self.game = False
        self.go(1500)
        self.assertEqual(self.kinds().count("regression"), 1)
        self.assertIsNotNone(self.g.state().lock)
        self.wa.answer_regression(False)
        self.assertIsNone(self.g.state().lock)
        self.assertEqual(self.g.state().current.version, 1)

    def test_app_reopened_after_power_cut(self):
        self.begin()
        node = self.ana.play()
        self.game = False
        self.ana.boot()
        self.new()
        self.wa.tick()
        self.assertEqual(self.g.lineage(self.g.state().current)[-1], node)

    def test_app_reopened_with_game_open(self):
        self.begin()
        self.ana.boot()
        self.new()
        self.g.cloud.now += 900
        self.wa.renew_tick()
        self.wa.tick()
        self.assertGreater(self.g.state().lock.expires_at, self.g.cloud.now + 1000)

    def test_tick_during_start_or_local_upload_does_not_close(self):
        """La vigilancia corre en otro hilo mientras el usuario inicia o resuelve."""
        self.now = 10_000  # la app lleva horas abierta
        threads = []

        def meddle(op, when):
            if op == "put" and when == "after":
                t = threading.Thread(target=self.wa.tick)
                threads.append(t)
                t.start()
                time.sleep(0.05)
        self.ana.play(parent=self.ana.engine.export_copy(self.w))
        self.ana.backend.hook = meddle
        self.assertEqual(self.ana.engine.resolve_local(self.w, "publish").outcome, "published")
        self.wa.start(self.w)
        [t.join(5) for t in threads]
        self.assertGreater(len(threads), 1)
        self.assertNotIn("finished", self.kinds())
        self.assertEqual(self.ana.engine.journal.active.phase, "playing")

    def test_close_now(self):
        self.begin()
        with self.assertRaises(SyncError):
            self.wa.close_now()
        self.game = False
        self.wa.close_now()
        self.assertIsNone(self.g.state().lock)


class GroupTest(unittest.TestCase):
    def setUp(self):
        self.b = MemoryBackend(Cloud())
        self.admin = grp.create_group(self.b, "Fábrica", "Leo")

    def test_people(self):
        ana = grp.add_member(self.b, " Ana ", None)
        with self.assertRaises(SyncError):
            grp.add_member(self.b, "ana")
        grp.edit_member(self.b, ana, active=False)
        g = grp.load_group(self.b)
        self.assertEqual(g.name_of(ana), "Ana")
        with self.assertRaises(AuthError):
            grp.check_member(g, ana)
        self.assertEqual(grp.add_member(self.b, "Ana", ana), ana)
        grp.check_member(grp.load_group(self.b), ana)
        with self.assertRaises(SyncError):
            grp.edit_member(self.b, self.admin, active=False)
        with self.assertRaises(SyncError):
            grp.create_group(self.b, "Otro", "X")

    def test_public_repo_refused(self):
        b = MemoryBackend(Cloud())
        b.is_private = lambda: False
        with self.assertRaises(SyncError):
            grp.create_group(b, "x", "y")
        self.assertEqual(b.c.docs, {})

    def test_invites(self):
        code = grp.Invite("o/r", "tok", "id").encode()
        self.assertEqual(grp.Invite.decode(f"  {code[:9]}\r\n{code[9:]} "), grp.Invite("o/r", "tok", "id"))
        for bad in ("", "hola", code[:-1], code.replace(".", ""), code[:12] + "x" + code[13:]):
            with self.assertRaises(SyncError):
                grp.Invite.decode(bad)


class ServiceTest(unittest.TestCase):
    def test_threads_end_to_end(self):
        """Hilos reales: jugar, autoguardar, cerrar y ver el mundo libre."""
        g = Group("ana")
        self.addCleanup(g.close)
        w = g.share()
        pc = g.pcs[0]
        b = MemoryBackend(g.cloud)
        me = grp.create_group(b, "G", "Ana")
        game = [False]
        sv = Service(Config("o/r", me, str(pc.saves), "pc1"), b, game_running=lambda: game[0],
                     launch_game=lambda: game.__setitem__(0, True), data=pc.root / "app",
                     tick=0.02, refresh=0.05, close_grace=0.1, retry=0.05)
        sv.run()
        self.addCleanup(sv.stop)
        started = []
        sv.submit(lambda: sv.play(w), started.append, started.append)
        seen = self.wait(sv, "call")
        seen[0](seen[1])
        self.assertIsInstance(started[0], Path)
        pc.play(parent=started[0])
        time.sleep(0.1)
        game[0] = False
        r = self.wait(sv, "finished")
        self.assertEqual(r.outcome, "published")
        self.assertIsNone(g.state().lock)

    def wait(self, sv, kind):
        end = time.time() + 15
        while time.time() < end:
            k, d = sv.events.get(timeout=15)
            if k == kind:
                return d
            self.assertNotIn(k, ("problem", "offline"), d)
        self.fail(kind)

    def test_renew_access(self):
        g = Group("ana")
        self.addCleanup(g.close)
        b = MemoryBackend(g.cloud)
        b.set_token = lambda t: used.append(t)
        me = grp.create_group(b, "G", "Ana")
        used, saved = [], []
        sv = Service(Config("o/r", me, str(g.pcs[0].saves)), b, game_running=lambda: False,
                     launch_game=lambda: None, data=g.pcs[0].root / "app")
        sv.make_backend = lambda repo, token: b
        sv.save_token = lambda repo, token: saved.append(token)
        for bad in (grp.Invite("o/otro", "t", me), grp.Invite("o/r", "t", "otra")):
            with self.assertRaises(SyncError):
                sv.renew_access(bad.encode())
        self.assertEqual((used, saved), ([], []))
        sv.renew_access(grp.Invite("o/r", "nuevo", me).encode())
        self.assertEqual((used, saved), (["nuevo"], ["nuevo"]))

    def test_account_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("123", "SaveGames_backup", "server"):
                (Path(d) / n).mkdir()
            self.assertEqual([p.name for p in account_dirs(Path(d))], ["123"])


if __name__ == "__main__":
    unittest.main()
