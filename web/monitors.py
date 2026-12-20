"""The system monitors the control panel offers: in the browser terminal and on the
Pi's HDMI screen, each on a console (tty) of its own.

Used by the web server (webterm.py: which programs a terminal may run) and by the
root helper (svcctl, via perfsettings: which program goes on which console). The
argv here is fixed: neither the page nor the settings can change what runs.
"""
import shutil

# id -> label, language, what it shows, argv. "net": reads network traffic, so the
# binary carries capabilities and only the rpi-netmon group may run it (chroot-build.sh).
MONITORS = {
    "btop": {"label": "btop", "lang": "C++", "argv": ["btop", "--utf-force"],
             "shows": "CPU per core, memory, network, disks and processes, with graphs"},
    "htop": {"label": "htop", "lang": "C", "argv": ["htop"],
             "shows": "processes with the service each belongs to (the CGROUP column), CPU and memory; F5 for a tree"},
    "bottom": {"label": "bottom", "lang": "Rust", "argv": ["btm"],
               "shows": "graphs of CPU, memory, network and temperature, and the processes"},
    "nethogs": {"label": "nethogs", "lang": "C++", "argv": ["nethogs", "-C"], "net": True,
                "shows": "network upload and download per program (TCP and UDP)"},
    "bandwhich": {"label": "bandwhich", "lang": "Rust", "argv": ["bandwhich", "--no-resolve"], "net": True,
                  "shows": "network per program, per connection and per remote address"},
    "below": {"label": "below", "lang": "Rust", "argv": ["below", "live"],
              "shows": "CPU, memory and I/O per service (cgroup), then per process"},
}

# htop's settings: a CGROUP column (on OpenRC, "openrc.<service>"), sorted by CPU.
# Columns are htop's field numbers: PID USER CGROUP CPU% MEM% RES TIME STATE COMMAND.
HTOPRC = """# written by the control panel (rpi-audio-web); htop may save over it
htop_version=3.3.0
config_reader_min_version=3
fields=0 48 113 46 47 39 49 2 1
sort_key=46
sort_direction=-1
hide_kernel_threads=1
hide_userland_threads=1
show_program_path=0
highlight_base_name=1
tree_view=0
color_scheme=0
"""

# consoles for the HDMI screen: tty1-6 are the login consoles
TTYS = ["7", "8", "9", "10", "11", "12"]


def installed(which=shutil.which) -> dict:
    """id -> label, for the monitors whose program is installed."""
    return {k: m["label"] for k, m in MONITORS.items() if which(m["argv"][0])}
