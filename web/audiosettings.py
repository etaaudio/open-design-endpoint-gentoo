"""Per-endpoint settings for rpi-audio-web, shared by server.py (reads) and
svcctl (validates and writes, as root).

Each endpoint's settings live in /etc/rpi-audio/<service>.conf as shell
assignments, VAR='value', which the service's init script sources. Because a
root init script sources that file, every value is checked against the
endpoint's schema in endpoints.json before it is written, and no value can hold
a quote, a backslash, a dollar sign or a backtick.
"""
import os
import re
from pathlib import Path

SETTINGS_DIR = Path(os.environ.get("AUDIO_WEB_SETTINGS", "/etc/rpi-audio"))
ASOUND = Path(os.environ.get("AUDIO_WEB_ASOUND", "/proc/asound"))

# player names: letters (any script), digits, spaces and a little punctuation
NAME_CHARS = re.compile(r"^[\w .,+()\-]{1,40}$")
LINE = re.compile(r"^(?:export )?([A-Z][A-Z0-9_]*)='([^']*)'$")


class SettingsError(ValueError):
    pass


def output_devices() -> list[dict]:
    """ALSA playback devices, as hw:CARD=<id>,DEV=<n> (bit-perfect, no mixing)."""
    cards = {}
    try:
        lines = (ASOUND / "cards").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(\d+)\s+\[(\w+)\s*\]:\s*\S+\s+-\s+(.*)$", line)
        if m:
            cards[int(m.group(1))] = (m.group(2), m.group(3).strip())
    devices = []
    try:
        pcms = (ASOUND / "pcm").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        pcms = []
    for line in pcms:
        parts = [p.strip() for p in line.split(":")]
        m = re.match(r"^(\d+)-(\d+)$", parts[0]) if parts else None
        if not m or not any(p.startswith("playback") for p in parts[1:]):
            continue
        card, dev = int(m.group(1)), int(m.group(2))
        if card not in cards:
            continue
        cid, cname = cards[card]
        label = cname if dev == 0 else f"{cname} ({parts[1] or 'device ' + str(dev)})"
        devices.append({"value": f"hw:CARD={cid},DEV={dev}", "label": label})
    held = held_device()
    if held and held["value"] not in {d["value"] for d in devices}:
        devices.append(held)
    return devices


def held_device() -> dict | None:
    """The DAC ETA drives itself over USB (usb_direct): Linux doesn't list it meanwhile."""
    from features import eta      # not at the top: features use this module
    st = eta.status()
    dac, dacs = st.get("dac"), st.get("dacs")
    if not isinstance(dac, dict) or dac.get("output") != "usb" or not isinstance(dacs, list) or not dacs:
        return None
    dev = str(dacs[0].get("id") or "") if isinstance(dacs[0], dict) else ""
    if not re.fullmatch(r"hw:CARD=\w+,DEV=\d+", dev):
        return None
    return {"value": dev, "label": " ".join(str(dac.get("name") or dev).split())[:80]}


def settings_file(endpoint: dict) -> Path:
    return SETTINGS_DIR / f"{endpoint['services'][0]}.conf"


def read_values(endpoint: dict) -> dict:
    """Current values by setting key; missing ones are ''."""
    by_var = {s["var"]: s["key"] for s in endpoint.get("settings", [])}
    values = {s["key"]: "" for s in endpoint.get("settings", [])}
    try:
        text = settings_file(endpoint).read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if m and m.group(1) in by_var:
            values[by_var[m.group(1)]] = m.group(2)
    return values


def validate(endpoint: dict, data: dict) -> dict:
    """Check submitted values against the schema; returns {key: clean string}."""
    schema = {s["key"]: s for s in endpoint.get("settings", [])}
    if not schema:
        raise SettingsError(f"{endpoint['name']} has no settings here")
    unknown = set(data) - set(schema)
    if unknown:
        raise SettingsError(f"unknown setting: {', '.join(sorted(unknown))}")
    clean = read_values(endpoint)
    for key, raw in data.items():
        s = schema[key]
        value = "" if raw is None else raw
        if s["type"] == "bool":
            if not isinstance(value, bool):
                raise SettingsError(f"{s['label']}: expected true or false")
            value = "1" if value else ""
        elif s["type"] == "number":
            if value == "":
                pass
            elif isinstance(value, bool) or not isinstance(value, (int, str)) \
                    or not re.fullmatch(r"\d{1,6}", str(value)) \
                    or not s.get("min", 0) <= int(value) <= s.get("max", 999999):
                raise SettingsError(f"{s['label']}: a whole number from {s.get('min', 0)} to {s.get('max')}")
            else:
                value = str(int(value))
        elif not isinstance(value, str):
            raise SettingsError(f"{s['label']}: expected text")
        elif s["type"] == "text":
            value = " ".join(value.split())
            if value and not NAME_CHARS.match(value):
                raise SettingsError(f"{s['label']}: up to 40 letters, digits, spaces and . , + ( ) - _")
        elif s["type"] == "select":
            if value not in {o[0] for o in s["options"]}:
                raise SettingsError(f"{s['label']}: not one of the choices")
        elif s["type"] == "device":
            if value and value not in {d["value"] for d in output_devices()}:
                raise SettingsError(f"{s['label']}: that device isn't connected")
        else:
            raise SettingsError(f"{s['label']}: unsupported type")
        if any(c in value for c in "'\"\\$`\n"):  # belt and braces: sourced by a root shell
            raise SettingsError(f"{s['label']}: invalid characters")
        clean[key] = value
    return clean


def render(endpoint: dict, clean: dict) -> str:
    lines = [f"# {endpoint['name']} settings, written by the control panel (rpi-audio-web).",
             "# Edit here or in the panel; the service reads this file when it starts."]
    for s in endpoint["settings"]:
        value = clean.get(s["key"], "")
        if value:
            lines.append(f"{'export ' if s.get('export') else ''}{s['var']}='{value}'")
    return "\n".join(lines) + "\n"


def write(endpoint: dict, clean: dict) -> None:
    path = settings_file(endpoint)
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(render(endpoint, clean), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
