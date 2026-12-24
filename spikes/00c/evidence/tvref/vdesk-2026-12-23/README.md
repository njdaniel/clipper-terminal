# TradingView Desktop reference, virtual desktop, 2026-12-23 (a script test, not the reference run)

`spikes/00c/harness/tvref.py` against TradingView Desktop 3.5.1-1 on an Xvfb virtual desktop (software rendering,
host load 14 to 21 from other jobs), with a copy of the maintainer's profile (kept outside the repository; it holds
session cookies). 2 bench runs of 20 s, 10 symbol switches, 30 s idle. Reference only, not pass/fail.

| measure | TradingView | notes |
|---|---|---|
| spawn to drawn chart | 2.5 s | BATS:AAPL daily |
| pan/zoom, median / p5 FPS | 59.9 / 59.7 | over the 300 daily bars it loaded; Clipper's benchmark pans 10,000 1m bars, so not like for like |
| symbol switch, median / p95 to drawn | 295 / 495 ms | live data over the network |
| memory, steady / peak | 816 / 1,088 MiB | PSS + swap, whole process tree; renderer 844 MiB at the end |

Fixed while testing: Electron followed the session's Wayland hints and exited on the X display ("Failed to connect
to Wayland display"); the script now forces X11 on the display it is given and stops waiting as soon as
TradingView exits. Open: getting TradingView to load 10,000 bars for a like-for-like pan/zoom (a maintainer
question), and the real run on the reference session with #14.
