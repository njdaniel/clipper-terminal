#!/usr/bin/python3
"""Act like an assistive client: listen to every AT-SPI event and walk new windows' trees (vdesk only)."""
import os, sys, time
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib

run = os.environ.get("XDG_RUNTIME_DIR", "")
if not os.path.exists(os.path.join(run, "display")) or open(os.path.join(run, "display")).read().strip() != os.environ.get("DISPLAY"):
    sys.exit("atspi-listen: refusing: not inside a vdesk")
n = {"ev": 0, "walk": 0}

def walk(acc, depth=0):
    if acc is None or depth > 25:
        return
    try:
        acc.get_name(); acc.get_role_name(); acc.get_state_set()
        for i in range(acc.get_child_count()):
            walk(acc.get_child_at_index(i), depth + 1)
    except Exception:
        pass

def on_event(ev):
    n["ev"] += 1
    if ev.type.startswith(("window:create", "window:activate", "object:children-changed")):
        n["walk"] += 1
        walk(ev.source)

L = Atspi.EventListener.new(on_event)
for t in ("object:", "window:", "focus:", "document:"):
    L.register(t)

def tick():
    print(time.strftime("%H:%M:%S"), "events", n["ev"], "walks", n["walk"], flush=True)
    return True
GLib.timeout_add_seconds(10, tick)
Atspi.event_main()
