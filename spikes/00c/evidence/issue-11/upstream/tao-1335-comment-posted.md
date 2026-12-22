Additional data for this issue: it is still present in **tao 0.37.3**, it also builds up under `ControlFlow::Poll` whenever event-loop iterations are slower than GTK draws, and in a real Tauri 2 app it shows up as steady heap growth.

**Poll as well as Wait.** `EventState::DrawQueue` takes at most one id per iteration (`draws.try_recv()`), so the backlog grows whenever GTK draws arrive faster than the loop iterates, not only while it waits. A standalone reproducer (tao 0.37.3, gtk 0.18, three windows animating via `queue_draw()` every 16 ms, Xvfb), with the channel length read directly:

| Flow | Queued ids, unpatched | Queued ids, drain patch |
|---|---:|---:|
| Poll, 20 ms of work per `RedrawEventsCleared`, 55 s | 3,712 | 0 |
| Wait, 1 s `EventLoopProxy` heartbeat, 60 s | 10,621 | 0 |

With 16 explicit `request_redraw()` calls per window per tick added (both send sites feed the same channel), the heap grows **2.2 MiB/min (Poll)** and **2.8 MiB/min (Wait)** unpatched, and stays flat with the patch.

**In a Tauri 2 app** (tauri 2.12.7 / tauri-runtime-wry 2.12.5 / wry 0.57.4, WebKitGTK 2.52.6, two or three windows animating), a heaptrack diff between a 4-cycle and a 12-cycle soak attributed about **270 KiB of retained heap per 5-minute cycle** to crossbeam blocks allocated from tao's `connect_draw` callback. With the patch below that drops to about 21 KiB per cycle, which is an unrelated WebKitGTK leak. Since tauri-runtime-wry only handles `RedrawRequested` under `cfg(windows)`, a Tauri app on Linux never needs these queued ids at all.

**Patch we are vendoring for now** (drain and coalesce in the draw phase, in the spirit of `Event::RedrawRequested`'s documented coalescing):

```diff
--- a/src/platform_impl/linux/event_loop.rs
+++ b/src/platform_impl/linux/event_loop.rs
@@ -1169,7 +1169,15 @@
               _ => {
-                if let Ok(id) = draws.try_recv() {
+                let mut pending: Vec<WindowId> = Vec::new();
+                for id in draws.try_iter() {
+                  if !pending.contains(&id) {
+                    pending.push(id);
+                  }
+                }
+                for id in pending {
                   callback(
                     Event::RedrawRequested(RootWindowId(id)),
                     window_target,
```

This only fixes the draw-phase side. It does not fix the Wait/WaitUntil wake-up that this issue describes, which your proposed commit addresses. Coalescing on insertion (a per-window pending flag, or a set) would bound memory by the number of windows even before the draw phase is reached.

Reproducer, raw CSVs and run script: https://github.com/njdaniel/clipper-terminal/tree/spike/00c-tao-draw-repro/spikes/tao-draw-repro
