"""Opt-in integration tests. Start a private compositor, never use the live clipboard."""

import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(os.environ.get("LAUNCHER_TEST_WAYLAND") == "1", "requires headless Sway; set LAUNCHER_TEST_WAYLAND=1")
class WaylandClipboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for command in ("sway", "wl-copy", "wl-paste", "timeout"):
            if not shutil.which(command):
                raise RuntimeError(f"Wayland clipboard checks require {command}")
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        runtime = Path(directory.name)
        # A standard-stream Wayland FD would override WAYLAND_DISPLAY.
        cls.env = {k: v for k, v in os.environ.items()
                   if k not in ("WAYLAND_SOCKET", "WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK", "I3SOCK")}
        cls.env.update(XDG_RUNTIME_DIR=str(runtime), WLR_BACKENDS="headless", WLR_RENDERER="pixman",
                       WLR_LIBINPUT_NO_DEVICES="1")
        # Do not let the test instance update desktop environment variables in the
        # user's D-Bus/systemd session.
        cls.env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        log = tempfile.TemporaryFile()
        cls.addClassCleanup(log.close)
        config = runtime / "sway.conf"
        config.write_text("xwayland disable\n")
        cls.compositor = subprocess.Popen(["sway", "-c", str(config)], stdin=subprocess.DEVNULL,
                                          stdout=log, stderr=log, env=cls.env, start_new_session=True)
        cls.addClassCleanup(cls.stop, cls.compositor)
        deadline = time.monotonic() + 5
        while cls.compositor.poll() is None and time.monotonic() < deadline:
            socket = next((p for p in runtime.glob("wayland-*") if p.is_socket()), None)
            if socket:
                cls.env["WAYLAND_DISPLAY"] = socket.name
                return
            time.sleep(0.025)
        log.seek(0)
        raise RuntimeError(f"Could not start headless Sway:\n{log.read().decode(errors='replace')}")

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=3)

    def paste(self):
        self.assertIsNone(self.compositor.poll(), "private compositor exited")
        result = subprocess.run(["wl-paste", "--no-newline", "--type", "text/plain"], env=self.env,
                                capture_output=True, timeout=1)
        if result.returncode:
            self.assertEqual((result.returncode, result.stderr.strip()), (1, b"Nothing is copied"))
        return result.stdout

    def copy_and_kill_backend(self, value, seconds):
        source = ("import signal, sys\n"
                  "from launcher.util import copy\n"
                  "copy(sys.stdin.read(), sensitive=True, expires_in=int(sys.argv[1]))\n"
                  "print('ready', flush=True)\n"
                  "signal.pause()\n")
        with subprocess.Popen([sys.executable, "-c", source, str(seconds)], env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              start_new_session=True) as backend:
            try:
                backend.stdin.write(value)
                backend.stdin.close()
                with selectors.DefaultSelector() as selector:
                    selector.register(backend.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=4), "backend did not confirm the copy")
                    self.assertEqual(backend.stdout.readline(), b"ready\n")
                self.assertEqual(self.paste(), value)
                types = subprocess.check_output(["wl-paste", "--list-types"], env=self.env, timeout=1)
                self.assertIn(b"x-kde-passwordManagerHint", types.splitlines())
            finally:
                self.stop(backend)

    def test_owner_expires_after_backend_sigkill(self):
        value = b"fixture with trailing newline\n"
        self.copy_and_kill_backend(value, 3)
        self.assertEqual(self.paste(), value)
        deadline = time.monotonic() + 4
        while self.paste() and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertEqual(self.paste(), b"")

    def test_replacement_owner_keeps_even_identical_text(self):
        value = b"same content, newer clipboard owner"
        self.copy_and_kill_backend(value, 2)
        subprocess.run(["wl-copy", "--type", "text/plain"], env=self.env, input=value, check=True,
                       timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(2.1)
        self.assertEqual(self.paste(), value)
