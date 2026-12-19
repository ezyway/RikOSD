import json
import os
import socket
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from rikosd import osd


class StubDaemon:
    def __init__(self):
        self.messages = []

    def dispatch(self, msg):
        self.messages.append(msg)
        if msg.get("cmd") == "ping":
            return {"ok": True, "pid": 1234}
        return {"ok": True, "echo": msg}


def ipc_request(path: Path, payload: bytes, timeout: float = 2.0) -> bytes:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(path))
        if payload:
            sock.sendall(payload)
        else:
            sock.shutdown(socket.SHUT_WR)
        data = b""
        while b"\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        return data
    finally:
        sock.close()


class CssAndConstantsTests(unittest.TestCase):
    def test_color_rgb(self):
        self.assertEqual(osd._color_rgb("#5ac8fa"), (90, 200, 250))
        self.assertEqual(osd._color_rgb("#ff9f0a"), (255, 159, 10))
        self.assertEqual(osd._color_rgb("#000000"), (0, 0, 0))

    def test_build_css_default_accent(self):
        css = osd.build_css()
        self.assertIn("rgba(90, 200, 250, 0.18)", css)
        self.assertIn("rgba(90, 200, 250, 0.28)", css)
        self.assertIn("color: #5ac8fa;", css)
        self.assertIn("background-color: #5ac8fa;", css)
        self.assertIn(".osd-card", css)
        self.assertIn("border-radius: 22px", css)
        self.assertIn(".osd-progress", css)

    def test_build_css_custom_accent(self):
        css = osd.build_css("#ff9f0a")
        self.assertIn("rgba(255, 159, 10, 0.18)", css)
        self.assertIn("color: #ff9f0a;", css)
        self.assertNotIn("90, 200, 250", css)
        self.assertIn("font-size: 23px", css)

    def test_constants(self):
        self.assertEqual(osd.OSD_HEIGHT, 112)
        self.assertEqual(osd.DEFAULT_ICON, "dialog-information-symbolic")
        self.assertIn("emblem-system-symbolic", osd.FALLBACK_ICONS)


class BackendSelectionTests(unittest.TestCase):
    def test_existing_display_forces_x11(self):
        env = dict(os.environ)
        env["DISPLAY"] = ":5"
        env["GDK_BACKEND"] = "wayland"
        with mock.patch.dict(os.environ, env, clear=True):
            osd._disable_wayland_backend()
            self.assertEqual(os.environ["GDK_BACKEND"], "x11")
            self.assertEqual(os.environ["DISPLAY"], ":5")

    def test_detects_x0_socket(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "GDK_BACKEND")}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("rikosd.osd.os.path.exists", return_value=True):
                osd._disable_wayland_backend()
            self.assertEqual(os.environ["DISPLAY"], ":0")
            self.assertEqual(os.environ["GDK_BACKEND"], "x11")

    def test_no_x11_available(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "GDK_BACKEND")}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("rikosd.osd.os.path.exists", return_value=False):
                osd._disable_wayland_backend()
            self.assertNotIn("GDK_BACKEND", os.environ)
            self.assertNotIn("DISPLAY", os.environ)


class IpcServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "osd.sock"
        self.daemon = StubDaemon()
        self.server = osd.OsdIpcServer(self.daemon, self.path)
        self.addCleanup(self._stop_server)
        self.server.start()

    def _stop_server(self):
        self.server.stop()
        self.server.join(timeout=2.0)

    def test_socket_permissions(self):
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_ping_roundtrip(self):
        data = ipc_request(self.path, b'{"cmd":"ping"}\n')
        self.assertEqual(json.loads(data), {"ok": True, "pid": 1234})
        self.assertEqual(self.daemon.messages, [{"cmd": "ping"}])

    def test_multiple_requests_and_ordering(self):
        for i in range(3):
            payload = json.dumps({"cmd": "show", "n": i}).encode() + b"\n"
            reply = json.loads(ipc_request(self.path, payload))
            self.assertEqual(reply["echo"]["n"], i)
        self.assertEqual(len(self.daemon.messages), 3)

    def test_invalid_json(self):
        data = ipc_request(self.path, b"this is not json\n")
        reply = json.loads(data)
        self.assertFalse(reply["ok"])
        self.assertIn("invalid JSON", reply["error"])
        self.assertEqual(self.daemon.messages, [])

    def test_non_object_json(self):
        data = ipc_request(self.path, b"[1, 2, 3]\n")
        reply = json.loads(data)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "message must be a JSON object")
        self.assertEqual(self.daemon.messages, [])

    def test_empty_connection_is_ignored(self):
        self.assertEqual(ipc_request(self.path, b""), b"")
        # Server is still alive and serving after the empty connection.
        data = ipc_request(self.path, b'{"cmd":"ping"}\n')
        self.assertEqual(json.loads(data)["pid"], 1234)

    def test_stop_removes_socket_and_stops_thread(self):
        self._stop_server()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.server.is_alive())
        # Cleanup runs again safely.
        self.server.stop()


class QuitTests(unittest.TestCase):
    def test_quit_stops_server_hides_window_and_quits_loop(self):
        from types import SimpleNamespace

        class FakeLoop:
            def __init__(self):
                self.quit_calls = 0

            def quit(self):
                self.quit_calls += 1

        class FakeWindow:
            def __init__(self):
                self.hidden = False

            def hide(self):
                self.hidden = True

        class FakeServer:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        daemon = osd.OsdDaemon.__new__(osd.OsdDaemon)
        daemon._quitting = False
        daemon._hide_timer_id = None
        daemon._fade_timer_id = None
        daemon._position_timer_id = None
        daemon._GLib = SimpleNamespace(source_remove=lambda _id: None)
        daemon._server = FakeServer()
        daemon.window = FakeWindow()
        daemon._loop = FakeLoop()

        self.assertFalse(daemon.quit())
        self.assertTrue(daemon._quitting)
        self.assertTrue(daemon._server.stopped)
        self.assertTrue(daemon.window.hidden)
        self.assertEqual(daemon._loop.quit_calls, 1)
        # Second call is a no-op.
        daemon.quit()
        self.assertEqual(daemon._loop.quit_calls, 1)


class SingleInstanceAndSocketOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "osd.sock"

    def test_instance_lock_is_exclusive_and_released_on_close(self):
        first = osd._acquire_instance_lock(self.path)
        self.assertIsNotNone(first)
        try:
            self.assertEqual((self.path.parent / "osd.sock.lock").read_text().strip(), str(os.getpid()))
            self.assertIsNone(osd._acquire_instance_lock(self.path))
        finally:
            first.close()
        again = osd._acquire_instance_lock(self.path)
        self.assertIsNotNone(again)
        again.close()

    def test_stop_does_not_remove_replaced_socket(self):
        daemon = StubDaemon()
        server = osd.OsdIpcServer(daemon, self.path)
        server.start()
        self.assertTrue(self.path.exists())
        # Simulate a newer daemon taking over the socket path.
        self.path.unlink()
        self.path.write_text("replacement")
        server.stop()
        server.join(timeout=2.0)
        self.assertFalse(server.is_alive())
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.read_text(), "replacement")


class MenuHelperTests(unittest.TestCase):
    def test_step_menu_value_continuous_and_menu(self):
        from rikosd.features import FEATURES_BY_KEY

        bri = FEATURES_BY_KEY["brightness"]
        self.assertEqual(osd.step_menu_value(bri, 95, 100, +1, step=5), 100)
        self.assertEqual(osd.step_menu_value(bri, 98, 100, +1, step=5), 100)
        self.assertEqual(osd.step_menu_value(bri, 2, 100, -1, step=5), 0)
        self.assertEqual(osd.step_menu_value(bri, 50, 100, -1, step=5), 45)

        preset = FEATURES_BY_KEY["color_preset"]
        self.assertEqual(osd.step_menu_value(preset, 0x0B, 0x0B, +1), 0x01)  # wraps
        self.assertEqual(osd.step_menu_value(preset, 0x01, 0x0B, -1), 0x0B)  # wraps back
        self.assertEqual(osd.step_menu_value(preset, 0x01, 0x0B, +1), 0x02)
        self.assertEqual(osd.step_menu_value(preset, 0x99, 0x0B, +1), 0x01)

    def test_menu_css_classes_present(self):
        css = osd.build_css("#ff9f0a")
        self.assertIn(".osd-menu-card", css)
        self.assertIn(".osd-menu-row-selected", css)
        self.assertIn("button.osd-menu-btn", css)
        self.assertIn("button.osd-menu-profile", css)

    def test_handle_message_menu_actions(self):
        events = []
        daemon = osd.OsdDaemon.__new__(osd.OsdDaemon)
        daemon._menu_visible = False
        daemon._visible = False
        daemon.open_menu = lambda *, mock=False, bus=None: (
            events.append(("open", mock, bus)),
            setattr(daemon, "_menu_visible", True),
        )
        daemon.close_menu = lambda: (
            events.append(("close",)),
            setattr(daemon, "_menu_visible", False),
        )
        daemon.hide_now = lambda: events.append(("hide",))

        self.assertEqual(
            daemon.handle_message({"cmd": "menu", "action": "toggle", "mock": True, "bus": 9}),
            {"ok": True, "menu_visible": True},
        )
        self.assertEqual(
            daemon.handle_message({"cmd": "menu", "action": "toggle"}),
            {"ok": True, "menu_visible": False},
        )
        self.assertEqual(
            daemon.handle_message({"cmd": "menu", "action": "open"}),
            {"ok": True, "menu_visible": True},
        )
        self.assertEqual(
            daemon.handle_message({"cmd": "menu", "action": "close"}),
            {"ok": True, "menu_visible": False},
        )
        bad = daemon.handle_message({"cmd": "menu", "action": "dance"})
        self.assertFalse(bad["ok"])
        self.assertEqual(
            events,
            [("open", True, 9), ("close",), ("open", False, None), ("close",)],
        )

        reply = daemon.handle_message({"cmd": "ping"})
        self.assertIn("menu_visible", reply)
        self.assertFalse(reply["menu_visible"])


if __name__ == "__main__":
    unittest.main()
