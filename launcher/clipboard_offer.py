"""One bounded text offer for {clipboard}. Never classify and read via separate selections."""

import os
import re
import selectors
import subprocess
import sys
import tempfile
import time


def write_offer(directory, limit, state, source, reply):
    # Watch mode supplies CLIPBOARD_STATE and stdin from the *same* offer.
    # Only one callback gets to reply; no payload is ever written to disk.
    try:
        os.mkdir(os.path.join(directory, "first"))
    except FileExistsError:
        return
    data = source.read(limit + 1) if state == "data" else None
    size = len(data) if data is not None and len(data) <= limit else -1
    reply.write(size.to_bytes(4, "big", signed=True))
    if size > 0:
        reply.write(data)


def snippet_clipboard() -> str:
    from . import util
    # Earlier releases could report "data" even for marked offers. In 2.3
    # wl-paste recognizes x-kde-passwordManagerHint (as does Omarchy).
    v = re.match(r"wl-clipboard (\d+)\.(\d+)\b", util.run(["wl-paste", "--version"], timeout=2))
    if not v or (int(v[1]), int(v[2])) < (2, 3):
        raise util.ActionUnavailable("{clipboard} requires wl-clipboard 2.3 or later")
    try:
        with tempfile.TemporaryDirectory(prefix="launcher-offer-") as directory:
            # Bound the process group independently as well: restarting the
            # backend mid-read must not orphan a permanent clipboard watcher.
            proc = subprocess.Popen(["timeout", "--kill-after=1s", "2s", "wl-paste", "--type", "text", "--watch",
                                     sys.executable, __file__, directory, str(util.MAX_OUTPUT)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    env={k: v for k, v in os.environ.items() if k != "CLIPBOARD_STATE"}, start_new_session=True)
            try:
                # The watcher does not exit after a callback. Read one frame,
                # then stop it and its helpers even on timeout or excess data.
                frame = bytearray()
                deadline = time.monotonic() + 2
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while len(frame) <= util.MAX_OUTPUT + 4 and selector.select(max(0, deadline - time.monotonic())):
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk or time.monotonic() > deadline:
                            break
                        frame.extend(chunk)
                        if len(frame) >= 4:
                            size = int.from_bytes(frame[:4], "big", signed=True)
                            if size < 0:
                                raise util.ActionUnavailable("Cannot expand a sensitive or unavailable clipboard")
                            if size > util.MAX_OUTPUT:
                                break
                            if len(frame) == size + 4:
                                return frame[4:].decode("utf-8")
            finally:
                util.kill_group(proc)
                proc.stdout.close()
                proc.wait(timeout=1)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise util.ActionUnavailable("Could not read a classified text clipboard")


if __name__ == "__main__":
    write_offer(sys.argv[1], int(sys.argv[2]), os.environ.get("CLIPBOARD_STATE"), sys.stdin.buffer, sys.stdout.buffer)
