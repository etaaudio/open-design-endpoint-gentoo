"""Browser terminals for rpi-audio-web: one program on a pseudo-terminal, over a WebSocket.

Only the programs in APPS can run, never a shell, and they run as the panel's own
unprivileged user. The terminal lives exactly as long as its WebSocket: closing
the terminal in the page (or the tab, or losing the connection) hangs the program
up and kills it.

Browser -> Pi: binary frames are keystrokes; a text frame {"resize": [cols, rows]}
resizes. Pi -> browser: binary frames of terminal output. Standard library only
(RFC 6455, the parts a browser uses).
"""
import base64
import hashlib
import json
import os
import select
import shutil
import signal
import socket
import struct
import threading
import time
from pathlib import Path

import monitors

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_SESSIONS = 6   # one per monitor
HOME = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rpi-audio-web")) / "term-home"

# id -> (label, argv): the monitors in monitors.py and eta-tui, and nothing else
APPS = {k: (m["label"], m["argv"]) for k, m in monitors.MONITORS.items()}
APPS["eta-tui"] = ("eta-tui", ["eta-tui", "--socket", "/run/eta-rx/eta-rx.sock"])   # the ETA page

_sessions = 0
_lock = threading.Lock()


class WebSocketError(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def available() -> dict:
    """The apps that are installed: id -> label."""
    return {k: label for k, (label, argv) in APPS.items() if shutil.which(argv[0])}


def _prepare_home() -> None:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    htoprc = HOME / ".config/htop/htoprc"
    if not htoprc.exists():   # the user's own changes in htop are kept after this
        htoprc.parent.mkdir(parents=True, exist_ok=True)
        htoprc.write_text(monitors.HTOPRC, encoding="utf-8")


# ------------------------------------------------------------------ framing
def _read_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise WebSocketError("closed")
        buf += chunk
    return buf


def read_frame(sock):
    """One frame from the browser: (opcode, payload). Client frames are masked."""
    b1, b2 = _read_exact(sock, 2)
    opcode, masked, length = b1 & 0x0F, b2 & 0x80, b2 & 0x7F
    if not masked:
        raise WebSocketError("unmasked client frame")
    if length == 126:
        length = struct.unpack(">H", _read_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _read_exact(sock, 8))[0]
    if length > 1 << 16:
        raise WebSocketError("frame too large")
    mask = _read_exact(sock, 4)
    data = bytearray(_read_exact(sock, length))
    for i in range(length):
        data[i] ^= mask[i % 4]
    return opcode, bytes(data)


def frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    if n < 126:
        head = struct.pack(">BB", 0x80 | opcode, n)
    elif n < 1 << 16:
        head = struct.pack(">BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack(">BBQ", 0x80 | opcode, 127, n)
    return head + payload


# ------------------------------------------------------------------ session
def run(sock, app: str, cols: int = 100, rows: int = 30) -> None:
    """Serve one terminal on an upgraded socket until either side ends it."""
    global _sessions
    import fcntl
    import pty
    import termios

    label, argv = APPS[app]
    with _lock:
        if _sessions >= MAX_SESSIONS:
            sock.sendall(frame(0x8, struct.pack(">H", 1013) + b"too many terminals open"))
            return
        _sessions += 1
    pid = fd = None
    try:
        _prepare_home()
        pid, fd = pty.fork()
        if pid == 0:  # child: the program, alone in its own session
            env = {"TERM": "xterm-256color", "HOME": str(HOME), "LANG": "C.UTF-8",
                   "PATH": "/usr/local/bin:/usr/bin:/bin", "COLORTERM": "truecolor"}
            try:
                os.execvpe(argv[0], argv, env)
            finally:
                os._exit(127)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        sock.setblocking(True)
        while True:
            ready, _, _ = select.select([sock, fd], [], [], 30)
            if not ready:
                sock.sendall(frame(0x9, b""))   # ping: notice a vanished browser
                continue
            if fd in ready:
                try:
                    out = os.read(fd, 16384)
                except OSError:
                    out = b""
                if not out:                     # the program exited
                    sock.sendall(frame(0x8, struct.pack(">H", 1000) + f"{label} ended".encode()))
                    return
                sock.sendall(frame(0x2, out))
            if sock in ready:
                opcode, data = read_frame(sock)
                if opcode == 0x8:               # the browser closed the terminal
                    sock.sendall(frame(0x8, struct.pack(">H", 1000)))
                    return
                if opcode == 0x9:
                    sock.sendall(frame(0xA, data))
                elif opcode == 0x2:
                    os.write(fd, data)
                elif opcode == 0x1:
                    try:
                        msg = json.loads(data)
                        c, r = (int(x) for x in msg["resize"])
                        if 10 <= c <= 500 and 5 <= r <= 200:
                            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", r, c, 0, 0))
                            os.kill(pid, signal.SIGWINCH)
                    except (ValueError, KeyError, TypeError, OSError):
                        pass
    except (WebSocketError, OSError, socket.error):
        pass                                    # connection gone: end the program below
    finally:
        if pid:
            _end(pid)
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        with _lock:
            _sessions -= 1


def _end(pid: int) -> None:
    """Hang up, then kill: the program never outlives its terminal."""
    for sig, wait in ((signal.SIGHUP, 1.0), (signal.SIGTERM, 1.0), (signal.SIGKILL, 2.0)):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                return
            if done:
                return
            time.sleep(0.05)
