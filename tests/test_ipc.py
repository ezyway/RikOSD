import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from rikosd import ipc
from rikosd.config import runtime_dir, socket_path
from rikosd.device import Timing
from rikosd.monitor import Monitor


class OneShotServer(threading.Thread):
    """Accepts one Unix-socket connection, records the request, sends a reply."""

    def __init__(self, path: Path, reply: bytes | None = b'{"ok": true}\n'):
        super().__init__(daemon=True)
        self.path = path
        self.reply = reply
        self.received: list[bytes] = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.sock.listen(2)
        self.sock.settimeout(2.0)
        self.start()

    def run(self) -> None:
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(1.0)
            try:
                self.received.append(conn.recv(65536))
            except OSError:
                pass
            if self.reply is not None:
                try:
                    conn.sendall(self.reply)
                except OSError:
                    pass

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
        self.join(timeout=1.5)


class IpcTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runtime = runtime_dir()

    def server(self, reply: bytes | None = b'{"ok": true}\n') -> OneShotServer:
        server = OneShotServer(socket_path(), reply=reply)
        self.addCleanup(server.close)
        return server


class HelperTests(unittest.TestCase):
    def test_entry_command_prefers_checkout_launcher(self):
        cmd = ipc.entry_command("osd", "serve")
        self.assertEqual(cmd[0], ipc.sys.executable)
        self.assertTrue(cmd[1].endswith("bin/rikosd"))
        self.assertEqual(cmd[2:], ["osd", "serve"])

    def test_child_env_prepends_src_without_duplicates(self):
        src = str(ipc.repo_root() / "src")
        with mock.patch.dict(os.environ, {"PYTHONPATH": f"{src}{os.pathsep}/foo{os.pathsep}/bar"}):
            env = ipc.child_env()
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep), [src, "/foo", "/bar"])
        self.assertEqual(env["PYTHONPATH"].count(src), 1)

    def test_sanitize_color(self):
        self.assertEqual(ipc.sanitize_color("#5ac8fa"), "#5ac8fa")
        self.assertEqual(ipc.sanitize_color("  #FF9F0A "), "#ff9f0a")
        self.assertEqual(ipc.sanitize_color("#12345"), "#5ac8fa")
        self.assertEqual(ipc.sanitize_color("red"), "#5ac8fa")
        self.assertEqual(ipc.sanitize_color(None), "#5ac8fa")
        self.assertEqual(ipc.sanitize_color(123), "#5ac8fa")
        self.assertEqual(ipc.sanitize_color("bad", "#000000"), "#000000")
        self.assertEqual(ipc.sanitize_color("#abcdef", "#000000"), "#abcdef")

    def test_osd_message_for_reading(self):
        with Monitor.open(mock=True, timing=Timing.instant()) as monitor:
            monitor.capabilities()
            bri = monitor.read("brightness")
            msg = ipc.osd_message_for_reading(bri, monitor, accent="#ff9f0a")
            self.assertEqual(msg["title"], "Brightness")
            self.assertEqual(msg["value_text"], "95%")
            self.assertAlmostEqual(msg["fraction"], 0.95)
            self.assertEqual(msg["icon"], "display-brightness-symbolic")
            self.assertEqual(msg["accent"], "#ff9f0a")

            preset = monitor.read("color_preset")
            msg = ipc.osd_message_for_reading(preset, monitor)
            self.assertEqual(msg["title"], "Color preset")
            self.assertEqual(msg["value_text"], "User 1")
            self.assertIsNone(msg["fraction"])
            self.assertIsNone(msg["accent"])
            self.assertEqual(msg["icon"], "preferences-color-symbolic")


class RoundtripTests(IpcTestCase):
    def test_roundtrip_parses_reply_and_sends_json_line(self):
        server = self.server(b'{"ok": true, "pid": 42}\n')
        reply = ipc._roundtrip({"cmd": "ping"})
        self.assertEqual(reply, {"ok": True, "pid": 42})
        server.join(timeout=1.5)
        self.assertEqual(len(server.received), 1)
        self.assertTrue(server.received[0].endswith(b"\n"))
        self.assertEqual(json.loads(server.received[0]), {"cmd": "ping"})

    def test_roundtrip_empty_reply_is_ok(self):
        self.server(reply=None)
        self.assertEqual(ipc._roundtrip({"cmd": "hide"}), {"ok": True})

    def test_roundtrip_without_server_raises_oserror(self):
        with self.assertRaises(OSError):
            ipc._roundtrip({"cmd": "ping"}, timeout=0.2)

    def test_daemon_running(self):
        self.assertFalse(ipc.daemon_running())
        self.server(b'{"ok": true, "pid": 1}\n')
        self.assertTrue(ipc.daemon_running())

    def test_daemon_running_when_no_reply(self):
        self.server(reply=None)
        self.assertFalse(ipc.daemon_running())


class SendMessageTests(IpcTestCase):
    def test_send_message_with_running_daemon(self):
        server = self.server(b'{"ok": true, "visible": true}\n')
        with mock.patch("rikosd.ipc.autostart_daemon", side_effect=AssertionError("should not autostart")):
            reply = ipc.send_message({"cmd": "show"})
        self.assertEqual(reply, {"ok": True, "visible": True})
        server.join(timeout=1.5)
        self.assertEqual(json.loads(server.received[0]), {"cmd": "show"})

    def test_send_message_no_daemon_no_autostart(self):
        reply = ipc.send_message({"cmd": "ping"}, autostart=False)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "OSD daemon is not running")

    def test_send_message_autostart_failure_includes_log_tail(self):
        log = ipc.daemon_log_path()
        log.write_text("some old line\nGTK could not open display\n")
        with mock.patch("rikosd.ipc.autostart_daemon", return_value=False):
            reply = ipc.send_message({"cmd": "show"}, timeout=0.2)
        self.assertFalse(reply["ok"])
        self.assertIn("could not start the OSD daemon", reply["error"])
        self.assertIn(str(log), reply["error"])
        self.assertIn("GTK could not open display", reply["error"])

    def test_send_message_autostart_success(self):
        servers = []

        def fake_autostart() -> bool:
            servers.append(self.server(reply=b'{"ok": true, "started": true}\n'))
            return True

        with mock.patch("rikosd.ipc.autostart_daemon", side_effect=fake_autostart):
            reply = ipc.send_message({"cmd": "show"})
        self.assertEqual(reply, {"ok": True, "started": True})
        servers[0].join(timeout=1.5)
        self.assertEqual(json.loads(servers[0].received[0]), {"cmd": "show"})


class ShowOsdTests(unittest.TestCase):
    def capture(self, **kwargs):
        with mock.patch("rikosd.ipc.send_message", return_value={"ok": True}) as send:
            reply = ipc.show_osd(**kwargs)
        self.assertEqual(reply, {"ok": True})
        return send.call_args

    def test_show_osd_builds_message(self):
        args = self.capture(
            title="Brightness",
            value_text="95%",
            fraction=0.95,
            icon="display-brightness-symbolic",
            accent="#FF9F0A",
            timeout_ms=1234.9,
            autostart=False,
        )
        message = args.args[0]
        self.assertEqual(
            message,
            {
                "cmd": "show",
                "title": "Brightness",
                "text": "95%",
                "fraction": 0.95,
                "icon": "display-brightness-symbolic",
                "accent": "#ff9f0a",
                "timeout_ms": 1234,
            },
        )
        self.assertEqual(args.kwargs, {"autostart": False})

    def test_show_osd_defaults_and_clamping(self):
        args = self.capture(title="Title", value_text="Text", fraction=2.5)
        message = args.args[0]
        self.assertEqual(message["fraction"], 1.0)
        self.assertEqual(message["icon"], "emblem-system-symbolic")
        self.assertNotIn("accent", message)
        self.assertNotIn("timeout_ms", message)
        self.assertEqual(args.kwargs, {"autostart": True})

        args = self.capture(title="T", value_text="V", fraction=-1.0, accent="not-a-color")
        message = args.args[0]
        self.assertEqual(message["fraction"], 0.0)
        self.assertEqual(message["accent"], "#5ac8fa")

        args = self.capture(title="T", value_text="V")
        self.assertNotIn("fraction", args.args[0])


if __name__ == "__main__":
    unittest.main()
