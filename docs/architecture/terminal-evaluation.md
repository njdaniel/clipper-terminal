# Open-source trading terminals: evaluation for issue #17

**Status:** decision spike, 2026-12-23. **Accepted by the maintainer 2026-12-23 (D40):** continue Clipper,
reuse selectively. Decisions 2 to 5 below are still open. Nothing here
changes an ADR, a Phase 0 gate or the renderer choice, and no candidate code was copied into Clipper.
**Issue:** #17. **Branch:** `spike/17-terminal-eval` (from `main`).

**What Clipper is, for this comparison** (from the spike branches, read 2026-12-23; `main` carries only the
licence scaffolding): a Tauri 2 shell over the system WebKitGTK, a React/TypeScript UI drawing with
TradingView Lightweight Charts 5.3.0, and a Python 3.13 FastAPI service that owns state, indicators, MCP and
the CLI (overview §2, ADR-001). NautilusTrader runs every backtest and paper session, from a simulation-only
build (D1, D13). Data is tick-level trades and quotes, with Databento first (D38). The core is
AGPL-3.0-or-later, and Whalesback keeps dual-licensing rights (D3, D20). Phase 0 (proofs 0A to 0D) decides
whether the ADRs are accepted.

## Recommendation

**Continue Clipper's architecture. Do not adopt or fork any candidate. Reuse a few things selectively, and
keep one native renderer as a documented fallback.**

- **No candidate covers Clipper's core.** None integrates NautilusTrader or Databento. Each that has
  backtests or paper trading runs its own engine, which would mean a second engine beside Nautilus (D1, D13,
  D38). None has Clipper's grants, approvals, controller model or MCP halt (D2, D8, D15, D24, D36). All are
  crypto-first or retail-first.
- **They are young, and mostly one person each.** Three of the four named candidates are 4 to 11 weeks old,
  with one main author each. They release daily (DegenView `0.6.0-rc.58`; Opentern 0.3.30). A fork would
  inherit that churn.
- **Their strength is the chart, which Clipper gets from Lightweight Charts.** The gap that matters is
  drawings, layouts and indicator breadth. That is Epic 07 and 10 work on a library Clipper already uses.
- **What is worth reusing:**
  - designs: Sandchart's MCP tool shapes for drawings, replay and position outcomes, and DegenView's MCP
    security model (loopback, hashed tokens, grants checked per call, approval for destructive calls, an
    audit log);
  - permissively licensed code, case by case under `CONTRIBUTING.md`: Opentern (MIT) and Sandchart
    (MIT OR Apache-2.0) as reference implementations or test oracles, for example Pine-exact indicator
    values;
  - evidence: in the same VM, on software rendering and the same input, the two native egui apps kept up
    with the input at about 51 to 63 window updates per second. Both WebKitGTK apps (Clipper and Sandchart)
    managed about 22. The egui apps used more CPU to do it, and the loads differ (results below). This is
    not a GPU result. It does support keeping a native chart surface as a fallback if both WebKitGTK (#14)
    and CEF (#10) fail on the reference machine.
- **Licences:** importing GPL-3.0-only code (DegenView, Flowsurface) or AGPL code (Tradoor) is not
  recommended without legal review. It would end Whalesback's ability to dual-license the parts that contain
  it (D3).

The rest of this document gives the evidence, the run results and a staged plan that leaves the Phase 0
gates as they are.

## Candidates and what was verified

Every repository below was checked through the GitHub API on 2026-12-23 (UTC): it exists, its licence file,
stars, contributors and recent commits. The pinned SHA is the default-branch HEAD at that time. Feature
claims come from each project's README and docs at that SHA. They are **claimed, not verified**, unless the
VM runs below exercised them. Star counts are a weak signal: several projects gained hundreds of stars
within days.

### The four named candidates

| | [DegenView](https://github.com/degenview/degenview) | [Opentern](https://github.com/ahaan-shah/opentern) | [Sandchart](https://github.com/kennnyz/sandchart) | [OpenCharts](https://github.com/dylanpersonguy/OpenCharts) |
|---|---|---|---|---|
| Pinned HEAD | `0f699bf` (2026-12-23) | `689a560` (2026-12-22) | `c4aaef4` (2026-12-23) | `0deff15` (2026-12-13) |
| Release run in the VM | `v0.6.0-rc.58` (tag `d5ce9b1`) | `v0.3.30` (tag `689a560`) | `v0.8.1` (tag `8ca6aa5`) | not run |
| Created | 2026-10-10 | 2026-10-15 | 2026-11-27 | 2026-04-08 |
| Stars / forks | 664 / 156 | 111 / 35 | 28 / 8 | 535 / 173 |
| Contributors (top author's commits) | 29 (top author 4,920 commits) | 10 (589) | 1 (634) | 3 (19) |
| Licence (file) | GPL-3.0-only (`LICENSE.md`); bundled fonts OFL | MIT; indicator ports from MPL-2.0 Pine scripts stay MPL-2.0 per file | MIT OR Apache-2.0 (`LICENSE-MIT`, `LICENSE-APACHE`) | MIT; NOTICE carries TradingView's LWC Apache-2.0 attribution |
| Language / UI | Rust, egui 0.37 on eframe with wgpu (native) | Rust, egui 0.36 with glow (OpenGL); wgpu fallback on Windows (native) | Rust core + Tauri 2 on WebKitGTK; React/TS UI with its own Canvas 2D renderer | TypeScript/React/Vite, browser only; Lightweight Charts **v4.2** with custom plugins |
| Platforms (claimed) | macOS, Windows, Linux (tar.gz, Flatpak; glibc ≥ 2.35) | Linux, macOS, Windows (tar.gz, `curl \| sh` installer) | macOS, Windows, Linux (`.deb`, AppImage) | any browser (static hosting) |
| Markets (claimed) | crypto venues, Yahoo/Alpaca US stocks, Oanda, Twelve Data, MT5 bridge, Polymarket and more | crypto venues, Yahoo, Alpaca/OANDA/IB with your own keys, Upstox | Binance spot only | bundled Binance history replayed as a simulated feed; adapter interface |
| Indicators / scripting (claimed) | 25+ indicators; Pine Script v6 interpreter | 102 TradingView built-ins in Rust; Pine v5/v6, Python (unsandboxed), Luau, JS/TS | 10 built-in; your own as sandboxed WebAssembly (wasmtime) | 8 |
| Drawings (claimed) | 80+ | 27 | about 10 (trend, levels, rectangle, Fibonacci, positions, brush, notes, ruler) | about 18 |
| Layouts (claimed) | chart grids, linked tabs, saved layouts | up to 8 charts per workspace, synced; workspaces as tabs | single chart | single chart |
| Replay / backtest / paper (claimed) | bar replay; paper trading with its own order model; Pine strategies | bar replay; its own backtester matched to TradingView's Strategy Report; paper accounts | replay with paper trades in R; replay files | 1-minute session replay; in-browser paper engine |
| Agent control (claimed) | MCP over Streamable HTTP on loopback. Off by default, hashed bearer tokens, grants intersected with a global cap, approval in the app for deletes and orders, audit log | Starts the user's Claude Code / Codex / Antigravity / OpenCode CLI as a child process and serves the app's tools to it. Not an external MCP server | `sandchart-mcp`, a separate stdio MCP server on the same SQLite file. No tool can trade. Agent replay mode | none |
| Databento / NautilusTrader | none | none (one incidental code-search hit for "nautilus") | none | none |
| Self-update | yes | yes | yes (Tauri updater, signed) | n/a |

Full pinned SHAs:
- DegenView: `0f699bfb247abca8525ce2af91215e074ac2d24f`; tag `v0.6.0-rc.58` at
  `d5ce9b1443fb7f8d369d27b94ca679c7cd48d6c5`.
- Opentern: `689a560b9cb17ea5af499c2bb28f08f6eb98388e`, which is also tag `v0.3.30`.
- Sandchart: `c4aaef4ae772d0138f08019e8932b8775a84f6cc`; tag `v0.8.1` at
  `8ca6aa51a7bc17ad310d71c92dbdc478b1860117`.
- OpenCharts: `0deff156fa11348e8b05c5cc34c772caa05d8060`.
- Flowsurface: `73ab359e4df53c1c9347fea585880a3607913273`.
- KLineChart: `4a67cb9c0ac5395b0f0c65197ba5c1230b09cda0`.
- Lightweight Charts: `f095ffc364579ae2b218aa84649c341411bc7bac`.
- OpenBB: `97d575ea360144bafb71e986040f27f9df5d6cef`.
- Tradoor: `e7b35d66e566098b8910c6e1a6b09148c97bc37c`.

OpenCharts says its code "was extracted from a closed-source prop-trading platform". Its provenance cannot be
checked from outside, which is one more reason not to import from it.

### Other open-source alternatives found

Found through GitHub search ("trading terminal", "tradingview alternative", Nautilus UIs, order flow) and
known projects. They were checked the same way, but none was run.

| Project | Pinned HEAD | Licence | What it is | Fit for Clipper |
|---|---|---|---|---|
| [tradingview/lightweight-charts](https://github.com/tradingview/lightweight-charts) | `f095ffc` (latest release v5.4.0, 2026-12-09) | Apache-2.0, with an attribution requirement | Clipper's chart library today (5.3.0) | Keep. Consider 5.4 in Epic 07 after a changelog review |
| [klinecharts/KLineChart](https://github.com/klinecharts/KLineChart) | `4a67cb9` (v10.1.1) | Apache-2.0 | Canvas k-line library with built-in indicators and drawings, since 2019 | A credible alternative chart library if LWC's plugin model blocks drawings. Not benchmarked |
| [flowsurface-rs/flowsurface](https://github.com/flowsurface-rs/flowsurface) | `73ab359` (v0.9.0) | GPL-3.0 | Native Rust (iced + wgpu) crypto charting: footprint, heatmap, DOM, time and sales; 14 contributors, since 2024 | Strong reference for order-flow views (D38 makes ticks standard). GPL, so ideas only |
| [tradoor-terminal/tradoor](https://github.com/tradoor-terminal/tradoor) | `e7b35d6` | AGPL-3.0 | Browser terminal; Rust/WASM engine drawing WebGL2 in a worker; footprints, TPO; hosted with sign-in | Interesting renderer design. Hosted-first, and AGPL code from a third party blocks dual licensing |
| [openbq-org/OpenBB](https://github.com/openbq-org/OpenBB) (moved from `OpenBB-finance/OpenBB`; GitHub redirects) | `97d575e` | Apache-2.0 (LICENSE file) | Open Data Platform: Python data connectors for analysts and agents | Not a terminal. Possibly a data-import source later. Its Workspace UI is not open source |
| [perspective-dev/perspective](https://github.com/perspective-dev/perspective) | not pinned | Apache-2.0 | Streaming data grid and visualisation (WASM) | Candidate for blotters and trade logs, not charts |
| [Superior-Trade/trading-terminal](https://github.com/Superior-Trade/trading-terminal) | `f0a2081` | Apache-2.0 | Hyperliquid AI terminal that writes Freqtrade/Nautilus strategies; a hosted service | Hosted, single author, Hyperliquid-specific. Not a fit |
| [visualHFT/VisualHFT](https://github.com/visualHFT/VisualHFT) | `1e0561a` | Apache-2.0 | C# WPF market-microstructure terminal | Windows-only UI stack. Not a fit |
| [margbug01/OpenBar](https://github.com/margbug01/OpenBar) | `fc078f0` | MIT | Go native charting app; Pine claims | 8 weeks old; desktop renderer of unknown maturity. Not assessed further |
| [RitOnchain/opentick](https://github.com/RitOnchain/opentick) | `5ca2a77` | MIT | Claims to be written in "Anthropic's Rattle"; 1,453 stars four days after creation; one author | Claims not credible as stated. Excluded |
| [11charts/11charts-app](https://github.com/11charts/11charts-app) | `c684de9` | Proprietary (binaries only) | Order-flow terminal | Not open source. Excluded |
| NautilusTrader UIs ([Nautilus-Web-Interface](https://github.com/Black101081/Nautilus-Web-Interface), admin panels, Streamlit) | not pinned | MIT or none | Small admin dashboards | Too small to reuse. NautilusTrader itself ships no GUI |

**Unknowns.** For every candidate: behaviour on the RTX 4090 with the NVIDIA driver under COSMIC/XWayland
(nothing was run on the host); long-run memory beyond the 10-minute VM soaks below; how stable their
licences, governance and release cadence will be; the real feature depth behind README claims that were not
exercised; and whether OpenCharts' code is clean of the closed-source platform it came from.

## Scoring against the issue's list

Ratings: **●** strong fit, **◐** partial, **○** weak or absent, **?** unknown. Clipper's column describes the
spike and the plan, not a finished product.

| Criterion | Clipper (plan + spikes) | DegenView | Opentern | Sandchart | OpenCharts |
|---|---|---|---|---|---|
| Linux / NVIDIA 4090 | ◐ WebKitGTK problems found and worked around in 0C (DMABUF fence leak, tao redraw queue, SkiaGPUWorker crash); #14 still to run on the reference machine | ? egui/wgpu; ran in the VM on software rendering (wgpu backend not recorded) | ? egui/glow; ran in the VM on llvmpipe | ◐ the same WebKitGTK stack as Clipper, so the same 0C risks | ? browser-dependent |
| Renderer, FPS, memory, stability | ◐ D26 targets met on a host vdesk with ~2,640 bars; ~27 FPS with 10k shown (software); VM: 22 updates/s, 0.82 cores; soak verdicts pending #14 | ◐ VM: 51 updates/s, 2.3 cores, 262 MiB; no soak | ◐ VM: 63 updates/s, 2.4 cores, flat 142 MiB over 10 min | ◐ VM: 22 updates/s, 2.0 cores, 497 MiB | not run |
| Charting, layouts, indicators, drawings | ◐ LWC 5.3; D37 set done in the spike; no grids yet | ● broadest | ● broad, TradingView-like | ◐ single chart, small set | ◐ single chart |
| Replay, paper | ◐ backtests and paper through Nautilus (planned; spike workers exist); replay later | ◐ own engines | ◐ own engines | ◐ own replay and paper | ◐ toy engine |
| Databento + NautilusTrader | ● by design (D38) | ○ | ○ (Rust provider traits; would need a Databento client and a Nautilus bridge) | ○ (Rust `Provider` trait; Binance only) | ○ |
| MCP / agent control and security | ● grants, CLI acknowledgement, controller, halt (planned; 0D) | ● MCP security design (from docs) | ◐ in-app agent CLI; scripts and agents run with the user's full rights | ◐ stdio MCP, no grants, cannot trade | ○ |
| Local-first | ● | ● | ● | ● | ● (browser storage) |
| Packaging | ◐ `.deb` with side-by-side runtimes (D11, D23) | ◐ tar.gz/Flatpak, self-update | ◐ tar.gz, `curl \| sh`, self-update | ● `.deb`/AppImage, checksums (verified), build attestations and signed updates (claimed) | n/a |
| Maintainability | ◐ larger polyglot stack; upstream tao/WebKit issues | ○ one dominant author (about 98% of commits), very fast churn | ○ one main author | ○ one author | ○ small, low activity |
| Licence fit with AGPL + dual licensing | n/a | ○ GPL-3.0-only | ● MIT (+ MPL-2.0 files) | ● MIT/Apache | ● MIT (+ LWC attribution) |

## Licences and obligations

This is a reading of the licence files, not legal advice. D20 requires maintainer and legal review before any
release, and that applies here too.

- **MIT, Apache-2.0, MIT OR Apache-2.0** (Opentern, Sandchart, OpenCharts, KLineChart, Lightweight Charts,
  OpenBB, perspective): compatible with an AGPL-3.0-or-later core, and they keep dual licensing possible.
  The obligations are the copyright and licence notices, and carrying Apache `NOTICE` content into Clipper's
  `NOTICE` (`CONTRIBUTING.md` steps 1 to 5). Opentern's MPL-2.0 indicator files keep file-level copyleft:
  source for those files must stay available, and they stay MPL-2.0. That is compatible, but it needs
  tracking file by file. Lightweight Charts requires visible attribution with a link to tradingview.com, and
  Clipper already shows it.
- **GPL-3.0-only** (DegenView, Flowsurface, FreqUI): AGPLv3 §13 and GPLv3 §13 allow combining the two. The
  GPL parts stay GPL-3.0-only, so Whalesback could not relicense them commercially (D3). They also could not
  move to a later licence version with the rest of the core ("only" against Clipper's "or later"). Running
  such a program unmodified as a separate process is generally treated as aggregation rather than a
  combination, but it adds nothing Clipper needs.
- **AGPL-3.0 from third parties** (Tradoor; also [NoFxAiOS/nofx](https://github.com/NoFxAiOS/nofx), seen in search, not assessed): compatible with the core, but it has the same
  dual-licensing problem, because the copyright is not Whalesback's.
- **Hosted or commercial offerings:** AGPL §13 already obliges Clipper to offer source to network users of a
  modified version. Permissive imports add nothing to that. Copyleft imports would prevent a proprietary
  Cloud from reusing that code (D3, overview §12).
- **Data licences** are separate from code licences and do not transfer. Most candidates ship with public
  exchange or Yahoo data, which D5 excludes as unofficial for Clipper. Nothing here changes D38 or D39.

## Build and run in the disposable VM

**Where:** `clipper-0b` (libvirt session guest, D31), Pop!_OS 24.04, kernel 7.2.15, 4 vCPU and 8 GiB on the
host's Ryzen 7 7700X. A private `Xvfb :90` at 1920×1080 with xfwm4 (compositor off) ran under its own
D-Bus session. Mesa 26.1.6 llvmpipe provided GL; WebKitGTK was 2.52.6. **There is no GPU in the guest, so
nothing here is a D26 or check-10 result.** Nothing was run on the host or on the user's desktop. No accounts
were created and no keys were entered.

**Binaries, not source builds.** Each candidate ran from its published release asset, checked against the
project's `SHA256SUMS` (Opentern, Sandchart) or against the GitHub asset digest (DegenView, whose release has
no checksum file). Building from source was not needed to answer the issue's questions, and it would have
added a long Rust/wasm/pnpm toolchain setup to the VM. Clipper ran from its installed `clipper` 0.0.9
package, already in the guest.

```sh
# in the guest (as user clipper)
sudo apt-get install -y xvfb xfwm4 xdotool python3-xlib mesa-utils x11-utils imagemagick dbus-x11
curl -fsSLO https://github.com/ahaan-shah/opentern/releases/download/v0.3.30/opentern-x86_64-unknown-linux-gnu.tar.gz
curl -fsSLO https://github.com/ahaan-shah/opentern/releases/download/v0.3.30/SHA256SUMS && sha256sum --check --ignore-missing SHA256SUMS
curl -fsSLO https://github.com/kennnyz/sandchart/releases/download/v0.8.1/Sandchart_0.8.1_amd64.deb   # + SHA256SUMS, sandchart-mcp tarball
sudo apt-get install -y ./Sandchart_0.8.1_amd64.deb
curl -fsSLO https://github.com/degenview/degenview/releases/download/v0.6.0-rc.58/DegenView-v0.6.0-rc.58-linux-x64.tar.gz
sha256sum DegenView-*.tar.gz   # 7018ed88…aa35, equal to the GitHub asset digest
setsid dbus-run-session -- ~/e17tools/vdesk.sh &          # Xvfb :90 + xfwm4
~/e17tools/run-all.sh                                     # the four measured runs below
```

| Asset | SHA-256 | Checked against |
|---|---|---|
| `opentern-x86_64-unknown-linux-gnu.tar.gz` (v0.3.30) | `9913419a60aa3801e0cde28a8d47a7b7207d8cb74cc194d9ece388826f6c609a` | `SHA256SUMS`, GitHub digest |
| `Sandchart_0.8.1_amd64.deb` | `17e5ab06fa728a19291af14e0c2b442517dcdaa22fd4ced3c2e2dacbaf2c9f04` | `SHA256SUMS`, GitHub digest |
| `sandchart-mcp-x86_64-unknown-linux-gnu.tar.gz` (v0.8.1) | `5c5244bef6f06dcb96f4ed8734f8f673f03b4cc6643a7eabf9dbd739d0e320ed` | `SHA256SUMS`, GitHub digest |
| `DegenView-v0.6.0-rc.58-linux-x64.tar.gz` | `7018ed88a0ee0839bbe92e7b56b29580c3988179c263bcf43252b48a4d88aa35` | GitHub digest only |

**The measurement** ([`spikes/17-terminal-eval/measure.py`](../../spikes/17-terminal-eval/measure.py), with
`run-all.sh` and `vdesk.sh` beside it, copied into the guest as `~/e17tools/`; Clipper's harness client
`hctl.py` comes from `spikes/00c/harness/` on `spike/00c-display`). One
script ran every app with the same input, sent with XTEST to the private display only:
1. Spawn the app, find its first mapped client window, and move and resize it to 1600×900.
2. Settle for 30 s, then 10 s idle.
3. 40 wheel notches to zoom out as far as the app allows.
4. 60 s of a repeating pattern: 1.5 s of wheel zoom in, a 300 px drag pan each way, 1.5 s of wheel zoom back
   out, and pans again.
5. 10 minutes more of the same pattern as a short soak.

It recorded:
- time to the first window;
- X DAMAGE updates per second on the app's window, one count per damage report. This stands in for presented
  frames, and works the same way for GL, wgpu and WebKitGTK windows;
- CPU cores used by the process tree, plus Clipper's service cgroup;
- PSS (`smaps_rollup`) of the tree and the cgroup;
- liveness at the end.

**Calibration of the frame proxy:** in a Clipper probe, the page's own `requestAnimationFrame` benchmark
(harness `bench`, 30 s) reported a median of 17.9 FPS (483 frames, so a 16.1 FPS mean). DAMAGE counted 15.2
updates/s over the same 30 s. The main run gave 19.8 updates/s against 610 frames (20.3 FPS mean) and a 21.3
FPS median. So on WebKitGTK the proxy reads low by about 2 to 15%, depending on whether it is compared with
the mean or the median. Its accuracy for the GL apps is not independently checked.

**The workloads are not identical.** The input is the same, but each app zooms out to a different limit and
draws its own data:
- **Clipper:** the 0.0.9 page, with 5,000 synthetic 1-minute bars in the chart, about 3,000 of them shown
  at the limit (LWC `minBarSpacing` 0.5 in that page), with EMA 20, RSI 14 and volume. The harness `bench`
  loads 50,000 bars and requests 10,000 visible.
- **Opentern:** `--demo` offline data, BTCUSDT 1h, about 1,900 bars shown at its limit (the end of the demo
  history), with volume.
- **Sandchart:** live Binance BTCUSDT 1h over the network, about 800 bars shown at its limit (drawn as a
  line at that density), with volume.

Read the numbers as "how each app copes with the same input on the same software stack", not as a renderer
benchmark at equal load.

### Results (2026-12-23, guest `clipper-0b`, software rendering)

Raw per-run JSON: [`spikes/17-terminal-eval/results/`](../../spikes/17-terminal-eval/results/). "Updates/s" is
the X DAMAGE proxy described above. PSS is in MiB. For Clipper it is the shell's process tree plus the
service's cgroup.

| Run | Processes | First window | Idle updates/s | Gesture updates/s: median (p5), mean | CPU cores under gesture | PSS after settle → after gesture → end | 10-min soak: last vs first quarter | Alive at end |
|---|---|---|---|---|---|---|---|---|
| **Opentern** 0.3.30 `--demo` (egui/glow) | 1 | 0.27 s | 3.9 | **63 (33)**, 62.0 | 2.39 | 138 → 142 → 142 | 0.0% | yes |
| **Sandchart** 0.8.1, live Binance (Tauri/WebKitGTK, Canvas 2D) | 3 (app, WebKit web, network) | 0.12 s | 2.0 | **22 (5)**, 20.8 | 1.98 | 444 → 474 → 497 | +1.3% | yes |
| **Clipper** 0.0.9 package (Tauri/WebKitGTK, LWC 5.3.0) | 4 (shell, WebKit web, network, service) | 1.46 s | 1.9 | **22 (12)**, 23.4 | 0.82 | 370 → 406 → 537 | +3.5% | yes |
| **DegenView** 0.6.0-rc.58 (egui/wgpu), MSFT 1D from Yahoo, about 7,000 daily bars shown; 60 s gesture, no soak | 1 | 0.24 s | 4.0 | **51 (48)**, 51.4 | 2.28 | 238 → 262 | not run | yes |

- **Clipper's own frame counter agrees with the proxy.** During the main run, the page's `bench` (30 s,
  10,000 bars requested) reported a median of 21.3 FPS, p5 15.2 and p99 frame time 81 ms. DAMAGE counted
  19.8/s over the same window. These are far below D26's 30 FPS floor, but that floor is defined on the
  reference machine's GPU. On a host vdesk with software rendering the same page reached about 27 FPS with
  10,000 bars shown (0C README). The 4-vCPU guest is slower.
- **"First window"** is the first mapped X window, not the first chart. Clipper's first chart came after
  about 0.8 to 1.7 s (its `first_chart` report and status line). The others were not instrumented.
- **The egui apps reach higher update rates by spending CPU.** With llvmpipe, GL rendering runs on the CPU,
  so about 2.3 to 2.4 cores went to drawing. Clipper reached its rate on 0.82 cores while drawing more
  bars and two indicators. Sandchart used 1.98 cores on fewer bars. Xvfb's own CPU, which receives every
  frame, is not counted for any app, and no app's bottleneck was profiled. None of this predicts behaviour on the
  4090.
- **Memory:** Opentern was flat at about 142 MiB through the soak. Clipper and Sandchart are WebKit
  multi-process apps at 400 to 550 MiB, and Clipper's figure includes its Python service (about 100 to
  105 MiB). Ten-minute soaks are far too short for D27 verdicts (a 15-minute warm-up and 2 hours). The
  growth figures above say nothing about leaks.
- **Not measured:** detached and multi-window behaviour, hardware GPU paths, DPI changes, 2-hour soaks,
  and latency from input to frame.
- **Smoke-test notes:**
  - DegenView's first run stopped at a "Welcome" dialog asking for optional provider keys. The measured
    run clicked "Set Up Later" and opened a chart from its home screen (`--pre` steps in `measure.py`).
    No keys were entered.
  - Opentern's first run showed a one-click "Begin" screen.
  - During smoke testing, an Opentern instance once survived its measuring script in its own session. Its
    `--help` documents a `--daemon` alert watcher "started by Opentern when it closes", which is relevant
    to D24-style lifecycle rules. The cause was not established. The script now kills any process it
    started, and no app process was left at the end.
- **MCP check:** `sandchart-mcp` 0.8.1 answered `initialize` (protocol 2025-06-18) and `tools/list` over
  stdio with 12 tools: `compute_indicator`, `delete_alert`, `delete_drawing`, `get_candles`, `list_alerts`,
  `list_drawings`, `list_indicators`, `position_outcome`, `run_replay`, `save_drawing`,
  `search_instruments` and `set_alert` (`mcp_list.py`). DegenView's HTTP MCP (off by default, needs a
  token created in the app) and Opentern's in-app agent (needs a signed-in agent CLI) were not exercised.

DegenView re-run command (not in `run-all.sh`):

```sh
python3 -I ~/e17tools/measure.py --name degenview2 --out ~/e17out/final --settle 15 --gesture 60 \
  --pre "mousemove 573 740 click 1" --pre "sleep 4" --pre "mousemove 400 537 click 1" --pre "sleep 15" \
  -- env NO_AT_BRIDGE=1 ~/e17/degenview/x/degenview
```

The guest was shut down afterwards. The candidates' binaries and caches stay inside it, under
`/home/clipper/e17` and the apps' own data folders.

## Effort and risk by option

| Option | What it means | Effort (order of magnitude) | Main risks |
|---|---|---|---|
| **Adopt** a candidate as Clipper | Ship Opentern, DegenView or Sandchart, and add Nautilus, Databento, grants and MCP to it | Large: rewrite the service boundary inside a Rust GUI app; two engines, or rip out theirs | Replaces ADR-001's runtime split and the ADR-009 chart choice, and makes most 0B/0C shell evidence moot; upstream single-author churn; GPL for DegenView |
| **Fork** one | Take a snapshot and diverge | Large, then ongoing: Rust UI work replaces React/TS; every upstream fix is merged by hand | Fork drift within weeks at their pace; Rust in the UI (against ADR-001); weak bus factor upstream |
| **Reuse components** | Take designs, and permissive code case by case | Small to medium per item | Licence bookkeeping (MPL files, NOTICE); the code is young and lightly reviewed |
| **Continue Clipper** | Keep the current plan and Phase 0 gates | As planned (Epics 07 and 10 carry the chart gap) | The WebKitGTK risks stay open until #14 and #10 report; chart feature breadth arrives later than in the candidates |

## Staged plan (Phase 0 gates unchanged)

1. **Now: record and review.** This document goes to the maintainer under #17. No ADR changes. 0C (#14 on
   the reference machine), #10 (CEF) and 0D go ahead as planned.
2. **After #14 and #10 report: a renderer decision point (maintainer).**
   - If WebKitGTK passes check 10 on the 4090: no action from this spike.
   - If WebKitGTK fails and CEF passes: follow #10.
   - If both fail: open a native chart-surface spike (egui/wgpu, as Opentern and DegenView ship), embedded in
     the Tauri shell or as a separate window. It would reuse the service, MCP and workspace contracts
     unchanged, under a new ADR and on the same D26/D27 gates.
3. **Epic 07: borrow designs, not code by default.**
   - Compare Clipper's workspace tools with Sandchart's MCP drawing, replay and position-outcome tools, and
     with DegenView's MCP security model, during 0D and Epic 07 design.
   - Where an MIT/Apache implementation would save real time (an indicator, a drawing's geometry), import it
     through `CONTRIBUTING.md`'s dependency steps, with attribution.
   - Use Opentern's Pine-exact indicator values as an external test oracle for service-computed indicators,
     comparing outputs only.
4. **Optional, maintainer-scheduled: matched runs on the reference machine.** Measure Opentern and Sandchart
   beside #14 on the 4090, but only if the renderer decision in step 2 needs it. `measure.py` sends XTEST
   input, so it must never target the live desktop. That needs either a private GPU-backed session or
   input from the maintainer, as 0C's checklists do.
5. **Recheck in about three months.** Revisit the candidates' activity, licences and features before Epic 10.
   Projects this young can change direction or licence quickly.

## Decisions for the maintainer

1. ~~Accept "continue Clipper, reuse selectively", or ask for a deeper look at one candidate.~~ Accepted
   2026-12-23 (D40).
2. Is a GPL-3.0-only or third-party AGPL import ever acceptable? The recommendation is no, because of D3. If
   the answer is no, add a line to `CONTRIBUTING.md` under "needs review".
3. Should a native chart surface be the named fallback if #14 and #10 both fail? (Step 2.)
4. Should Opentern's indicator values be used as a test oracle? That needs an MIT attribution entry only if
   code or data files are copied.
5. Should Lightweight Charts move from 5.3.0 to 5.4.0 in Epic 07? It was released 2026-12-09 and has not been
   reviewed here.
