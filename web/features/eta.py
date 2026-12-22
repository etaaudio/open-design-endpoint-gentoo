"""eta-tui, ETA's own live view, in a browser terminal on the ETA page (webterm.py)."""
import webterm

APP = "eta-tui"


def endpoint_view(e, item):
    if e["id"] == "eta":
        item["terminal"] = APP in webterm.available()
