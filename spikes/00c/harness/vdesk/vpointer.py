"""Move the X pointer on a virtual desktop (XTest), for native checks that need hover. Never the real desktop:
refuses unless DISPLAY is the one given on the command line and it is not :0 or :1.
    vpointer.py <display> <x> <y> [<x> <y> ...]     (one motion per pair, 60 ms apart)
"""
import ctypes
import os
import sys
import time

disp = sys.argv[1]
if os.environ.get("DISPLAY") != disp or disp in (":0", ":1", ":0.0", ":1.0"):
    sys.exit(f"refusing: DISPLAY={os.environ.get('DISPLAY')!r}, expected virtual desktop {disp!r}")
x11 = ctypes.CDLL("libX11.so.6")
xtst = ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
x11.XFlush.argtypes = [ctypes.c_void_p]
x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
d = x11.XOpenDisplay(disp.encode())
if not d:
    sys.exit(f"cannot open {disp}")
pts = [int(v) for v in sys.argv[2:]]
for x, y in zip(pts[::2], pts[1::2]):
    xtst.XTestFakeMotionEvent(d, -1, x, y, 0)
    x11.XFlush(d)
    time.sleep(0.06)
x11.XCloseDisplay(d)
