"""Proof 0C harness development: drive windows on a vdesk display (never the maintainer's session).
Needs python-xlib. Run through vrun.sh.
   list | click <title-substr> <x> <y> | move <title> <x> <y> | resize <title> <w> <h> | close <title> | shot <title> <png>
   | wheel <x> <y> <notches> (screen position; negative: wheel up, zoom in; positive: down)
   | key <combo> ... (to the focused window, e.g. alt+3 F6 shift+F6)"""
import os, sys, time, subprocess
# Refuse anything but a vdesk display: vrun.sh sets XDG_RUNTIME_DIR to the vdesk's run dir, which names its display.
_vd = os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), "display")
if os.environ.get("WAYLAND_DISPLAY") or not os.path.exists(_vd) or open(_vd).read().strip() != os.environ.get("DISPLAY"):
    sys.exit("xdrive: refusing: not inside a vdesk (run through vdesk/vrun.sh)")
from Xlib import X, display, protocol
from Xlib.ext import xtest
d = display.Display(); root = d.screen().root
NET_NAME = d.intern_atom('_NET_WM_NAME'); UTF8 = d.intern_atom('UTF8_STRING')
def name(w):
    try:
        p = w.get_full_property(NET_NAME, UTF8)
        return p.value.decode() if p else (w.get_wm_name() or '')
    except Exception: return ''
def walk(w):
    try: kids = w.query_tree().children
    except Exception: return
    for c in kids:
        yield c; yield from walk(c)
def find(sub):
    hits = [w for w in walk(root) if sub in name(w)]
    hits = [w for w in hits if w.get_attributes().map_state == X.IsViewable]
    if not hits: sys.exit(f"no viewable window matching {sub!r}")
    return hits[0]
def geo(w):
    g = w.get_geometry(); t = w.translate_coords(root, 0, 0)
    return -t.x, -t.y, g.width, g.height
def client_msg(w, atom, data):
    ev = protocol.event.ClientMessage(window=w, client_type=d.intern_atom(atom), data=(32, data + [0]*(5-len(data))))
    root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask); d.flush()
cmd = sys.argv[1]
if cmd == 'list':
    for w in walk(root):
        n = name(w)
        if 'Clipper' in n and w.get_attributes().map_state == X.IsViewable: print(hex(w.id), repr(n), geo(w))
elif cmd == 'click':
    w = find(sys.argv[2]); x, y, _, _ = geo(w)
    tx, ty = x + int(sys.argv[3]), y + int(sys.argv[4])
    xtest.fake_input(d, X.MotionNotify, x=tx, y=ty); d.sync(); time.sleep(0.15)
    xtest.fake_input(d, X.ButtonPress, 1); d.sync(); time.sleep(0.05)
    xtest.fake_input(d, X.ButtonRelease, 1); d.sync()
    print("clicked", tx, ty)
elif cmd == 'wheel':
    xtest.fake_input(d, X.MotionNotify, x=int(sys.argv[2]), y=int(sys.argv[3])); d.sync(); time.sleep(0.15)
    n = int(sys.argv[4]); btn = 4 if n < 0 else 5
    for _ in range(abs(n)):
        xtest.fake_input(d, X.ButtonPress, btn); d.sync(); time.sleep(0.02)
        xtest.fake_input(d, X.ButtonRelease, btn); d.sync(); time.sleep(0.12)
    print("wheel", n)
elif cmd == 'key':
    from Xlib import XK
    mods = {'alt': 'Alt_L', 'shift': 'Shift_L', 'ctrl': 'Control_L'}
    for combo in sys.argv[2:]:
        codes = [d.keysym_to_keycode(XK.string_to_keysym(mods.get(p.lower(), p))) for p in combo.split('+')]
        for c in codes: xtest.fake_input(d, X.KeyPress, c); d.sync(); time.sleep(0.03)
        for c in reversed(codes): xtest.fake_input(d, X.KeyRelease, c); d.sync(); time.sleep(0.03)
        time.sleep(0.4); print("key", combo)
elif cmd == 'move':
    w = find(sys.argv[2])
    # _NET_MOVERESIZE_WINDOW: gravity static + x,y flags, source = pager/user (2)
    client_msg(w, '_NET_MOVERESIZE_WINDOW', [(1<<8)|(1<<9)|(2<<12)|10, int(sys.argv[3]), int(sys.argv[4]), 0, 0])
    time.sleep(0.5); print("now", geo(w))
elif cmd == 'resize':
    w = find(sys.argv[2])
    client_msg(w, '_NET_MOVERESIZE_WINDOW', [(1<<10)|(1<<11)|(2<<12)|10, 0, 0, int(sys.argv[3]), int(sys.argv[4])])
    time.sleep(0.5); print("now", geo(w))
elif cmd == 'close':
    w = find(sys.argv[2]); client_msg(w, '_NET_CLOSE_WINDOW', [int(time.time()) & 0xffffffff, 2]); print("close sent")
elif cmd == 'shot':
    w = find(sys.argv[2]); subprocess.run(['import', '-window', hex(w.id), sys.argv[3]], check=True); print("saved", sys.argv[3])
