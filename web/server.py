#!/usr/bin/env python3
"""rpi-audio-web: a small control panel, served to the local network, that switches
the Pi's audio endpoints on and off. Python standard library only.

Started as root, it binds the port and then drops to an unprivileged user
(--user). Reading OpenRC state needs no privileges; changing it goes through
`sudo -n svcctl`, a root-owned helper that only acts on the services listed in
endpoints.json.

    server.py [--port 80] [--bind ::] [--user rpi-audio-web]   serve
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
import ssl
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import audiosettings  # noqa: E402  (installed next to this file)
import netsettings  # noqa: E402
import perfsettings  # noqa: E402
import webterm  # noqa: E402
import monitors  # noqa: E402
import tlscerts  # noqa: E402
import updates  # noqa: E402
import addons  # noqa: E402

SHARE = Path(os.environ.get("AUDIO_WEB_SHARE", "/usr/share/rpi-audio-web"))
STATE = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/rpi-audio-web"))
PASSWORD_FILE = STATE / "password"
DEFAULT_MARKER = STATE / "password-is-default"
THEME_FILE = STATE / "theme"
THEMES = ("wireframe", "ode", "walnut", "studio")   # app.css; the first is the default
SERVICE_USER = os.environ.get("AUDIO_WEB_USER", "rpi-audio-web")
INITD = Path(os.environ.get("AUDIO_WEB_INITD", "/etc/init.d"))
RUNLEVEL_DIR = Path(os.environ.get("AUDIO_WEB_RUNLEVEL", "/etc/runlevels/default"))
RC_STATE = Path(os.environ.get("AUDIO_WEB_RCSTATE", "/run/openrc"))
RC_SERVICE = os.environ.get("AUDIO_WEB_RCSERVICE", "rc-service").split()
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
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("ode-icon.svg", "image/svg+xml"),
    # the browser terminal (Performance tab), loaded only when a terminal is opened
    "/vendor/xterm.js": ("vendor/xterm.js", "text/javascript; charset=utf-8"),
    "/vendor/xterm.css": ("vendor/xterm.css", "text/css; charset=utf-8"),
    "/vendor/addon-fit.js": ("vendor/addon-fit.js", "text/javascript; charset=utf-8"),
}
ENDPOINT_ID = re.compile(r"^/api/endpoints/([a-z0-9-]+)$")
SETTINGS_PATH = re.compile(r"^/api/endpoints/([a-z0-9-]+)/settings$")
ADDON_PATH = re.compile(r"^/api/endpoints/([a-z0-9-]+)/(install|remove)$")


INITD = Path(os.environ.get("AUDIO_WEB_INITD", "/etc/init.d"))


def load_endpoints():
    """Every endpoint ODE knows. The panel lists them all; the ones this Pi doesn't have
    are shown as not installed, with an install prompt."""
    return json.loads((SHARE / "endpoints.json").read_text(encoding="utf-8"))


def is_installed(e) -> bool:
    """An endpoint is installed when all its services' init scripts are (and it isn't an
    add-on removed since this boot, whose files leave at the next restart)."""
    return all((INITD / s).exists() for s in e["services"]) and e["id"] not in addons.removed_ids()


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


def read_theme() -> str:
    try:
        t = THEME_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return THEMES[0]
    return t if t in THEMES else THEMES[0]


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


# ------------------------------------------------------------------ OpenRC
def service_state(svc: str) -> dict:
    """OpenRC state of one service, read without privileges.

    installed: /etc/init.d/<svc> exists; enabled: it is in the default runlevel;
    state: from OpenRC's state dirs under /run/openrc, plus `rc-service status`
    for started services, which exits 32 when supervise-daemon gave up (crashed).
    """
    if not (INITD / svc).exists():
        return {"installed": False, "enabled": False, "state": "missing"}
    enabled = (RUNLEVEL_DIR / svc).exists()
    if (RC_STATE / "starting" / svc).exists():
        state = "activating"
    elif (RC_STATE / "stopping" / svc).exists():
        state = "deactivating"
    elif (RC_STATE / "started" / svc).exists():
        status = subprocess.run([*RC_SERVICE, svc, "status"], capture_output=True, timeout=10)
        state = "failed" if status.returncode == 32 else "active"
    elif (RC_STATE / "failed" / svc).exists():
        state = "failed"
    else:
        state = "inactive"
    return {"installed": True, "enabled": enabled, "state": state}


def endpoint_view(endpoints, with_settings=()):
    """State of every endpoint. Settings are read only for the ids in with_settings:
    the page asks for an endpoint's settings when its tab is opened or it's switched on."""
    view = []
    # ETA always on top (built into every image), then installed, then the rest
    for e in sorted(endpoints, key=lambda e: (e["id"] != "eta", not is_installed(e))):
        state = service_state(e["services"][0]) if is_installed(e) else \
            {"installed": False, "enabled": False, "state": "missing"}
        item = {
            "id": e["id"],
            "name": e["name"],
            "desc": e["desc"],
            "note": e.get("note"),
            "info": e.get("info"),
            "hasSettings": bool(e.get("settings")),
            **state,
        }
        if e["id"] not in addons.BUILTIN:     # installed and removed from the panel (addons.py)
            item["addon"] = True
            item["job"] = addons.get_status(e["id"])
        if e["id"] in with_settings and state["installed"]:
            values = audiosettings.read_values(e)
            item["settings"] = [{**s, "value": values.get(s["key"], "")} for s in e.get("settings", [])]
        view.append(item)
    return view


def one_endpoint(endpoints, eid):
    """One endpoint with its settings, and the sound devices its menus offer."""
    item = next(v for v in endpoint_view([e for e in endpoints if e["id"] == eid], (eid,)))
    if any(s["type"] == "device" for s in item.get("settings", [])):
        item["devices"] = audiosettings.output_devices()
    return item


def change(endpoint_id: str, action: str, stdin: str = ""):
    result = subprocess.run([*SVCCTL, action, endpoint_id], input=stdin,
                            capture_output=True, text=True, timeout=90)
    return result.returncode == 0, (result.stderr or result.stdout).strip()


def performance_view(endpoints):
    p = perfsettings
    available = p._read(p.SYS / "devices/system/cpu/cpu0/cpufreq/scaling_available_governors").split()
    return {"settings": p.read_settings(), "rebootNeeded": p.reboot_needed(),
            "governors": [g for g in p.GOVERNORS if not g[0] or not available or g[0] in available],
            "isolatedOptions": p.ISOLATED, "coreSets": p.CORE_SETS,
            "endpoints": [{"id": e["id"], "name": e["name"]} for e in endpoints
                          if e["id"] not in p.SELF_PINNED and is_installed(e)],
            "monitors": [{"id": k, "label": m["label"], "lang": m["lang"], "shows": m["shows"],
                          "net": bool(m.get("net")), "installed": k in installed}
                         for installed in [webterm.available()]
                         for k, m in monitors.MONITORS.items() if k in installed]}   # only what this image has


def svcctl(*args, stdin=""):
    result = subprocess.run([*SVCCTL, *args], input=stdin, capture_output=True, text=True, timeout=60)
    return result.returncode == 0, result.stdout, (result.stderr or result.stdout).strip()


class UpdateCheck:
    """The last answer from the update server. Checked once a day while the setting is
    on (and whenever the page asks); nothing is downloaded or installed without a click."""
    DAILY = 24 * 3600

    def __init__(self):
        self._lock, self.last = threading.Lock(), None

    def run(self):
        result = updates.check()
        with self._lock:
            self.last = result
        return result

    def view(self):
        with self._lock:
            last = self.last
        return {**updates.current(), "settings": updates.read_settings(), "last": last, **updates.status()}

    def loop(self):
        time.sleep(300)              # let the network come up first
        while True:
            if updates.read_settings()["check"]:
                try:
                    self.run()
                except Exception as e:   # noqa: BLE001  keep the thread alive
                    print(f"update check: {e}", file=sys.stderr)
            time.sleep(self.DAILY)


UPDATES = UpdateCheck()


def network_view():
    return {"settings": netsettings.read_settings(), "status": netsettings.status(),
            "countries": netsettings.COUNTRIES}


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

    def is_tls(self) -> bool:
        return isinstance(self.connection, ssl.SSLSocket)

    def host_name(self) -> str:
        host = self.headers.get("Host", "")
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        return name.strip("[]").lower()

    def cookie(self, value: str, max_age: int) -> str:
        secure = "; Secure" if self.is_tls() else ""
        return f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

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
                         # xterm.js adds a <style> element for its colours; scripts stay 'self' only
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
                         f"connect-src 'self'{self.https_probe()}; frame-ancestors 'none'")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def https_probe(self) -> str:
        """Over plain HTTP the page checks whether this device trusts the Pi's
        certificate (a request to the same host over HTTPS), and moves there if so."""
        if self.is_tls() or not HTTPS_PORT:
            return ""
        name = self.host_name()
        if not re.fullmatch(r"[a-z0-9.-]+|[0-9a-f:]+", name or ""):
            return ""
        host = f"[{name}]" if ":" in name else name
        return f" https://{host}" + (f":{HTTPS_PORT}" if HTTPS_PORT != 443 else "")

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

    def addon_job(self, eid, job):
        """Install or remove an add-on player: svcctl starts it in the background, the
        page follows its progress in the endpoint's "job"."""
        endpoint = next((e for e in self.endpoints if e["id"] == eid), None)
        if endpoint is None:
            return self.error(HTTPStatus.NOT_FOUND, "no such endpoint")
        if eid in addons.BUILTIN:
            return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is part of ODE")
        current = addons.get_status(eid)
        if current and current.get("state") in addons.RUNNING:
            return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is busy: {current['state']}")
        if job == "install" and is_installed(endpoint):
            return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is already installed")
        if job == "remove" and not is_installed(endpoint):
            return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} isn't installed on this Pi")
        try:
            ok, _, message = svcctl(f"addon-{job}", eid)
        except (OSError, subprocess.SubprocessError) as e:
            ok, message = False, str(e)
        if not ok:
            return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or f"couldn't start: {job}")
        return self.send(HTTPStatus.OK, addon_job_view(self, eid))

    # -- GET
    def do_GET(self):
        if not self.gate():
            return
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            name, ctype = STATIC[path]
            # before login only the login page is served; the terminal's files come after
            if path.startswith("/vendor/") and not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            return self.send(HTTPStatus.OK, (SHARE / name).read_bytes(), ctype)
        # HTTPS: the Pi's CA certificate (public, needed before a device trusts it)
        if path == "/ode-ca.crt":
            try:
                body = tlscerts.CA_CRT.read_bytes()
            except OSError:
                return self.error(HTTPStatus.NOT_FOUND, "no certificate yet")
            host = re.sub(r"[^A-Za-z0-9-]", "", socket.gethostname()) or "ode"
            return self.send(HTTPStatus.OK, body, "application/x-x509-ca-cert",
                             headers={"Content-Disposition": f'attachment; filename="ODE-{host}-CA.crt"'})
        if path == "/api/tls-ping":     # the HTTP page's check that this device trusts it
            return self.send(HTTPStatus.NO_CONTENT)
        if path == "/api/tls":
            return self.send(HTTPStatus.OK, {**TLS_INFO.get(), "https": self.is_tls(), "port": HTTPS_PORT})
        if path == "/api/session":
            return self.send(HTTPStatus.OK, {
                "authenticated": self.authed(),
                "hostname": socket.gethostname(),
                "defaultPassword": DEFAULT_MARKER.exists(),
                "passwordSet": PASSWORD_FILE.exists(),
                "theme": read_theme(),
            })
        if path == "/api/endpoints":
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            try:
                return self.send(HTTPStatus.OK, {"endpoints": endpoint_view(self.endpoints)})
            except (OSError, subprocess.SubprocessError) as e:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"OpenRC query failed: {e}")
        m = ENDPOINT_ID.match(path)
        if m:
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            if m.group(1) not in {e["id"] for e in self.endpoints}:
                return self.error(HTTPStatus.NOT_FOUND, "no such endpoint")
            try:
                return self.send(HTTPStatus.OK, one_endpoint(self.endpoints, m.group(1)))
            except (OSError, subprocess.SubprocessError) as e:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, f"OpenRC query failed: {e}")
        if path == "/api/network":
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            return self.send(HTTPStatus.OK, network_view())
        if path == "/api/update":
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            return self.send(HTTPStatus.OK, UPDATES.view())
        if path == "/api/term":
            return self.terminal()
        if path in ("/api/performance", "/api/monitor"):
            if not self.authed():
                return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
            if path == "/api/monitor":
                return self.send(HTTPStatus.OK, perfsettings.monitor())
            return self.send(HTTPStatus.OK, performance_view(self.endpoints))
        self.error(HTTPStatus.NOT_FOUND, "not found")

    do_HEAD = do_GET

    def terminal(self):
        """WebSocket: one of webterm.APPS on a pseudo-terminal, until the page closes it."""
        if not self.authed():
            return self.error(HTTPStatus.UNAUTHORIZED, "log in first")
        # WebSockets aren't covered by the same-origin rule: only our own page may open one
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if origin not in (f"http://{host}", f"https://{host}"):
            return self.error(HTTPStatus.FORBIDDEN, "bad origin")
        query = dict(p.split("=", 1) for p in self.path.partition("?")[2].split("&") if "=" in p)
        app = query.get("app", "")
        if app not in webterm.available():
            return self.error(HTTPStatus.NOT_FOUND, "no such program here")
        key = self.headers.get("Sec-WebSocket-Key", "")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not key:
            return self.error(HTTPStatus.BAD_REQUEST, "expected a WebSocket")
        try:
            cols, rows = int(query.get("cols", 100)), int(query.get("rows", 30))
        except ValueError:
            cols, rows = 100, 30
        self.wfile.write((
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {webterm.accept_key(key)}\r\n\r\n").encode())
        self.wfile.flush()
        self.close_connection = True
        webterm.run(self.connection, app, max(10, min(cols, 500)), max(5, min(rows, 200)))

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
            return self.send(HTTPStatus.OK, {"ok": True}, headers={"Set-Cookie": self.cookie(SESSIONS.create(), SESSION_TTL)})

        if path == "/api/logout":
            SESSIONS.drop(self.token())
            return self.send(HTTPStatus.OK, {"ok": True},
                             headers={"Set-Cookie": self.cookie("", 0)})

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
            try:  # the system runs from RAM: put the new password on the card now
                subprocess.run([*SVCCTL[:-1], SVCCTL[-1], "save"], capture_output=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                pass  # rpi-persist's periodic save picks it up
            SESSIONS.drop()  # log every other browser out
            return self.send(HTTPStatus.OK, {"ok": True}, headers={"Set-Cookie": self.cookie(SESSIONS.create(), SESSION_TTL)})

        if path == "/api/theme":
            theme = data.get("theme")
            if theme not in THEMES:
                return self.error(HTTPStatus.BAD_REQUEST, "unknown theme")
            tmp = THEME_FILE.with_suffix(".tmp")
            tmp.write_text(theme + "\n", encoding="utf-8")
            os.replace(tmp, THEME_FILE)
            try:  # the system runs from RAM: put it on the card, without making the page wait
                subprocess.Popen([*SVCCTL, "save"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass  # rpi-persist's periodic save picks it up
            return self.send(HTTPStatus.OK, {"theme": theme})

        if path == "/api/performance":
            try:
                perfsettings.validate(data, [e["id"] for e in self.endpoints])  # svcctl checks again
                ok, out, message = svcctl("performance", stdin=json.dumps(data))
            except perfsettings.PerfError as e:
                return self.error(HTTPStatus.BAD_REQUEST, str(e))
            except (OSError, subprocess.SubprocessError) as e:
                ok, out, message = False, "", str(e)
            if not ok:
                return self.error(HTTPStatus.BAD_REQUEST, message or "saving failed")
            try:
                errors = json.loads(out or "{}").get("errors", [])
            except ValueError:
                errors = []
            return self.send(HTTPStatus.OK, {**performance_view(self.endpoints), "errors": errors})

        if path == "/api/reboot":
            try:
                ok, _, message = svcctl("reboot")
            except (OSError, subprocess.SubprocessError) as e:
                ok, message = False, str(e)
            if not ok:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "restart failed")
            return self.send(HTTPStatus.OK, {"ok": True})

        if path == "/api/update":
            if "check" in data:              # the daily check on or off
                try:
                    ok, _, message = svcctl("update-settings", stdin=json.dumps({"check": data["check"]}))
                except (OSError, subprocess.SubprocessError) as e:
                    ok, message = False, str(e)
                if not ok:
                    return self.error(HTTPStatus.BAD_REQUEST, message or "saving failed")
            elif data.get("action") == "check":
                UPDATES.run()
            elif data.get("action") == "install":
                try:
                    ok, _, message = svcctl("update-install")
                except (OSError, subprocess.SubprocessError) as e:
                    ok, message = False, str(e)
                if not ok:
                    return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "couldn't start the update")
            else:
                return self.error(HTTPStatus.BAD_REQUEST, 'send {"check": true|false} or {"action": "check"|"install"}')
            return self.send(HTTPStatus.OK, UPDATES.view())

        if path == "/api/network":
            try:
                netsettings.validate(data)  # early, friendly check; svcctl checks again
                result = subprocess.run([*SVCCTL[:-1], SVCCTL[-1], "network"], input=json.dumps(data),
                                        capture_output=True, text=True, timeout=30)
            except netsettings.NetError as e:
                return self.error(HTTPStatus.BAD_REQUEST, str(e))
            except (OSError, subprocess.SubprocessError) as e:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, str(e))
            if result.returncode:
                return self.error(HTTPStatus.BAD_REQUEST, (result.stderr or result.stdout).strip() or "saving failed")
            try:
                changed = json.loads(result.stdout or "{}")
            except ValueError:
                changed = {}
            return self.send(HTTPStatus.OK, {**network_view(), "changed": changed})

        m = ADDON_PATH.match(path)
        if m:
            return self.addon_job(m.group(1), m.group(2))

        m = SETTINGS_PATH.match(path)
        if m:
            endpoint = next((e for e in self.endpoints if e["id"] == m.group(1)), None)
            if endpoint is None:
                return self.error(HTTPStatus.NOT_FOUND, "no such endpoint")
            if not is_installed(endpoint):
                return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} isn't installed on this Pi")
            try:
                audiosettings.validate(endpoint, data)  # early, friendly check; svcctl checks again
                ok, message = change(endpoint["id"], "set", json.dumps(data))
            except audiosettings.SettingsError as e:
                return self.error(HTTPStatus.BAD_REQUEST, str(e))
            except (OSError, subprocess.SubprocessError) as e:
                ok, message = False, str(e)
            if not ok:
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "saving failed")
            return self.send(HTTPStatus.OK, one_endpoint(self.endpoints, endpoint["id"]))

        m = ENDPOINT_ID.match(path)
        if m:
            eid = m.group(1)
            endpoint = next((e for e in self.endpoints if e["id"] == eid), None)
            if endpoint is None:
                return self.error(HTTPStatus.NOT_FOUND, "no such endpoint")
            if not is_installed(endpoint):
                return self.error(HTTPStatus.CONFLICT, f"{endpoint['name']} isn't installed on this Pi")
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
            if action == "disable":   # off: just its state
                return self.send(HTTPStatus.OK, endpoint_view([e for e in self.endpoints if e["id"] == eid])[0])
            return self.send(HTTPStatus.OK, one_endpoint(self.endpoints, eid))   # on: with its settings

        self.error(HTTPStatus.NOT_FOUND, "not found")


def addon_job_view(handler, eid):
    return endpoint_view([e for e in handler.endpoints if e["id"] == eid])[0]


class DualStackServer(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class TLSServer(DualStackServer):
    """The same panel over HTTPS. The handshake runs in the request's own thread, so
    a slow or refusing client never holds up the others."""
    ctx = None

    def finish_request(self, request, client_address):
        request.settimeout(15)
        try:
            conn = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return          # e.g. a browser that doesn't trust the certificate yet
        conn.settimeout(None)
        try:
            self.RequestHandlerClass(conn, client_address, self)
        finally:
            try:
                conn.close()
            except OSError:
                pass


HTTPS_PORT = 0


class TlsInfo:
    """What the System tab shows; read again when the certificate changes."""
    def __init__(self):
        self._lock, self._mtime, self._info = threading.Lock(), None, {"ready": False}

    def get(self):
        try:
            mtime = tlscerts.CRT.stat().st_mtime
        except OSError:
            mtime = None
        with self._lock:
            if mtime != self._mtime:
                self._mtime, self._info = mtime, tlscerts.info()
            return dict(self._info)


TLS_INFO = TlsInfo()


def tls_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(tlscerts.CRT, tlscerts.KEY)
    return ctx


def tls_upkeep(ctx):
    """Keep the certificate right as the Pi's addresses or name change: ask the root
    helper to issue a new one (svcctl tls), then use it for new connections."""
    loaded = tlscerts.CRT.stat().st_mtime
    while True:
        time.sleep(60)
        try:
            if tlscerts.wanted_names() != tlscerts.cert_names(tlscerts.CRT):
                subprocess.run([*SVCCTL, "tls"], capture_output=True, timeout=60)
            mtime = tlscerts.CRT.stat().st_mtime
            if mtime != loaded:
                ctx.load_cert_chain(tlscerts.CRT, tlscerts.KEY)
                loaded = mtime
        except Exception as e:   # noqa: BLE001  keep serving whatever happens here
            print(f"tls: {e}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bind", default=os.environ.get("AUDIO_WEB_BIND", "::"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("AUDIO_WEB_PORT", "80")))
    ap.add_argument("--tls-port", type=int, default=int(os.environ.get("AUDIO_WEB_TLS_PORT", "443")),
                    help="HTTPS port, with the Pi's own certificate (0: HTTP only)")
    ap.add_argument("--user", help="after binding, drop root privileges to this user")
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

    global HTTPS_PORT
    Handler.endpoints = load_endpoints()
    server = DualStackServer((args.bind, args.port), Handler)
    tls_server = None
    if args.tls_port:
        try:   # as root, before dropping privileges: make the CA and certificate if needed
            if tlscerts.ensure() and os.path.exists("/usr/sbin/rpi-persist"):
                subprocess.Popen(["/usr/sbin/rpi-persist", "save"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            TLSServer.ctx = tls_context()
            tls_server = TLSServer((args.bind, args.tls_port), Handler)
            HTTPS_PORT = args.tls_port
        except (OSError, RuntimeError, ssl.SSLError) as e:
            print(f"HTTPS off: {e}", file=sys.stderr)
    if args.user:
        drop_privileges(args.user)
    print(f"rpi-audio-web on [{args.bind}]:{args.port}" + (f", https {HTTPS_PORT}" if HTTPS_PORT else "")
          + f", {len(Handler.endpoints)} endpoints", file=sys.stderr)
    threading.Thread(target=UPDATES.loop, daemon=True).start()
    if tls_server:
        threading.Thread(target=tls_server.serve_forever, daemon=True).start()
        threading.Thread(target=tls_upkeep, args=(TLSServer.ctx,), daemon=True).start()
    server.serve_forever()


def drop_privileges(name: str) -> None:
    """After binding a low port as root, become `name` for good."""
    if pwd is None or os.geteuid() != 0:
        return
    user = pwd.getpwnam(name)
    os.initgroups(name, user.pw_gid)
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.environ["HOME"] = user.pw_dir
    if os.geteuid() == 0 or os.getuid() == 0:
        sys.exit("could not drop root privileges")


if __name__ == "__main__":
    main()
