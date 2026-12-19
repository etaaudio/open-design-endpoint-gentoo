#!/usr/bin/env python3
"""rpi-audio-web: a small control panel, served to the local network, that switches
the Pi's audio endpoints on and off. Python standard library only.

It runs as an unprivileged user. Reading unit state uses `systemctl show`, which
needs no privileges; changing it goes through `sudo -n svcctl`, a root-owned
helper that only acts on the units listed in endpoints.json.

    server.py [--port 80] [--bind ::]     serve
    server.py --set-password [--default]  read a new password from stdin
"""
import argparse
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
try:
    import pwd
except ImportError:  # not on Windows, where the tests run
    pwd = None
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path

SHARE = Path(os.environ.get("AUDIO_WEB_SHARE", "/usr/share/rpi-audio-web"))
STATE = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rpi-audio-web"))
PASSWORD_FILE = STATE / "password"
DEFAULT_MARKER = STATE / "password-is-default"
SERVICE_USER = os.environ.get("AUDIO_WEB_USER", "rpi-audio-web")
SYSTEMCTL = os.environ.get("AUDIO_WEB_SYSTEMCTL", "systemctl").split()
SVCCTL = os.environ.get("AUDIO_WEB_SUDO", "sudo -n").split() + [
    os.environ.get("AUDIO_WEB_SVCCTL", "/usr/lib/rpi-audio-web/svcctl")]

ITERATIONS = 200_000
SESSION_TTL = 12 * 3600
MIN_PASSWORD = 8
LOCKOUT_AFTER, LOCKOUT_SECONDS = 5, 60
COOKIE = "rpi_audio_session"
STATIC = {  # path -> (file, content type)
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
ENDPOINT_ID = re.compile(r"^/api/endpoints/([a-z0-9-]+)$")


def load_endpoints():
    return json.loads((SHARE / "endpoints.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def check_password(password: str) -> bool:
    try:
        algo, iterations, salt, digest = PASSWORD_FILE.read_text().strip().split("$")
    except (OSError, ValueError):
        return False
    if algo != "pbkdf2_sha256":
        return False
    got = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(got.hex(), digest)


def write_password(password: str, default: bool = False) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = PASSWORD_FILE.with_name("password.tmp")
    tmp.write_text(hash_password(password) + "\n")
    os.chmod(tmp, 0o600)
    if pwd and os.geteuid() == 0:  # set by root (build or rpi-audio-web-passwd): hand it to the service user
        try:
            user = pwd.getpwnam(SERVICE_USER)
            for path in (STATE, tmp):
                os.chown(path, user.pw_uid, user.pw_gid)
        except KeyError:
            pass
    os.replace(tmp, PASSWORD_FILE)
    if default:
        DEFAULT_MARKER.touch()
    else:
        DEFAULT_MARKER.unlink(missing_ok=True)


# ------------------------------------------------------------------ sessions
class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.tokens = {}    # token -> expiry
        self.failures = {}  # client ip -> (count, locked until)

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.tokens[token] = time.time() + SESSION_TTL
        return token

    def valid(self, token) -> bool:
        if not token:
            return False
        with self.lock:
            expiry = self.tokens.get(token)
            if expiry is None or expiry < time.time():
                self.tokens.pop(token, None)
                return False
            return True

    def drop(self, token=None):
        with self.lock:
            if token is None:
                self.tokens.clear()
            else:
                self.tokens.pop(token, None)

    def locked_for(self, ip) -> int:
        with self.lock:
            count, until = self.failures.get(ip, (0, 0))
            return max(0, int(until - time.time()))

    def record(self, ip, ok: bool):
        with self.lock:
            if ok:
                self.failures.pop(ip, None)
                return
            count, _ = self.failures.get(ip, (0, 0))
            count += 1
            until = time.time() + LOCKOUT_SECONDS if count >= LOCKOUT_AFTER else 0
            self.failures[ip] = (0 if until else count, until)


SESSIONS = Sessions()


# ------------------------------------------------------------------ systemd
def unit_states(units):
    """systemctl show for several units -> {unit: {property: value}}."""
    props = "Id,LoadState,ActiveState,SubState,UnitFileState"
    out = subprocess.run([*SYSTEMCTL, "show", f"--property={props}", "--", *units],
                         capture_output=True, text=True, timeout=15).stdout
    states = {}
    for block in out.strip().split("\n\n"):
        info = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if "Id" in info:
            states[info["Id"]] = info
    return states


def endpoint_view(endpoints):
    units = [u for e in endpoints for u in e["units"]]
    states = unit_states(units)
    view = []
    for e in endpoints:
        main = states.get(e["units"][0], {})
        installed = main.get("LoadState") == "loaded"
        active = main.get("ActiveState", "inactive")
        view.append({
            "id": e["id"],
            "name": e["name"],
            "desc": e["desc"],
            "note": e.get("note"),
            "installed": installed,
            "enabled": main.get("UnitFileState", "").startswith("enabled"),
            "state": active if installed else "missing",
            "detail": main.get("SubState", ""),
        })
    return view


def change(endpoint_id: str, action: str):
    result = subprocess.run([*SVCCTL, action, endpoint_id], capture_output=True, text=True, timeout=90)
    return result.returncode == 0, (result.stderr or result.stdout).strip()


# ------------------------------------------------------------------ HTTP
def client_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return addr.is_private or addr.is_loopback or addr.is_link_local


def host_allowed(host: str) -> bool:
    """Refuse DNS-rebinding: the Host header must be an IP, a .local name or this host."""
    if not host:
        return False
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    name = name.strip("[]").lower()
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    me = socket.gethostname().lower()
    return name in ("localhost", me, f"{me}.local") or name.endswith(".local")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "rpi-audio-web"
    sys_version = ""
    endpoints = []

    # -- helpers
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.client_address[0], fmt % args))

    def send(self, status, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def error(self, status, message):
        self.send(status, {"error": message})

    def token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return None

    def authed(self):
        return SESSIONS.valid(self.token())

    def json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 4096:
            raise ValueError("body too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data

    def gate(self) -> bool:
        if not client_allowed(self.client_address[0]):
            self.error(HTTPStatus.FORBIDDEN, "local network only")
            return False
        if not host_allowed(self.headers.get("Host", "")):
            self.error(HTTPStatus.MISDIRECTED_REQUEST, "unknown host name")
            return False
        return True

    # -- GET
    def do_GET(self):
        if not self.gate():
            return
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.send(HTTPStatus.OK, (SHARE / name).read_bytes(), ctype)
        if path == "/api/session":
            return self.send(HTTPStatus.OK, {
                "authenticated": self.authed(),
                "hostname": socket.gethostname(),
                "defaultPassword": DEFAULT_MARKER.exists(),
                "passwordSet": PASSWORD_FILE.exists(),
            })
        if path == "/api/endpoints":
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            try:
                return self.send(HTTPStatus.OK, endpoint_view(self.endpoints))
            except (OSError, subprocess.SubprocessError) as e:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"systemctl failed: {e}")
        self.error(HTTPStatus.NOT_FOUND, "not found")

    do_HEAD = do_GET

    # -- POST
    def do_POST(self):
        if not self.gate():
            return
        # CSRF: browsers only send this header from our own page's fetch()
        if self.headers.get("X-Requested-With") != "rpi-audio-web" or \
                not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.error(HTTPStatus.FORBIDDEN, "bad request origin")
        try:
            data = self.json_body()
        except ValueError as e:
            return self.error(HTTPStatus.BAD_REQUEST, str(e))
        path = self.path.split("?", 1)[0]
        ip = self.client_address[0]

        if path == "/api/login":
            wait = SESSIONS.locked_for(ip)
            if wait:
                return self.error(HTTPStatus.TOO_MANY_REQUESTS, f"too many attempts, wait {wait} s")
            ok = check_password(str(data.get("password", "")))
            SESSIONS.record(ip, ok)
            if not ok:
                time.sleep(1)
                return self.error(HTTPStatus.UNAUTHORIZED, "wrong password")
            cookie = f"{COOKIE}={SESSIONS.create()}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}"
            return self.send(HTTPStatus.OK, {"ok": True}, headers={"Set-Cookie": cookie})

        if path == "/api/logout":
            SESSIONS.drop(self.token())
            return self.send(HTTPStatus.OK, {"ok": True},
                             headers={"Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})

        if not self.authed():
            return self.error(HTTPStatus.UNAUTHORIZED, "log in first")

        if path == "/api/password":
            if not check_password(str(data.get("current", ""))):
                time.sleep(1)
                return self.error(HTTPStatus.FORBIDDEN, "current password is wrong")
            new = str(data.get("new", ""))
            if len(new) < MIN_PASSWORD:
                return self.error(HTTPStatus.BAD_REQUEST, f"use at least {MIN_PASSWORD} characters")
            write_password(new)
            SESSIONS.drop()  # log every other browser out
            cookie = f"{COOKIE}={SESSIONS.create()}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}"
            return self.send(HTTPStatus.OK, {"ok": True}, headers={"Set-Cookie": cookie})

        m = ENDPOINT_ID.match(path)
        if m:
            eid = m.group(1)
            if eid not in {e["id"] for e in self.endpoints}:
                return self.error(HTTPStatus.NOT_FOUND, "no such endpoint")
            if data.get("action") == "restart":
                action = "restart"
            elif isinstance(data.get("enabled"), bool):
                action = "enable" if data["enabled"] else "disable"
            else:
                return self.error(HTTPStatus.BAD_REQUEST, 'send {"enabled": true|false} or {"action": "restart"}')
            try:
                ok, message = change(eid, action)
            except (OSError, subprocess.SubprocessError) as e:
                ok, message = False, str(e)
            if not ok:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or f"{action} failed")
            view = {e["id"]: e for e in endpoint_view(self.endpoints)}
            return self.send(HTTPStatus.OK, view[eid])

        self.error(HTTPStatus.NOT_FOUND, "not found")


class DualStackServer(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bind", default=os.environ.get("AUDIO_WEB_BIND", "::"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("AUDIO_WEB_PORT", "80")))
    ap.add_argument("--set-password", action="store_true", help="read a new password from stdin and exit")
    ap.add_argument("--default", action="store_true", help="with --set-password: mark it as the factory default")
    args = ap.parse_args()

    if args.set_password:
        if sys.stdin.isatty():
            import getpass
            pw = getpass.getpass("New control panel password: ")
            if pw != getpass.getpass("Again: "):
                sys.exit("passwords differ")
        else:
            pw = sys.stdin.readline().rstrip("\n")
        if len(pw) < MIN_PASSWORD and not args.default:
            sys.exit(f"use at least {MIN_PASSWORD} characters")
        write_password(pw, default=args.default)
        print(f"password saved to {PASSWORD_FILE}")
        return

    Handler.endpoints = load_endpoints()
    server = DualStackServer((args.bind, args.port), Handler)
    print(f"rpi-audio-web on [{args.bind}]:{args.port}, {len(Handler.endpoints)} endpoints", file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()
