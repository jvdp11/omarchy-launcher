"""Publish one sensitive Wayland offer with a lifetime independent of Launcher."""

import os
import secrets
import selectors
import subprocess
import sys
import tempfile
import threading
import time

from . import util

STARTUP = 3
READY = b"ready\n"


def publish(text: str, seconds: int) -> None:
    if not util.have("wl-copy") or not util.have("wl-paste"):
        raise util.ActionUnavailable("Sensitive copies require wl-clipboard")
    if seconds > 0 and not util.have("timeout"):
        raise util.ActionUnavailable("Expiring copies require GNU timeout")
    try:
        # Provide complete input without putting the secret in argv, the
        # environment, or a pipe the backend could leave half-written.
        with os.fdopen(os.memfd_create("launcher-clipboard", os.MFD_CLOEXEC), "w+b") as data:
            data.write(text.encode())
            data.seek(0)
            deadline = time.monotonic() + STARTUP
            proc = subprocess.Popen([sys.executable, "-B", "-m", "launcher.clipboard_owner",
                                     str(seconds), str(deadline)], cwd=util.PLUGIN_DIR,
                                    stdin=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        with proc.stdout as ready, selectors.DefaultSelector() as selector:
            threading.Thread(target=proc.wait, daemon=True).start()
            selector.register(ready, selectors.EVENT_READ)
            if selector.select(max(0, deadline - time.monotonic()) + 0.25) and os.read(ready.fileno(), len(READY)) == READY:
                return
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    raise util.ActionUnavailable("Could not copy to the clipboard")


def _serve(seconds: int, deadline: float) -> None:
    # wl-copy temporarily spools stdin. This supervisor cleans up its
    # per-copy directory even if the backend dies before publication.
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm"
    with tempfile.TemporaryDirectory(prefix="launcher-clipboard-", dir=runtime) as staging:
        marker = "text/x-launcher-" + secrets.token_hex(16)
        if time.monotonic() >= deadline:
            return
        # The outer cap is a fallback if this supervisor dies. Normally the
        # full configured timer starts only after the compositor confirms the offer.
        argv = ["wl-copy", "--foreground", "--sensitive", "--type", marker]
        if seconds > 0:
            argv = ["timeout", "--kill-after=1s", f"{seconds + STARTUP}s"] + argv
        proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, TMPDIR=staging), start_new_session=True)
        try:
            while proc.poll() is None and (remaining := deadline - time.monotonic()) > 0:
                # wl-copy adds standard text formats alongside this marker.
                # Probe metadata only; never read back the secret or clear globally.
                offered = util.run(["wl-paste", "--list-types"], timeout=min(remaining, 0.25))
                if marker in offered.splitlines() and time.monotonic() < deadline and proc.poll() is None:
                    try:
                        os.write(sys.stdout.fileno(), READY)
                    except BrokenPipeError:
                        pass  # the backend went away; keep the timed offer
                    proc.wait(timeout=seconds or None)
                    return
                time.sleep(min(0.02, max(0, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            pass
        finally:
            if proc.poll() is None:
                util.kill_group(proc)
                proc.wait(timeout=1)


if __name__ == "__main__":
    _serve(int(sys.argv[1]), float(sys.argv[2]))
