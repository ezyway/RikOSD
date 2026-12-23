import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from rikosd import config as C
from rikosd.errors import ConfigError


class ConfigLoadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write(self, text: str, name: str = "config.toml") -> Path:
        path = self.dir / name
        path.write_text(text)
        return path

    def test_missing_file_returns_defaults_copy(self):
        cfg = C.load_config(self.dir / "nope.toml")
        self.assertEqual(cfg, C.DEFAULTS)
        cfg["device"]["bus"] = 7
        self.assertIsNone(C.DEFAULTS["device"]["bus"])

    def test_full_and_partial_merge(self):
        path = self.write(
            """
[device]
bus = 9

[profiles.night]
brightness = 30
volume = 10
"""
        )
        cfg = C.load_config(path, strict=True)
        self.assertEqual(cfg["device"]["bus"], 9)
        self.assertEqual(cfg["profiles"]["night"], {"brightness": 30, "volume": 10})

        partial = self.write("[profiles.night]\nbrightness = 50\n", "partial.toml")
        cfg = C.load_config(partial, strict=True)
        self.assertEqual(cfg["profiles"]["night"], {"brightness": 50})
        self.assertIsNone(cfg["device"]["bus"])

    def test_device_bus_coercion(self):
        path = self.write('[device]\nbus = "12"\n')
        self.assertEqual(C.load_config(path)["device"]["bus"], 12)
        bad = self.write('[device]\nbus = "abc"\n', "bad.toml")
        self.assertIsNone(C.load_config(bad)["device"]["bus"])

    def test_invalid_toml(self):
        path = self.write("this is [not toml")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            cfg = C.load_config(path)
        self.assertEqual(cfg, C.DEFAULTS)
        self.assertIn("ignoring invalid config", stderr.getvalue())
        with self.assertRaises(ConfigError):
            C.load_config(path, strict=True)

    def test_explicit_path_and_env_path(self):
        path = self.write("[device]\nbus = 7\n")
        with mock.patch.dict(os.environ, {"RIKOSD_CONFIG": str(path)}):
            self.assertEqual(C.config_path(), path)
            self.assertEqual(C.load_config()["device"]["bus"], 7)

    def test_env_override_for_config_path(self):
        env_path = self.dir / "env.toml"
        env_path.write_text("[device]\nbus = 8\n")
        explicit = self.write("[device]\nbus = 9\n")
        with mock.patch.dict(os.environ, {"RIKOSD_CONFIG": str(env_path)}):
            self.assertEqual(C.load_config()["device"]["bus"], 8)
            # Explicit argument wins over the environment.
            self.assertEqual(C.load_config(explicit, strict=True)["device"]["bus"], 9)


class BusAndMockHelperTests(unittest.TestCase):
    def test_resolve_bus_precedence(self):
        cfg = {"device": {"bus": 7}}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RIKOSD_BUS", None)
            self.assertIsNone(C.resolve_bus(None, None))
            self.assertEqual(C.resolve_bus(3, cfg), 3)
            self.assertEqual(C.resolve_bus(None, cfg), 7)
            with mock.patch.dict(os.environ, {"RIKOSD_BUS": "5"}):
                self.assertEqual(C.resolve_bus(None, cfg), 5)
                self.assertEqual(C.resolve_bus(3, cfg), 3)
            with mock.patch.dict(os.environ, {"RIKOSD_BUS": "not-a-number"}):
                self.assertEqual(C.resolve_bus(None, cfg), 7)

    def test_env_mock(self):
        with mock.patch.dict(os.environ, {"RIKOSD_MOCK": ""}):
            self.assertFalse(C.env_mock(False))
            self.assertTrue(C.env_mock(True))
        for truthy in ("1", "true", "TRUE", "yes", "on"):
            with mock.patch.dict(os.environ, {"RIKOSD_MOCK": truthy}):
                self.assertTrue(C.env_mock(False), truthy)
        for falsy in ("0", "false", "no", ""):
            with mock.patch.dict(os.environ, {"RIKOSD_MOCK": falsy}):
                self.assertFalse(C.env_mock(False), falsy)


class RuntimePathTests(unittest.TestCase):
    def test_runtime_dir_uses_xdg_runtime_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
                path = C.runtime_dir()
                self.assertEqual(path, Path(tmp) / "rikosd")
                self.assertTrue(path.is_dir())
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)
                self.assertEqual(C.bus_lock_path(9), path / "i2c-bus-9.lock")

    def test_runtime_dir_fallback_without_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
            with mock.patch.dict(os.environ, env, clear=True):
                with mock.patch("rikosd.config.tempfile.gettempdir", return_value=tmp):
                    path = C.runtime_dir()
                    self.assertEqual(path, Path(tmp) / f"rikosd-{os.getuid()}")
                    self.assertTrue(path.is_dir())

    def test_repo_root(self):
        root = C.repo_root()
        self.assertTrue((root / "bin" / "rikosd").exists())
        self.assertTrue((root / "src" / "rikosd" / "config.py").exists())


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.cfg_file = self.dir / "config.toml"

    def test_config_profiles_and_validation(self):
        self.cfg_file.write_text(
            """
[profiles.night]
brightness = 25
color_preset = "5000 K"

[profiles.day]
brightness = 90
volume = 30
"""
        )
        cfg = C.load_config(self.cfg_file, strict=True)
        self.assertEqual(cfg["profiles"]["night"], {"brightness": 25, "color_preset": "5000 K"})
        self.assertEqual(cfg["profiles"]["day"], {"brightness": 90, "volume": 30})

        bad = self.dir / "bad.toml"
        bad.write_text('[profiles.night]\nbrightness = true\n')
        with self.assertRaises(ConfigError):
            C.load_config(bad, strict=True)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            cfg2 = C.load_config(bad)
        self.assertEqual(cfg2["profiles"], {})

    def test_saved_profiles_roundtrip_and_merge(self):
        self.cfg_file.write_text('[profiles.night]\nbrightness = 20\n[profiles.day]\nbrightness = 85\n')
        cfg = C.load_config(self.cfg_file, strict=True)
        saved_path = C.profiles_path(self.cfg_file)
        C.save_profile("night", {"brightness": 35, "volume": 10}, saved_path)
        C.save_profile("movie", {"brightness": 60, "contrast": 95}, saved_path)

        merged = C.all_profiles(cfg, cfg_file=self.cfg_file)
        self.assertEqual(merged["day"], ("config.toml", {"brightness": 85}))
        self.assertEqual(merged["night"], ("profiles.json", {"brightness": 35, "volume": 10}))
        self.assertEqual(merged["movie"], ("profiles.json", {"brightness": 60, "contrast": 95}))

        self.assertTrue(C.delete_profile("movie", saved_path))
        self.assertFalse(C.delete_profile("missing", saved_path))
        self.assertNotIn("movie", C.load_saved_profiles(saved_path))

    def test_profile_name_validation(self):
        self.assertEqual(C.validate_profile_name("night-mode_1.0"), "night-mode_1.0")
        for bad in ("", "bad name", "../escape", "-leading"):
            with self.assertRaises(ConfigError, msg=bad):
                C.validate_profile_name(bad)


if __name__ == "__main__":
    unittest.main()
