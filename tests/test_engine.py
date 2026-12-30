import random
import threading
import unittest

from satisfactosync.errors import *  # noqa: F403
from satisfactosync.savefile import read_header
from tests.helpers import Crash, Group, make_save

EXPIRE = 21 * 60


class Base(unittest.TestCase):
    def setUp(self):
        self.g = Group("ana", "leo")
        self.addCleanup(self.g.close)
        self.w = self.g.share()
        self.ana, self.leo = self.g.pcs


class NormalUse(Base):
    def test_share_hides_and_other_continues(self):
        self.assertEqual(self.ana.visible(), [])
        path = self.leo.engine.start(self.w)
        self.assertTrue(path.exists())
        node = self.leo.play()
        r = self.leo.engine.finish()
        self.assertEqual((r.outcome, r.version), ("published", 2))
        self.assertEqual(self.leo.visible(), [])
        w = self.g.check(self)
        self.assertIsNone(w.lock)
        self.assertTrue(w.current.final)
        self.assertEqual(self.g.lineage(w.current), [self.g.first, node])

    def test_busy_for_others_until_upload_ends(self):
        self.ana.engine.start(self.w)
        with self.assertRaises(WorldBusy) as e:
            self.leo.engine.start(self.w)
        self.assertEqual(e.exception.lock.member, "ana")
        self.assertIsNone(self.leo.engine.journal.active)
        self.ana.play()
        self.ana.engine.finish()
        self.leo.engine.start(self.w)

    def test_no_new_save_releases_without_version(self):
        self.ana.engine.start(self.w)
        self.ana.play("OtroMundo")
        self.assertEqual(self.ana.engine.finish().outcome, "nothing")
        w = self.g.check(self)
        self.assertIsNone(w.lock)
        self.assertEqual(w.current.version, 1)
        self.assertEqual(len(self.ana.visible("OtroMundo")), 1)

    def test_progress_publishes_only_newest_once(self):
        e = self.ana.engine
        e.start(self.w)
        self.ana.play(name="a.sav")
        self.ana.play(name="b.sav")
        self.assertEqual(e.publish_progress().version, 2)
        self.assertEqual(e.publish_progress().outcome, "nothing")
        r = e.finish()
        self.assertEqual(r.outcome, "nothing")
        self.assertEqual(self.g.state().current.version, 2)

    def test_clock_behind_does_not_lose_progress(self):
        self.g.close()
        g = Group("ana", "leo")
        self.addCleanup(g.close)
        w = g.share()
        leo = g.pcs[1]
        leo.skew = -10 * 86400
        path = leo.engine.start(w)
        leo.play(parent=path)
        self.assertEqual(leo.engine.finish().outcome, "published")

    def test_duplicate_session_and_backups_hidden(self):
        self.leo.play(name="x.sav")
        with self.assertRaises(DuplicateSession):
            self.leo.engine.share_world("Fabrica", "Otra")
        self.assertEqual(len(self.leo.visible()), 1)
        self.ana.engine.start(self.w)
        (self.ana.backups / "old.sav").write_bytes(make_save("Fabrica", 1, 5))
        self.ana.engine.finish()
        self.assertEqual(list(self.ana.backups.iterdir()), [])


class Relief(Base):
    """La tabla de la regla de relevo del plan."""

    def setUp(self):
        super().setUp()
        self.ana.engine.start(self.w)
        self.ana.play()
        self.ana.engine.publish_progress()  # v2
        self.lost = self.ana.play()  # se va la luz sin subir esto

    def test_lock_still_valid(self):
        self.assertEqual(self.ana.boot().recover(False).outcome, "published")
        self.assertIn(self.lost, self.g.lineage(self.g.check(self).current))

    def test_expired_but_nobody_took_it(self):
        self.g.cloud.now += EXPIRE
        self.assertEqual(self.ana.boot().recover(False).outcome, "published")

    def test_other_playing_without_publishing(self):
        self.g.cloud.now += EXPIRE
        self.leo.engine.start(self.w)
        self.assertEqual(self.ana.boot().recover(False).outcome, "conflict")
        w = self.g.check(self)
        self.assertEqual(w.lock.member, "leo")
        self.assertEqual(self.ana.visible(), [])

    def test_other_published(self):
        self.g.cloud.now += EXPIRE
        self.leo.engine.start(self.w)
        node = self.leo.play()
        self.leo.engine.finish()
        self.assertEqual(self.ana.boot().recover(False).outcome, "conflict")
        w = self.g.check(self)
        self.assertEqual(self.g.lineage(w.current)[-1], node)
        self.assertEqual(len(w.conflicts), 1)

    def test_other_left_without_publishing(self):
        self.g.cloud.now += EXPIRE
        self.leo.engine.start(self.w)
        self.leo.engine.finish()
        self.assertEqual(self.ana.boot().recover(False).outcome, "published")

    def test_original_host_still_playing_is_told(self):
        self.g.cloud.now += EXPIRE
        self.leo.engine.start(self.w)
        with self.assertRaises(LockLost):
            self.ana.engine.renew()
        self.assertEqual(self.ana.engine.publish_progress().outcome, "conflict")
        self.ana.play()
        self.assertEqual(self.ana.engine.finish().outcome, "conflict")
        self.assertEqual(len(self.g.check(self).conflicts), 1)

    def test_force(self):
        self.leo.engine.start(self.w, force=True)
        with self.assertRaises(LockLost):
            self.ana.engine.renew()
        self.assertIn("forzó", self.g.state().events[-1]["action"])

    def test_accept_conflict_becomes_baseline(self):
        self.test_other_published()
        before = self.g.state()
        self.leo.engine.resolve_conflict(self.w, before.conflicts[0].asset, True)
        w = self.g.check(self)
        self.assertEqual(w.conflicts, [])
        self.assertIn(self.lost, self.g.lineage(w.current))
        self.assertIn(before.current.asset, [v.asset for v in w.history])

    def test_app_restart_with_game_running(self):
        self.g.cloud.now += 600
        self.assertEqual(self.ana.boot().recover(True).outcome, "resumed")
        self.assertEqual(self.g.state().lock.expires_at, self.g.cloud.now + 1200)


class LocalFiles(Base):
    def test_exported_copy_played_without_app(self):
        path = self.ana.engine.export_copy(self.w)
        node = self.ana.play(parent=path)
        with self.assertRaises(LocalChanges):
            self.ana.engine.start(self.w)
        self.assertIsNone(self.g.state().lock)
        self.assertEqual(self.ana.engine.resolve_local(self.w, "publish").outcome, "published")
        self.assertEqual(self.g.lineage(self.g.check(self).current)[-1], node)
        self.ana.engine.start(self.w)

    def test_exported_copy_after_others_advanced(self):
        self.ana.play(parent=self.ana.engine.export_copy(self.w))
        self.leo.engine.start(self.w)
        self.leo.play()
        self.leo.engine.finish()
        self.assertEqual(self.ana.engine.resolve_local(self.w, "publish").outcome, "conflict")

    def test_private_world_same_name_is_untouched(self):
        self.leo.play(name="privado.sav")
        with self.assertRaises(LocalChanges):
            self.leo.engine.start(self.w)
        self.assertTrue((self.leo.saves / "privado.sav").exists())
        self.leo.engine.resolve_local(self.w, "aside")
        self.assertEqual(len(list((self.leo.root / "vault").rglob("*privado.sav"))), 1)

    def test_untouched_export_is_hidden_silently(self):
        self.ana.engine.export_copy(self.w)
        self.ana.engine.start(self.w)

    def test_regression(self):
        path = self.ana.engine.start(self.w)
        self.ana.play(parent=path, minutes=-5)
        self.assertEqual(self.ana.engine.publish_progress().outcome, "regressed")
        with self.assertRaises(RegressionNeedsConfirmation):
            self.ana.engine.finish()
        self.assertEqual(self.ana.engine.finish("discard").outcome, "nothing")
        self.assertEqual(self.g.state().current.version, 1)

    def test_truncated_save_falls_back(self):
        self.ana.engine.start(self.w)
        good = self.ana.play(name="a.sav")
        self.ana.play(name="b.sav", bad_md5=True)
        r = self.ana.engine.finish()
        self.assertEqual((r.outcome, len(r.corrupt)), ("published", 1))
        self.assertEqual(self.g.lineage(self.g.state().current)[-1], good)

    def test_garbage_files_ignored(self):
        (self.ana.saves / "ServerManager_V2.sav").write_bytes(b"\1\2" * 50)
        self.ana.engine.start(self.w)
        self.ana.engine.finish()
        self.assertTrue((self.ana.saves / "ServerManager_V2.sav").exists())

    def test_offline_play(self):
        self.ana.engine.start(self.w)
        self.ana.engine.finish()
        self.ana.engine.start_offline(self.w)
        self.ana.play()
        self.assertEqual(self.ana.engine.finish().outcome, "published")

    def test_corrupt_download_releases_lock(self):
        w = self.g.state()
        self.g.cloud.blobs[w.current.asset] = b"roto"
        with self.assertRaises(CorruptDownload):
            self.leo.engine.start(self.w)
        self.assertIsNone(self.g.state().lock)
        self.assertIsNone(self.leo.engine.journal.active)

    def test_retention(self):
        for _ in range(4):
            self.ana.engine.start(self.w)
            for _ in range(8):
                self.ana.play()
                self.ana.engine.publish_progress()
            self.ana.engine.finish()
        w = self.g.check(self)
        self.assertEqual(len(w.history), 10 + 4 - 1)
        self.assertEqual(set(self.g.cloud.blobs), w.assets())


class Races(Base):
    def test_many_start_at_once(self):
        g = Group(*[f"p{i}" for i in range(8)])
        self.addCleanup(g.close)
        w = g.share()
        barrier, wins = threading.Barrier(8), []

        def go(pc):
            waited = []

            def hook(op, when):
                if op == "put" and when == "before" and not waited:
                    waited.append(1)
                    barrier.wait(10)  # todos leyeron el mundo como libre
            pc.backend.hook = hook
            try:
                pc.engine.start(w)
                wins.append(pc.name)
            except WorldBusy:
                pass
        ts = [threading.Thread(target=go, args=(p,)) for p in g.pcs]
        [t.start() for t in ts]
        [t.join(20) for t in ts]
        self.assertEqual(len(wins), 1)
        self.assertEqual(g.state().lock.member, wins[0])

    def test_renewal_in_flight_cannot_retake_after_finish(self):
        self.ana.engine.start(self.w)
        self.ana.play()
        fired = []

        def hook(op, when):
            if op == "put" and when == "before" and not fired:
                fired.append(1)
                self.ana.engine.finish()
        self.ana.backend.hook = hook
        self.ana.engine.renew()
        self.assertTrue(fired)
        self.assertIsNone(self.g.state().lock)


class LostResponse(Base):
    """GitHub aceptó la publicación, pero la respuesta nunca llegó."""

    def lose_next_put(self):
        def hook(op, when):
            if (op, when) == ("put", "after"):
                self.ana.backend.hook = lambda *a: None
                raise NetworkError("respuesta perdida")
        self.ana.backend.hook = hook

    def test_newer_save_before_retrying(self):
        self.ana.engine.start(self.w)
        self.ana.play()
        self.lose_next_put()
        with self.assertRaises(NetworkError):
            self.ana.engine.publish_progress()
        self.ana.play()
        r = self.ana.engine.finish()
        self.assertEqual((r.outcome, r.version), ("published", 3))
        self.assertEqual(self.g.check(self).conflicts, [])

    def test_other_continued_from_it(self):
        self.ana.engine.start(self.w)
        self.ana.play()
        self.lose_next_put()
        with self.assertRaises(NetworkError):
            self.ana.engine.finish()
        self.leo.engine.start(self.w)
        self.leo.play()
        self.leo.engine.finish()
        r = self.ana.boot().recover(False)
        self.assertEqual((r.outcome, r.version), ("published", 2))
        self.assertEqual(self.g.check(self).conflicts, [])


class Faults(unittest.TestCase):
    """Corta la partida en cada paso posible y comprueba que nada se pierde."""

    def scenario(self, stop_at, kind, takeover):
        g = Group("ana", "leo")
        self.addCleanup(g.close)
        w = g.share()
        ana, leo = g.pcs
        ana.boot()
        count = [0]

        def step(*_):
            count[0] += 1
            if count[0] == stop_at:
                raise kind("corte")
        ana.backend.hook = step
        save, store = ana.engine.journal.save, ana.engine.store

        def journal_save():
            if kind is Crash:
                step()
            save()
            if kind is Crash:
                step()
        ana.engine.journal.save = journal_save
        for name in ("snapshot", "place", "hide"):
            def wrap(fn):
                def f(*a, **k):
                    out = fn(*a, **k)
                    if kind is Crash:
                        step()
                    return out
                return f
            setattr(store, name, wrap(getattr(store, name)))
        nodes, hit = [], False
        for act in (lambda: ana.engine.start(w), lambda: nodes.append(ana.play()),
                    ana.engine.publish_progress, lambda: nodes.append(ana.play()),
                    ana.engine.finish):
            try:
                act()
            except (Crash, NetworkError):
                hit = True
                if act is not ana.engine.publish_progress or kind is Crash:
                    break
        ana.boot()
        if takeover:
            g.cloud.now += EXPIRE
            leo.engine.start(w)
            leo.play()
            leo.engine.finish()
        ana.engine.recover(False)
        self.assertIsNone(ana.engine.journal.active)
        state = g.check(self)
        self.assertIsNone(state.lock)
        self.assertEqual(ana.visible(), [])
        kept = {n for v in state.history + state.conflicts for n in g.lineage(v)}
        self.assertLessEqual(set(nodes), kept)
        if not takeover:
            self.assertEqual(state.conflicts, [])
            self.assertEqual(g.lineage(state.current), [g.first] + nodes)
        # El mundo sigue siendo jugable para todos.
        for pc in (leo, ana):
            pc.engine.start(w)
            pc.engine.finish()
        g.close()
        return hit

    def every_step(self, kind, takeover):
        k = 1
        while self.scenario(k, kind, takeover):
            k += 1
        self.assertGreater(k, 15)

    def test_crash(self):
        self.every_step(Crash, False)

    def test_crash_and_relief(self):
        self.every_step(Crash, True)

    def test_network(self):
        self.every_step(NetworkError, False)

    def test_network_and_relief(self):
        self.every_step(NetworkError, True)


class Simulation(unittest.TestCase):
    """Partidas al azar con cortes: historia lineal y ningún guardado perdido."""

    def seeds(self, start):
        for seed in range(start, start + 15):
            with self.subTest(seed=seed):
                self.run_seed(random.Random(seed))

    def test_seeds_0(self):
        self.seeds(0)

    def test_seeds_15(self):
        self.seeds(15)

    def test_seeds_30(self):
        self.seeds(30)

    def test_seeds_45(self):
        self.seeds(45)

    def run_seed(self, rnd):
        g = Group("a", "b", "c", keep=1000)
        w = g.share()
        nodes = {g.first}
        for _ in range(60):
            pc = rnd.choice(g.pcs)
            g.cloud.now += rnd.choice([1, 60, 600, 1300])

            def flaky(op, when):
                if rnd.random() < 0.06:
                    raise NetworkError("corte") if rnd.random() < 0.6 else Crash()
            pc.backend.hook = flaky
            try:
                if not pc.engine.journal.active:
                    pc.engine.start(w, force=rnd.random() < 0.1)
                elif pc.engine.journal.active.phase != "playing":
                    pc.engine.recover(False)
                else:
                    act = rnd.randrange(5)
                    if act == 0:
                        pc.engine.finish()
                    elif act == 1:
                        pc.engine.publish_progress()
                    elif act == 2:
                        pc.engine.renew()
                    else:
                        nodes.add(pc.play())
            except (NetworkError, WorldBusy, LockLost):
                pass
            except Crash:
                pc.boot()
        for pc in g.pcs:
            pc.boot().recover(False)
        state = g.check(self)
        self.assertIsNone(state.lock)
        prev = []
        for v in state.history:
            line = g.lineage(v)
            self.assertEqual(line[:len(prev)], prev, "una versión pisó progreso ajeno")
            prev = line
        kept = {n for v in state.history + state.conflicts for n in g.lineage(v)}
        self.assertEqual(nodes - kept, set())
        g.close()


class Header(unittest.TestCase):
    def test_versions_and_unicode(self):
        import pathlib
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "a.sav"
            for version in (13, 14):
                p.write_bytes(make_save("Fábrica ñ", 3600, 77, version=version))
                h = read_header(p)
                self.assertEqual((h.session_name, h.play_seconds, h.ticks, h.checksum_ok),
                                 ("Fábrica ñ", 3600, 77, True))
            for junk in (b"", b"\0" * 200, make_save("x", 1, 1)[:30]):
                p.write_bytes(junk)
                with self.assertRaises(InvalidSave):
                    read_header(p)


if __name__ == "__main__":
    unittest.main()
