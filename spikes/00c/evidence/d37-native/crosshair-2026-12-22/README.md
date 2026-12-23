# Crosshair sync between native windows (draft issue E1), 2026-12-22

`spikes/00c/harness/d37_xh_native.sh` on a virtual desktop (shell `c1953531…`): main window SYNM 1m, detached
SYND 1m, then detached SYNM 15m on top. The pointer (XTest via `vdesk/vpointer.py`, which refuses any display but
the virtual one) hovers the main chart, then leaves it.

- `hover.png`: main at 28 Nov '26 15:45; the SYNM 15m window draws the crosshair at 28 Nov '26 15:45 and its
  legend shows that bar. So WebKitGTK windows of the shell share the `BroadcastChannel`.
- `left.png`: after the pointer leaves the main chart, the 15m window's crosshair is gone.
- The SYND window is behind the 15m one here; the browser test checks that another symbol is not touched.
