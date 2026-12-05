"""Small helpers shared by the providers: running things, the clipboard, paths."""

from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

HOME = Path.home()
OMARCHY_PATH = os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy"
STATE = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "omarchy-launcher"
CONFIG = HOME / ".config/omarchy/omarchy-launcher.json"
USER_DIR = HOME / ".config/omarchy/launcher"
PLUGIN_DIR = Path(__file__).resolve().parent.parent
MAX_JSON = 8 * 1024 * 1024
MAX_OUTPUT = 4 * 1024 * 1024


def read_bounded(path, limit=MAX_JSON) -> bytes:
    """Read local data without blocking on special files or racing a growing file."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Not a regular file within the size limit")
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError("File exceeds size limit")
        return data


def write_private_json(path, data, *, indent=None) -> None:
    directory = Path(path).parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".{Path(path).name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent, allow_nan=False)
            if indent is not None:
                f.write("\n")
            if f.tell() > MAX_JSON:
                raise ValueError("File exceeds size limit")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(path or ""))))


def tilde(path: str | Path) -> str:
    """A path the way people write it: ~/Work instead of /home/me/Work."""
    p = str(path)
    home = str(HOME)
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


# Every command runs in a session of its own (start_new_session), never in the
# backend's: 1Password authorizes op per session, and that authorization is
# meant for the launcher's own op calls only (providers/onepassword.py), not
# for scripts, shell commands or menu conditions that happen to call op.

def kill_group(proc: subprocess.Popen) -> None:
    """Stop a command and everything it started (its own session = its own process group)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


class OutputLimitExceeded(subprocess.SubprocessError):
    pass


class ActionUnavailable(RuntimeError):
    """A desktop helper failed to start or complete the requested action."""


def _limited_output(proc, timeout: float, limit: int) -> tuple[str, str]:
    deadline = time.monotonic() + timeout
    buffers = [bytearray(), bytearray()]
    remaining = limit
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ, 0)
        selector.register(proc.stderr, selectors.EVENT_READ, 1)
        while selector.get_map():
            wait = deadline - time.monotonic()
            if wait <= 0:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            for key, _ in selector.select(wait):
                data = os.read(key.fd, min(65536, remaining + 1))
                if not data:
                    selector.unregister(key.fileobj)
                    continue
                remaining -= len(data)
                if remaining < 0:
                    raise OutputLimitExceeded(f"Output exceeded {limit} bytes")
                buffers[key.data].extend(data)
        proc.wait(timeout=max(0, deadline - time.monotonic()))
    return tuple(buf.decode("utf-8", "replace") for buf in buffers)


def communicate(argv: list[str], timeout: float, cwd: str | None = None,
                env: dict | None = None, *, max_output: int = MAX_OUTPUT) -> tuple[int, str, str]:
    """(returncode, stdout, stderr). On a timeout the whole process group goes, not
    just the direct child: `a | b` in a shell would otherwise leave `a` running.
    Output that isn't valid UTF-8 is decoded with replacement characters."""
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=cwd, env=env, start_new_session=True)
    return collect_output(proc, timeout, max_output)


def collect_output(proc, timeout: float, max_output: int) -> tuple[int, str, str]:
    """Collect a child started in its own process group."""
    try:
        out, err = _limited_output(proc, timeout, max_output)
    except (subprocess.TimeoutExpired, OutputLimitExceeded, OSError):
        kill_group(proc)
        proc.wait(timeout=1)
        raise
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None and not pipe.closed:
                pipe.close()
    return proc.returncode, out, err


def run(argv: list[str], timeout: float = 3, cwd: str | None = None) -> str:
    """Run a command and return its stdout ("" on any failure)."""
    try:
        code, out, _ = communicate(argv, timeout, cwd=cwd)
        return out if code == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def run_ok(argv: list[str], timeout: float = 5) -> tuple[bool, str]:
    """Run a command; (succeeded, stdout + stderr)."""
    try:
        code, out, err = communicate(argv, timeout)
        return code == 0, (out + err).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)


def spawn(argv: list[str], cwd: str | None = None, env: dict | None = None) -> None:
    """Start something that outlives the launcher, in its own session."""
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=full_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError) as e:
        raise ActionUnavailable(f"Could not start {os.path.basename(argv[0])}: {getattr(e, 'strerror', None) or e}") from None
    threading.Thread(target=proc.wait, daemon=True).start()


def spawn_shell(command: str, cwd: str | None = None) -> None:
    """A command line from the user's own config (menu actions, settings): bash -lc."""
    spawn(["bash", "-lc", "--", command], cwd=cwd)


def app(argv: list[str], cwd: str | None = None) -> None:
    """Start a GUI program the way Omarchy does, as its own systemd scope."""
    spawn(["setsid", "uwsm-app", "--"] + argv if have("uwsm-app") else argv, cwd=cwd)


def open_target(target: str) -> None:
    """Open a web URL or file. Never interpret a file name as a URI scheme or option."""
    if not isinstance(target, str) or not target or "\x00" in target:
        return
    if not is_http_url(target):
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
            return
        target = os.path.abspath(target)
    app(["xdg-open", target])


def is_http_url(value) -> bool:
    if not isinstance(value, str) or len(value) > 8192 or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        return False
    try:
        url = urllib.parse.urlsplit(value)
        return url.scheme in ("https", "http") and bool(url.hostname) and url.username is None and (
            url.port is None or 1 <= url.port <= 65535
        )
    except ValueError:
        return False


def window_address(value) -> str:
    m = re.fullmatch(r"(?:0x)?([a-fA-F0-9]{1,16})", str(value or ""), re.I)
    return "0x" + m[1].lower() if m and int(m[1], 16) else ""


def hypr_dispatch(lua: str, *legacy: str) -> bool:
    if run(["hyprctl", "dispatch", lua], timeout=2).strip() == "ok":
        return True
    return bool(legacy) and run(["hyprctl", "dispatch", *legacy], timeout=2).strip() == "ok"


def terminal(argv: list[str] | None = None, cwd: str | None = None) -> None:
    """Open the default terminal, optionally running a command, in a folder."""
    cmd = ["xdg-terminal-exec"]
    if cwd:
        cmd.append(f"--dir={cwd}")
    app(cmd + (argv or []))


def editor(path: str) -> None:
    spawn(["omarchy-launch-editor", str(path)])


def escape_markup(text: str) -> str:
    """Notification bodies may be read as markup; titles, errors and names come from elsewhere."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def notify(title: str, body: str = "", icon: str = "") -> None:
    argv = ["notify-send", "-a", "Launcher"]
    if icon:
        argv += ["-i", icon]
    # D-Bus summaries are plain text; the body explicitly allows markup.
    try:
        spawn(argv + ["--", str(title)] + ([escape_markup(body)] if body else []))
    except ActionUnavailable:
        pass


def copy(text: str, sensitive: bool = False) -> bool:
    """Put text on the clipboard. Sensitive text is kept out of Omarchy's history."""
    argv = ["wl-copy", "--type", "text/plain"]
    if sensitive:
        argv.append("--sensitive")
    try:
        subprocess.run(argv, input=text, text=True, timeout=3, start_new_session=True, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise ActionUnavailable("Could not copy to the clipboard (wl-copy)") from None
    return True


def copy_files(paths: list[str]) -> None:
    uris = "".join(Path(p).absolute().as_uri() + "\r\n" for p in paths)
    try:
        subprocess.run(["wl-copy", "--type", "text/uri-list"], input=uris, text=True, timeout=3,
                       start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ActionUnavailable("Could not copy files to the clipboard (wl-copy)") from None


def prepare_paste(text: str, sensitive: bool = False) -> None:
    """Prepare a copy after dismissal; only the overlay may send the paste key."""
    if not have("wtype"):
        raise ActionUnavailable("Pasting requires wtype")
    copy(text, sensitive=sensitive)
    if sensitive:
        clear_clipboard_after(1, text)


def clear_clipboard_after(seconds: int, secret: str) -> None:
    """Empty the clipboard after a while, if it still holds the secret.

    Done here, in the backend, so nothing about the secret (not even a hash)
    ends up in another process's arguments, where `ps` would show it.
    """
    if seconds <= 0:
        return
    import hashlib
    import hmac
    digest = hashlib.sha256(secret.encode()).digest()

    def check():
        current = run(["wl-paste", "--no-newline", "--type", "text/plain"], timeout=3)
        if current and hmac.compare_digest(hashlib.sha256(current.encode()).digest(), digest):
            try:
                spawn(["wl-copy", "--clear"])
            except ActionUnavailable:
                notify("Launcher", "Could not clear the clipboard")

    t = threading.Timer(seconds, check)
    t.daemon = True
    t.start()
