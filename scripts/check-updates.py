#!/usr/bin/env python3
"""What could be updated in ODE: the versions this repository holds, against their makers'
newest, and Gentoo's security advisories since the packages were last refreshed. Prints a
report (Markdown) and changes nothing. .github/workflows/updates.yml runs it weekly and keeps
the result in one issue; docs/RELEASES.md says what to do with it.

    python3 scripts/check-updates.py [board]     exit 0: up to date, 10: something to look at

Needs only Python and curl; GH_TOKEN, if set, raises GitHub's request limit.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("GITHUB_REPOSITORY", "etaaudio/open-design-endpoint-gentoo")
BOARD = sys.argv[1] if len(sys.argv) > 1 else "rpi4"
REFRESH_DAYS = 35            # Gentoo's packages: refresh about monthly


def get(url: str) -> str:
    cmd = ["curl", "-fsSL", "--retry", "2", "-m", "60", url]
    if url.startswith("https://api.github.com/") and os.environ.get("GH_TOKEN"):
        cmd[1:1] = ["-H", "Authorization: Bearer " + os.environ["GH_TOKEN"]]
    return subprocess.run(cmd, capture_output=True, check=True).stdout.decode("utf-8", "replace")


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def ebuild(name: str) -> tuple[str, str]:
    """(version without Gentoo's -rN, contents) of an overlay package's only ebuild"""
    path = max((ROOT / "overlay/media-sound" / name).glob("*.ebuild"))
    return re.sub(r"-r\d+$", "", path.stem[len(name) + 1:]), path.read_text(encoding="utf-8")


def release(repo: str) -> str:
    return json.loads(get(f"https://api.github.com/repos/{repo}/releases/latest"))["tag_name"].lstrip("v")


def key(version: str):
    return [int(n) for n in re.findall(r"\d+", version)]


# name, version here, how to find the newest, where to change it
def eta():
    return re.search(r"ETA_VERSION:-([\d.]+)", text("build.sh"))[1], release("etaaudio/ETA"), "`ETA_VERSION` in build.sh, and rename the ebuild in overlay/media-sound/eta-tui/, and change the number in README.md; drop or renew config/portage/patches/media-sound/eta-receiver-*"


def sendspin():
    return (re.search(r"^SENDSPIN_VERSION=([\d.]+)", text("scripts/build-packages.sh"), re.M)[1],
            json.loads(get("https://pypi.org/pypi/sendspin/json"))["info"]["version"],
            "`SENDSPIN_VERSION` in scripts/build-packages.sh and addons/music-assistant/post-install.sh")


def tagged(name: str, repo: str, extra: str = ""):
    return lambda: (ebuild(name)[0], release(repo), f"rename the ebuild in overlay/media-sound/{name}/{extra}")


def squeezelite():
    have = re.search(r'^COMMIT="(\w+)"', ebuild("squeezelite")[1], re.M)[1]
    new = json.loads(get("https://api.github.com/repos/ralph-irving/squeezelite/commits?per_page=1"))[0]
    if new["sha"] == have:
        return have[:7], have[:7], ""
    return have[:7], f"{new['sha'][:7]} ({new['commit']['committer']['date'][:10]})", "`COMMIT` and the date in overlay/media-sound/squeezelite/"


def networkaudiod():
    have = ebuild("networkaudiod")[0].replace("_p", "-")
    names = re.findall(r"networkaudiod_([\d.]+-\d+)_arm64\.deb", get("https://www.signalyst.eu/bins/naa/linux/trixie/"))
    return have, max(names, key=key), "rename the ebuild in overlay/media-sound/networkaudiod/"


TARBALL = " and its tarball in scripts/build-packages.sh"
SOURCES = {
    "ETA": eta,
    "shairport-sync (AirPlay)": tagged("shairport-sync", "mikebrady/shairport-sync"),
    "nqptp (AirPlay)": tagged("nqptp", "mikebrady/nqptp"),
    "tune-bridge (Tune)": tagged("tune-bridge", "Tune-Audio/oaat", TARBALL),
    "squeezelite (Lyrion)": squeezelite,
    "networkaudiod (HQPlayer)": networkaudiod,
    "sendspin (Music Assistant)": sendspin,
}


def gentoo() -> tuple[list[str], bool]:
    """Age of the Gentoo packages, and the advisories published since for packages we build."""
    store = f"https://github.com/{REPO}/releases/download/packages-{BOARD}"
    try:
        tree = re.search(r"^tree=(\w+)", get(f"{store}/pin.txt"), re.M)[1]
        when = json.loads(get(f"https://api.github.com/repos/gentoo-mirror/gentoo/commits/{tree}"))["commit"]["committer"]["date"]
    except (subprocess.CalledProcessError, TypeError, KeyError, ValueError):
        return [f"No stored packages for {BOARD} yet: can't tell how old they are."], False
    then = datetime.fromisoformat(when.replace("Z", "+00:00"))
    days = (datetime.now(timezone.utc) - then).days
    try:
        ours = {m.lower() for m in re.findall(r"/([\w+.-]+?)-\d[^/]*\.gpkg\.tar", get(f"{store}/binpkgs-index.txt"))}
    except subprocess.CalledProcessError:
        ours = set()
    alerts = []
    for item in re.findall(r"<item>(.*?)</item>", get("https://security.gentoo.org/glsa/feed.rss"), re.S):
        title, link = re.search(r"<title>(.*?)</title>", item)[1], re.search(r"<link>(.*?)</link>", item)[1]
        date = re.search(r"<pubDate>(.*?)</pubDate>", item)
        if not date or datetime.strptime(date[1][:25].strip(), "%a, %d %b %Y %H:%M:%S").replace(tzinfo=timezone.utc) < then:
            continue
        words = {w.lower() for w in re.findall(r"[\w+.-]+", title.split(":", 1)[1])} if ":" in title else set()
        if not ours or words & ours:
            alerts.append(f"- [{title}]({link})")
    lines = [f"The Gentoo packages are from {then:%B %d, %Y} ({days} days ago)."
             + (" Time for a refresh." if days > REFRESH_DAYS else "")]
    if alerts:
        lines += ["", "**Security advisories since then for packages we build:**", *alerts]
    return lines, bool(alerts) or days > REFRESH_DAYS


def main() -> int:
    rows, failed, behind = [], [], 0
    for name, check in SOURCES.items():
        try:
            have, new, where = check()
        except Exception as e:   # noqa: BLE001  one site being down doesn't hide the others
            failed.append(f"- {name}: could not check ({type(e).__name__})")
            continue
        old = have != new and (key(new) > key(have) if "(" not in new else True)
        behind += old
        rows.append(f"| {name} | {have} | {'**' + new + '**' if old else new} | {where if old else ''} |")
    lines, stale = gentoo()
    print("## Players and their versions\n\n| | In ODE | Newest | To update |\n|---|---|---|---|")
    print("\n".join(rows))
    if failed:
        print("\n" + "\n".join(failed))
    print("\n## Gentoo packages, the kernel source included\n\n" + "\n".join(lines))
    print("\nHow to take these in: [docs/RELEASES.md](https://github.com/" + REPO + "/blob/main/docs/RELEASES.md).")
    return 10 if behind or stale else 0


if __name__ == "__main__":
    sys.exit(main())
