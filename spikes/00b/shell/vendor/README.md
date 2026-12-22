# Vendored crates (Proof 0C)

## tao 0.37.3, patched: `tao-0.37.3/`

Maintainer decision 2026-12-22 (#11). This is crates.io tao 0.37.3, with the same checksum as `Cargo.lock`
(`02ca9c0ce2a2fd70dc4ef4449ca5e8d30e6fa0db111cd8008594602a06a68371`). `examples/` is dropped, and one change is
applied: `tao-0.37.3-drain-draws.patch`. The patch is wired in through `[patch.crates-io]` in `../Cargo.toml`.

**Why.** tao's Linux event loop sends a window id into an unbounded channel on every GTK `draw` signal, and its
draw phase takes only one id per loop iteration. While charts animate, the backlog grows without bound: about
2 MiB of shell heap per 40 minutes in the vdesk soak, the main part of the D27 heap rise. The patch drains the
channel and delivers one `RedrawRequested` per distinct window per draw phase. That is the coalescing tao's own
`RedrawRequested` documentation describes. Behaviour is unchanged for this shell: on Linux, Tauri 2.12 does nothing on
`RedrawRequested` (tauri-runtime-wry 2.12.5 handles it only under `#[cfg(windows)]`), so the patch only stops
the queue from growing. Evidence: `spikes/00c/README.md` ("Heap: the soak cycle's rise is tao's
redraw queue"), `spikes/00c/evidence/issue-11/soak-heap/`, and the standalone reproducer on branch
`spike/00c-tao-draw-repro`.

**Remove when** upstream tao fixes the queue (the DRAFT issue is in the reproducer's README), or when the shell
moves off tao. To verify the vendored copy, download `https://static.crates.io/crates/tao/tao-0.37.3.crate`, check
its sha256 against `Cargo.lock`, unpack it, and `diff -r --exclude=examples` against `tao-0.37.3/`. Only
`src/platform_impl/linux/event_loop.rs` should differ, by the patch.
