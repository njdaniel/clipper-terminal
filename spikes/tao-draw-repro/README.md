# Tao Linux redraw queue reproduction

This project isolates Tao 0.37.3's GTK3 redraw dispatch from Clipper and WebKit. It creates three animated Tao windows. Each has a GTK DrawingArea whose frame-clock tick invalidates the widget, and the program counts the **top-level GTK window's actual `draw` signals** (the same signal Tao uses), plus Tao's delivered `Event::RedrawRequested` events.

## Build and run

From this directory, with Rust/Cargo, GTK3 and D-Bus development files available:

```sh
./run.sh build
./run.sh matrix 310 20 0
```

On the measurement host, GTK3 development files were absent. Run `./setup-dev.sh` before building to download and unpack the version-pinned development packages in `dev-packages.txt` into `.work/sysroot`. This is specific to the measured Pop!_OS 24.04 amd64 installation. Its GLib and Wayland development packages were already installed. Its versioned runtime libraries stay in the system library directories. The older installed gdk-pixbuf version is retrieved from Ubuntu's snapshot archive because the current APT index has superseded it. The script needs neither sudo nor installation of any package. The build script sets `PKG_CONFIG_PATH` and `PKG_CONFIG_SYSROOT_DIR` for the extracted pkg-config files and repaired linker symlinks.

The test requires the Clipper private desktop harness at `../00c/harness/vdesk/` and its dedicated directory `/home/nick/vms/clipper-0b/build-0c-taorepro`. The runner starts `vdesk.sh` on **:98** in its own process group, invokes each executable through `vrun.sh`, and stops that group on exit. It refuses an occupied :98 or a harness directory with an existing display marker. Mesa software rendering is selected for Xvfb because the host's NVIDIA EGL vendor crashed Xvfb at startup.

The manifest pins Tao to `=0.37.3`. Tao exposes its GTK window through `WindowExtUnix::gtk_window` but does not re-export gtk, so the manifest also declares the same GTK 0.18 Rust binding that Tao itself uses. Cargo.lock pins the resolved versions. The ordinary release build uses Tao from crates.io. For the second release build, the script extracts the checksum-verified Tao 0.37.3 crate into `.work/patched/tao-0.37.3`, applies [drain-draws.patch](drain-draws.patch), and generates a second manifest containing:

```toml
[patch.crates-io]
tao = { path = "tao-0.37.3" }
```

The patch is identical to `../00c/evidence/issue-11/soak-heap/tao-0.37.3-drain-draws.patch`. Both executables use the same application source, transitive versions, release profile and system GTK libraries. The development sysroot, binaries, extracted crate, Cargo build artifacts, and scratch logs are ignored in `.work/`.

Run a single case or choose different pacing:

```sh
./run.sh run unpatched poll 310 20 0
./run.sh run patched wait 310 0 0
./run.sh matrix 310 0 0
```

The arguments after the case are duration in seconds, simulated work in milliseconds per `RedrawEventsCleared`, and optional explicit `request_redraw()` calls per window every 16 ms. The latter is zero in the GTK-animation-only experiments. Pacing the consumer models a workload that spends time processing each Tao event cycle while GTK dispatches draws. With zero pacing, Poll is free to spin as fast as possible. The one-second `EventLoopProxy` heartbeat lets Wait reach the draw phase and terminate at the requested duration.

For a standalone Linux reproduction outside this repository, build the provided Cargo project with installed GTK3 and D-Bus development files and run its executable with `poll 310 20 0` or `wait 310 0 0` in a disposable X11 session. The source is [src/main.rs](src/main.rs).

## Environment

- Measurement date: 2026-12-21, America/New_York.
- Pop!_OS 24.04 LTS (Ubuntu noble), x86_64, kernel 7.0.11-76070011-generic.
- Rust/Cargo 1.96.1, optimized release build.
- Tao 0.37.3 (crates.io), gtk-rs gtk 0.18.2, crossbeam-channel 0.5.17.
- GTK 3.24.41 (`libgtk-3-0t64 3.24.41-4ubuntu1.3`), GLib 2.80.0 (`2.80.0-6ubuntu3.10`), Xvfb 21.1.12 (`2:21.1.12-1ubuntu1.9`), xfwm4 4.18.0-1build3 without compositor, glibc 2.39-0ubuntu8.13, X11 on :98 at 2560×1440. No Wry or WebKit.

## Measurements

Each process samples `/proc/self/smaps_rollup` Anonymous and the `[heap]` mapping's Rss from `/proc/self/smaps` in KiB about every five seconds, immediately after the Tao redraw phase. CSV records include cumulative GTK draw signals, optional explicit redraw calls, `RedrawRequested` events, completed event cycles, and maximum redraws per cycle. There is one fresh process per run. The three initial requests made internally by `WindowBuilder::build` and possible startup signal ordering differences affect only the initial counts.

For the unpatched build, the increase in (draw signals + explicit requests − delivered redraw events) after startup estimates how many additional WindowIds remain enqueued. The patched build consumes duplicates and emits one event per distinct window in each batch, so this difference cannot estimate its queue length. Its delivered events per cycle and memory trend are the comparison. Anonymous includes all resident anonymous memory, including the heap. Heap RSS reflects resident allocator pages, so startup allocations, reuse, and retained pages can mask the exact number of live crossbeam blocks.

### GTK animation only (310 seconds, 20 ms callback work)

Each row uses the first sample at or after 10 seconds through the last sample at or after 310 seconds (approximately five minutes, excluding startup). Counts are differences between those samples. The growth rates in KiB/min are the endpoint differences divided by elapsed minutes. Raw data is in [results/](results/).

| Tao | Flow | GTK draw signals | RedrawRequested | Tao cycles | Max redraws/cycle | Estimated added pending IDs | Anonymous KiB/min | Heap RSS KiB/min |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 0.37.3 | Poll | 34,796 | 14,769 | 14,769 | 1 | 20,027 | 0.0 | 0.0 |
| Drain patch | Poll | 35,060 | 35,060 | 14,843 | 3 | — | 0.0 | 0.0 |
| 0.37.3 | Wait | 53,422 | 300 | 300 | 1 | 53,122 | −371.8 | −127.9 |
| Drain patch | Wait | 53,419 | 900 | 300 | 3 | — | 0.0 | 0.0 |

The unpatched paced Poll run accumulated about 67 IDs/s. Wait accumulated about 177 IDs/s as it serviced only one request per heartbeat. The patched Poll build delivered all GTK draws in the measured interval and the patched Wait build coalesced about 178 draws per second to one event per window per heartbeat.

Resident memory is noisy at this scale. Poll had no resident growth during the five minutes despite the increasing count of pending IDs. Unpatched Wait experienced a large resident drop at 210.129 s, from 4,532 to 2,468 KiB Anonymous and 2,712 to 1,864 KiB heap RSS. During the subsequent 100 seconds until exit, both resumed growing (Anonymous +204 KiB, heap RSS +208 KiB, about +122.3 and +124.7 KiB/min respectively). The cause of the resident drop was not established. Both patched GTK-only runs had flat resident memory throughout the post-startup interval. The direct queue-length and explicit-request experiments below measure the backlog and the resident-memory effect under greater load.

### Direct queue-length cross-check

To verify the private queue directly, [queue-len.patch](queue-len.patch) adds only a five-second `draws.len()` log immediately before `RedrawEventsCleared`. These separate diagnostic builds leave the version-comparison binaries as the original release and the candidate patch.

```sh
./run.sh build diagnostic
./run.sh diag-matrix 60 20 0
```

| Tao | Flow | Initial queued IDs | Queued IDs at last diagnostic sample | Time of last sample |
|---|---|---:|---:|---:|
| 0.37.3 + instrumentation | Poll | 2 | 3,712 | 55.174 s |
| Drain patch + instrumentation | Poll | 0 | 0 | 55.173 s |
| 0.37.3 + instrumentation | Wait | 2 | 10,621 | 60.034 s |
| Drain patch + instrumentation | Wait | 0 | 0 | 60.033 s |

At every matched sample, the unpatched queue length was exactly the application's cumulative draw signals plus the three startup requests minus delivered events. The patched queue length was zero at every sampled draw-phase boundary in both flows. The diagnostic CSVs include both the app counters and direct channel lengths. Patched Wait still accumulates requests between heartbeats, then drains them on each draw phase.

### Unpaced control and explicit-request stress

A 60-second zero-pacing control (`./run.sh matrix 60 0 0`) established that the effect depends on the rate of Tao event cycles. In the approximately 50 seconds after warmup, both Poll builds delivered all 9,000 draw signals, completing over eight million event cycles. Unpatched Wait delivered 50 events from 9,003 draw signals, and patched Wait delivered 150 from 9,003. All four control runs had flat resident memory over the short interval. Wait therefore reproduces the queue buildup without simulated callback work.

To make the heap RSS signal larger, `./run.sh matrix 310 20 16` repeats the five-minute measurements with GTK animation plus 16 explicit requests per window per GTK timer tick (approximately every 16 ms, subject to event-loop scheduling). Both Tao send sites feed the same queue. This is a deliberately increased redraw load, with the explicit requests counted independently.

Stress results, 10 s to 310 s (run by Claude after the Codex session ended; CSVs in [results/](results/)):

| Tao | Flow | GTK draw signals | Explicit requests | RedrawRequested | Tao cycles | Requests not delivered as events | Anonymous KiB/min | Heap RSS KiB/min |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 0.37.3 | Poll | 35,009 | 711,888 | 14,831 | 14,831 | 732,066 (queued) | 2,215.2 | 2,216.8 |
| Drain patch | Poll | 34,520 | 702,432 | 43,893 | 14,631 | 693,059 (coalesced) | 0.0 | 0.0 |
| 0.37.3 | Wait | 53,382 | 867,840 | 300 | 300 | 920,922 (queued) | 2,844.8 | 2,846.4 |
| Drain patch | Wait | 53,400 | 876,576 | 900 | 300 | 929,076 (coalesced) | 0.0 | 0.0 |

Unpatched, every undelivered request stays in the channel and the heap grows by about 2.2–2.8 MiB per minute.
With the patch, the same requests are coalesced into one event per window per draw phase and memory stays flat.

## Mechanism and fix

The crates.io Tao 0.37.3 source confirms the finding:

- `src/platform_impl/linux/event_loop.rs:235` creates an unbounded crossbeam draw channel.
- At lines 930–932, every GTK window draw signal sends its WindowId to that channel.
- `src/platform_impl/linux/window.rs:451–455` sends another WindowId for each explicit request.
- `src/platform_impl/linux/event_loop.rs:1172` calls `draws.try_recv()` once in `EventState::DrawQueue`, then dispatches `RedrawEventsCleared`. GTK main-loop iterations occur between the Tao state-machine steps.
- At line 1101 (Wait) and in the WaitUntil branch, NewStart checks only the ordinary events channel. A GTK draw or explicit redraw request alone may leave the Tao draw phase unscheduled even though GTK continues processing frames.

Reading the public upstream `dev` source on 2026-12-21 also identified the unbounded channel (line 237), GTK signal send (line 938), and single receive (line 1195). The retrieved file's SHA-256 was `99e976e61b3c8fd01ac495dedc3f62f4e236f308aaacd2826a5d1a42615bfe47`. [Linux event loop source](https://raw.githubusercontent.com/tauri-apps/tao/dev/src/platform_impl/linux/event_loop.rs). The experiment itself uses the published 0.37.3 version.

Crossbeam-channel 0.5.17 allocates linked blocks of 31 slots. On this x86_64 target a 4-byte WindowId plus padding and an 8-byte atomic slot state makes a 16-byte slot, plus an 8-byte next pointer per block (504 bytes per allocation, before allocator overhead). The prior Clipper [heaptrack diff](../00c/evidence/issue-11/soak-heap/sht-12-minus-4-diff-head.txt) reports 1.96M retained in 3,904 calls from crossbeam's WindowId send path, directly under Tao's GTK draw trampoline. That is consistent with roughly 121,000 additional pending IDs (3,904 × 31).

The candidate patch drains the receiver using `try_iter()`, keeps only the first occurrence of each ID in an ordered Vec, and calls `RedrawRequested` once per distinct window. This implements the coalescing already described in Tao's own `Event::RedrawRequested` documentation (`src/event.rs:100–101` in 0.37.3). It changes the delivered event count and avoids replaying stale duplicates ahead of a fresh draw. Requests arriving while callbacks are being dispatched will be picked up in a subsequent draw phase. The patch leaves Wait/WaitUntil's scheduling condition intact. With Wait and no ordinary events or heartbeat, pending IDs may still accumulate indefinitely because the draw phase is never entered.

A more robust upstream design is to coalesce on insertion. Maintain a thread-safe set of pending window IDs (or a pending flag per live window plus a ready queue), and enqueue an ID only when it transitions from clear to pending. Take a snapshot and clear its membership before delivering callbacks, without holding the lock across callbacks. Requests arriving during the callbacks can then schedule the next iteration without losing invalidations. Remove destroyed windows' pending entries and preserve first-arrival order if required. Check pending redraws in Wait/WaitUntil and wake the GTK context when new work becomes pending, including requests made from other threads. Memory would be bounded by the number of windows even before reaching DrawQueue, and the snapshot bounds dispatch work per iteration. The candidate drain loop can take arbitrarily long if concurrent producers keep the channel nonempty, and its Vec membership check is linear in the number of distinct windows. 

## DRAFT upstream issue (not filed)

**Title:** Linux: unbounded redraw request queue when GTK draws outpace Tao event cycles

**Environment:** Tao 0.37.3, Rust 1.96.1, GTK 3.24.41, Pop!_OS 24.04 x86_64, X11/Xvfb. Also inspected the dev branch's corresponding receive loop.

**Steps to reproduce**

1. Create a Cargo project using `tao = "=0.37.3"` and `gtk = "0.18"`. Use the attached `src/main.rs`.
2. Build in release mode and run in X11: `cargo run --release -- poll 310 20 0`. Repeat using `wait 310 20 0`. A shorter `wait 60 0 0` run also reproduces the backlog with no delay.
3. Observe the GTK top-level draw signal counter, Tao's redraw-event counter and process anonymous/heap memory printed every five seconds. The Poll case simulates callback work with a 20 ms delay after each redraw phase. Wait has a one-second ordinary-event heartbeat.

**Expected behavior**

Duplicate redraw requests for a window are coalesced, consistent with Tao's documented redraw event contract. Pending redraw memory remains bounded by the number of windows, including when GTK draws arrive more frequently than Tao can deliver events.

**Actual behavior**

Each request stays queued until it is delivered one per event-loop iteration. With three animated windows and a
20 ms callback, 20,027 ids accumulated in five minutes under Poll and 53,122 under Wait. Direct `draws.len()`
instrumentation showed 3,712 queued ids after 55 s (Poll) and 10,621 after 60 s (Wait). With 16 explicit
`request_redraw` calls per window per tick, the heap grew 2.2 MiB/min (Poll) and 2.8 MiB/min (Wait) with no bound.
Under Wait, three windows animating at about 60 fps produce one `RedrawRequested` per second. In a Tauri 2 app on
WebKitGTK (a charting terminal, two to three windows animating), heaptrack attributed about 270 KiB of retained
heap per five-minute cycle to this queue.

**Suggested fix**

The Linux event loop currently uses an unbounded crossbeam channel for redraw IDs. Each GTK draw signal and explicit `request_redraw` appends an ID while DrawQueue consumes at most one before `RedrawEventsCleared`. This lets stale requests accumulate whenever production exceeds consumption. Draining and coalescing by window in the draw phase addresses this symptom. Prefer coalescing on insertion with a per-window pending flag/set so the queue cannot become large even when the consumer is delayed. Wait/WaitUntil should also consider pending draws and wake when they become pending. A regression test could submit repeated redraw requests for two or three windows between event cycles and assert one notification per window per cycle, bounded pending storage and correct wake behavior.
