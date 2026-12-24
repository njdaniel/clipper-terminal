# Phase 0 · proof 0C: display, GPU and memory (plan)

**Status:** plan drafted 2026-12-14, not yet approved. Harness under construction (C0). No measured results yet.
**Issue:** #6 (parent #3; architecture #1 / PR #2).
**Specification:** the [pinned revision-4 validation spec](https://github.com/njdaniel/clipper-terminal/blob/899859b8465be65121a6887d217ef20a68cf3d5f/docs/architecture/desktop-validation.md#0c-display-gpu-and-memory-d7-d17-d26),
checks 10–13. It is authoritative. Later accepted changes that bear on 0C are listed under
[Changes since the pinned spec](#changes-since-the-pinned-spec).
**Branch:** `spike/00c-display`, stacked on `spike/00b-packages-lifecycle`. Disposable spike code, not production.
**Predecessor:** 0B: checks 5–9 pass (check 9 with three evidence gaps the maintainer accepted as known limits, 2026-12-12).

**Rules:**
- Synthetic OHLCV fixtures with provenance only (D25). No credentials, real accounts or real execution.
- Every check is reported as PASS, FAIL or NOT RUN. Missing hardware or GPU access is NOT RUN, not PASS.
- If XWayland fails, stop and escalate (D17). CEF only at the maintainer's direction. Native Wayland is diagnostic only.
- **No synthetic input on the maintainer's desktop.** Harness automation never injects mouse or keyboard events into
  the live session. Scripted work goes through the shell's harness channel (below), the service, the CLI or MCP.
  Steps that need real input (two monitors, unplugging, DPI, tray) are done by the maintainer from a checklist while
  the harness records. Mechanics are developed on a private Xvfb desktop (`spikes/00c/harness/vdesk/`), whose numbers
  never count: it has no GPU.
- The one exception is check 13's `xdotool` probe, which by definition injects input. It runs only with the
  maintainer's explicit consent at run time, at a moment the maintainer chooses.

## Changes since the pinned spec

- **D27** (2026-11-26) supersedes D26's 1 GB cap: no fixed cap; the soak, steady-state, release and engine criteria
  below are D27's. The pinned spec already cites D27.
- **D25** synthetic data only; the 0C fixtures are `fixtures.py` v2 (seeded walk, SYNA–SYND, 1m–1d).

## Environment (reference machine, recorded per run by `harness/env.sh`)

| | 2026-12-14 |
|---|---|
| OS / kernel | Pop!_OS 24.04 LTS, 7.0.11 |
| Desktop | COSMIC, cosmic-comp 1.0.0; XWayland 24.1.13 on `DISPLAY=:1` |
| GPU | NVIDIA RTX 4090, driver 580.159.03; AMD Raphael iGPU also present (which one renders XWayland is recorded) |
| Monitors | DP-6 3440×1440 (primary), DP-4 1920×1200 to its right |
| WebKitGTK | libwebkit2gtk-4.1-0 2.52.6 (the shell links the system library) |
| CPU / RAM | Ryzen 7 7700X, 61 GiB |

Measured runs use the **0.0.9 packages installed on the workstation** (0.0.6 until 2026-12-21; 0.0.7 adds the
DMABUF renderer default; 0.0.8 adds the vendored tao redraw-queue patch; 0.0.9 adds the WebKitGTK unparent
workaround, on by default) (the maintainer runs `sudo apt install`).
Development runs use the from-source tools in this directory (`dev-run.sh`, `dev-browser.py`).

## The test load

The chart workspace in `spikes/00b/shell/ui` (Lightweight Charts 5.3.0 over the service's synthetic bars), main
window plus detached chart windows. It is a disposable test load: the real UI is Phase 3 (Epic 07).
The pan/zoom protocol is the page's scripted gesture (`panZoomBenchmark`): 30 s, 10 000 visible bars ±20% zoom on a
6 s cycle, panning across the loaded history on a 15 s cycle, one `setVisibleLogicalRange` per frame. It reports
median, p5 and p1 FPS and p99/max frame time from `requestAnimationFrame` deltas.

**Correction (2026-12-22): earlier runs did not show 10 000 bars.** Lightweight Charts never draws bars closer
than its `minBarSpacing` (default 0.5 px) and clamps the requested range to fit, so a chart W pixels wide showed at
most W / 0.5 bars: about 2,640 at 1,320 px, about 6,800 on a maximised 3440-wide window. The report recorded the
*requested* 10 000. Every pan/zoom figure before this note (rehearsal, perf runs, soaks) was measured with fewer
bars than 10.2 asks for. The page now sets `minBarSpacing: 0.05` and each report carries `shown_bars_median` and
`shown_bars_min`, the range the chart actually showed. First numbers with 10 000 shown (software rendering on a
virtual desktop, loaded host, D37 branch): plain chart about 27 FPS median, p5 about 19, against 62.5 / 52.6 at
~2,640 bars (`spikes/00c/evidence/d37-native/fps-split-2026-12-22/` on `spike/d37-charting`). 10.2 must be rerun
on the reference machine (#14) with this page.

## Harness (`spikes/00c/harness/`)

| Piece | What it does | State |
|---|---|---|
| `env.sh` | Versions, GPU/driver, monitors (mode, refresh, scale), session type, env flags → `env.json` | C0, built |
| `memsample.py` | Every N s: PSS (`smaps_rollup`) per process group (shell, webviews, service, workers by cgroup), process counts, GPU memory → JSONL | C0, built |
| `memreport.py` | D27 verdicts from the JSONL: warm-up, plateau growth, cross-cycle trend, release, orphans, per-run backtest peaks; `tests/test_memreport.py` | C0, built |
| shell harness channel + `hctl.py` | `CLIPPER_HARNESS=1` socket: `windows`, `detach`, `close chart-*`, `bench` without input (Q1). Tested on vdesk 2026-12-14; a normal launch removes a stale socket (13.6) | C0, built |
| `backtest_worker.py` (in `clipper_spike`) | Q2: one NautilusTrader `BacktestEngine` per process over fixture bars, long-only SMA(10/30) cross; checks its signals against the service's `/v1/trades` rule; records peak RSS (VmHWM). `POST /v1/jobs {"kind": "backtest", "spec": {...}}`, `clipper job start --backtest`. Engine-free checks: `tests/test_backtest_spec.py` | C0, built |
| `perf.py` | Cold/warm launches × `WEBKIT_DISABLE_DMABUF_RENDERER` unset/1 (cold = file pages evicted with `posix_fadvise`, residency recorded with `mincore`, WebKit cache cleared); blank check on the chart area of a read-only screenshot (`tests/test_blank.py`); first-chart time from the shell's report timestamp; benchmarks in the main and a detached window through the harness socket; GPU device nodes the WebKit processes hold open (Q3) | C0, built; real runs C2 |
| `soak.py` | D27 two-hour two-window workload: main + one persistent detached window; each 10-minute cycle opens and closes a transient detached window, and repeats pan/zoom benchmarks, CLI symbol/timeframe switches (pages follow the workspace), `reconnect` of both pages' live connections (harness socket; renews the bearer), fixture backtests; `--paper` keeps a paper session up all run. Writes the events `memreport.py` reads; records WebKit processes left 10 s after the shell stops | C0, built; real run C4 |
| `vdesk/` | Private Xvfb + xfwm4 desktop with its own D-Bus, runtime dir and service, for developing the harness; `xdrive.py` refuses any other display | C0, built |

## Checks, pass criteria and evidence

### Check 10: XWayland (`GDK_BACKEND=x11`), `WEBKIT_DISABLE_DMABUF_RENDERER` unset and `=1`

Each sub-check runs in both renderer modes unless noted.

| # | Sub-check | Pass | How |
|---|---|---|---|
| 10.1 | No blank window at startup | 10 cold + 10 warm launches: every main window reports `first_chart` within 30 s and its chart area is not uniform (pixel standard deviation ≥ 0.01) | `perf.py` |
| 10.2 | Pan/zoom FPS | median ≥ 30 FPS sustained in every run, p5 reported; target 60 | `perf.py`, 5 runs × main and detached window |
| 10.3 | First chart time, cold and warm | Recorded (no threshold in the spec) | `perf.py` |
| 10.4 | Two windows on two monitors: detach, restore after relaunch | Detached window on DP-4 comes back on DP-4 at the same geometry after quit + relaunch | maintainer checklist; `chart_restored` event + window geometry |
| 10.5 | Monitor unplugged | With DP-4 unplugged at launch, the window lands on the primary monitor, fully visible; `chart_restore_fallback` | maintainer checklist |
| 10.6 | Resize and DPI change | Window resize and a COSMIC scale change (100% ↔ 125%) re-render without blank or stretched content; `devicePixelRatio` recorded | maintainer checklist + screenshots |
| 10.7 | Tray on COSMIC | Tray icon present; Open Clipper / Stop service / Quit shell work; closing the main window hides it to the tray | maintainer checklist |
| 10.8 | Memory soak (D27) | Each group plateaus after 15 min warm-up; growth < 5% of post-warm-up level; no rise across cycles | `soak.py` + `memreport.py` |
| 10.9 | Release | Closing detached windows and finishing jobs: shell, webview and service within 10% of the pre-cycle baseline; no orphaned webview processes | `soak.py` + `memreport.py` |
| 10.10 | Engine | 20 sequential fixture backtests in fresh workers, no rise in per-run peak; peak reported (Q2: real `BacktestEngine` worker) | `memsample.py` |
| 10.11 | Reporting | Peak and steady-state PSS per group, NautilusTrader separately | `memreport.py` |

Worker trial on the pinned engine (2.0.0rc9, scratch venv, 2026-12-14; not a result): SYNA 1m, 100 000 bars,
3 869 signals matching the service's rule, 3 869 fills, about 0.27 s in `engine.run()`, 0.74 s in all, peak RSS
219 MiB in three fresh processes (spread 0.1%). A run is far shorter than the 60 s sampling interval, so 10.10 uses
each worker's own VmHWM (with the unit's cgroup `memory.peak` as a cross-check), not the sampler.
Through the service the worker needs an installed runtime (`/opt/clipper/<v>/venv`), so the end-to-end job path is
exercised with the 0.0.6 packages (C1).

Harness trial on the vdesk (2026-12-14; mechanics only, no GPU, numbers do not count): 8 launches in both modes,
none blank; benchmarks ran in the main and a detached window through the socket. Findings for the real runs:
- WebKit masks the WebGL renderer string ("Apple GPU"), so Q3 is recorded from the device nodes the WebKit
  processes hold open (`renderD129:nvidia`, `/dev/nvidia*`), not from the page.
- A whole-window standard deviation cannot catch a blank chart: a window with only its toolbar drawn scores 0.17,
  above a real chart's 0.10. The check measures the chart area.
- The page's clock is coarsened to 1 ms, so frame times are whole milliseconds and FPS values come in steps
  (58.8, 62.5); p99 frame time is recorded alongside.
- Pages a running process has mapped cannot be evicted: with another WebKitGTK app open, the WebKit libraries stay
  resident, so a "cold" launch is only shell-cold. Residency after eviction is recorded per launch.

D27 also names a 2-hour replay-fed paper session that must plateau: `soak.py --paper` keeps one up all run and
`memreport.py` applies the 10.8 growth and trend tests to its unit's cgroup memory (verdict `10.10_paper`).

Soak trial on the vdesk (2026-12-14; compressed 12-minute run, no GPU and no installed runtime, numbers do not
count): 46 benchmarks, 44 switches, 40 reconnects, 6 transient windows, no orphaned WebKit process. Findings:
- **The service's caches grow per symbol and timeframe.** `fixtures.series`, `indicators.full` and two more are
  bounded `lru_cache`s; each new combination the workload reaches adds about 60 MiB (127 → 482 MiB over the trial,
  in steps). That is a plateau at all 20 combinations, not a leak, but a random walk that reaches a combination late
  reads as growth and as a failed release. **Harness choice, for review:** the soak's first switches visit every
  combination once (seeded order), so the caches fill inside D27's warm-up. The cache ceiling itself is reported.
- The CLI wraps replies as `{"http_status", "body"}`; the first driver missed it and lost a started paper session
  (fixed; a session whose worker does not come up is now ended).
- A switch to the series a window already shows re-renders nothing; the driver now always changes series.

### Check 11: native Wayland (diagnostic only)

The same matrix with `CLIPPER_GDK_BACKEND=wayland`. Results are recorded, never a fallback, and do not change a
check 10 verdict.

### Check 12: if XWayland fails

Stop and escalate to the maintainer (D17). Nothing in this plan works around a check 10 failure.

### Check 13: webview least privilege

| # | Sub-check | How |
|---|---|---|
| 13.1 | Commands declared through `AppManifest::commands` | `build.rs` and the generated ACL in the build |
| 13.2 | A detached chart window is denied the main window's commands (`bootstrap`, `rebootstrap`, `report`, `detach_chart`) | page-side probe in a chart window; denial recorded by the shell |
| 13.3 | `on_navigation` and `on_new_window` deny | probe navigations and `window.open`; `denied` list |
| 13.4 | No token in arguments, logs, URLs or the bundle | scan `/proc/*/cmdline`, logs, window URLs, the installed package |
| 13.5 | `xdotool` under XWayland vs Wayland (threat-model evidence) | consent-gated (see Rules). Preliminary, 2026-12-14: an XTEST pointer move + click sent from an X client on `DISPLAY=:1` was ignored by COSMIC's XWayland (pointer did not move). On a private Xvfb display XTEST drives the shell fully. |
| 13.6 | The harness channel is absent from a normal launch | launch without the harness flag; channel not present |

Static results on the 0.0.6 build (2026-12-14; preliminary, before the Codex review):
- **13.1:** `build.rs` declares all seven commands through `AppManifest::commands`; the generated ACL
  (`gen/schemas/capabilities.json`) grants `chart-*` windows only `chart_bootstrap`, `chart_report` and `chart_state`,
  and `main` all seven.
- **13.4 (package part):** both 0.0.6 packages extracted: no token-, secret- or key-named file outside third-party
  libraries, no literal token assignment in the service, app or page, no `/home/` path in the shell binary. Bearers
  are minted at run time (`secrets`), so the run-time part (`/proc/*/cmdline`, logs, URLs) still has to be checked.
- **13.2 / 13.3:** `hctl.py probe chart-<n>` makes a detached chart window try `bootstrap`, `rebootstrap`, `report`,
  `detach_chart`, `window.open` and a navigation, and report each result (`privilege_probe`); `hctl.py denied` returns
  the shell's refused list. The 0B probe page covers an uncapable window, not a `chart-*` one. Vdesk, 2026-12-14:
  all four commands "not allowed by ACL", `window.open` refused, the navigation stayed, and the shell's denied list
  holds both URLs; `probe main` is refused (the main window is allowed those commands and would act).
- **13.4 (run-time part, vdesk):** no bearer-shaped string (43-character URL-safe, as `auth.issue_bearer` mints) in
  the command lines of the shell, the service or the WebKit processes, nor in the shell and service logs,
  `chart-reports.jsonl`, `shell-events.jsonl` or `layout.json`.

0.0.6 job path in the clipper-0b VM (2026-12-14): `apt-get install` over 0.0.5; the running service activated 0.0.6
in about 4 s. A bad spec is refused before launch (400 `bad_backtest_spec`). 20 sequential backtests through the
installed service, each a `clipper-job-*` user unit: all finished, 3,869 signals and fills each, signals matching,
peak RSS 209.3-209.6 MiB, 0.9-1.6 s. A paper session started as a `clipper-session-*` unit, ran, and ended
`drained` with no unresolved receipts and no unit left.

**0.0.9 packages (2026-12-22, #11), for the official runs (#14); supersede 0.0.8.** The maintainer adopted the
WebKitGTK unparent workaround (branch `spike/00c-webview-unparent`, now in this branch): on chart-window close the
shell unparents the WebKitWebView's internal `GtkTextView`, which WebKitGTK 2.52.6 leaves parented on GTK3
dispose (about 22 KiB per closed window). It is **on by default**; `CLIPPER_WEBKIT_UNPARENT_WORKAROUND=0` turns it
off for A/B runs. Evidence and review: `evidence/issue-11/unparent/`. Built with the same scripts and image; the
shell is `670f45fb…`, Cargo.lock unchanged (gtk 0.18.2 was already resolved). In the clipper-0b VM, `apt-get
install` over 0.0.8 activated 0.0.9 (`clipper status`: code and runtime 0.0.9) and the installed
`/usr/bin/clipper-shell` matches the build hash. 20 sequential fixture backtests all finished with signals
matching, median 1.40 s, no `clipper-job-*` unit left; peak RSS 209.1-209.6 MiB in 19 runs and 197.7 MiB in one
(run 3; the engine and wheel are the same as 0.0.8's, so read as run-to-run variation). Evidence in
`evidence/pkg-0.0.9/`.

**0.0.8 packages (2026-12-22, #11); superseded by 0.0.9.** The maintainer decided to vendor
the tao redraw-queue patch (`spikes/00b/shell/vendor/`, see its README; crates.io tao 0.37.3 with its checksum
verified, plus one hunk). Built with the same scripts, `build-packages22.sh <out> 0.0.8`. The shell is `84c4f159…`. In
the clipper-0b VM, `apt-get install` over 0.0.7 activated 0.0.8 (`clipper status`: code and runtime 0.0.8), and
the installed `/usr/bin/clipper-shell` matches the build hash. 20 sequential fixture backtests all finished with
signals matching, peak RSS 209.33-209.58 MiB, median 1.07 s each, no `clipper-job-*` unit left. A 3-cycle vdesk soak
of the same shell rendered every switch (92), with no workload errors and stability PASS. Evidence in
`evidence/pkg-0.0.8/`.

**Two-hour vdesk soak of the 0.0.8 shell, PSS only (2026-12-22, superseded by the swap-aware rerun).** 12 cycles,
every switch rendered (50 per cycle), stability PASS, no orphaned web process. The memory numbers cannot be used:
the workstation swaps to zram with `vm.swappiness=180` (11.9 GiB in swap during the run), and the sampler counted
PSS alone, so pages moved to swap read as memory freed. The shell's PSS fell 89 → 42 MiB (growth −52.75%), and
the 10.9 FAIL comes from release pairs that straddle swap-outs and swap-ins (service 0.434 then 2.276) plus one
webview pair at 1.202. What the run does show: no step-up in the shell after the first cycle, and its SysV pool
stayed at 24 MiB from cycle 1 until it fell to 5 MiB at 110 min (cairo released it). **Harness fix:** `memsample.py`
now records `SwapPss` per group (`swap_pss_kib`), and `memreport.py` judges PSS + SwapPss (`footprint`); two new
tests (swap-out is not shrinkage; growth that lands in swap fails 10.8), 32/32. For the official runs (#14) the
footprint is the measure; `env.sh` now records swappiness and swap devices and use. Evidence: `evidence/pkg-0.0.8/soak-2h-pss-only/`.

**Two-hour vdesk soak of the 0.0.8 shell, swap-aware (2026-12-22, diagnostic: vdesk, software rendering).** Same
workload and settings, 12 cycles, 50 switches rendered per cycle, stability PASS, no orphans; nothing of the
three groups was in swap this time. **The shell is flat:** cycle medians 70.9 → 71.1 MiB (growth +0.29%,
Theil-Sen projection +0.3%; Mann-Kendall z 2.88 is significant but under the 1% floor), so 10.8 PASS for the shell,
and every judged shell release pair is 0.998-1.016. The remaining +0.2 MiB over 11 cycles (about 18 KiB a cycle,
one transient window each) matches the WebKit per-window leak; with the tao patch the soak-cycle heap rise is gone.
The service is flat too (+0.34%). SysV stayed at 7 MiB (the window sizes the workload uses).
**Webviews FAIL 10.8 and 10.9 under the current rules, and the trace reads as noise, not growth:** cycle medians
729-813 MiB with no monotone rise (744, 764, 730, 774, 749, 755, 779, 756, 813, 747, 806), Mann-Kendall z 1.56 (not
significant), but the Theil-Sen projection is 6.28%, over the 5% bound that fails regardless of significance. The
whole-cycle median mixes in the transient window's web process; the two persistent web processes alone have
per-cycle medians 536-696 MiB with no trend. 10.9 fails on one webview pair (1.345, cycle 6; the others
0.69-1.08). **Maintainer decision (2026-12-22): judge webviews on the persistent processes only** (the WebKit processes alive
at the first judged release baseline: the persistent windows' web processes and the network process). The
transient window's process is excluded from 10.8 growth and trend; 10.9 and 10.11 still use the whole group (10.9's
windows already fall outside the transient's life), and the projection bound is unchanged. `memsample.py` now
records PSS + SwapPss per web process (`per_pid_kib`); `memreport.py` reports which series it judged
(`judged_on`) and falls back to the whole group, saying so, for older traces. Three new tests, 35/35. Re-judged
from this trace's samples in which only the persistent processes were alive (24 of 361, about two per cycle, so
a weak check): webviews 10.8 PASS (growth −34%, Mann-Kendall z −1.4). The 0.0.9 soak, which has per-process
samples, is the real check. Evidence: `evidence/pkg-0.0.8/soak-2h/`.

**Growth on the last three cycles (maintainer decision 2026-12-23).** 10.8 growth compares the median of the last
three cycle medians with the first cycle after warm-up, so one noisy final cycle neither fails nor passes a run.
Re-judging the two 0.0.9 soaks also found they had been reported with a 60 s warm-up, not D27's 15 minutes; with
D27's warm-up both pass 10.8 and still fail 10.9 on web pages. Details: `evidence/pkg-0.0.9/SOAK.md`.

**0.0.7 packages (2026-12-21, #13), for the official runs (#14).** 0.0.6 predates c58a632, so its shell still
ran with the DMABUF renderer unset (the `sync_file` leak). 0.0.7 is built from `b8984b3` with the same 22.04 image,
engine wheel and scripts (`build-shell22.sh`, `build-packages22.sh <out> 0.0.7`); its shell binary is
bit-identical to the vdesk build of the same commit (`5709560b…`). Evidence in `evidence/pkg-0.0.7/`. In the
clipper-0b VM, `apt-get install` over 0.0.6 activated 0.0.7 (`clipper status`: code and runtime 0.0.7, three
runtimes installed), and 20 sequential backtests through the installed service all finished with signals
matching, peak RSS 209.25-209.73 MiB (flat, as 0.0.6), 0.9-1.4 s each (median 1.0), no `clipper-job-*` unit left. A paper session ran as `clipper-session-*` and ended `drained`, sealed, no unit left.

**vdesk portal stub (#13).** `vdesk.sh` now starts `vdesk/portal-stub.py`, which owns
`org.freedesktop.portal.Desktop` on the vdesk's private bus and answers GTK's Settings reads with "no settings".
Shell startup on the vdesk (launch to harness socket answering): 0.63 s, from about 30 s (GtkApplication blocking
on portal activation, traced 2026-12-16). The stub refuses to run on any bus but the vdesk's own.

### Shell memory growth with window churn (#11, 2026-12-21, vdesk; diagnostic, not check 10 results)

Soak 2 and the DMABUF=1 soak both failed 10.8/10.9 on the shell: about +0.4-0.5 MiB per cycle after warm-up
(DMABUF=1 medians 104.1 → 107.7 MiB, Mann-Kendall z 3.9), so the growth is not specific to the old renderer
default. Soak 3's breakdown put most of it in attached SysV shared memory (6.0 → 20.8 MiB) and some in the heap
(9.2 → 11.9 MiB). These are two separate mechanisms.

**SysV shared memory: cairo's XShm pools, bounded but large.** The shell's segments are created by the shell and
last used by the X server (`ipcs -m -p`); they are cairo-xlib's shared-memory upload pools (cairo 1.18.0,
`cairo-xlib-surface-shm.c`, `_cairo_xlib_shm_pool_create`). Each pool is the next power of two above the
requested image, **times 8**, managed by a buddy allocator; a pool is destroyed only when completely empty, and
pages it has touched stay resident until then. So the shell's SysV resident size is a high-water mark that climbs
as allocations land on new parts of a pool, then stops. Evidence in `evidence/issue-11/`:
- fixed 960×600 detached window, 15 cycles: 8 → 12 MiB on the first detach, then flat (one 32 MiB pool, one
  512 KiB);
- detached window resized to a random size up to 2559×1399 each cycle, 60 cycles: 12 → 39.7 MiB by cycle 11, flat
  to cycle 41, a step to 53.1 MiB at cycle 42, then flat to 60. Pools at the end: 128 MiB and 32 MiB.

No cairo setting turns XShm off for one client. The ceiling scales with the largest window: a maximized window
on the reference machine's 3440×1440 primary monitor is a 19.8 MB image, i.e. a 256 MiB pool, so on the real
desktop the plateau can sit well above the 21 MiB soak 3 reached, and a two-hour soak can end before it is
reached. These are short vdesk mechanism probes (3.5 and 16 minutes on Xvfb), not D27 evidence: they explain
where the growth comes from, they do not show it is bounded in the real workload or that the pool count stays
small. Options for the maintainer (Codex review 2026-12-21): (a) keep D27 as written: run the official two-hour
soak with a realistic, predeclared warm-up (windows at their real sizes on the 3440×1440 and 1920×1200 monitors)
and count all memory; it passes only if plateau, trend and release pass; (b) amend D27 to tolerate measured
retained allocator capacity, which needs evidence of an aggregate bound first (repeated clean plateaus, realistic
sizes and DPI, concurrent windows, release); (c) count it as growth and treat it as a WebKitGTK/X11 cost. Option
(a) needs no amendment. A CEF comparison of the same metric belongs to #10 (maintainer-directed under D17).

**Heap: a small per-window accumulation allocated inside WebKitGTK's view construction.** Detach/close only, 300 cycles: the shell's
`[heap]` grew 3.6 → 7.8 MiB over the first 160 cycles, about 26 KiB per window, linear (after cycle ~163 the host
swapped the shell's pages out, so later resident samples do not count). heaptrack (1.5, run from a user-local
copy) over 20 and 120 cycles: leaked at exit 5.17 → 7.28 MiB, **21.6 KiB per window**. Each window's
`WebKitWebView` and `GtkWindow` are created, destroyed and finalized one-for-one (an `LD_PRELOAD` counter on
`g_object_new_with_properties` with weak refs, `heap/gcount.c`), so neither Clipper, Tauri nor wry keeps a webview
alive. What leaks is allocated inside WebKit's own construction of each view (frames resolved with the Ubuntu
`libwebkit2gtk-4.1-0-dbgsym` 2.52.6 symbols, `heap/heaptrack-60-per-window-resolved.txt`):
- `KeyBindingTranslator::KeyBindingTranslator()` in `_WebKitWebViewBasePrivate`: the hidden `GtkTextView` WebKit
  uses to translate key bindings, its buffer and its ten signal connections are never finalized, although
  `webkitWebViewBaseDispose` calls `invalidate()` (a GTK3 path; upstream fixed a leak of this widget in 2022,
  WebKit bug 245384, so this may be a regression);
- `PageClientImpl::accentColor()` from `WebPageProxy::creationParameters`: GTK style objects per page;
- `WebCore::GLDisplay::create` via `WebProcessPool::initializeNewWebProcess`: an EGL display per web process.

At this rate the leak is about 0.3 MiB over a two-hour soak's 12 cycles (under 0.3% of the shell), so it does not
explain soak 3's heap rise of 2.7 MiB; that comes from the rest of each cycle (switches, benchmarks,
reconnects), profiled below. That the allocations originate in an upstream library does not exempt them from
D27; it is a cost the product pays either way. A standalone reproducer (plain GTK3 + WebKitGTK 2.52.6, no Tauri;
branch `spike/00c-webkit-leak-repro`, 5fd2181, Codex) reproduces about 22 KiB per view and places it in
`KeyBindingTranslator`'s internal `GtkTextView`, which GTK3 dispose never unparents. Unparenting it before destroy
takes the 180-window heaptrack differential from +3.4 MB to −910 bytes. That suggests both an upstream fix and a
shell-side workaround, neither yet built. The DRAFT upstream report is not filed.

**Heap: the soak cycle's rise is tao's redraw queue (Tauri's windowing layer), not WebKit.** Two soak workloads
under heaptrack on the vdesk, 4 and 12 cycles of 300 s (same build, `--backtests-per-cycle 0 --no-paper`, 10 s
benchmarks; identical event counts per cycle), differenced 12 − 4: +2.14 MiB over 8 cycles (273 KiB per cycle), of
which 2.0 MiB is 3,904 allocations from crossbeam's channel send under tao's GTK `draw` handler
(`tao::platform_impl::platform::window::WindowId` send ← `connect_draw` closure). tao 0.37.3's Linux event loop
(`event_loop.rs`) sends every window's draw signal into an unbounded channel and takes at most one id per loop
iteration (`draws.try_recv()` in `EventState::DrawQueue`), so while charts animate, the backlog grows without
bound: about 120,000 pending ids (31-slot blocks of 504 bytes). Upstream tao `dev` has the same code; no upstream
issue was found. **With a patch that drains and coalesces the queue** (`evidence/issue-11/soak-heap/
tao-0.37.3-drain-draws.patch`, a scratch build; the shell's sources are unchanged), the same pair gives +0.17 MiB
over 8 cycles (about 21 KiB per cycle, i.e. the WebKit per-window leak above, one transient window per cycle).

| heaptrack, total leaked at exit | 4 cycles | 12 cycles | 12 − 4 | per cycle |
|---|---:|---:|---:|---:|
| tao 0.37.3 (shipped) | 5.82 MiB | 7.96 MiB | +2.14 MiB | 273 KiB |
| tao + drain patch | 4.90 MiB | 5.07 MiB | +0.17 MiB | 21 KiB |

A standalone tao reproducer (no Clipper, no WebKit; branch `spike/00c-tao-draw-repro`, Codex) measures the
private queue directly: unpatched, it reached 3,712 queued ids after 55 s with `ControlFlow::Poll` and 10,621 after
60 s with `Wait`; patched, it was 0 at every draw-phase boundary. For D27 this is a real, unbounded heap growth in the shipped
shell, roughly 3.3 MiB over a two-hour soak at this rate and proportional to animation time. The rate on the
real desktop (165 Hz, GPU) is unmeasured and likely higher. Options: vendor the patch via `[patch.crates-io]` for
0C (a maintainer decision: it changes a pinned dependency), report it upstream (a DRAFT is in the tao reproducer's
README), or both. **Done:** the patch is vendored (0.0.8) and, since tao#1335 already reports the same root cause,
our evidence was added there as a comment (2026-12-22); the WebKit leak is WebKit bug 285617, comment drafted for
the maintainer. See `evidence/issue-11/upstream/`. Evidence: `evidence/issue-11/soak-heap/`.

### Shell and GPU-process crashes (#12, 2026-12-21, vdesk with the GPU; diagnostic)

**Correction (Codex review, 2026-12-21).** A first round of these tests is withdrawn: its "DMABUF unset" arm ran
with the renderer disabled, because since c58a632 the shell turns an unset `WEBKIT_DISABLE_DMABUF_RENDERER` into
`1` (the crash night's builds predate that and ran with it effectively `0`). Those runs are kept under
`evidence/issue-12/superseded/`. The runs below set the value explicitly after `vrun.sh` and record the shell's
`renderer` event and each web process's environment and GPU device files (`renderD129`, NVIDIA device files,
45 NVIDIA libraries mapped). Same NVIDIA driver (580.159.03), WebKitGTK 2.52.6 and shell binary as 12-14/15.

- **SkiaGPUWorker teardown (crash 2): reproduced, and specific to the DMABUF renderer.** 25 detach/close rounds
  each, one run at a time, counting only segfaults whose PID/TID belongs to that run's own web processes:
  `WEBKIT_DISABLE_DMABUF_RENDERER=0`: **25 of 25** teardowns segfault in `libnvidia-eglcore.so.580.159.03` (18 on
  the `SkiaGPUWorker` thread, the rest on the web process's main thread, the same two code offsets every time);
  `=1`: **0 of 25**. So the shell's renderer default (c58a632) avoids this crash as well as the `sync_file` leak.
  Not a fix of the driver or WebKit: any configuration that selects the DMABUF renderer on this driver crashes
  on every web-process exit.
- **AT-SPI bridge (crash 1): not reproduced.** With `NO_AT_BRIDGE` unset, the bridge loaded in the shell, a
  registry, and a client (`atspi-listen.py`) registered for every object/window/focus/document event and walking
  each new window's tree: 400 rounds with software rendering (497,047 events) and 300 rounds on the GPU with
  `WEBKIT_DISABLE_DMABUF_RENDERER=0`, the crash night's mode (376,761 events, web processes crashing on every
  teardown as above): the shell never crashed. Whether the listener resembles COSMIC's own clients, and what else
  the real session adds (XWayland, timing), is unknown; a reproduction needs the real desktop with core dumps on.
  Kernel records for 12-14/15 have rotated out and core dumps are off (`core_pattern` "core", limit 0).

**For the maintainer.** Crash 2 is check 12 / D17 evidence against the DMABUF renderer on this driver, and support
for keeping the default. `NO_AT_BRIDGE=1` would remove crash 1's code path but also screen-reader access; with no
reproduction there is no evidence that the trade is needed. Suggest leaving the bridge on, enabling core dumps
for the official runs (#14), and keeping both as check 12 / D17 evidence. A web-process segfault is a stability
finding even when no window shows it.

## Overnight rehearsal findings (2026-12-14/15, real desktop, from source; not official results)

Run dir `~/vms/clipper-0b/build-0c-runs/20261214-2341/`. The workstation carried other work (load average 7-22).
- **10.1:** no blank window in 40 launches (20 per DMABUF mode); all rendered on the RTX 4090 (`renderD129`).
- **10.3:** first chart median 1.76 s cold / 1.35 s warm (DMABUF unset), 1.90 / 1.23 s (DMABUF=1).
- **10.2:** DMABUF unset: 56-60 FPS average, p5 45-56 (PASS). DMABUF=1: the main window 24-39 FPS while the load
  average was 20-22, rising as it fell; the detached window 54-62 (FAIL as measured; to rerun when quiet).
  WebKit paces frames at 60 Hz even on the 165 Hz monitor.
- **Crash 1 (user-visible): the shell segfaulted in `libatk-bridge-2.0` (the AT-SPI accessibility bridge) while
  creating a detached window** (`clipper-shell[...]: segfault ... in libatk-bridge-2.0.so`, kernel log), 11 minutes
  into the DMABUF-unset soak; once in about five detaches that night. The vdesk never hit it: it runs with
  `NO_AT_BRIDGE=1`. Disabling the bridge would cost screen-reader users; for the maintainer (D17 escalation).
  Not reproduced on the vdesk with the bridge on, an AT-SPI bus and registry running: 40 detach/close rounds, no
  crash. So it needs something only the real session has (COSMIC's accessibility clients, XWayland, timing).
- **Crash 2 (on teardown): WebKit's `SkiaGPUWorker` thread segfaults in `libnvidia-eglcore.so.580.159.03`** when a
  web process shuts down (window closed, shell stopped): 58 kernel records, all during Clipper runs (perf
  launches, vdesk trials, soak window closes). No visible effect seen (the process is exiting), but every closed
  window ends in a crash; check 12 evidence.
- **Soak 2 (`WEBKIT_DISABLE_DMABUF_RENDERER=1`, 2 h, 12 cycles, no crash).** Stability PASS, 10.10 backtests PASS
  (24 runs, peak RSS 196–205 MiB, projected rise 0.16%), 10.11 PASS (no orphan webviews), 10.10_paper NOT RUN (the
  dev service cannot start session workers). 10.8 FAIL and 10.9 FAIL:
  - **Shell** rose every cycle: whole-cycle medians 92 → 104 MiB after the first cycle, then +0.4–0.5 MiB per cycle
    to 108 MiB (Mann-Kendall z 3.9; growth 16.8% against the first cycle, 3.4% from cycle 2). Each release pair's
    shell ratio is 1.004–1.006, i.e. a closed transient window leaves about 0.4 MiB behind.
  - **Webviews** fell overall (-11%), but two of ten judged release pairs exceeded 1.10× (1.115, 1.149).
  - **Service** rose 1.05 → 1.13 GiB in steps (+42 MiB at cycle 4, +20 MiB at cycle 7). This was the maintainer's
    long-running dev service (old code, also serving the browser preview and MCP), not a fresh one; its growth
    is not a clean measurement. The official soak uses a freshly started installed service.
- **Where the shell's rise comes from (vdesk, software rendering, 60 rounds each).** Idle and `reconnect` rounds: flat.
  Detach/close rounds: +28 KiB per round after the first 20, flat again when idle. So window churn is the cause,
  but on the vdesk it costs a fifteenth of what it costs on the real desktop (see the next soak for where it goes). One unbounded list in the shell (`served`, one entry with
  the full CSP per asset load, about 2 KiB per window) is now capped at 256 entries.
- **Soak 3 (DMABUF unset, 2 h, fixed driver): rendering stopped after 52 minutes.** Cycles 1–5 ran normally
  (58.8 FPS median in both windows). At 02:57–02:59 the NVIDIA DRM driver logged `Attempt to wait on invalid sync
  FD: -24` (-24 is EMFILE, "too many open files") and `Failed to create sync file from fence`, four minutes after a
  `SkiaGPUWorker` teardown segfault. From then on no page in the shell reported again: every benchmark returned no
  report, switches applied but never rendered, reconnects failed, and new transient windows did not report either.
  The shell did not crash (stability PASS) and backtests kept running. Six of ten cycles therefore did not count:
  10.8 NOT RUN, 10.10 NOT RUN (fewer than 20 backtests), 10.11 PASS. The process that hit EMFILE was found the
  next morning (below); the harness now records open file descriptors per group in every sample. In practice this is a frozen chart after under an hour of use with
  the default renderer: check 12 / D17 evidence alongside the teardown segfault.
- **Which process ran out of file descriptors (found 2026-12-15, vdesk with the NVIDIA GPU, not software
  rendering).** The WebKit web process, with DMABUF unset. It keeps every `anon_inode:sync_file` (GPU fence) it
  creates: the main window's web process went from 149 to 34,372 open files over twelve rounds of a 20-second
  pan/zoom benchmark plus a detach/close (about 2,900 per round, ~150 a second while animating, ~2.5 per frame);
  a detached window's process gained 16 per round just loading. The shell, network process and service stayed
  flat. With `WEBKIT_DISABLE_DMABUF_RENDERER=1` there are no `sync_file`s and counts stay flat. The maintainer's
  own shell, idle for five hours on the real desktop with DMABUF unset, held 252 and 154 `sync_file`s in its two
  web processes, so the leak is on the real path too. The same pattern (thousands of `sync_file`s, then
  exhaustion) is reported for other apps on NVIDIA explicit sync (KDE bug 497424, NVIDIA forum), so it may be
  the driver rather than WebKit. Check 12 / D17 evidence: the default renderer cannot run for hours on this GPU.
- **Real-desktop leak rate (2026-12-15 10:07–10:15, one soak cycle, DMABUF unset, per-process fd watch every
  30 s; stopped after one cycle at the maintainer's request so windows stopped opening on their screen).** The two
  long-lived web processes gained about 25,000–29,000 `sync_file`s a minute each while the soak alternated
  benchmarks between them (to 155,758 and 168,323 after seven minutes): roughly 450 a second while animating,
  three times the vdesk rate. The transient window's process stopped at 139 once idle. The shell (1), network
  process (0), XWayland (2–3) and cosmic-comp (11–17) stayed flat. At this rate a web process reaches the
  1,048,576 limit in about 40 minutes of soak load, which fits soak 3's stall at 52 minutes.
- **What grows in the shell (real desktop, soak 3, 02:16 → 03:54).** Total PSS 85.6 → 103.2 MiB, of which attached
  SysV shared memory (X11 MIT-SHM segments) 6.0 → 20.8 MiB and the heap 9.2 → 11.9 MiB; every library mapping was
  flat. So the per-window cost is mostly shared-memory image buffers the shell keeps attached after a window
  closes, not GPU driver memory. The harness now records SysV shared memory per group.
- **Second benchmark pass (04:06–04:16, desktop idle, load average about 2).** DMABUF unset: 60.0 FPS average in
  both windows, p5 55.6. DMABUF=1: the detached window 62.3, but the main window 42.9–43.6 in all five runs (p5 40,
  p99 frame 26 ms) with the machine idle, so the earlier 24–39 FPS was not only load. Both modes pass the 30 FPS
  floor; DMABUF=1 misses the 60 FPS target in the main (larger) window. (This build predates the per-second floor,
  so `min_1s_fps` is absent.)
- The soak driver now records a crash (`workload_aborted`, the shell's exit) and still cleans up and reports;
  memreport's `stability` verdict fails a run that crashed.

| Milestone | Content | Who |
|---|---|---|
| C0 | Plan; `env.sh`, `memsample.py`, `memreport.py`, vdesk; harness channel (Q1); backtest worker (Q2) | Claude |
| C1 | 0.0.9 packages (0C service, shell and page, harness channel, DMABUF renderer default, vendored tao patch, WebKit unparent workaround); install on the workstation | Claude builds, maintainer installs |
| C2 | Check 10.1–10.3 matrix on the real desktop (windows open on the maintainer's screen; announced before each run) | Claude, maintainer present |
| C3 | Check 10.4–10.7 checklist | maintainer, harness records |
| C4 | Soak (10.8–10.11): two hours, maintainer's desktop otherwise idle | Claude |
| C5 | Check 11 diagnostic; check 13 | Claude; 13.5 with consent |
| C6 | Codex review of harness and raw evidence; results written here; report on #6 | Codex, Claude |

## Maintainer answers (2026-12-14)

- **Q1. Harness channel: socket.** When started with `CLIPPER_HARNESS=1`, the shell listens on
  `$XDG_RUNTIME_DIR/clipper/harness.sock` (0600, same-UID peer check) for `detach`, `close <chart>`,
  `bench <seconds>` and `windows`. Off by default; check 13.6 verifies it is absent otherwise. The measured binary is
  the shipped binary.
- **Q2. Backtest workload: real.** A fixture backtest worker runs a NautilusTrader `BacktestEngine` over the synthetic
  bars with the SMA-cross strategy, so 10.10's per-run peak is engine memory.
- **Q3. Renderer GPU: default, recorded.** Runs use whatever GPU the desktop renders XWayland on by default; the GPU
  actually used is recorded per run. Nothing is forced.
