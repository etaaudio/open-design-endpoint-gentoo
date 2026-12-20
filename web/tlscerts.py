"""HTTPS for the control panel without browser warnings: a certificate authority of
this Pi's own, trusted once on each device, and a server certificate it signs.

  /etc/rpi-audio-web/tls/ca.key      the Pi's CA key (root only, never leaves the Pi)
  /etc/rpi-audio-web/tls/ca.crt      the CA certificate, downloaded from the panel and
                                     trusted on phones and computers (public)
  /etc/rpi-audio-web/tls/server.key  the panel's key (root and rpi-audio-web)
  /etc/rpi-audio-web/tls/server.crt  the panel's certificate: <hostname>.local and the
                                     Pi's current home-network addresses

Each Pi makes its own CA on first start, so no two share a key. The CA is limited by
name constraints to .local names and private addresses: trusting it lets it vouch for
this kind of local device only, never for a real website. The server certificate is
issued again when the hostname or an address changes, and before it expires
(397 days, within what Apple and Chrome accept).

Done as root (the panel before it drops privileges, or svcctl tls), with the openssl
command line tool. AUDIO_WEB_TLS overrides the directory for tests.
"""
import datetime
try:
    import grp
except ImportError:   # tests on Windows
    grp = None
import hashlib
import ipaddress
import os
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path

DIR = Path(os.environ.get("AUDIO_WEB_TLS", "/etc/rpi-audio-web/tls"))
CA_KEY, CA_CRT = DIR / "ca.key", DIR / "ca.crt"
KEY, CRT = DIR / "server.key", DIR / "server.crt"
GROUP = "rpi-audio-web"
SERVER_DAYS = 397
RENEW_DAYS = 30

# what the CA may sign for: .local names and private / link-local / loopback IPv4
CONSTRAINTS = ("permitted;DNS:local, "
               "permitted;IP:10.0.0.0/255.0.0.0, permitted;IP:172.16.0.0/255.240.0.0, "
               "permitted;IP:192.168.0.0/255.255.0.0, permitted;IP:169.254.0.0/255.255.0.0, "
               "permitted;IP:127.0.0.0/255.0.0.0")


def _openssl(*args, input_text=None):
    r = subprocess.run(["openssl", *args], input=input_text, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"openssl {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def local_ipv4s() -> list[str]:
    """This Pi's private IPv4 addresses, the ones a browser at home would use."""
    found = set()
    try:
        import netsettings
        for name in ("eth0", "wlan0"):
            iface = netsettings._ipv4(name)
            if iface:
                found.add(iface.split("/")[0])
    except Exception:   # noqa: BLE001  (tests on other systems)
        pass
    out = []
    for a in sorted(found):
        ip = ipaddress.ip_address(a)
        if ip.is_private and not ip.is_loopback:
            out.append(a)
    return out


def wanted_names(hostname: str | None = None, ips=None) -> tuple[list[str], list[str]]:
    host = (hostname or socket.gethostname()).split(".")[0].lower()
    return [f"{host}.local"], sorted(ips if ips is not None else local_ipv4s())


def _cert_text(path: Path) -> str:
    return _openssl("x509", "-in", str(path), "-noout", "-text", "-enddate")


def cert_names(path: Path = CRT) -> tuple[list[str], list[str]]:
    """The DNS names and IPs in a certificate's subjectAltName."""
    text = _cert_text(path)
    dns = sorted(re.findall(r"DNS:([^,\s]+)", text))
    ips = sorted(re.findall(r"IP Address:([0-9.]+)", text))
    return dns, ips


def not_after(path: Path) -> datetime.datetime:
    end = re.search(r"notAfter=(.+)", _openssl("x509", "-in", str(path), "-noout", "-enddate")).group(1).strip()
    return datetime.datetime.strptime(end, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=datetime.timezone.utc)


def fingerprint(path: Path = CA_CRT) -> str:
    """SHA-256 of the certificate, as browsers and phones show it (AA:BB:...)."""
    der = ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii"))
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def ca_name() -> str:
    m = re.search(r"Subject:.*?CN\s*=\s*([^,\n]+)", _cert_text(CA_CRT))
    return m.group(1).strip() if m else ""


def _tmp(path: Path) -> Path:
    return path.with_name(path.name + ".tmp")


def _write_conf(text: str) -> str:
    fd, path = tempfile.mkstemp(prefix="ode-tls-", suffix=".cnf")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def _own(path: Path, mode: int, group: str | None = None) -> None:
    os.chmod(path, mode)
    if group and grp is not None and hasattr(os, "chown"):
        try:
            os.chown(path, 0, grp.getgrnam(group).gr_gid)
        except (KeyError, PermissionError, OSError):
            pass


def make_ca(hostname: str) -> None:
    DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    host = hostname.split(".")[0]
    name = f"ODE local CA {host} {secrets.token_hex(3)}"   # unique: each Pi its own
    conf = _write_conf(f"""[req]
distinguished_name = dn
prompt = no
x509_extensions = v3
[dn]
CN = {name}
O = ODE
[v3]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical, {CONSTRAINTS}
""")
    try:
        tmp = _tmp(CA_KEY)
        _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(tmp))
        _own(tmp, 0o600)
        _openssl("req", "-new", "-x509", "-key", str(tmp), "-days", "3650", "-sha256",
                 "-config", conf, "-out", str(_tmp(CA_CRT)))
        os.replace(tmp, CA_KEY)
        os.replace(_tmp(CA_CRT), CA_CRT)
        _own(CA_CRT, 0o644)
    finally:
        os.unlink(conf)


def make_server(dns: list[str], ips: list[str]) -> None:
    alt = ", ".join([f"DNS:{d}" for d in dns] + [f"IP:{i}" for i in ips])
    conf = _write_conf(f"""[req]
distinguished_name = dn
prompt = no
[dn]
CN = {dns[0]}
[v3]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectAltName = {alt}
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
""")
    key_tmp, csr, crt_tmp = _tmp(KEY), DIR / "server.csr", _tmp(CRT)
    try:
        _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key_tmp))
        _own(key_tmp, 0o640, GROUP)
        _openssl("req", "-new", "-key", str(key_tmp), "-config", conf, "-out", str(csr))
        _openssl("x509", "-req", "-in", str(csr), "-CA", str(CA_CRT), "-CAkey", str(CA_KEY),
                 "-set_serial", str(int.from_bytes(secrets.token_bytes(15), "big")),
                 "-days", str(SERVER_DAYS), "-sha256", "-extfile", conf, "-extensions", "v3", "-out", str(crt_tmp))
        _own(crt_tmp, 0o644)
        os.replace(key_tmp, KEY)
        os.replace(crt_tmp, CRT)
    finally:
        os.unlink(conf)
        for p in (csr, key_tmp, crt_tmp):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


def needs_server(dns, ips) -> bool:
    if not (KEY.exists() and CRT.exists()):
        return True
    try:
        have_dns, have_ips = cert_names(CRT)
        expiring = not_after(CRT) - datetime.datetime.now(datetime.timezone.utc) < datetime.timedelta(days=RENEW_DAYS)
    except (RuntimeError, AttributeError, ValueError):
        return True
    return expiring or have_dns != sorted(dns) or have_ips != sorted(ips)


def ensure(hostname: str | None = None, ips=None) -> bool:
    """Make whatever is missing or out of date. True when something was (re)made."""
    dns, want_ips = wanted_names(hostname, ips)
    made = False
    if not (CA_KEY.exists() and CA_CRT.exists()):
        make_ca(dns[0])
        made = True
    if made or needs_server(dns, want_ips):
        make_server(dns, want_ips)
        made = True
    return made


def info() -> dict:
    """For the panel's System tab: no secrets in here."""
    if not CA_CRT.exists():
        return {"ready": False}
    try:
        dns, ips = cert_names(CRT) if CRT.exists() else ([], [])
        return {"ready": True, "ca": ca_name(), "fingerprint": fingerprint(),
                "caExpires": not_after(CA_CRT).date().isoformat(),
                "names": dns + ips, "expires": not_after(CRT).date().isoformat() if CRT.exists() else ""}
    except (RuntimeError, OSError, ValueError, AttributeError):
        return {"ready": False}
