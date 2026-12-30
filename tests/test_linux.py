"""Pruebas de la capa Linux: rutas XDG/Steam, token, instancia única y detección."""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from satisfactosync import config as cfg
from satisfactosync import group as grp
from satisfactosync import service
from satisfactosync.errors import SyncError
from satisfactosync.service import Service
from tests.helpers import Cloud, MemoryBackend

IS_LINUX = sys.platform.startswith("linux")
if IS_LINUX:
    from satisfactosync import linuxutil, sysutil


@unittest.skipUnless(IS_LINUX, "solo Linux")
class LinuxConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        env = {"HOME": str(self.home)}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("SATISFACTOSYNC_HOME", "SATISFACTOSYNC_SAVE_ROOT", "SATISFACTOSYNC_TOKEN_STORAGE",
                  "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "STEAM_DIR"):
            os.environ.pop(k, None)

    def test_xdg_dirs(self):
        os.environ["XDG_CONFIG_HOME"] = str(self.root / "cfg")
        os.environ["XDG_DATA_HOME"] = str(self.root / "data")
        self.assertEqual(cfg.config_path(), self.root / "cfg/SatisfactoSync/config.json")
        self.assertEqual(cfg.secrets_dir(), self.root / "cfg/SatisfactoSync/secrets")
        self.assertEqual(cfg.data_dir(), self.root / "data/SatisfactoSync")

    def test_default_dirs_under_home(self):
        self.assertEqual(cfg.config_dir(), self.home / ".config/SatisfactoSync")
        self.assertEqual(cfg.data_dir(), self.home / ".local/share/SatisfactoSync")

    def test_save_root_override(self):
        os.environ["SATISFACTOSYNC_SAVE_ROOT"] = str(self.root / "mis_guardados")
        self.assertEqual(cfg.save_root(), self.root / "mis_guardados")

    def test_steam_libraries_save_root_and_build(self):
        main = self.home / ".local/share/Steam"
        other = self.root / "juegos"
        sav = (other / linuxutil.SAVE_SUBPATH)
        sav.mkdir(parents=True)
        (sav / "account").mkdir()
        (main / "steamapps").mkdir(parents=True)
        (main / "steamapps/libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n'
            '\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % (main, other), "utf-8")
        ver = other / "steamapps/common/Satisfactory/Engine/Binaries/Win64"
        ver.mkdir(parents=True)
        (ver / "FactoryGameSteam-Win64-Shipping.version").write_text(
            '{"Changelist": 424242, "GameVersion": "1.2.5.3"}', "utf-8-sig")

        self.assertEqual(linuxutil.steam_libraries(), [main.resolve(), other.resolve()])
        self.assertEqual(cfg.save_root(), sav)
        self.assertEqual(linuxutil.installed_build(), 424242)

    def test_save_root_without_steam(self):
        r = cfg.save_root()
        self.assertTrue(str(r).endswith(str(linuxutil.SAVE_SUBPATH)))
        self.assertIsNone(linuxutil.installed_build())


@unittest.skipUnless(IS_LINUX, "solo Linux")
class LinuxPlatformTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Path(self.tmp.name) / "app"
        self.runtime = Path(self.tmp.name) / "run"
        self.runtime.mkdir()
        env = {"SATISFACTOSYNC_HOME": str(self.app), "XDG_RUNTIME_DIR": str(self.runtime)}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("SATISFACTOSYNC_TOKEN_STORAGE", None)

    def test_token_file_roundtrip(self):
        self.assertEqual(linuxutil._token_backend(), "file")  # en pruebas no toca el llavero
        linuxutil.save_token("ana/mundos", "ghp_secreto")
        f = linuxutil._token_file("ana/mundos")
        self.assertEqual(linuxutil.load_token("ana/mundos"), "ghp_secreto")
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(f.parent.stat().st_mode), 0o700)
        Service.save_token("ana/mundos", "ghp_nuevo")
        self.assertEqual(linuxutil.load_token("ana/mundos"), "ghp_nuevo")
        linuxutil.delete_token("ana/mundos")
        self.assertIsNone(linuxutil.load_token("ana/mundos"))

    def test_single_instance(self):
        first = linuxutil.claim_single_instance("SatisfactoSyncTest")
        self.assertIsNotNone(first)
        self.assertIsNone(linuxutil.claim_single_instance("SatisfactoSyncTest"))
        first.close()
        again = linuxutil.claim_single_instance("SatisfactoSyncTest")
        self.assertIsNotNone(again)
        again.close()

    def test_game_name_matching(self):
        self.assertTrue(linuxutil._is_game_name("FactoryGameSteam-Win64-Shipping.exe"))
        self.assertTrue(linuxutil._is_game_name(
            r"Z:\home\camilo\.local\share\Steam\steamapps\common\Satisfactory"
            r"\FactoryGameSteam\Binaries\Win64\FactoryGameSteam-Win64-Shipping.exe"))
        self.assertTrue(linuxutil._is_game_name("factorygame-win64-shipping.exe"))
        self.assertFalse(linuxutil._is_game_name("steamwebhelper"))
        self.assertFalse(linuxutil._is_game_name("python3"))
        self.assertFalse(linuxutil._is_game_name("FactoryGameSteam-Win64-Shipping.dll.bak"))

    def test_process_names_finds_self(self):
        names = linuxutil.process_names()
        self.assertTrue(any("python" in n.lower() for n in names))
        self.assertIsInstance(linuxutil.game_running(), bool)

    def test_notifier_can_be_disabled(self):
        os.environ["SATISFACTOSYNC_NO_NOTIFY"] = "1"
        n = linuxutil.Notifier()
        self.assertFalse(n.ok)
        n.show("título", "texto")  # no debe fallar ni avisar
        n.close()

    def test_sysutil_dispatch(self):
        self.assertIs(sysutil.game_running, linuxutil.game_running)
        self.assertIs(sysutil.installed_build, linuxutil.installed_build)
        self.assertIs(sysutil.save_token, linuxutil.save_token)


@unittest.skipUnless(IS_LINUX, "solo Linux")
class InviteEnvTest(unittest.TestCase):
    """Configuración automática a partir del código de invitación en el entorno."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Path(self.tmp.name) / "app"
        self.saves = Path(self.tmp.name) / "saves"
        self.saves.mkdir()
        env = {"SATISFACTOSYNC_HOME": str(self.app)}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("SATISFACTOSYNC_INVITE", "SATISFACTOSYNC_INVITE_FILE",
                  "SATISFACTOSYNC_SAVE_DIR", "SATISFACTOSYNC_SAVE_ROOT"):
            os.environ.pop(k, None)
        self.cloud = Cloud()
        self.backend = MemoryBackend(self.cloud)
        grp.create_group(self.backend, "Grupo", "Ana")
        self.member = grp.add_member(self.backend, "Luis")
        self.code = grp.Invite("ana/mundos", "tok-secreto", self.member).encode()
        self.factory = lambda repo, token: self.backend

    def test_join_with_code_saves_config_and_token(self):
        conf = service.join_with_code(self.code, save_dir=self.saves, backend_factory=self.factory)
        self.assertEqual((conf.repo, conf.member_id, conf.save_dir),
                         ("ana/mundos", self.member, str(self.saves)))
        self.assertEqual(linuxutil.load_token("ana/mundos"), "tok-secreto")
        again = cfg.Config.load()
        self.assertTrue(again.ready)
        self.assertEqual(again.member_id, self.member)

    def test_join_with_code_autodetects_save_dir(self):
        os.environ["SATISFACTOSYNC_SAVE_ROOT"] = str(self.saves)
        (self.saves / "123456").mkdir()
        conf = service.join_with_code(self.code, backend_factory=self.factory)
        self.assertEqual(conf.save_dir, str(self.saves / "123456"))

    def test_join_with_code_rejects_garbage(self):
        with self.assertRaises(SyncError):
            service.join_with_code("no-es-un-codigo", save_dir=self.saves,
                                   backend_factory=self.factory)

    def test_invite_from_env_variable_and_file(self):
        self.assertIsNone(service.invite_from_env())
        os.environ["SATISFACTOSYNC_INVITE"] = f"  {self.code}\n"
        self.assertEqual(service.invite_from_env(), self.code)
        os.environ.pop("SATISFACTOSYNC_INVITE")
        f = Path(self.tmp.name) / "invite.txt"
        f.write_text(self.code + "\n", "utf-8")
        os.environ["SATISFACTOSYNC_INVITE_FILE"] = str(f)
        self.assertEqual(service.invite_from_env(), self.code)


if __name__ == "__main__":
    unittest.main()
