"""Optional parts of ODE's control panel: one feature per file, in this folder.

A feature adds its own files here and edits nothing else in the panel, so branches that
add different features don't touch the same files (docs/MODULES.md). For <name>:

  <name>.py   imported by server.py and svcctl; it may define any of
      ROUTES = [("GET"|"POST", r"^/api/...$", fn)]   fn(req, match, data): answer with
                  req.send(...) / req.error(...); the user must be logged in
      COMMANDS = {"name": (fn, "help line")}         svcctl name ...: fn(args, persist)
      endpoint_view(e, item)     add fields to an endpoint's view for the page
      installed(e) -> bool       False: the panel shows the endpoint as not installed
      before_enable(e, all) -> []    svcctl, before a player starts: the ones switched off for it
      players_changed(all, prepare)  svcctl, after players were switched on or off
      tuned(all)                 svcctl, after it applied the performance settings (at boot too)
      before_restart(version)    updates.py, just before it restarts into a new version
  <name>.js   served, all features together, as /features.js (after app.js): ODE.on(...)
  <name>.css  served, all together, as /features.css

server is the running server module (set by server.py), for its helpers.
Files load in name order. A feature that fails to import is left out and logged, so one
broken feature doesn't take the panel down.
"""
import importlib
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent
server = None        # server.py sets this to itself
_loaded = None


def modules():
    global _loaded
    if _loaded is None:
        _loaded = []
        for path in sorted(DIR.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                _loaded.append(importlib.import_module(f"{__name__}.{path.stem}"))
            except Exception as e:   # noqa: BLE001
                print(f"features: {path.name} left out: {type(e).__name__}: {e}", file=sys.stderr)
    return _loaded


def each(name):
    """Every feature's <name>, for the ones that define it."""
    for m in modules():
        value = getattr(m, name, None)
        if value is not None:
            yield value


def call(name, *args):
    """Call every feature's <name>(*args); one failing doesn't stop the others."""
    for fn in each(name):
        try:
            fn(*args)
        except Exception as e:   # noqa: BLE001
            print(f"features: {name}: {type(e).__name__}: {e}", file=sys.stderr)


def routes(method):
    import re
    for table in each("ROUTES"):
        for m, pattern, fn in table:
            if m == method:
                yield re.compile(pattern), fn


def commands():
    out = {}
    for table in each("COMMANDS"):
        out.update(table)
    return out


def bundle(ext):
    """All features' .js or .css, in name order, as one file."""
    parts = [f"/* {p.name} */\n{p.read_text(encoding='utf-8')}" for p in sorted(DIR.glob(f"*.{ext}"))]
    return "\n".join(parts).encode()
