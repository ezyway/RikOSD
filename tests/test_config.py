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
        cfg["osd"]["accent"] = "#000000"
        self.assertEqual(C.DEFAULTS["osd"]["accent"], "#5ac8fa")

    def test_full_and_partial_merge(self):
        path = self.write(
            """
[osd]
accent = "#ff9f0a"
hide_after_ms = 2500
position = "top-right"
margin = 20
width = 520

[device]
bus = 9
"""
        )
        cfg = C.load_config(path)
        self.assertEqual(cfg["osd"]["accent"], "#ff9f0a")
        self.assertEqual(cfg["osd"]["hide_after_ms"], 2500)
        self.assertEqual(cfg["osd"]["position"], "top-right")
        self.assertEqual(cfg["osd"]["margin"], 20)
        self.assertEqual(cfg["osd"]["width"], 520)
        self.assertEqual(cfg["device"]["bus"], 9)
        # Unspecified keys keep defaults.
        self.assertEqual(cfg["osd"]["monitor"], "HDMI-1")

        partial = self.write("[osd]\naccent = \"#123456\"\n", "partial.toml")
        cfg = C.load_config(partial)
        self.assertEqual(cfg["osd"]["accent"], "#123456")
        self.assertEqual(cfg["osd"]["width"], 472)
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

    def test_invalid_position_corrected_or_rejected(self):
        path = self.write('[osd]\nposition = "diagonal"\n')
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            cfg = C.load_config(path)
        self.assertEqual(cfg["osd"]["position"], "bottom-center")
        self.assertIn("invalid osd.position", stderr.getvalue())
        with self.assertRaises(ConfigError):
            C.load_config(path, strict=True)

    def test_out_of_range_numbers(self):
        path = self.write("[osd]\nhide_after_ms = 50\nmargin = -3\nwidth = 100\n")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            cfg = C.load_config(path)
        self.assertEqual(cfg["osd"]["hide_after_ms"], 1600)
        self.assertEqual(cfg["osd"]["margin"], 64)
        self.assertEqual(cfg["osd"]["width"], 472)
        for bad in (
            "[osd]\nhide_after_ms = 50\n",
            "[osd]\nhide_after_ms = 999999\n",
            "[osd]\nmargin = -1\n",
            "[osd]\nwidth = 100\n",
            '[osd]\nwidth = "wide"\n',
            "[osd]\nhide_after_ms = true\n",
        ):
            p = self.write(bad, "badnum.toml")
            with self.assertRaises(ConfigError, msg=bad):
                C.load_config(p, strict=True)

    def test_non_string_accent_resets_to_default(self):
        path = self.write("[osd]\naccent = 123\n")
        cfg = C.load_config(path)
        self.assertEqual(cfg["osd"]["accent"], "#5ac8fa")

    def test_explicit_path_and_env_path(self):
        path = self.write('[osd]\naccent = "#abcdef"\n')
        with mock.patch.dict(os.environ, {"RIKOSD_CONFIG": str(path)}):
            self.assertEqual(C.config_path(), path)
            self.assertEqual(C.load_config()["osd"]["accent"], "#abcdef")

    def test_env_override_for_config_path(self):
        env_path = self.dir / "env.toml"
        env_path.write_text('[osd]\nwidth = 480\n')
        explicit = self.write('[osd]\nwidth = 500\n')
        with mock.patch.dict(os.environ, {"RIKOSD_CONFIG": str(env_path)}):
            self.assertEqual(C.load_config()["osd"]["width"], 480)
            # Explicit argument wins over the environment.
            self.assertEqual(C.load_config(explicit, strict=True)["osd"]["width"], 500)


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
                self.assertEqual(C.socket_path(), path / "osd.sock")
                self.assertEqual(C.daemon_log_path(), path / "osd.log")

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


if __name__ == "__main__":
    unittest.main()
