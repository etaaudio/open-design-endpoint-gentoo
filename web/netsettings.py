"""Network settings for rpi-audio-web: hostname, Ethernet addressing and Wi-Fi.

server.py reads them (status and current values, no secrets); svcctl validates
and writes them as root. The panel's choices are kept in
/etc/rpi-audio/network.json (no Wi-Fi password), and rendered into:

  /etc/hostname, /etc/conf.d/hostname     the hostname
  /etc/dhcpcd.conf                        a marked block: eth0's fixed address, if any
  /etc/wpa_supplicant/wpa_supplicant.conf Wi-Fi network (0600; the key is stored
                                          hashed, as wpa_passphrase does)

Wi-Fi is joined by the rpi-wifi service (wpa_supplicant on wlan0); dhcpcd gives
both ports their addresses. Paths are overridable for tests (AUDIO_WEB_NETROOT,
AUDIO_WEB_SYSNET, AUDIO_WEB_PROCNET).
"""
import hashlib
import ipaddress
import json
import os
import re
import socket
import struct
from pathlib import Path

import host

ROOT = Path(os.environ.get("AUDIO_WEB_NETROOT", "/"))
SYS_NET = Path(os.environ.get("AUDIO_WEB_SYSNET", "/sys/class/net"))
PROC_NET = Path(os.environ.get("AUDIO_WEB_PROCNET", "/proc/net"))

SETTINGS = ROOT / "etc/rpi-audio/network.json"
DHCPCD = ROOT / "etc/dhcpcd.conf"
WPA = ROOT / "etc/wpa_supplicant/wpa_supplicant.conf"
HOSTNAME = ROOT / "etc/hostname"
HOSTNAME_CONFD = ROOT / "etc/conf.d/hostname"
BEGIN, END = "# BEGIN rpi-audio-web", "# END rpi-audio-web"

HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")

# Wi-Fi country (regulatory domain): a common subset, ISO 3166 codes
COUNTRIES = [
    ("US", "United States"), ("CA", "Canada"), ("GB", "United Kingdom"), ("IE", "Ireland"),
    ("DE", "Germany"), ("FR", "France"), ("NL", "Netherlands"), ("BE", "Belgium"),
    ("LU", "Luxembourg"), ("CH", "Switzerland"), ("AT", "Austria"), ("IT", "Italy"),
    ("ES", "Spain"), ("PT", "Portugal"), ("DK", "Denmark"), ("SE", "Sweden"),
    ("NO", "Norway"), ("FI", "Finland"), ("PL", "Poland"), ("CZ", "Czechia"),
    ("GR", "Greece"), ("AU", "Australia"), ("NZ", "New Zealand"), ("JP", "Japan"),
    ("KR", "South Korea"), ("CN", "China"), ("HK", "Hong Kong"), ("TW", "Taiwan"),
    ("SG", "Singapore"), ("IN", "India"), ("BR", "Brazil"), ("MX", "Mexico"),
    ("ZA", "South Africa"), ("IL", "Israel"), ("AE", "United Arab Emirates"),
]
COUNTRY_CODES = {c for c, _ in COUNTRIES}

DEFAULTS = {"hostname": "", "eth_mode": "dhcp", "address": "", "prefix": 24, "gateway": "",
            "dns": "", "wifi": False, "ssid": "", "country": ""}


class NetError(ValueError):
    pass


# ------------------------------------------------------------------ reading
def current_hostname() -> str:
    try:
        name = HOSTNAME.read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    return name or socket.gethostname()


def wifi_key_set() -> bool:
    try:
        return re.search(r"^\s*psk=", WPA.read_text(encoding="utf-8"), re.M) is not None
    except OSError:  # 0600: the server can't read it; network.json says instead
        return False


def read_settings() -> dict:
    """The panel's current choices; never the Wi-Fi key."""
    values = dict(DEFAULTS)
    try:
        stored = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            values.update({k: stored[k] for k in DEFAULTS if k in stored})
            values["wifi_key"] = bool(stored.get("wifi_key"))
    except (OSError, ValueError):   # nothing saved here yet: what the system uses, if it says
        now = getattr(host, "network_now", dict)()
        values.update({k: v for k, v in now.items() if k in values or k == "wifi_key"})
    values.setdefault("wifi_key", False)
    values["hostname"] = current_hostname()
    return values


def _ipv4(name: str) -> str:
    """eth0's IPv4 address/prefix, through ioctl (Linux; no privileges needed)."""
    fake = os.environ.get("AUDIO_WEB_FAKE_IPV4", "")
    if fake:  # tests: "eth0=192.168.1.40/24 wlan0=..."
        return dict(p.split("=", 1) for p in fake.split() if "=" in p).get(name, "")
    try:
        import fcntl
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            req = struct.pack("256s", name.encode()[:15])
            addr = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, req)[20:24])   # SIOCGIFADDR
            mask = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x891B, req)[20:24])   # SIOCGIFNETMASK
        finally:
            s.close()
        return str(ipaddress.IPv4Interface(f"{addr}/{mask}"))
    except (ImportError, OSError, ValueError):
        return ""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _gateway() -> tuple[str, str]:
    """(interface, gateway) of the IPv4 default route, from /proc/net/route."""
    for line in _read(PROC_NET / "route").splitlines()[1:]:
        f = line.split()
        if len(f) > 2 and f[1] == "00000000":
            try:
                return f[0], socket.inet_ntoa(struct.pack("<I", int(f[2], 16)))
            except (ValueError, OSError):
                pass
    return "", ""


def _dns() -> list[str]:
    out = []
    for line in _read(ROOT / "etc/resolv.conf").splitlines():
        f = line.split()
        if len(f) >= 2 and f[0] == "nameserver":
            out.append(f[1])
    return out


def _signal(name: str) -> str:
    """Wi-Fi signal level in dBm from /proc/net/wireless."""
    for line in _read(PROC_NET / "wireless").splitlines()[2:]:
        f = line.replace(":", " ").split()
        if f and f[0] == name and len(f) > 3:
            return f[3].rstrip(".")
    return ""


def status() -> dict:
    """What the network looks like now: each real port, the default route, DNS."""
    ports = []
    try:
        names = sorted(p.name for p in SYS_NET.iterdir())
    except OSError:
        names = []
    for name in names:
        d = SYS_NET / name
        if name == "lo" or not (d / "device").exists():
            continue
        wifi = (d / "wireless").exists() or (d / "phy80211").exists()
        speed = _read(d / "speed")
        ports.append({
            "name": name,
            "kind": "wifi" if wifi else "ethernet",
            "mac": _read(d / "address"),
            "link": _read(d / "carrier") == "1",
            "state": _read(d / "operstate") or "unknown",
            "speed": int(speed) if speed.lstrip("-").isdigit() and int(speed) > 0 else None,
            "ipv4": _ipv4(name),
            "signal": _signal(name) if wifi else "",
        })
    via, gw = _gateway()
    return {"ports": ports, "gateway": gw, "gatewayPort": via, "dns": _dns(),
            "hostname": socket.gethostname()}


# ------------------------------------------------------------------ checking
def validate(data: dict) -> tuple[dict, str | None]:
    """Check submitted settings. Returns (clean settings, new Wi-Fi password or None).

    A missing key keeps its current value. password: "" or missing keeps the
    current key (an open network if there is none and the network name changed).
    """
    unknown = set(data) - set(DEFAULTS) - {"password"}
    if unknown:
        raise NetError(f"unknown setting: {', '.join(sorted(unknown))}")
    cur = read_settings()
    clean = {k: cur[k] for k in DEFAULTS}
    clean["wifi_key"] = cur["wifi_key"]

    def text(key, limit=64):
        v = data.get(key, clean[key])
        if not isinstance(v, str) or len(v) > limit:
            raise NetError(f"{key}: expected text")
        return v.strip()

    host = text("hostname").lower()
    if not HOST_RE.match(host):
        raise NetError("Hostname: letters, digits and hyphens, up to 63, not starting or ending with a hyphen")
    clean["hostname"] = host

    mode = data.get("eth_mode", clean["eth_mode"])
    if mode not in ("dhcp", "static"):
        raise NetError("Ethernet: automatic (DHCP) or fixed address")
    clean["eth_mode"] = mode
    prefix = data.get("prefix", clean["prefix"])
    if isinstance(prefix, str) and prefix.isdigit():
        prefix = int(prefix)
    if isinstance(prefix, bool) or not isinstance(prefix, int) or not 8 <= prefix <= 30:
        raise NetError("Subnet: a prefix length from 8 to 30 (24 is 255.255.255.0)")
    clean["prefix"] = prefix
    for key in ("address", "gateway", "dns"):
        clean[key] = text(key, 100)
    if mode == "static":
        try:
            iface = ipaddress.IPv4Interface(f"{clean['address']}/{prefix}")
        except ValueError:
            raise NetError("Address: an IPv4 address such as 192.168.1.50") from None
        if iface.ip in (iface.network.network_address, iface.network.broadcast_address) \
                or not iface.ip.is_private:
            raise NetError("Address: a private address that fits the subnet (not its first or last)")
        try:
            gw = ipaddress.IPv4Address(clean["gateway"])
        except ValueError:
            raise NetError("Router: an IPv4 address such as 192.168.1.1") from None
        if gw not in iface.network or gw == iface.ip:
            raise NetError(f"Router: must be another address in {iface.network}")
        clean["address"], clean["gateway"] = str(iface.ip), str(gw)
        servers = clean["dns"].replace(",", " ").split()
        if len(servers) > 3:
            raise NetError("DNS: up to 3 servers")
        try:
            clean["dns"] = " ".join(str(ipaddress.IPv4Address(s)) for s in servers)
        except ValueError:
            raise NetError("DNS: IPv4 addresses separated by spaces, e.g. 1.1.1.1 9.9.9.9") from None

    wifi = data.get("wifi", clean["wifi"])
    if not isinstance(wifi, bool):
        raise NetError("Wi-Fi: on or off")
    clean["wifi"] = wifi
    ssid = data.get("ssid", clean["ssid"])
    if not isinstance(ssid, str) or len(ssid.encode()) > 32 or any(ord(c) < 32 for c in ssid):
        raise NetError("Network name: up to 32 bytes, no control characters")
    country = data.get("country", clean["country"])
    if country not in COUNTRY_CODES and country != "":
        raise NetError("Country: pick one from the list")
    clean["country"] = country

    password = data.get("password", "")
    if not isinstance(password, str):
        raise NetError("Wi-Fi password: expected text")
    if password:
        if not (8 <= len(password) <= 63 and all(32 <= ord(c) < 127 for c in password)) \
                and not HEX64.match(password):
            raise NetError("Wi-Fi password: 8 to 63 characters (letters, digits, symbols)")
    if ssid != clean["ssid"] and not password:
        clean["wifi_key"] = False          # new network, no password: an open one
    clean["ssid"] = ssid
    if password:
        clean["wifi_key"] = True
    # only when Wi-Fi itself changes: a network set up elsewhere may have no country here
    if wifi and (password or any(clean[k] != cur[k] for k in ("wifi", "ssid", "country"))):
        if not ssid:
            raise NetError("Wi-Fi: enter the network name")
        if not country:
            raise NetError("Wi-Fi: pick your country (it sets the allowed channels)")
    return clean, (password or None)


# ------------------------------------------------------------------ writing (root)
def _atomic(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def dhcpcd_block(clean: dict) -> str:
    if clean["eth_mode"] != "static":
        return ""
    lines = [BEGIN, "# fixed address for eth0, set in the control panel", "interface eth0",
             f"static ip_address={clean['address']}/{clean['prefix']}",
             f"static routers={clean['gateway']}",
             f"static domain_name_servers={clean['dns'] or clean['gateway']}", END]
    return "\n".join(lines) + "\n"


def wpa_conf(clean: dict, password: str | None) -> str:
    """wpa_supplicant.conf; a new password is hashed, else the old key line is kept."""
    old_psk = None
    if password is None and clean["wifi_key"]:
        m = re.search(r"^\s*psk=([0-9a-f]{64})\s*$", _read(WPA), re.M)
        old_psk = m.group(1) if m else None
    lines = ["# Wi-Fi, written by the control panel (rpi-audio-web).",
             "ctrl_interface=DIR=/run/wpa_supplicant GROUP=wheel",
             "update_config=0", f"country={clean['country'] or 'US'}", ""]
    if clean["ssid"]:
        ssid_hex = clean["ssid"].encode().hex()
        lines += ["network={", f"\tssid={ssid_hex}", "\tscan_ssid=1"]
        if password and HEX64.match(password):
            lines.append(f"\tpsk={password.lower()}")
        elif password:
            psk = hashlib.pbkdf2_hmac("sha1", password.encode(), clean["ssid"].encode(), 4096, 32)
            lines.append(f"\tpsk={psk.hex()}")
        elif old_psk:
            lines.append(f"\tpsk={old_psk}")
        else:
            lines.append("\tkey_mgmt=NONE")
        lines.append("}")
    return "\n".join(lines) + "\n"


def write(clean: dict, password: str | None) -> dict:
    """Write every file; returns which parts changed: {hostname, ethernet, wifi}."""
    before = read_settings()
    changed = {
        "hostname": clean["hostname"] != before["hostname"],
        "ethernet": any(clean[k] != before[k] for k in ("eth_mode", "address", "prefix", "gateway", "dns")),
        "wifi": password is not None or any(clean[k] != before[k] for k in ("wifi", "ssid", "country"))
                or clean["wifi_key"] != before["wifi_key"],
    }
    if hasattr(host, "write_network"):
        host.write_network(clean, password, changed)
        _atomic(HOSTNAME, clean["hostname"] + "\n")
        _atomic(SETTINGS, json.dumps(clean, indent=1) + "\n")
        return changed
    _atomic(WPA, wpa_conf(clean, password), 0o600)
    text = _read(DHCPCD)
    text = re.sub(rf"\n?{re.escape(BEGIN)}.*?{re.escape(END)}\n?", "\n", text, flags=re.S).rstrip("\n")
    block = dhcpcd_block(clean)
    _atomic(DHCPCD, (text + "\n" if text else "") + ("\n" + block if block else ""))
    _atomic(HOSTNAME, clean["hostname"] + "\n")
    _atomic(HOSTNAME_CONFD, f'# set by the control panel\nhostname="{clean["hostname"]}"\n')
    _atomic(SETTINGS, json.dumps(clean, indent=1) + "\n")
    return changed
