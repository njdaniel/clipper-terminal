# WebKitGTK GTK3 unparent workaround (shell prototype)

2026-12-22, `spike/00c-webview-unparent`. Candidate for maintainer review for
[issue #11](../../../README.md#shell-memory-growth-with-window-churn-11-2026-12-21-vdesk-diagnostic-not-check-10-results).

**Adopted 2026-12-22 (maintainer decision).** Brought into `spike/00c-display` and turned **on by default**:
the hook now runs unless `CLIPPER_WEBKIT_UNPARENT_WORKAROUND=0`. The measurements below were recorded with the
opt-in build (unset meant off); `run-ab.sh` now sets `=0` for the off arm and leaves the on arm unset, so it
tests the default (`OPTIN=1` replays the opt-in arms). `summarize.py <raw> [out_dir]` takes an output directory.

**Default-on A/B rerun, 0.0.9 shell (`670f45fb`), 2026-12-22, `default-on-2/`: PASS, no swap.** 100 chart
window open/close cycles per arm, heap swap recorded (0 throughout in both arms). Off (`=0`): heap RSS 24.9 KiB per
window (OLS 24.87), SysV RSS +39.9 KiB per window. Default (workaround on, no variable set): heap 3.2 KiB per window
(OLS; endpoint 3.0), SysV flat (0). Anonymous memory 25.9 vs 4.0 KiB per window. The workaround removes about 87% of
the per-window heap growth with its default setting. Caveat: browser tests on the D37 branch ran on the same machine
during part of this run; neither arm swapped.

**Default-on A/B, 0.0.9 shell (`670f45fb`), 2026-12-22, `default-on/`: confounded by swap.** Off (`=0`): heap RSS
24.6 KiB/window over cycles 20-100 (OLS 24.7), no swap, matching the opt-in run's 25.3. On (unset): the host's
zram swap (swappiness 180) took 18.7 MiB of the shell from cycle 32, so its endpoint slopes are not usable; over
the clean cycles 20-31 the heap grew 4.7 KiB/window (anon 8.0), consistent with the workaround being active by
default but too short to count. `run-ab.sh` now also records the `[heap]` mapping's swapped pages
(`heap_swap_kib`; `summarize.py` adds `heap_total_kib`), and the A/B is being rerun.

## Change

The [standalone reproducer](../../../../webkit-leak-repro/README.md) traced about
22 KiB of resident heap growth per destroyed web view to WebKitGTK 2.52.6's
`KeyBindingTranslator` and its hidden `GtkTextView`. Explicitly releasing the
GTK3 parent reference before window destruction removed that growth in the
reproducer.

The shell now has a Linux-only, opt-in hook in the `chart-*` window
`CloseRequested` branch of [main.rs](../../../../00b/shell/src/main.rs). It runs
only with `CLIPPER_WEBKIT_UNPARENT_WORKAROUND=1`. Tauri's `with_webview` callback
obtains the `WebKitWebView` and uses the GTK3 `ContainerExt::forall` API to
visit internal children, then unparents each `GtkTextView` whose immediate
parent is the web view. The Cargo change adds a direct Linux dependency on the
already-resolved GTK crate (0.18.2); the lockfile has no package version changes.

The pinned `tauri-runtime-wry` 2.12.5 implementation routes both the native
`TaoWindowEvent::CloseRequested` and the harness `WindowMessage::Close` to
`on_close_requested`. It calls the window event handlers before
`on_window_close` clears the underlying window. Its `with_webview` dispatch
handles the message synchronously on the event loop's UI thread. Consequently
this callback executes while the translator still owns its widget. The parent
check also protects against a second call on an already-unparented widget.
The main and 0B probe windows use Clipper's existing hide-on-close behavior.
This prototype targets detached chart churn and leaves the 0.0.7 build intact.

## Build and reproduce

From the worktree root on the test host. Docker was available, so the supported
Ubuntu 22.04 image and `clipper0b-cargo-registry` volume were used. The dev
headers inside the build image are WebKitGTK 2.50.4. The resulting executable
loads the host's 2.52.6 WebKitGTK and GTK 3.24.41 at runtime (confirmed with
`ldd`). The release build completed in 80 seconds. [Build record](build-toolchain.txt)
includes dependency versions, host packages and SHA-256.

```sh
B=/home/nick/vms/clipper-0b/build-0c-unparent
mkdir -p "$B/shell"
ln -s /home/nick/vms/clipper-0b/build-0c-vdesk/dev-venv "$B/dev-venv"
spikes/00b/build/build-shell22.sh "$B"
diff -u spikes/00b/shell/Cargo.lock "$B/shell/Cargo.lock"
ldd "$B/shell/clipper-shell"

# Python Xlib is needed only for the native window-manager close smoke check.
mkdir -p "$B/xlib"
(cd "$B/xlib" && apt-get download python3-xlib=0.33-2 && \
  dpkg-deb -x python3-xlib_0.33-2_all.deb root)

# Check the display lock and socket before starting. :98 was occupied.
ls -l /tmp/.X97-lock /tmp/.X11-unix/X97 /tmp/.X98-lock
spikes/00c/evidence/issue-11/unparent/run-ab.sh "$B"
```

The [runner](run-ab.sh) invokes [heap-churn.sh](../scripts/heap-churn.sh) using a
generated copy with these adjustments:

- Resolve the worktree path instead of the main checkout. Record the PID of
  each session started for safe cleanup. Use `KEEP=1` to inspect the running
  shell after sample 100 and then stop the two process groups started for the
  arm.
- Use fresh runtime and sandbox state for each arm; preserve the underlying
  build and Python environment. Both use `:97`, Xvfb 2560×1440×24, xfwm4,
  a private D-Bus session, `WEBKIT_DISABLE_DMABUF_RENDERER=1`,
  `LIBGL_ALWAYS_SOFTWARE=1`, `NO_AT_BRIDGE=1` and the Mesa EGL vendor file.
- Record the shell's swap total as an additional sample column. The original
  detach (SYNB 5m, 960×600), 5-second settle, harness close, 3-second settle and
  `/proc` measurement loop is preserved. Each arm starts with sample 0 and
  collects one sample after each of 100 closes. No resize workload is enabled.
- After sample 100, enumerate windows, create another chart, close it via the
  window manager's native `_NET_CLOSE_WINDOW` request, enumerate windows again,
  run the main chart's four-second pan/zoom benchmark and check its report.

Raw logs and state are retained in the build directory (`ab.JKEBeJ`). Only
small evidence files are saved in the worktree. No system packages were
installed. Both private desktop sessions were stopped and the `:97` lock and
socket were absent after the runner exited successfully.

## Measurement

The `[heap]` RSS column is the resident memory of the shell's brk heap, in KiB.
`anon_kib`, `pss_kib`, `sysv_rss_kib` and `swap_kib` are from the original
`smaps`/`smaps_rollup` sampling (with swap added). Following the standalone
reproducer, use cycles 20–100 as the warm-up-excluded interval. Report both
endpoint and ordinary least-squares slopes, in KiB per completed detach/close.

```sh
python3 spikes/00c/evidence/issue-11/unparent/summarize.py "$B/ab.JKEBeJ"
```

### Results

| Setting | Cycles | Heap RSS at 0 (KiB) | Heap RSS at 20 (KiB) | Heap RSS at 100 (KiB) | Heap endpoint KiB/window | Heap OLS KiB/window |
|---|---:|---:|---:|---:|---:|---:|
| Env unset | 100 | 2,900 | 3,628 | 5,652 | **25.30** | 25.48 |
| Env = `1` | 100 | 2,900 | 3,216 | 3,504 | **3.60** | 3.62 |
| Difference (unset − enabled) | | | | | **21.70** | 21.86 |

Enabling the workaround reduced post-warm-up heap RSS growth by approximately
86%, or 1,736 KiB over the 80-window interval. The measured reduction of
21.70 KiB/window agrees with the standalone GTK3 reproducer and the earlier
shell heaptrack estimate of 21.6 KiB/window. Residual heap growth in the enabled
run was 288 KiB over the same interval. These are resident page measurements
and include allocator behavior as well as outstanding allocations.

| Metric | Env unset at 20 → 100 (KiB) | Env = `1` at 20 → 100 (KiB) | Endpoint slope unset / enabled (KiB/window) |
|---|---:|---:|---:|
| Anonymous | 26,492 → 28,612 | 26,100 → 26,420 | 26.50 / 4.00 |
| PSS | 59,280 → 59,905 | 60,305 → 61,004 | 7.81 / 8.74 |
| SysV RSS | 12,008 → 12,008 | 12,008 → 16,008 | 0 / 50.00 |
| Swap | 0 → 0 | 0 → 0 | 0 / 0 |

The enabled run touched a further 4,000 KiB of SysV pages at cycle 51 and
remained at 16,008 KiB through cycle 100, with two mapped segments throughout
both runs. This matches the stepwise behavior of the Cairo XShm pools described
in issue #11. The enabled run's aggregate PSS therefore does not show an
improvement during this interval. Anonymous RSS, which excludes those shared
SysV pages, fell in growth by 22.50 KiB/window. Swap remained zero in every
sample in both arms.

Per-cycle samples are in [off.csv](off.csv) and [on.csv](on.csv). The
[slope summary](slopes.csv) includes both endpoint and regression estimates for
all five metrics. The two arms' shell environments and SHA-256 hashes are in
the [smoke summary](smoke-summary.json).

### Lifecycle and functional checks

| Check | Env unset | Env = `1` |
|---|---:|---:|
| Successful harness detach/close pairs | 100/100 | 100/100 |
| Detached charts reporting loaded data (including native-close smoke chart) | 101/101 | 101/101 |
| `chart_closed` lifecycle events | 101 | 101 |
| Visible windows after churn | main only | main only |
| Native `_NET_CLOSE_WINDOW` smoke check | passed | passed |
| Visible windows after native close and benchmark | main only | main only |
| Main pan/zoom benchmark, 50,000 loaded bars, 4 s | 235 frames | 239 frames |
| Shell panics, crashes or GTK/WebKit warnings in captured shell log | 0 | 0 |

The same shell process survived all cycles and the functional checks in each
arm. The native close was independently observed in the X window list, the
harness window list and the shell's lifecycle events. The main chart continued
to load data and render after the detached charts closed. The Xlib smoke driver
reported missing Xauthority details on the isolated Xvfb display, then
successfully sent the close request in both arms. Full checks and benchmark
reports are in [smoke-summary.json](smoke-summary.json).

## Caveats and maintainer decision

- This touches private WebKitGTK implementation details. The hidden `GtkTextView`
  is used for translating GTK keybindings; GTK parenting can affect style and
  focus. The hook runs on the UI thread at the point where the detached window
  is committed to close. Input methods with active composition, focus changes,
  keybindings or text editing during close could exercise different teardown
  callbacks. These experiments used ordinary chart windows and did not test
  those cases. The hook is scoped to chart close requests, with process exit
  and direct destruction paths outside its scope.
- This is an opt-in candidate for the affected GTK3 WebKit version. Newer
  WebKitGTK releases could fix the ownership bug or change the meaning of an
  internal text view. Review the workaround when upgrading WebKitGTK.
- There is one run per setting on Xvfb with software rendering. There is no
  allocation-profile attribution of the residual 3.60 KiB/window in this
  shell run. Aggregate PSS includes other mechanisms discussed in issue #11,
  including the Cairo XShm pools. The test does not establish D27 soak results,
  real-desktop behavior, or GPU-renderer stability.

The result supports the shell-side workaround for the diagnosed per-view leak.
The maintainer can evaluate it independently using the default-off binary at
`/home/nick/vms/clipper-0b/build-0c-unparent/shell/clipper-shell`.
