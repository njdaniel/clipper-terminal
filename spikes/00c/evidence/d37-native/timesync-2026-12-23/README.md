# Time sync between native windows, per chart (draft issue E1), 2026-12-23

`spikes/00c/harness/d37_ts_native.sh <build> :95 <out>` on an Xvfb virtual desktop (software rendering), shell built
from `feat/36-sync` (sha256 in `clipper-shell.sha256`). Synthetic data only. Host load about 9 to 11 (1-minute average) during the run
(`run.log`); no timing is judged here.

Windows: main SYNA 1h (left), detached SYNB 15m (`chart-1`, top right), detached SYND 1h (`chart-2`, bottom
right). Sync settings were set through the CLI (`clipper chart set <id> --link A --sync-time on`, the path agents
use; `sync-state.txt` reads them back from the service at each step). The main chart is zoomed with the mouse wheel
(XTest through `vdesk/xdrive.py wheel`, virtual display only, pointer near the right edge), then the pointer leaves
the chart so no synced crosshair is drawn. Judged by the time axes in the screenshots.

- `1-before.png`: main and `chart-1` in link A with Sync time on; `chart-2` unlinked with Sync time on. Each window
  shows its own link (menu) and pressed Sync crosshair / Sync time buttons.
- `2-zoom-linked.png`: main zoomed in to about 1 Sep to 28 Nov. `chart-1` (another symbol and timeframe) shows the
  same range; its 5,000 15m bars start on 10 Oct, so the left part is empty. `chart-2` (unlinked) did not move.
- `3-zoom-unlinked.png`: after `--link ''` on `chart-1`, main zoomed in again (about 22 Sep to 27 Nov); `chart-1`
  stays where step 2 left it and `chart-2` still has not moved.
- `4-zoom-relinked.png`: after `--link A` on `chart-2`, main zoomed out (about 3 Sep to 28 Nov); `chart-2` (SYND 1h)
  now shows the same range; `chart-1` (unlinked) stays put.

So WebKitGTK windows of the shell share the `clipper-timesync` channel, and the per-chart link group decides who
follows whom: linked windows follow across symbols and timeframes, unlinked ones with Sync time on do not join the
group, and a CLI change to a window's link takes effect in the open window without a reload.
