#!/usr/bin/python3
"""Proof 0C vdesk: own org.freedesktop.portal.Desktop on the vdesk's private session bus so GTK does not wait.

Without a session manager, GtkApplication startup asks D-Bus to activate the desktop portal and blocks up to 25 s
when no portal answers (vdesk's xdg-desktop-portal hangs without claiming the name). This stub answers the
Settings interface GTK reads at startup with "no settings" and nothing else. Only for the private vdesk bus, as a
fail-closed guard against misconfiguration (not a security boundary: any same-user process can own names on its
own bus): it refuses the user's session bus (/run/user/<uid>/bus), the bus vdesk.sh was started from, and any
address that is not the one vdesk.sh published, and it never queues for the name.
Uses the system Python's GObject introspection (python3-gi), not a venv.
"""
import os
import sys

from gi.repository import Gio, GLib

print("portal-stub: started, pid", os.getpid(), flush=True)
run = os.environ.get("XDG_RUNTIME_DIR", "")
addr_file = os.path.join(run, "dbus.addr")
addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
live = f"/run/user/{os.getuid()}/bus"
if (not addr or live in addr or addr == os.environ.get("VDESK_OUTER_BUS") or not os.path.exists(addr_file)
        or open(addr_file).read().strip() != addr):
    sys.exit("portal-stub: refusing: not on a vdesk's private bus")

XML = """<node>
  <interface name="org.freedesktop.portal.Settings">
    <method name="ReadAll"><arg type="as" name="namespaces" direction="in"/>
      <arg type="a{sa{sv}}" name="value" direction="out"/></method>
    <method name="Read"><arg type="s" name="namespace" direction="in"/><arg type="s" name="key" direction="in"/>
      <arg type="v" name="value" direction="out"/></method>
    <method name="ReadOne"><arg type="s" name="namespace" direction="in"/><arg type="s" name="key" direction="in"/>
      <arg type="v" name="value" direction="out"/></method>
    <property name="version" type="u" access="read"/>
  </interface>
</node>"""
NODE = Gio.DBusNodeInfo.new_for_xml(XML)


def on_call(conn, sender, path, iface, method, params, inv):
    if method == "ReadAll":
        inv.return_value(GLib.Variant("(a{sa{sv}})", ({},)))
    else:
        inv.return_dbus_error("org.freedesktop.portal.Error.NotFound", "vdesk portal stub: no settings")


def on_get(conn, sender, path, iface, prop):
    return GLib.Variant("u", 2)


def on_bus(conn, name):
    conn.register_object("/org/freedesktop/portal/desktop", NODE.interfaces[0], on_call, on_get, None)


def on_name(conn, name):
    print("portal-stub: owns", name, flush=True)


def on_lost(conn, name):
    # SystemExit raised inside a GLib callback can be swallowed without output, so report and exit explicitly.
    owner = ""
    if conn is not None:
        try:
            owner = conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                   "GetNameOwner", GLib.Variant("(s)", (name,)), None, 0, 2000, None)[0]
        except GLib.Error as e:
            owner = e.message
    print("portal-stub: could not own", name, "owner:", owner or "none", file=sys.stderr, flush=True)
    os._exit(1)


Gio.bus_own_name(Gio.BusType.SESSION, "org.freedesktop.portal.Desktop", Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                 on_bus, on_name, on_lost)
GLib.MainLoop().run()
