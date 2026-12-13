# Phase 0 · proof 0B: packages, channels, lifecycle and durability (plan)

**Status:** plan approved 2026-12-01 (D31). **M0 complete. M1: check 5 PASS** (D32 exception). **M2: check 6 PASS** after an independent security review; webview results pending workstation confirmation (answer 3). **M3: check 7 PASS, 18 of 18**, after D34 (orderly reboot) and three independent review passes. **M4: check 8, 13 of 13 sub-checks pass** after seven Codex review passes. D24's 30 s logout budget is not available at the last logout with lingering off (M4-2): resolved by **D35** (D24 amended). Two hardening items carried forward for the maintainer to confirm. **M5 (check 9) in progress.**
**Issue:** #5 (parent #3; architecture #1 / PR #2).
**Specification:** the [pinned revision-4 validation spec](https://github.com/njdaniel/clipper-terminal/blob/899859b8465be65121a6887d217ef20a68cf3d5f/docs/architecture/desktop-validation.md#0b-package-channels-lifecycle-and-durability),
checks 5–9. It is authoritative. Later accepted changes that bear on 0B are listed under
[Changes since the pinned spec](#changes-since-the-pinned-spec).
**Branch:** `spike/00b-packages-lifecycle`. This branch is disposable spike code, not production. Do not merge it.
**Predecessor:** 0A's escalation was resolved by D30 on 2026-12-01, so 0B may start.

**Rules:**
- Synthetic OHLCV and bid/ask fixtures with provenance only (D25).
- No credentials, real accounts or real execution.
- Synthetic controller, worker and strategy only.
- Every check is reported as PASS, FAIL or NOT RUN. Nothing unrun counts as a pass.
- A failure is reported and escalated, never worked around. Where the spec names a diagnostic alternative
  (the Rust bridge for an opaque origin, a fixed per-user port for CSP), the alternative is run **in addition
  to** recording the FAIL.

## Changes since the pinned spec

| Change | Effect on 0B |
|---|---|
| **VM instead of the reference machine** (maintainer, 2026-12-01). To record as **D31** on approval of this plan. | Installs, second logins, logouts, reboots, power cuts and disk-full tests run in a disposable KVM guest, not on the workstation. The guest's differences from the reference machine are recorded per check (see [Fidelity](#fidelity-what-a-vm-can-and-cannot-show)). |
| 0A deviation 2: the Ubuntu 22.04 build base belongs to 0B | The restricted engine wheel is **rebuilt in the 22.04 container** (0A built it on the host, glibc 2.39). The resulting glibc floor is recorded. |
| D29 / D30 | Do not bear on 0B. D30's gate settings are used by the paper worker where it runs the engine (check 9 halt tests). |
| **D34** (maintainer, 2026-12-02): an orderly reboot ends a paper session through its stop procedure | Check 7.8 is re-scored against D34, and 7.8o adds a stop procedure that overruns `TimeoutStopSec`. Overview §4 changes at the Epic 00E ADR amendments (D28). |
| **D35** (maintainer, 2026-12-04): at the last logout without lingering, the logout end gets what the user manager allows (amends D24) | Check 8.7a and 8.5o are scored against D35: 30 s while the user manager stays, about 15 s at the last logout with lingering off. |
| **D36** (maintainer, 2026-12-04): MCP halt relies on the Clipper gate; upstream `HALTED` only where the engine exposes it | Check 9.9 is scored against D36: (e) records rc9's native `HALTED` behaviour from a Rust probe, since the Python API cannot set it; the withdrawable latency queue is Clipper's. |

## Environments

All work happens on the host as an unprivileged user. Nothing is installed on the host and no host `sudo`
is needed: the user is in the `docker` and `libvirt` groups, and `/dev/kvm` is available.

| Role | Environment | Used for |
|---|---|---|
| **Build** | Docker, `ubuntu:22.04` image pinned by digest | Restricted engine wheel (from 0A's `build_engine.sh`), standalone CPython 3.13, `clipper-runtime-<v1>` and `clipper-runtime-<v2>` built **at** `/opt/clipper/<version>/`, the `clipper` package (Tauri 2.12.x shell, launchers, units) |
| **Test guest** | libvirt/KVM VM running **Pop!_OS 24.04** (answer 1). 4 vCPU, 8 GiB, a 40 GiB system disk plus a small separate data disk for disk-full tests. Snapshots before each destructive group. | Checks 5–9 |
| **Host** | The reference workstation, unchanged | Drives the guest over SSH and `virsh`; collects evidence |

**Inside the guest:**
- User `clipper` runs the product. A second user, `intruder`, exists only for wrong-UID tests.
- Two logins of `clipper` come from the graphical session plus an SSH or VT login. Both are real logind
  sessions.
- Test-only packages (`webkit2gtk-driver` for `tauri-driver`, `sqlite3`, `strace`) are installed after the
  offline install-and-launch test. They are listed in the evidence.
- The guest's network is **detached** for the offline install and first launch (check 5).

### Fidelity: what a VM can and cannot show

- **Can show:** dpkg and maintainer-script behaviour, systemd user units and transient units, logind
  sessions and logout, lingering on and off, socket credentials, the WebKitGTK webview's actual
  `Origin`/`Host`, reboots, hard power-off (`virsh destroy`), and disk-full on a small filesystem.
- **Cannot show:**
  - the reference NVIDIA GPU, which belongs to 0C;
  - the exact COSMIC build or WebKitGTK version, unless the guest runs Pop!_OS 24.04 at the same versions;
  - hardware-level power-loss behaviour of the reference NVMe drive. A VM power cut tests SQLite's `FULL`
    durability against the virtual disk with `cache=none`.
- Each check records the guest's OS, kernel, systemd, WebKitGTK and SQLite versions next to the
  reference values in `overview.md` §13.
- If a check-6 webview result may depend on a version difference, it is confirmed by a maintainer-run
  install on the workstation (answer 3). Other checks record the difference.

## What gets built (minimal, synthetic)

Only what checks 5–9 need, following the overview's component names so the evidence maps onto the
architecture. None of it is production code.

| Component | Minimal form for 0B | Spec sections |
|---|---|---|
| `clipper-runtime-<v>` | Standalone CPython 3.13 and a venv built at its final path from locked, non-editable wheels: the restricted engine, FastAPI/uvicorn, `mcp`, and the spike service code | §4 Packaging, ADR-017 |
| `clipper` | Tauri shell, `/usr/bin/clipper`, `clipper-mcp`, `clipper.service` user unit, runtime state file and resolver, `prerm`, `clipper runtime prune` | §4, ADR-016/017 |
| Service | FastAPI gateway on `$XDG_RUNTIME_DIR/clipper/service.sock` (`SO_PEERCRED`), plus loopback TCP for the webview. Bootstrap, webview bearer, stream tickets, grants, `app.db` (WAL, `FULL`), outbox, change log, launcher, logind watcher, drain | §3, §4, §7, §8 |
| Shell | Tauri 2.12.x: single instance, tray, its own asset protocol with a CSP header naming the port, socket bootstrap, and a test page that exercises REST and the WebSocket and reports what it sees | §4 Webview security |
| Paper worker | Transient user unit pinned by absolute runtime path. It holds the lease (`O_CLOEXEC`, stable inode) and writes the journal (WAL, `FULL`): receipts, outcomes, terminal record and seal in one transaction, sealing triggers, reserved block. It runs a sandbox `LiveNode` on a synthetic replay feed through the Clipper gate, for the halt tests. | §7, ADR-004/008 |
| Fault harness | Host-side driver: kill points by named boundary, `virsh destroy`, disk filler, gateway stop/start, relay listener, wrong-UID client, stale socket | Checks 6–9 |

**Versions:** the candidates in `overview.md` §14 (Tauri 2.12.x, `single-instance` and `window-state` 2.5.x,
FastAPI 0.165.x / Pydantic 2.14.x, `mcp` 2.3.x, CPython 3.13.x). The exact tested selections, lock files,
SQLite version and checksums are recorded at M1.

## Checks, pass criteria and evidence

Pass criteria are the spec's. "Evidence" lists what is attached.

### Check 5: side-by-side packages (D23)

| # | Test | Pass when | Evidence |
|---|---|---|---|
| 5.1 | Build v1, v2 and `clipper` in the 22.04 container, at final paths | Builds reproduce from pinned inputs | Image digest, lock files, checksums, build logs |
| 5.2 | For every launcher and worker: interpreter symlink, `pyvenv.cfg`, `sys.executable`, `sys.base_prefix`, `ldd`, grep for build paths | All resolve under `/opt/clipper/<v>/`; no missing libraries; no staging paths | Per-binary report |
| 5.3 | Offline clean install and first launch, network detached, on a snapshot with the developer toolchain **removed** (Pop!_OS installs `build-essential` by default; see M0) | Installs and runs with no download and no toolchain | Install log, `dpkg -l`, absence of compilers |
| 5.4 | Upgrade to v2 while a v1 worker runs | v1 files remain; the worker keeps running; activation waits behind the admission fence; a user `daemon-reload` runs on activation | Process and file listings before and after, fence log, journal of the worker |
| 5.5 | Remove v1 while in use, then prune | `prerm` refuses while in use; `clipper runtime prune` removes it afterwards | dpkg output, prune report |
| 5.6 | Uninstall | User data under `~/.local/share/clipper` and `~/.config/clipper` is kept | Listings |

### Check 6: channels and authentication

| # | Test | Pass when |
|---|---|---|
| 6.1 | Unix socket from user `intruder`; a stale socket left from a killed service; a wrong-version service | All refused, with typed errors |
| 6.2 | Relay listener between a client and the service | It obtains no credential: native clients never use TCP, and the port is learned over the socket |
| 6.3 | Second bind on the service port | Fails while the service runs; `SO_REUSEPORT` is not set (checked with `ss` and `getsockopt`) |
| 6.4 | Installed webview: authenticated REST read and write | Succeeds with the bearer; fails without it or with an expired one |
| 6.5 | Stream tickets: issue; consumed before upgrade; two simultaneous redemptions; expiry; wrong origin; wrong scope | Exactly one of two concurrent redemptions succeeds; every other case is denied before upgrade |
| 6.6 | Record the actual HTTP and WebSocket `Origin` and `Host` | Recorded values match `tauri://localhost` (or the spec's handling). **An opaque origin is a FAIL**, then the Rust bridge is tested as the diagnostic. |
| 6.7 | CSP header from the shell's protocol handler naming the current port, present before content loads | Header observed on the first response; a script connecting to another port is blocked. On failure: FAIL, then test the fixed per-user port fallback. |
| 6.8 | Bearer rotation on reattach; MCP grant rotation and revocation while a stream is open | Old bearer refused after rotation; revocation closes the grant's streams; the principal is unchanged |

Evidence: request and response traces with secrets redacted, `ss` output, the recorded origins, CSP headers.

### Check 7: lifecycle

| # | Test | Pass when |
|---|---|---|
| 7.1 | Second launch of the shell | Focuses the existing instance (session D-Bus) |
| 7.2 | Close the last window while a job runs | Tray stays; job continues |
| 7.3 | `kill -9` the shell, reopen | The service and workers are unaffected; the shell reattaches |
| 7.4 | Restart the service with a live worker | Adopted, with `InvocationID`, lease and generation all checked |
| 7.5 | Intent stuck in `starting` | Unit stopped, then takeover |
| 7.6 | Inherited descriptor; replaced lock path | Both refused |
| 7.7 | "Stop service" | Admits no new work, drains, reports, exits |
| 7.8 | Reboot the guest with a session running | Next start takes over and records `interrupted` *(amended by D34: a stop procedure that completes leaves the worker's `stopped`/`system_shutdown` and the next start only repairs; one that overruns `TimeoutStopSec` is taken over as `interrupted` (7.8o))* |

Evidence: `systemctl --user` and `journalctl --user` extracts, launch-intent rows, lease inode and FD listings.

### Check 8: logout and the controller (D24)

| # | Test | Pass when |
|---|---|---|
| 8.1 | A non-controller login attempts approve, cancel and stop | Refused |
| 8.2 | Transfer control with an approval pending | Approval invalidated; `control_transferred` journalled with both principals and logins |
| 8.3 | Non-controller logs out | Session keeps running |
| 8.4 | Controller logs out with working orders and queued submit and cancel | Ends within 30 s as `logout`; cancels resolve; journal sealed |
| 8.5 | Drain forced past 30 s | Supervised stop; takeover marks `interrupted` / `logout_timeout`; history preserved |
| 8.6 | Gateway unavailable during logout | Drain still completes (it doesn't depend on the gateway) |
| 8.7 | Lingering on and off | 8.4 behaves correctly in both; with lingering off, the `ExecStop` drain covers the user manager stopping |

Logout is driven with `loginctl terminate-session`, plus at least one logout through the desktop's own menu.
The two can differ (for example COSMIC's `cosmic-session.target` binding).

M4 added sub-checks (see M4 results): 8.0 (which login a caller is in), 8.5s and 8.5t (the budget's backstop and its
cutoff), 8.7 split into 8.7a (8.4 with lingering off), 8.7b (the user manager's stop with no watcher) and 8.5o (8.5 at
the last logout), and 8.9 (integrity).

Evidence: logind events with timestamps, the drain timeline, the terminal record and seal.

### Check 9: durability

| # | Test | Pass when |
|---|---|---|
| 9.1 | Outbox → receipt → outcome chain, with `SIGKILL` at each named boundary (gateway and worker) | No false acknowledgement, no duplicate, no silent loss; replay converges |
| 9.2 | Expiry after a lost receipt | The receipt is looked up, never marked `expired_undelivered` |
| 9.3 | Same command ID, changed digest | `conflict` |
| 9.4 | Gateway outage while the worker commits, then replay | All commits published once, in order |
| 9.5 | Crash between the journal's terminal commit and the `app.db` repair | Idempotent repair on restart; exactly one terminal record |
| 9.6 | Sealed-journal INSERT, UPDATE and DELETE on every ledger table, including the seal row | All abort |
| 9.7 | Disk full on the data disk | The reserved block is used for the terminal write, or the session goes to `finalization_pending`; no terminal state is reported before its commit |
| 9.8 | Hard power-off (`virsh destroy`) during commits, `synchronous=FULL`, many iterations | Every acknowledged commit survives; databases pass `integrity_check` |
| 9.9 | MCP halt: an `on_stop` that cancels; a delayed submit in the latency queue; a halt racing a dispatch | `on_stop` not invoked; the delayed submit is withdrawn (`withdrawn_by_halt`); the race resolves to one consistent outcome; working orders stay live |

Evidence: per-iteration ledgers, invariant checker output, `integrity_check` results.

## Order and milestones

Each milestone ends with its checks reported in this README, a commit on this branch, and a comment on #5.

| Milestone | Delivers | Rough effort |
|---|---|---|
| **M0** | Guest built and snapshotted; versions recorded; D31 recorded | ½ day |
| **M1** | Build container, engine wheel on 22.04, runtime v1/v2 and `clipper` packages; **check 5** | 1–1½ days |
| **M2** | Service channels, auth, minimal shell and webview test page; **check 6** | 1–1½ days |
| **M3** | Launcher, leases, adoption, drain, reboot; **check 7** | 1 day |
| **M4** | Controller model, logind watcher, logout drain; **check 8** | 1 day |
| **M5** | Journal, outbox and fault harness, power loss, halt; **check 9** | 1–1½ days |

Total about 6–7 working days. That is beyond the spec's 6–10-day timebox for all four proofs together, so
0B is likely the largest of them.

## M0 results: test guest (2026-12-01)

**Guest:** libvirt session-mode KVM guest `clipper-0b`, defined by [`vm/create-vm.sh`](vm/create-vm.sh).
- **Hardware:** q35, UEFI (OVMF, no Secure Boot), 4 vCPU, 8 GiB, virtio disks with `cache=none`.
- **Disks:** a 40 GiB system disk and a 2 GiB ext4 data disk (`LABEL=clipper-data`, not mounted).
- **Access:** SSH from the host via QEMU user networking, `127.0.0.1:2230` → guest `:22`.
- **Offline tests:** [`vm/net.sh`](vm/net.sh) cuts the guest's link.
- **Snapshots:** [`vm/snapshot.sh`](vm/snapshot.sh) takes them offline, as qcow2 internal snapshots plus a copy of
  the UEFI variable store, because libvirt refuses internal snapshots for pflash guests. A marker-file
  round trip confirmed that revert works.
- Host files (the disks, an SSH key dedicated to the guest, and a random guest password at mode 0600) live in
  `~/vms/clipper-0b/`, outside the repository.

**Install:**
- **Media:** Pop!_OS 24.04 `intel` ISO, build 20. SHA-256
  `a0ef3842ab710db4f4407cf3499560b59dddbbcd59bee17beab7b0e99dc22b4c` matches System76's build API.
- **Installer:** driven from the host with keyboard input (`virsh send-key`) and console screenshots. Clean install on
  `/dev/vda`, user `clipper`, no disk encryption, since a boot passphrase would block the reboot and
  power-loss tests.
- **Updates:** a `full-upgrade` followed, so the guest matches a current reference install as closely as the archive
  allows.

**Harness-only settings** ([`vm/provision-guest.sh`](vm/provision-guest.sh)), none of them product behaviour:
- `openssh-server`;
- passwordless sudo for `clipper`;
- user `intruder`, for wrong-UID tests;
- the data disk formatted but not mounted;
- lingering on, as on the reference.

Snapshot **`m0-base`** holds this state.

**Guest vs reference** ([`evidence/m0/guest-baseline.txt`](evidence/m0/guest-baseline.txt),
[`evidence/m0/reference-host-versions.txt`](evidence/m0/reference-host-versions.txt)):

| Component | Guest | Reference | Note |
|---|---|---|---|
| OS | Pop!_OS 24.04 LTS | Pop!_OS 24.04 LTS | same |
| Kernel | 7.2.15-76070215 | 7.0.11-76070011 | guest newer |
| glibc | 2.39-0ubuntu8.12 | 2.39-0ubuntu8.9 | same release |
| systemd | 255.4-1ubuntu8.19pop0 | 255.4-1ubuntu8.15pop0 | same release |
| WebKitGTK 4.1 | **2.52.6** | **2.52.3** | guest newer at M0. The reference has since updated to 2.52.6 (2026-12-13), so check 6's webview results stand without a workstation run (answer 3) |
| SQLite (system) | 3.45.1-1ubuntu2.11 | 3.45.1-1ubuntu2.6 | same release. The runtime's standalone CPython bundles its own SQLite, recorded at M1. |
| COSMIC session / greeter | 1.12.0 / 1.12.0 | 1.0.0 / 0.1.0 | guest newer; matters for check 8 logout |
| cosmic-comp, XWayland, appindicator | identical | identical | same |
| Yama `ptrace_scope` | 1 | 1 | same |

**Findings:**
- **M0-1:** Pop!_OS installs `build-essential` (gcc, g++, make) by default, so "no developer toolchain" (check 5.3)
  is not the default state. Check 5.3 therefore runs on a snapshot with the toolchain removed. The default
  install keeps it.
- **M0-2:** the graphical login is a COSMIC `wayland` session on `seat0`. Second logins for check 8 come from
  SSH (`class=user`, `type=tty`).

## M1 results: packages and check 5 (2026-12-01)

### Verdict: **check 5 PASS**: 12 of 12 sub-checks, in one clean run from snapshot `m1-notoolchain`

[`evidence/m1/check5-run.log`](evidence/m1/check5-run.log) has every command and its raw output, and
[`evidence/m1/check5-results.txt`](evidence/m1/check5-results.txt) has the verdicts. The driver is
[`check5/run-check5.sh`](check5/run-check5.sh) and the guest-side verifier is
[`check5/verify-install.sh`](check5/verify-install.sh).

| # | Sub-check | Result |
|---|---|---|
| 5.1 | v1, v2 and `clipper` built in the pinned 22.04 image, each runtime at `/opt/clipper/<v>/` | **PASS**. Built from pinned inputs: the image digest, Rust 1.99.1, uv 0.11.27, a hash-locked wheel set, and an engine wheel checked against its recorded SHA-256. Bit-identical rebuilds of the `.deb` files were not tested and are not claimed. |
| 5.2a/b | Every runtime and launcher: interpreter symlinks, `pyvenv.cfg`, `sys.executable`/`sys.base_prefix` (directly, via `clipper`, `clipper-mcp`, the service and each worker), `ldd`, native imports, build-path scan | **PASS** with one documented exception (SBOM provenance, below) |
| 5.3a | Offline install with no compiler on the guest | **PASS**. apt reported nothing to fetch, and the firewall blocked every download. |
| 5.3b | First launch offline: service, shell window and a worker | **PASS**. Screenshot: [`check5-shell-first-launch.png`](evidence/m1/check5-shell-first-launch.png) |
| 5.4a | Upgrade to v2 while a v1 worker runs: v1 files remain and the worker keeps running | **PASS**. Same PID, heartbeat advancing, 0 of v1's files missing. |
| 5.4b | Activation deferred while v1 is in use | **PASS**. The service, state file and launchers stay on 0.0.1 with 0.0.2 pending. |
| 5.4c | Activation behind the admission fence, user `daemon-reload` | **PASS**. Timeline below. |
| 5.4d | New workers start on the activated runtime | **PASS** |
| 5.5a | `prerm` refuses removal of a runtime in use | **PASS**. The worker kept running. |
| 5.5b | `clipper runtime prune` removes the unused runtime and keeps the active one | **PASS** |
| 5.6a | Uninstall while the service runs is refused as a whole | **PASS** (needed fix M1-3) |
| 5.6b | After stopping the service, purge removes everything and keeps user data | **PASS**. All 11 user-data files unchanged by checksum. |

**Fence timeline** (from the service's `fence.log`, seconds after the v1 service started):

| t | Event |
|---|---|
| 40.0 s | `activation_pending`: 0.0.2 installed, v1 worker still running |
| 182.4 s | Worker ended → `fence_closed` (test hold of 8 s, set in `~/.config/clipper/spike.json`) |
| 183.0, 183.4 s | Two job requests refused: `admission_fenced` |
| 190.4 s | State file switched to 0.0.2 |
| 190.5 s | `systemctl --user daemon-reload` (exit 0), then exit 75 |
| 191.3 s | systemd restarts the service under 0.0.2 (`RestartForceExitStatus=75`) |

### Build

| Artifact | Result |
|---|---|
| Restricted engine (0A's `build_engine.sh`, unchanged, on 22.04) | `manylinux_2_34`, so the **glibc floor drops from 0A's 2.39 to 2.34**. The patch and prune, the Cargo crate list and the feature graph are identical to 0A's. 843 s. Wheel SHA-256 `59b17616…4f27`. Build-host paths are remapped (finding M1-5). |
| Shell (Tauri) | `tauri` 2.12.7, `tauri-build` 2.7.6, `tauri-plugin-single-instance` 2.5.5, `wry` 0.57.4. glibc floor 2.34. Built against WebKitGTK 2.50.4 headers. |
| Runtime | CPython 3.13.14 (python-build-standalone), SQLite 3.53.1. FastAPI 0.165.0, Pydantic 2.14.4, uvicorn 0.55.0, httpx 0.29.0 ([`pkg/runtime/requirements.lock`](pkg/runtime/requirements.lock)). No pip in the runtime. |
| Packages | `clipper-runtime-<v>` (Depends `libc6 (>= 2.34)`) and `clipper` (Depends from `dpkg-shlibdeps`, plus `libayatana-appindicator3-1`, which is loaded at runtime with `dlopen`). Checksums: [`evidence/m1/packages/SHA256SUMS`](evidence/m1/packages/SHA256SUMS) |

### Design choices made for check 5 (spike, for review)

- **Activation.** The per-user service polls for a newer complete runtime (one with a `RUNTIME.json`). When no
  job is running it closes admission, re-checks, writes the state file atomically, runs `daemon-reload` and
  exits 75, and systemd restarts it under the new runtime. While fenced, job requests get a retryable
  `admission_fenced`.
- **Launchers.** `/usr/lib/clipper/resolve-runtime` reads the user's state file. If the runtime it names isn't
  installed, it falls back to the `clipper` package's default.
- **`prerm` (runtime).** Refuses `remove` while any process executes or maps the prefix.
- **`prerm` (`clipper`).** Refuses `remove`, but not `upgrade`, while any Clipper runtime is in use (M1-3).
- **Prune.** `clipper runtime prune --yes` purges unused runtimes through `sudo apt-get purge`. The runtime's
  `prerm` stays the authoritative check.

### Findings

| ID | Finding | Resolution |
|---|---|---|
| M1-1 | Pop!_OS ships `build-essential`, and also `gcc-14` and arch-prefixed compiler drivers as separate packages. | 5.3 used a snapshot with every C, C++ and Rust compiler removed ([`toolchain-removal.txt`](evidence/m1/toolchain-removal.txt)). The arch-prefixed `as` and `ld` from `binutils-x86-64-linux-gnu` remain, but they can't build anything without a compiler. |
| M1-2 | uv rewrites CPython's `_sysconfigdata` for its install directory, so **copying** a uv-managed interpreter into place leaves the staging path behind. | uv installs CPython **directly under the final prefix** (`/opt/clipper/<v>/python/`). |
| M1-3 | Uninstalling both packages while the service runs removed `clipper` (launchers and unit file) first, then failed on the in-use runtime. That left a running service with no unit file. | `clipper` now has a `prerm` that refuses removal while any runtime is in use, so the whole transaction is refused (5.6a). |
| M1-4 | Installing a local wheel file records its staging path in `direct_url.json`. | Wheels are installed **by name** from a local `--find-links` directory. |
| M1-5 | Rust binaries embed Cargo-registry and source paths. The engine sets its own Linux rustflags (lld, gc-sections), and an environment `RUSTFLAGS` would **replace** them. | `--remap-path-prefix`, passed to the engine through `CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS`, which Cargo **joins** with the engine's flags. The feature graph is unchanged. |
| M1-6 | The guest desktop auto-suspends when idle, which stalled one run. | Harness: sleep targets masked in the guest. |
| M1-7 | `apt-get install --no-download` with local `.deb` files fails with an internal apt error. | "Offline" is enforced by a guest firewall that drops all outbound traffic except the SSH control connection. A full link cut would also cut control, because both share one NIC. |

**Exception for maintainer review: SBOM provenance paths.** Two CycloneDX SBOMs record the directories their
wheels were built in:
- the engine's (`/work/engine/nt-build/...`, our container);
- pydantic-core's (upstream CI paths).

Nothing reads them at runtime. The verifier lists them as an explicit exception rather than a failure. The
alternative is to strip `dist-info/sboms/`, which loses the provenance.
**Ruled 2026-12-01 (D32): keep the SBOMs** as a named exception.

**Informational:** `/root/` and `/home/` strings appear only in hash-locked third-party PyPI files
(pydantic-core's binary and FastAPI's README text); the verifier fails such strings in any file Clipper builds.
`_tkinter` needs the runtime's bundled Tcl/Tk, which `ldd` alone can't resolve. `import _tkinter` under the
runtime succeeds.

**Harness corrections made during M1**, recorded because they briefly produced wrong verdicts:
- An early driver masked remote exit codes behind a filter, giving a **false PASS** for 5.3a and 5.6. All
  remote commands now run with `pipefail`, and 5.6 requires that the packages were actually installed first.
- A host-side `grep` scan missed hits the in-guest verifier later found. Only the in-guest verifier's output
  counts as evidence.

## M2 results: channels and authentication, check 6 (2026-12-01)

### Verdict: **check 6 PASS**: 21 of 21, in one clean run (revision 3), after an independent security review

- The webview results (6.6, 6.7, 6.9) were **pending workstation confirmation**, per answer 3, because the guest
  ran WebKitGTK 2.52.6 and the reference machine 2.52.3. **Resolved by version match (2026-12-13):** the reference
  machine now runs `libwebkit2gtk-4.1-0 2.52.6-0ubuntu0.24.04.2`, the version the guest passed on, so the maintainer
  recorded the confirmation as satisfied without the workstation run. Not covered: differences other than the
  WebKitGTK version (GPU, the real COSMIC session).
- Raw output: [`evidence/m2/check6-run.log`](evidence/m2/check6-run.log). Verdicts:
  [`evidence/m2/check6-results.txt`](evidence/m2/check6-results.txt).
- Driver: [`check6/run-check6.sh`](check6/run-check6.sh). Guest probe: [`check6/probe.py`](check6/probe.py).
- The installed webview runs its own probe page ([`shell/ui/app.js`](shell/ui/app.js)) and reports through the shell.

| # | What was shown | Key evidence |
|---|---|---|
| 6.1a | Wrong-UID peers refused. User `intruder` gets EACCES from the 0700 directory. Root connects, but `SO_PEERCRED` drops it before any HTTP. | `6.1-root.json` (connection reset); `peer.log` `peer_refused … peer_uid 0` |
| 6.1b | A stale socket gets a typed `service_not_running`. The shell starts the service through the user manager, which replaces the socket. Restart after SIGKILL. | `6.1-stale.json`, `6.1-stale-socket-shell.json` |
| 6.1c | A socket served by root is refused as `wrong_uid_server` by the CLI, `clipper-mcp` and the shell. | `6.1-wrong-uid-server*.json/.txt` |
| 6.1d | A wrong protocol version is refused by the CLI, `clipper-mcp` and the shell. | `6.1-wrong-version*.json/.txt` |
| 6.2a | The CLI and `clipper-mcp` make only Unix-socket connects (strace). A listener no client was told about receives nothing. | `6.2-strace-cli.txt`, `6.2-strace-mcp.txt` |
| 6.2b | **A stale-port relay as another UID.** After the service stopped, the old port stayed unbindable for **60.5 s** (FIN_WAIT); then `intruder` took it and impersonated the service. It captured the webview's old bearer, and the replay to the restarted service got **401**. The page detected **7** spoofed responses and trusted none. It re-learned port and epoch over the socket (49081 → 57571), and the shell did not restart the stopped service. | `6.2-stale-port-relay.txt`, `webview-reports-history.jsonl`, `webview-after-restart.json` |
| 6.2c | **A real foreign-origin page (headless Firefox)** holding a leaked bearer and ticket is refused for its origin: REST, the preflight and the WebSocket. Nothing was allowed. | `6.2-foreign-page.txt`, `webview-headers-firefox.log` |
| 6.2d | **The shell and WebKit under `strace -f`**: all 15 TCP connects go to `127.0.0.1:<learned port>`, from WebKit's network process. | `6.2-strace-shell.txt` |
| 6.3 | A second bind is refused with and without `SO_REUSEPORT`. The service socket has `SO_REUSEPORT=0`. | `6.3-*.json` |
| 6.4 / 6.4s | REST read and write work from the installed webview with the bearer. 401 without the bearer or with a bad one. 403 for a missing, wrong or `null` Origin. 421 for a wrong Host. CORS reflects only the exact origin. | `webview-report.json`, `6.4-rest.json` |
| 6.5w / 6.5s / 6.5e | Tickets, **asserted by refusal reason**, from the installed webview and the probe. Single use; exactly one of two simultaneous redemptions wins; expiry after 30 s; origin, host, scope, subprotocol and forged tickets refused; refusals are HTTP 403 before any upgrade; only `clipper.v1` is selected. A ticket and a bearer from the previous epoch are refused. | `webview-headers-main-run.log`, `6.5-tickets.json`, `6.5-epoch.txt` |
| 6.6 | **WebKitGTK sends a real origin, `Origin: clipper://localhost`, for HTTP and WebSocket. It is not opaque**, so the Rust-bridge fallback is not needed. Host is `127.0.0.1:<learned port>`. | `webview-report.json` `seen_origin`/`seen_host` |
| 6.7 | Every response from the shell's own `clipper://` protocol handler carries a CSP naming the learned port. `connect-src` violations block another port (http and ws) and the internet. After a restart, the reloaded page's CSP names the new port. | `webview-report.json` `csp_violations`, `shell_served` |
| 6.8a / 6.8b | A webview bearer rotates on reattach within one epoch: the old bearer is refused and its stream closes with 4401 in 0.5 s. MCP grant rotation keeps the principal: the old token works within the grace period, then the adapter reconnects with the new one. Revocation closes the stream and `whoami` returns `grant_invalid`. The principal record is kept and the token file is 0600. | `6.8-*.json`, `auth-and-peer.log` |
| 6.9 | Webview security (§4): navigation away is refused. A gesture-initiated `window.open` (a real key press sent through the VM console) reaches the shell's `on_new_window` handler and is denied. The detached window, which has no capability, gets "Command bootstrap not allowed by ACL". | `webview-report*.json` `shell_denied`, `detached_window_url` |
| 6.x | No bearer, ticket or grant-token value appears in any service log, the user journal or the webview reports. The scan uses the exact recorded values. | run log, "secrets never logged" |

### Independent security review (three passes, by a fresh Claude reviewer)

The reviewer was given the spec, the code, the tests and the raw evidence, and never this README.

| Pass | Outcome | What changed |
|---|---|---|
| 1 (`7b75fcd`, 15/15) | No exploitable gap within the threat model; 11 findings and untested areas. Main points: a race in `bearer_valid`; `on_new_window` missing; no window reload after a restart; a relay test true by construction; ticket cases not driven from the webview; refusals not asserted by reason. | Lock and prune; deny new windows; reload on rebootstrap; reasons via a WebSocket denial response; webview-driven ticket cases; stale-port relay, Firefox and shell-UID tests; proxy headers off; exact-value secret scan |
| 2 (`0cef701`, 19/19) | The findings were mostly resolved, but two new defects came in: **A**, the heartbeat trusted any 200 (impersonation by another UID while the service is down); **B**, `rebootstrap` restarted a service the user had stopped. 6.2b passed vacuously. | The heartbeat requires the echoed epoch and bearer ID; rebootstrap never starts the service; 6.2b requires a real capture and a refused replay; strace of the shell |
| 3 (`602d45e`, 21/21) | **"Check 6 is now proven as specified for a spike."** All items confirmed; nothing blocking. | none |

**Accepted for the spike** (reviewer and author agree):
- The epoch-mismatch and ticket-origin branches can't be reached from outside, because tickets live in memory and fail as unknown first. They remain as defence in depth.
- The test can't show which step the losing redemption lost at.
- Grant management is refused by header presence rather than principal; acceptable under D2.
- uvicorn makes the socket 0666 inside the 0700 directory.
- The page reloads when its 15-minute bearer expires.
- Chromium was not tested; WebKitGTK is the product engine.

**Carried forward**, not accepted silently:
1. **Response authentication beyond the heartbeat.** Every UI read should verify the echoed epoch and bearer ID, or the shell should watch the socket for a stopped service. Today only the heartbeat checks.
2. **Don't log the epoch and bearer ID.** The shell writes them to the user journal while the impersonation check treats them as secret. A one-line fix, left as tested so the evidence matches the code.
3. **Spec update for 00E.** Overview §4 names `tauri://localhost` as the Linux webview origin. The design actually validated is a shell-served `clipper://localhost` scheme, because that's what lets the CSP header name the current port.
4. **Bearer refresh without a reload,** so streams survive the 15-minute TTL.
5. **Observation:** the shell journal shows one duplicate "rebootstrap ok" at one restart. It did no harm and wasn't investigated.

### Findings (M2)

| ID | Finding |
|---|---|
| M2-1 | **Build:** uv's cache installed a stale wheel with the same name and version, so one run tested old code. Fixed with `--no-cache` plus a guard that fails the build if any installed module differs from source. M1's evidence was checked and is unaffected. |
| M2-2 | **WebKitGTK 2.52.6 gives a custom scheme a real origin.** `clipper://localhost` is sent exactly for fetch and WebSocket, so the opaque-origin fallback (Rust bridge) is not needed on this version. The reference machine now runs 2.52.6 too. |
| M2-3 | **WebKitGTK blocks `window.open` without a user gesture** before the request reaches Tauri's `on_new_window`. Testing the handler itself needs a trusted gesture. |
| M2-4 | **A stopped service's port stays unbindable for about 60 s** (FIN_WAIT from the webview's keep-alive connections). That's a timing property, not a defence; the defence is epoch-bound bearers plus the verified heartbeat. |
| M2-5 | **Harness corrections:** under `pipefail`, `cmd | grep -q` takes `cmd`'s exit status; a relay check once passed vacuously; set-based checks replaced brittle list matches. Each was caught before a verdict and fixed. |

## M3 results: lifecycle, check 7 (2026-12-02)

### Verdict: **check 7 PASS: 18 of 18** after D34 (orderly reboot), two Claude review passes and a Codex pass

- One clean run (run 8) from snapshot `m1-notoolchain`. Raw output:
  [`evidence/m3/check7-run.log`](evidence/m3/check7-run.log). Verdicts:
  [`evidence/m3/check7-results.txt`](evidence/m3/check7-results.txt).
- Driver: [`check7/run-check7.sh`](check7/run-check7.sh). Guest probe: [`check7/probe7.py`](check7/probe7.py)
  (read-only journal and app.db views, the tray over D-Bus, descriptor flags).
- Code: [`lease.py`](src/clipper_spike/lease.py) (lease and journal), [`session_worker.py`](src/clipper_spike/session_worker.py)
  (synthetic paper worker), [`launcher.py`](src/clipper_spike/launcher.py) (intents, launch, adoption, takeover,
  drain), plus the session and drain endpoints in [`service.py`](src/clipper_spike/service.py) and the tray,
  single instance and "Stop service" in [`shell/src/main.rs`](shell/src/main.rs).
- Earlier runs are kept because they hold findings: [`m3-run1`](evidence/m3-run1) and [`m3-run2`](evidence/m3-run2)
  (review pass 1), [`m3-run4`](evidence/m3-run4) (the drain refusing to call a quarantined session drained),
  [`m3-run6`](evidence/m3-run6) (review pass 2; 16 of 17, 7.8 escalated), [`m3-run7`](evidence/m3-run7) (the
  5 s user-manager stop timeout found).

| # | What was shown | Key evidence |
|---|---|---|
| 7.2 | Both windows closed with a real Super+Q (main, then detached). The window hides; the shell PID stays the owner of the tray item; the backtest heartbeat and the session's events keep advancing. | `7.2-*.png`, `7.2-close-events.jsonl`, `7.2-tray-after.json` |
| 7.1 | A second launch exits 0. The owner of `com.whalesback.clipper.spike0b.SingleInstance` goes from hidden to visible and focused; one shell remains. | `7.1-event.json`, `7.1-after-second-launch.png` |
| 7.3 | `kill -9` of the shell: the service (PID, epoch), the job and the session (InvocationID, PID) are untouched and keep committing. No webview process remains. The reopened shell reattaches with the same epoch and a rotated bearer. | `7.3-*.json` |
| 7.4 | A restarted service adopts the live worker: the unit's InvocationID equals the intent's; the lock path names the recorded file (inode **and nonce**) and the unit's MainPID is the holder in `/proc/locks`; the worker's socket hello (SO_PEERCRED pid = MainPID) reports the intent's generation and InvocationID. Worker PID unchanged, events advancing. | `7.4-adopted.json`, `lifecycle.log` |
| 7.4n / 7.4n2 | Negative controls: a tampered InvocationID fails exactly `invocation_ok` and `worker_invocation_ok`; a tampered generation fails exactly `generation_ok`. Both are fenced, never adopted or taken over; the restored intent is adopted by the next service. | `7.4n-*.json`, `fence.log` |
| 7.4n3 | A worker that answers correctly but does not hold its lease (fault `drop_lease_after_start`) is refused on `lease_held` alone: the path is fine, `/proc/locks` has no holder. | `7.4n3-adoption.json` |
| 7.5a | A worker hung before taking its lease leaves the intent `starting`. Past the launch timeout the unit is stopped first (`inactive`), then takeover writes `interrupted`/`launch_timeout` under the lease. | `7.5a-*.json`, `7.5a-lifecycle.jsonl` |
| 7.5b | The service dies between the intent and the unit request. The CLI gets a typed `service_disconnected`; the restarted service takes the session over as `interrupted`/`launch_lost`. | `7.5b-*.json` |
| 7.5c | The service dies after the unit request, before recording the InvocationID. The running unit is promoted with the InvocationID read from the journal's generation row (checked equal to the unit's), and the next service adopts it. | `7.5c-*.json` |
| 7.6a | Every session descriptor of the worker has O_CLOEXEC (fdinfo `02500002`). Exec'd children, with `close_fds` False and True, hold no lease descriptor. An un-exec'd fork does share the locked descriptor: it fails the startup check and cannot take a fresh lease, but it keeps the lock alive while it lives. Hence: workers never fork without exec, and the unit's cgroup is stopped whole. | `7.6a-fdinfo.json` |
| 7.6b | Refused before any journal write: an inherited descriptor (rc 65, matched by inode, not path), a symlink at the lock path (O_NOFOLLOW, rc 66) and a missing lock path (rc 66, never re-created). The proper launch then runs. | `7.6b-*.json`, `7.6b-worker-log.jsonl` |
| 7.7 | "Stop service…" from the tray (driven through dbusmenu): a native confirmation (Escape cancels and nothing changes; Enter confirms). New work gets 503 `service_draining`; the backtest is cancelled; each paper session ends through its end procedure (`drained`, written by the worker, sealed). The outcome is shown in a native dialog and acknowledged; the service exits 0 and is not restarted (`inactive`/`success`, no `service_started` after the exit). | `7.7-*.json`, `7.7-*.png`, `7.7-drain-report.json` |
| 7.6c | A lock path replaced under a running worker: the worker records `lease_path_replaced`; adoption is refused on `lease_held`; after the worker dies takeover is refused (`lease_path_replaced`). The session stays fenced and its journal unsealed; no terminal state is reported. | `7.6c-*.json` |
| 7.6d | A lock file deleted and re-created (ext4 handed back the **same inode number**) and another session's lock moved over the path: both refused (`lease_path_replaced`) before any journal write. With the inode reused, the nonce is what refuses it; the moved lock had a different inode number, so it was refused on the inode. | `7.6d-*.json`, `7.6d-worker-log-A.jsonl` |
| 7.8 | Under D34. Orderly `systemctl reboot`: the worker's `stop_context` sees the system `stopping`; it writes its clean terminal (`stopped`, `system_shutdown`) and seals before the reboot; the next start only repairs app.db (`takeover_repair_only`, no takeover) to `ended:stopped`; every pre-reboot event kept. Was FAIL against the original criterion in runs 1–6; escalated and resolved by D34. | `7.8-worker-stop.jsonl`, `7.8-journal.json`, `7.8-takeover-repair-only.json`, `7.8-session-after-start.json` |
| 7.8o | Under D34, in the same reboot: a worker whose stop procedure overruns (fault `stop_overrun`) commits its `fault_stop_overrun` event, then is SIGKILLed with no terminal record, **after 5 s by the user manager's stop timeout**, not its own 30 s (finding M3-7). The next start takes over: `interrupted`/`reboot` under the lease, `last_event_id` = that event, `ended:interrupted`. | `7.8o-*.json`, `7.8-shutdown-system-journal.log` (`user@1000.service: Killing process … (python)`) |
| 7.8b | Hard reset (`virsh reset`, no SIGTERM reaches anything): the intent is still `running` from the old boot ID; the next start takes over and writes `interrupted`/`reboot` under the lease; every event seen before the reset is kept; `integrity_check` ok on every database. | `7.8b-*.json` |

### 7.8: escalated, resolved by D34

Overview §4 said both that a reboot ends a paper session as `interrupted` by takeover and that SIGTERM runs the
stop procedure. On an orderly reboot systemd sends SIGTERM first, and the worker sealed a clean `stopped` about a
second later, so 7.8 failed against the original criterion in every run through run 6. The maintainer chose to
amend §4 (**D34**, 2026-12-02): an orderly reboot runs the stop procedure; one that completes leaves the
worker's `stopped`/`system_shutdown`; one that overruns, a crash or a power loss is taken over as
`interrupted`. 7.8 was re-scored against D34 and 7.8o added for the overrun. The §4 text changes at the Epic 00E
ADR amendments (D28).

**The budget is 5 s, not 30 (finding M3-7).** Run 7's first 7.8o failed: the overrunning worker was killed 6 s
after SIGTERM with no unit timeout logged. Ubuntu's `systemd` package ships `user@.service.d/timeout.conf`
(`TimeoutStopSec=5`, "avoid long hangs during shutdown … X.org going away too early"); Pop!_OS inherits it and the
reference workstation has it too. When the system stops `user@<uid>.service`, it SIGKILLs the user manager and
every process left in it after 5 s, before a unit's own `TimeoutStopSec=30` can fire. D34's outcome holds; the
7.8o assertion now accepts either kill and records which (run 8: the user manager's). The same 5 s bounds any
stop of the user manager, which bears on **D24's 30-second logout drain** at a last logout with lingering off:
open for check 8.

**The ~88 s shutdown in run 2** (review pass 1) did not recur in runs 4, 6, 7 or 8, whose system journals show
the guest reaching `reboot.target` within about 6 s of `systemctl reboot`. Run 2 captured no system journal, so
its cause is not proven; the one change on that path is the test shell moving from a transient service to a
scope (M9).

### Independent review (two Claude passes, then Codex)

Each reviewer was given the spec, the code, the harness and the raw evidence, not this README.

| Pass | Outcome |
|---|---|
| 1 (after run 2) | Two blocking (B1, B2), six important (I1–I6), eleven minor (M1–M11). Dispositions below. |
| 2 (`4141804`, run 6) | **"Check 7 without 7.8 is proven as specified for a spike: 16 of 16 sub-checks earned."** 7.8 correctly left FAIL and escalated; the reading of §4 as inconsistent confirmed. Two new important design findings (N1, N2) and minor items, carried forward below. No secrets in any evidence directory (the guest password was compared without printing it). |
| 3, Codex (`990c719`, run 8; the D34 changes and the 7.8 family) | **No blocking findings; 7.8, 7.8o and 7.8b earned.** Widening 7.8o to accept the user manager's kill "recognizes the actual failure boundary". D34's normative text should name the effective deadline (now done). Three important items and two minor ones carried forward (9–12 below). No secrets in `evidence/m3` (text and screenshots). |

Pass 1 findings:

| ID | Finding | Disposition |
|---|---|---|
| B1 | 7.8 not earned; §4 is inconsistent | Kept as FAIL and escalated (above). The shutdown system and user journals are now captured. |
| B2 | 7.7 never scored PASS in a run (criterion changed after run 2; NRestarts resets) | Criterion is now "no `service_started` after the exit, `inactive`/`success`"; scored PASS in run 6. |
| I1 | The lease was identified by (dev, inode); ext4 reuses inode numbers (seen in the evidence) | A 32-hex nonce is written into the lock file at creation and checked after every open. 7.6d shows a reused inode refused by the nonce. |
| I2 | A crash after the unit request left a session impossible to adopt | `fill_invocation` takes the InvocationID from the journal only if it equals the unit's. 7.5c. |
| I3 | A missing journal was silently created, then crashed the service at startup | Journals are opened `mode=rw`/`ro`, never created after the session; each session is isolated in adoption and the monitor and fenced on error. |
| I4 | Every SIGTERM sealed a clean `stopped`, and the drain counted it as drained | `stop_context()` records `system_shutdown`, `user_manager_stopping` or `unit_stop`; the drain reports `drained` only when every session's worker wrote `drained`. |
| I5 | `unit_inactive` failed open | Unknown unit state now refuses (`unit_state_unknown`). |
| I6 | Takeover took the lease before reading a sealed journal; fenced sessions block activation forever | A sealed journal is repaired read-only without the lease. Fenced sessions do hold the activation fence: decided, see carry-forward 4. |
| M1 | The fork half of 7.6a was overstated | Reworded to what is shown (7.6a above). |
| M2 | Inherited descriptors matched by path | Matched by (dev, inode) of the lease, journal and WAL. |
| M3 | Adoption showed someone held the lease, not the worker | Holder PID from `/proc/locks` must be MainPID; SO_PEERCRED pid checked on the socket; negative control 7.4n3. |
| M4 | Generation is always 1; "no takeover while fenced" is vacuous | Carried forward (1). |
| M5 | Sequential drain inside one HTTP request the shell times out at 300 s | Carried forward (2). |
| M6 | A `systemd-run` failure was labelled `launch_lost` | Now `launch_failed`, with the return code. |
| M7 | Fault injection reachable by any same-UID client | Refused unless `allow_faults` is set in `spike.json` (403 `faults_not_allowed`). |
| M8 | Launch timeout measured from intent creation | Carried forward (3). |
| M9 | "No webview left" came from the harness's unit, not the shell | The shell now runs in a scope, as a desktop launch would; a scope does not kill leftovers when the main process dies, so 7.3 now shows WebKit's processes exiting on their own. |
| M10 | The drain report reached only a log | Shown in a native dialog and acknowledged. |
| M11 | Evidence mislabelled or empty around the reboots | Relabelled; the shutdown journals and the boot before the reset are captured. |

### Findings (M3)

| ID | Finding |
|---|---|
| M3-1 | **Inode numbers are reused immediately on ext4.** In 7.6d the first delete and re-create of a lock file got the same inode number. Any identity based on (dev, inode) alone accepts a replaced file; the nonce is required. |
| M3-2 | **An un-exec'd fork keeps an flock alive** after the holder dies, because it shares the open file description. O_CLOEXEC doesn't help without exec. The rule is: workers never fork without exec, and stopping the unit's whole cgroup is what ends the lease. |
| M3-3 | **The drain refuses to call a quarantined session drained.** In run 4 a session left with a replaced lock path (from 7.6d, then ordered before 7.7) was reported `drained_with_interruptions`, and the outcome dialog showed it. The dialog also counted it as "ended", which was a shell bug: it now counts only sessions actually ended and names the rest. 7.6d now runs after 7.7. |
| M3-4 | **`systemctl show -p A,B --value` prints in systemd's order, not the order asked,** and `NRestarts` is reset by a manual start. Both broke harness assertions in run 1 and 2 before any verdict. |
| M3-5 | **A scope inherits the caller's environment, not the user manager's.** Run 3 started the shell over SSH with no `DISPLAY` and GTK failed; the harness now imports the display variables from the manager. |
| M3-6 | **Harness:** run 1 and 2 wrote `spike.json` before `~/.config/clipper` existed, so 7.5a ran on the default 20 s launch timeout instead of 15 s. Fixed; no verdict depended on it. |
| M3-7 | **On Ubuntu and Pop!_OS a user unit gets at most 5 s to stop when the user manager stops** (orderly reboot, shutdown, last logout without linger), whatever its own `TimeoutStopSec`: the distro's `user@.service.d/timeout.conf` sets the user manager's stop timeout to 5 s, and the kill takes every process left in it. Product stop procedures that must finish in that case have to fit in about 5 s, or the product must change the user manager's timeout (a system-wide drop-in, root) or rely on lingering. Decision needed with check 8 (D24). |
| M3-8 | **The repo's root `.gitignore` drops `*.log`.** Commit `4141804` left out every evidence log, including `check7-run.log`; they were force-added in `990c719`. |

**Carried forward**, not accepted silently:
1. **Generations beyond 1.** Relaunch of an ended session is refused, so generation fencing is exercised only by
   tampering with app.db (M4). Check 9 or the product needs a real relaunch path.
2. **Drain concurrency and timeouts.** The drain is sequential, up to about 70 s per stuck session, inside one
   HTTP request the shell abandons at 300 s (M5). The product drain should run sessions in parallel and stream
   progress.
3. **Launch timeout from intent creation** can kill a healthy but slow first start (cold import) (M8). It should
   run from unit start, or the worker should report progress.
4. **Fenced sessions hold the activation fence.** A session quarantined for a replaced lock path blocks runtime
   activation until someone resolves it. Decided for the spike as the safe side; the product needs an operator
   action to resolve or abandon a quarantined session.
5. **Enter confirms "Stop service".** The rfd/GTK dialog makes the confirm button the default. A destructive
   action should probably default to Cancel.
6. **The lease identity includes `st_dev`, which can change across a reboot (pass 2, N1).** The guest's root is a
   device-mapper device; its minor number depends on activation order. If it shifts, takeover is refused for
   good as `lease_path_replaced` and, with item 4, blocks activation. On btrfs, `stat`'s `st_dev` may not match
   what `/proc/locks` prints, which would refuse every adoption. Not seen here (dev was stable over both
   reboots). The product should match inode and nonce (or the filesystem UUID) rather than the raw device number.
7. **Fail-closed fences are never retried (N2).** One failed `systemctl show`, or an exception in adoption,
   leaves a healthy worker fenced until the next service restart. The product needs retry and an operator
   resolve/abandon action (with item 4).
8. **Pass-2 minor items:** the drain's socket call doesn't check the peer pid as adoption does; a backtest whose
   stop didn't reach `inactive` is still reported `cancelled`; the read-only repair trusts the sealed journal at
   the path without checking its meta; the "Not ended" dialog branch hasn't run with the final binary; the
   shutdown journal capture uses `tail -n 600` instead of `--since` the reboot (it would miss a 90 s delay);
   nothing ties a `.deb` to a git revision. Paths only partly exercised: the adoption-time InvocationID fill
   (7.5c covers the monitor's), a missing journal (I3), an unknown unit state (I5), a sealed journal with a
   replaced lock path (I6), a forced stop during drain (I4), and the fault guard's refusal (M7).

9. **Classify the stop cheaply (Codex).** `stop_context` runs two `systemctl` queries in turn (up to 3 s each)
   inside a 5 s budget, and falls back to `/run/nologin`, which appears late in this shutdown. A failed query
   can label a reboot `unit_stop`. The product should decide the cause from a cheap, early signal (logind's
   `PrepareForShutdown`, or the stop being part of a shutdown job) and write the terminal record first.
10. **The service's monitor during shutdown (Codex).** `clipper.service` and the workers stop concurrently with
    no ordering, and the monitor isn't stopped on SIGTERM. A worker that exits unsealed while the monitor still
    runs could be finalised as `worker_exited` on the old boot instead of `interrupted`/`reboot`. Not seen; the
    product should stop the monitor first, or order the service after its workers.
11. **D24's 30 s logout drain and the 5 s user-manager stop (M3-7; Codex's options).** The drain must start
    before the user manager stops (logind's `UserStopDelaySec` gives a head start after the last login ends),
    or the product ships a later-sorting `user@.service.d` drop-in raising the timeout (system-wide, root), or
    relies on lingering. `ExecStop=` and `After=` ordering can't extend the parent's deadline. The logout cause
    should be persisted before teardown so recovery can write `logout_timeout`. For check 8.
12. **Assertions:** "every pre-reboot event kept" compares heads, not each row or payload (the synthetic IDs are
    contiguous, so the counts do match); the worker unit's own 30 s escalation is untested.

These are left as tested, so the evidence matches the code.

## M4 results: logout and the controller, check 8 (2026-12-02)

### Verdict: **check 8: 13 of 13 sub-checks pass. D24's 30 s is not available at the last logout with lingering off (escalated; resolved by D35, option 1). Two hardening items that the last Codex pass classes as blocking are carried forward, for the maintainer to confirm.**

- One clean run (run 12) from snapshot `m1-notoolchain`, packages `clipper` and `clipper-runtime` 0.0.4. Raw
  output: [`evidence/m4/check8-run.log`](evidence/m4/check8-run.log). Verdicts:
  [`evidence/m4/check8-results.txt`](evidence/m4/check8-results.txt).
- Driver: [`check8/run-check8.sh`](check8/run-check8.sh). Guest probe: [`check8/probe8.py`](check8/probe8.py).
  A harness agent, [`check8/gagent.sh`](check8/gagent.sh), runs commands *inside* a chosen login: in a graphical
  login it is started through COSMIC's own launcher with real keystrokes (`.desktop` entry
  [`check8-agent.desktop`](check8/check8-agent.desktop)); in an SSH login, over that SSH session.
  [`check8/agentctl.sh`](check8/agentctl.sh) drives it from the host. Everything else is inspected through a
  test-only `observer` account (`sudo -u clipper`), which opens no `clipper` login, so the lingering-off tests see
  the user's real last logout.
- Code: [`logins.py`](src/clipper_spike/logins.py) (login attribution and session state, sd-login through
  ctypes), [`control.py`](src/clipper_spike/control.py) (controllers, approvals, transfers),
  [`session_worker.py`](src/clipper_spike/session_worker.py) (receipts, synthetic orders and venue, the end
  procedure, the worker's own login watch, SIGTERM classification), [`launcher.py`](src/clipper_spike/launcher.py)
  (the logind watcher, the persisted logout, supervised stop, takeover's reason and unresolved list), plus the
  endpoints in [`service.py`](src/clipper_spike/service.py) and the CLI.
- Earlier runs, kept for their findings or because a review pass read them: [`m4-run1`](evidence/m4-run1) (the 90 s
  `closing` login, M4-3), [`m4-run2`](evidence/m4-run2) (the 15.3 s budget; a stale `closing` SSH login, M4-4),
  [`m4-run4`](evidence/m4-run4) (11 of 11, read by the first Codex pass), [`m4-run5`](evidence/m4-run5) (12 of 12,
  read by the second), [`m4-run7`](evidence/m4-run7) (11 of 13: the supervisor racing the worker's own budget, and a
  harness approval sent before the session was `running`; both fixed), [`m4-run10`](evidence/m4-run10) (10 of 13:
  a leftover `closing` setup login kept the user manager alive through all three lingering-off tests, M4-4). Runs 6,
  8, 9 and 11 were clean re-runs on intermediate code (13 of 13 each) and are not kept; run 3 was aborted by a
  harness bug.

Logins in the run: G1–G6 are graphical COSMIC logins on seat0, typed at the greeter; L2 and L3 are persistent SSH
logins; "ephemeral" are one-command SSH logins.

| # | What was shown | Key evidence |
|---|---|---|
| 8.0 | Login attribution. G1's agent, which COSMIC's launcher started as a *user-manager service* (audit session 1, cgroup `app.slice`: finding M4-1), is attributed to seat0's login 20 through its display server (`via: display:WAYLAND_DISPLAY=wayland-1`). L2 and an ephemeral SSH login are attributed by audit session. A user service with no display variables has no login. | `8.0-whoami-*.json`, `8.0-logins.json` |
| 8.1 | S1 is created from G1, which becomes its controller. Refused with 403 before reaching the worker: approve, cancel, stop, end and release from L2; approve and stop from an ephemeral login; approve from a caller with no login (`caller_login: null`); approve, cancel, stop and **Stop service** from an MCP principal (`mcp_cannot_control`). G1's approve succeeds with a receipt. The journal holds exactly one receipt (G1's) and no end or control event; the session keeps running. | `8.1-attempts.jsonl`, `8.1-journal.json`, `8.1-appdb.json` |
| 8.2 | With approval A2 pending under G1: L2's take without confirmation gets 428 `confirmation_required`. With confirmation, A2 becomes `invalidated` / `control_transferred`; L2 approving it gets 409 `approval_invalidated`, G1 gets 403 `not_controller`. The worker journals `control_transferred` (event 16: mode `take`, from login 20 to 26, both principals, the reason), then L2 releases control back (event 19: mode `release`, 26 to 20). app.db: two transfers tied to their journal event IDs, a `control_taken` notification to G1, G1 controlling at epoch 3. | `8.2-*.json` |
| 8.3 | L2 (a former controller, now not one) is logged out with `loginctl terminate-session`. S1 keeps running: same worker PID, ticks advancing (20 → 34), no logout detected, no end started. Sent straight to the worker's socket, a `logout`, a `submit` and an `end` naming L2 are refused (`not_controller_login`, controller 20) and a transfer from L2 is refused (`controller_mismatch`); the submit leaves no receipt, and the journal still has only 8.2's two transfers. | `8.3-*.json`, `8.3-stale-logout-reply.json`, `8.3-foreign-*-reply.json` |
| 8.4 | Lingering on. G1, the controller, logs out **through COSMIC's own log-out dialog** (`8.4-logout-dialog.png`), with two working orders, a queued submit (600 s delay) and a queued cancel. Both watchers see login 20 `closing` (the worker's own started the end); 0.77 s after the service's detection the worker has sealed `logout` / `controller_logout`: the queued submit `withdrawn_by_logout`, the queued cancel and the end procedure's own cancel both resolved by `order_cancelled`, both orders cancelled, no unresolved receipt. The service is untouched (same PID). | `8.4-journal.json`, `8.4-lifecycle.jsonl`, `8.4-system-journal.log` |
| 8.5 | Lingering on, `terminate-session`, a cancel the venue never acknowledges (fault `cancel_stall`). At the 30 s budget the worker journals `end_budget_exceeded` (+30.0 s) and exits **without** a terminal record, with no supervised stop; takeover (+31.4 s) writes `interrupted` / `logout_timeout` listing the dispatched cancel and the order still `pending_cancel`. Every event is kept (`last_event_id` = the `end_budget_exceeded` event = event count). | `8.5-journal.json`, `8.5-lifecycle.jsonl` |
| 8.5s | The backstop, with a worker that ignores its own budget (fault `end_hang`), controller L3 over SSH: the service's supervised stop at +33.8 s (the budget plus its 3 s grace); the worker logs the SIGTERM while already ending and carries on; the unit's `TimeoutStopSec=30` kills it (`State 'stop-sigterm' timed out. Killing.`); takeover at +64.1 s writes `interrupted` / `logout_timeout` with both unresolved items. | `8.5s-*.json`, `8.5s-user-journal.log` |
| 8.5t | The cutoff itself (fault `late_last_ack`, controller L4 over SSH): the venue acknowledges the last cancel at +29.1 s, inside the budget, but the terminal write is delayed past it. `write_terminal` checks the deadline inside its transaction and refuses; the worker journals `end_budget_exceeded` (`at: terminal`, +31.1 s) and exits; takeover writes `interrupted` / `logout_timeout` with nothing unresolved and every order cancelled. | `8.5t-journal.json`, `8.5t-lifecycle.jsonl` |
| 8.6 | Lingering on, gateway unavailable: `clipper.service` stopped (`inactive`) before G3 logs out. The worker's own watch of its controller's login sees `closing` (`logout_observed` `by: worker`), runs the same end procedure and seals `logout`; the service was still `inactive` when the seal was read. Restarted, the service only repairs app.db (`takeover_repair_only`, `ended:logout`). | `8.6-journal.json`, `8.6-after-restart-lifecycle.jsonl` |
| 8.7a | **Lingering off**, the controller's logout is the user's last (`8.7a-logins-before.txt`: one clipper login), through COSMIC's dialog, with the 8.4 order book. Both watchers see `closing` (the worker's own started the end; the check's text names the service's) and it is sealed `logout` 0.69 s after detection; the login is removed at +0.0 s and the system stops `user@1000.service` at +10.1 s (`UserStopDelaySec=10`), after the seal. | `8.7a-journal.json`, `8.7a-system-journal.log` |
| 8.7b | **Lingering off**, no watcher at all: the service stopped and the worker's own watch disabled (fault `no_self_watch`). Nothing happens until the system stops the user manager; at that instant (+0.01 s) the worker's SIGTERM is classified `user_manager_stopping` with the controller's login gone, and the same end procedure seals `logout` / `user_manager_stopping` 0.62 s later, inside the user manager's 5 s stop timeout. This is the role §4 gives `ExecStop=` (see the design choices). | `8.7b-worker.jsonl`, `8.7b-journal.json`, `8.7b-system-journal.log` |
| 8.5o | **Lingering off**, last logout through COSMIC's dialog, with the drain stalled: the login is removed at +11.6 s (COSMIC was slow this time), the user manager is stopped at +21.9 s and the worker is **SIGKILLed at +27.1 s** with it, before D24's 30 s, with no terminal record and no supervised stop. At the next start, takeover reads the persisted logout (the journal's `logout_observed` and app.db's `session_ending`) and writes `interrupted` / `logout_timeout`; every event is kept. | `8.5o-*.json`, `8.5o-system-journal.log` (`user@1000.service: Killing process … (python) with signal SIGKILL`) |
| 8.9 | `integrity_check` is `ok` on app.db and all eight journals. | `8.9-integrity.json` |

### D24 at the last logout: escalated, resolved by D35

**Resolution (2026-12-04): option 1.** The maintainer amended D24 (**D35**): 30 s while the user manager stays; at the
last logout with lingering off, the end is bounded by the user manager's stop, and the outcome past it is the same
`logout_timeout`. Nothing system-wide changes. 8.7a and 8.5o already show that behaviour, so no rerun is needed.

D24 gives a logout end 30 s. That holds whenever the user manager outlives the logout: with **lingering on**
(the reference workstation and the guest as provisioned: 8.4, 8.5, 8.5s, 8.6), or when the user keeps another
login. It does **not** hold at the user's **last logout with lingering off**. Then logind stops `user@<uid>.service`
`UserStopDelaySec` (10 s on Pop!_OS) after the last login is *removed*, and Ubuntu's `user@.service.d/timeout.conf`
kills everything in it 5 s later (M3-7). The end gets the time COSMIC takes to remove the login, plus 15 s:

| Run | Logout | Login removed | User manager stopped | Worker killed |
|---|---|---|---|---|
| 2 | COSMIC dialog | +0.05 s | +10.1 s | **+15.3 s** |
| 4 | COSMIC dialog | +14.0 s | +24.2 s | **+29.5 s** |
| 5 | COSMIC dialog | +0.1 s | +10.3 s | **+15.5 s** |
| 6 | COSMIC dialog | +0.1 s | +10.2 s | **+15.2 s** |
| 8 | COSMIC dialog | +0.1 s | +10.2 s | **+15.5 s** |
| 12 | COSMIC dialog | +11.6 s | +21.9 s | **+27.1 s** |
| 1 | `terminate-session` | +90 s (M4-3) | +100 s | (the 30 s supervisor acted first) |

The outcome stays D24's (`interrupted` / `logout_timeout`, history kept), but the graceful part can be about half
as long as promised. A normal end takes well under a second here (0.6–0.77 s across runs), so only a slow venue is affected.
The options (from the Codex review and the systemd documentation):

1. **Amend D24**: 30 s while the user manager stays; at the last logout without lingering, the end is bounded
   by `UserStopDelaySec` + the user manager's stop timeout (about 15 s on Ubuntu and Pop!_OS), and the outcome
   past it is the same `logout_timeout`. Nothing system-wide changes.
2. **Require or enable lingering** while a paper session exists (`loginctl enable-linger`, which any user may do for
   themselves under polkit's default `set-self-linger` rule, checked on the guest). The user manager and Clipper then outlive every
   logout, and D24's 30 s always holds; the cost is a user manager that runs from boot.
3. **Ship system-wide drop-ins** in the `.deb`: a `logind.conf.d` `UserStopDelaySec=` of at least 30 s and/or a
   later-sorting `user@.service.d` `TimeoutStopSec=`. Root-owned, they affect every user's logout and (for the
   timeout) shutdown.

A logind inhibitor does not help: delay inhibitors cover shutdown and sleep, not logout.

### Design choices made for check 8 (spike, for review)

- **Login attribution** (M4-1): a caller's login is its process's audit session ID when that names a live login of
  this user; otherwise the login of the display server its `WAYLAND_DISPLAY` / `DISPLAY` socket belongs to;
  otherwise none. A same-user process can still claim another login by setting its display variables, which stays
  within D2's same-user threat model.
- **The controller lives in app.db; transfers are journalled by the worker.** A transfer is journal-first (the
  worker commits `control_transferred`), then one app.db transaction moves the controller, bumps its epoch and
  invalidates pending approvals. If the service dies between the two, adoption makes app.db follow the worker's
  controller (`controller_reconciled_from_journal`). Control actions, `prepare` and the watcher's decision are
  serialised by one lock.
- **Synthetic orders**, not NautilusTrader's sandbox: receipts with their approval binding, a latency queue for
  deferred commands, and a venue that acknowledges a cancel after 0.5 s. That is enough to test that cancels
  resolve and deferred submits are withdrawn. The sandbox `LiveNode` comes with check 9's halt tests (M5).
- **The worker is the authority on who controls and on whether its controller has logged out.** It journals
  every transfer, so it knows the controller. It refuses `submit`, `cancel`, `stop` and `end` that do not name its
  current controller's login, and a transfer whose `from` is not its controller. Each check runs in the same
  critical section as the action, so a gateway whose app.db lags a transfer cannot act for the old controller. A
  transfer whose reply is lost asks the worker and makes app.db follow it. If the worker cannot answer, control of
  that session is fenced (`controller_unknown`) until it can.
- **Logout is observed by the worker, reported by three sources.** The service's logind watcher (sd-login change
  notification plus a 1 s poll) sends `logout`. The worker also watches its own controller's login, so the end
  does not depend on the gateway (8.6); this watch keeps running during an end. And SIGTERM is classified when the
  user manager stops (8.7b). Whichever comes first, the worker *observes* a logout only for its current
  controller's login, and only once that login is `closing` or gone (8.3), and journals `logout_observed`. No
  transfer is accepted after that.
- **The worker enforces D24's budget itself** (8.5, 8.5t). The budget runs on the monotonic clock from the
  earliest observation, over whatever end is under way. A stop or drain that stalls is cut short too. Past the
  budget, the worker journals `end_budget_exceeded` and exits with no terminal record, so takeover writes
  `interrupted` / `logout_timeout`. **Rule:** a clean seal is *decided* inside the terminal transaction, under the
  journal's write lock, at least 1 s before the deadline. A storage stall longer than that can still delay its
  COMMIT past the deadline, which no timestamp check can rule out.
- **The service supervises only what the worker recorded** (8.5s). Its backstop reads the journal's earliest
  `logout_observed` and the worker's own report of the time left (`hello`). It stops the unit 3 s after the
  budget, so the worker's own exit always comes first; in run 7 the two fired 30 ms apart. The app.db row
  (`session_ending`) only drives delivery of the watcher's `logout` and names takeover's reason. It never starts or
  withholds a stop, so a former controller's logout can never end the session. Codex passes 4 to 7 shaped this design
  (see the review table).
- **SIGTERM instead of `ExecStop=`.** §4 has the unit's `ExecStop=` trigger the drain. The spike's worker runs the
  same end procedure from its SIGTERM handler. Systemd sends SIGTERM at the same point when no `ExecStop=` is set,
  and this starts no extra process inside the 5 s budget. A literal `ExecStop=` is untested.
- **The logout cause is persisted** in the journal (`logout_observed`, written by the worker) and in app.db
  (`session_ending`, written by the service at detection). A takeover after the user manager killed everything still
  writes `logout_timeout` (8.5o).
- A logout end that begins while the system is stopping is recorded as D34's `stopped` / `system_shutdown`.
  An sd-login error is never read as a logout.

### Independent review (Codex, seven passes)

Each pass got the spec, the code, the harness and the raw evidence, not this README.

| Pass | Outcome |
|---|---|
| 1 (run 4) | Three blocking: (1) D24's 30 s is cut short at the last logout, and with lingering on a drain could still seal a clean `logout` during the supervised stop's SIGTERM grace; (2) a logout detected for the former controller could end the new controller's session, and a crash between the journal and app.db could split control; (3) an MCP grant could end every session through "Stop service". Important: one-shot logout delivery and supervision; a reboot racing into `logout`; sd-login errors read as "gone"; `prepare` and `end` outside the control lock; a `closing` login still able to act; controller boot IDs unchecked. All fixed except D24's budget (escalated above); 8.3, 8.1 and the new 8.5/8.5s cover the fixes. |
| 2 (run 5) | The MCP bypass, `prepare`/`end` outside the lock, sd-login errors and controller boot IDs fixed; the rest partly. Two still blocking: a late clean seal when the last acknowledgement or the terminal commit crosses the cutoff, and a lost transfer reply leaving app.db on the old controller while the worker trusted the gateway. Important: the two watchers' deadlines could differ; a "Stop service" drain reaping a logout-in-progress worker lost `logout_timeout`; pre-M4 journals broke takeover. All fixed; 8.5t and the extended 8.3 cover them. |
| 3 (run 6, not kept) | 8.5t and the extended 8.3 earned. Three narrower blocking gaps: a clean seal whose check passed just before the cutoff could still COMMIT after it, and the worker snapshotted its deadline once; after a lost transfer reply *and* a failed follow-up, the former controller could still `/end` or `/release` (the worker's drain and transfer paths did not check the controller); the worker's controller check and its action were separate lock holds. Fixed: a monotonic, live deadline with a 1 s commit margin checked inside the terminal transaction; the controller checked in the same critical section as every order-changing action, `end` and transfer (`from` must be the worker's controller); a gateway that cannot confirm the controller fences control (`controller_unknown`) until the worker answers. 8.3 adds a foreign `end` and a foreign transfer. |
| 4 (run 8, not kept) | The direct authority paths closed; 8.3, 8.5, 8.5s and 8.5t earned. Two items: (1) a seal whose check passes under the write lock could still COMMIT after the deadline if storage stalls longer than the 1 s margin, and a SIGTERM-started logout end kept no status, so a later earlier detection could not shorten its deadline; (2) after a doubly lost transfer reply, the service could still supervise-stop the worker for the *former* controller's logout. Fixed: the SIGTERM status is recorded; the supervisor asks the worker first and stops only a logout end the worker accepted (or a silent worker whose controller is confirmed), withdrawing a stale one; the watcher skips an unconfirmed controller; the worker switches controllers only after the transfer's COMMIT, in the same lock hold. The storage-stall case is bounded by a rule rather than code (see the design choices). |
| 5 (code; run 9) | Three more: a `hello` could overtake an in-flight transfer, so a former controller's logout could still reach supervision; SIGTERM classification could lose an earlier detection; a stop or drain stalled before the controller's logout escaped the budget. Rather than patch each race, the design changed: the worker observes and journals its controller's logout, and the service supervises only what the worker recorded (above). |
| 6 (code; run 10) | The normal former-controller and SIGTERM races closed. Four left: `observe_logout` published its deadline before its journal write; supervision still needed the app.db row; the global locks can delay the backstop; the silent-worker fallback used the first journalled detection only, and an EOF passed as a `hello`. Fixed: journal first, publish after; supervision reads the journal for every running session; every earlier observation is journalled; a reply counts only if it carries the session. The global locks are carried forward. |
| 7 (code; run 12) | The journal-first observation, supervision without the app.db row, and the EOF handling confirmed fixed. Three items. (1) A log write between the observation's commit and the flag that refuses transfers: fixed, and the supervisor now also refuses to stop a session whose observed login is not the worker's controller. (2) A worker *fenced* at adoption is never supervised, so a silent fenced worker with a journalled logout can stay alive. (3) A "Stop service" drain overlapping a logout holds the monitor lock past the backstop when the worker ignores its own budget (`end_hang`). **Codex classes (2) and (3) as blocking. I have carried them forward**: they need an identity failure at adoption (M3's N2, carry-forward 7) or a Stop service at the same moment as a worker that ignores its budget (M3's drain concurrency, carry-forward 2), and stopping a fenced unit safely needs the identity checks that N2's fix will add. This is for the maintainer to confirm. |

### Findings (M4)

| ID | Finding |
|---|---|
| M4-1 | **On COSMIC, apps started from the launcher, the dock or a desktop terminal are user-manager services** (`app-…@….service`, audit session 1), not members of the graphical login. Neither the audit session nor the cgroup names their login; the display server's socket does. A Clipper shell started from the desktop is such a process. |
| M4-2 | **At the last logout with lingering off, a logout end gets 15 s plus the login's removal time, not 30 s** (see "D24 at the last logout"). Measured from 15.2 to 29.5 s over six runs. |
| M4-3 | **A login can stay `closing` for 90 s.** After `loginctl terminate-session`, COSMIC's `cosmic-settings-daemon` sometimes ignored SIGTERM until the session scope's 90 s stop timeout (seen in several runs, with lingering on and off; `settle_logins` waits these out). Until then the login still counts, so the user manager is not stopped. |
| M4-4 | **logind can keep an emptied login in `closing` indefinitely.** Twice (runs 2 and 10) the SSH login that created the `observer` account stayed `closing` after its leader process and scope were gone: 7 minutes in run 2, the rest of the run in run 10. It still counts as a login, so the user manager is never stopped at the "last" logout. The harness now waits for `closing` logins before a lingering-off logout (`settle_logins`). After 30 s it terminates one with no leader process and no scope, which touches no process; it never touches an active login. Once the leftover was gone, the user manager stopped 10 s later. For the product: lingering off does not guarantee that the user manager stops at the user's last logout. |
| M4-5 | **The worker's own watch usually wins.** The service's watcher and the worker's both see `closing` within milliseconds; in run 12 the worker's own watcher started the end in 8.4, 8.6 and 8.7a (the service's did in other runs). Both paths run the same idempotent end procedure. |

**Carried forward:**
1. **D24 at the last logout** (above): resolved by D35 (option 1).
2. **"Stop service" is allowed to any human at a login**, not only to the controller of every session it ends.
   Whether it should need control of each session is a product decision.
3. **Delivery was one attempt per outbox row** in check 8. Check 9 adds the durable outbox and expiry lookup.
   See [the check 9 harness notes](check9/README.md) for the local suite and VM evidence to collect.
4. **`_logout_acked` and the `controller_unknown` fence are in memory**: a restarted service re-sends `logout`
   (ignored while ending) and re-learns the controller from the worker at adoption.
5. **A literal `ExecStop=`** (see the design choices) is untested.
6. **Controller notification** is an app.db row; nothing shows it to the previous controller yet.
7. **One global control lock**: a stalled `stop` on one session (up to 35 s) delays the service watcher's decision
   for others; each worker's own watch is unaffected. The product should lock per session.
8. **The shutdown probe** (`systemctl is-system-running`, up to 2 × 1 s) runs at the start of every logout end; a
   shutdown that begins just after it is still recorded `logout`. A cheap early signal (logind's
   `PrepareForShutdown`) should replace it (also M3 carry-forward 9).
9. **The service's backstop reads wall-clock times** from the journal (`logout_observed.detected_at`). The worker's
   own budget is monotonic, and a responsive worker's report decides. A wall-clock step can still move the backstop
   for a silent worker.
10. **Takeover's `logout_timeout`** is also written for a worker that crashed during its logout end before the
    budget ran out; D24 has no separate reason for that.
11. **Fenced workers are not supervised** (Codex pass 7, which classes it as blocking). A worker whose adoption failed
    is never stopped by the logout backstop. It still enforces its own budget unless it is wedged. Fix together with
    M3's N2 (retry fences, with identity checks before any stop).
12. **"Stop service" overlapping a logout** (Codex pass 7, which classes it as blocking). The drain holds the monitor
    lock for up to about 65 s, so the supervisor cannot act meanwhile. That matters only for a worker that ignores its
    own budget. Fix with M3's drain concurrency item (parallel, non-blocking drain).

## M5 results: durability, check 9 (2026-12-04 to 2026-12-10)

### Verdict: **check 9: all 9 sub-checks pass their harness assertions on the `25fa6ce` packages (0.0.5), scored against D36 for 9.9. Codex review 4 held full sign-off on three evidence gaps: 9.7 commit order, 9.8 cut overlap and 9.9's halt race through the service (carry-forward 1, 4 and 6). The maintainer accepted all three as known limits of proof 0B (2026-12-12), so check 9 passes. Checks 7 (18 of 18) and 8 (13 of 13) pass again on the M5 code.**

- Packages `clipper` and `clipper-runtime` 0.0.5, built from `25fa6ce` (hashes in each run's
  `package-sha256.txt`). Every run starts from snapshot `m1-notoolchain`. SQLite 3.53.1. Both writers use
  `journal_mode=wal`, `synchronous=FULL` ([`writer-settings.json`](evidence/m5-run8-9.8/writer-settings.json)).
- The passing results come from three runs on the same debs:
  - 9.1–9.7: [`m5-run4`](evidence/m5-run4). This run's 9.8 failed and its 9.9 was cut off when the session ended.
  - 9.8: [`m5-run8-9.8`](evidence/m5-run8-9.8), with the request marker moved after the send (Codex review 4).
  - 9.9: [`m5-run6`](evidence/m5-run6).

  The harness fixes made after run 4 change only 9.8's load, the sync before power cuts and the ledger parser, so
  run 4's 9.1–9.7 results still stand (confirmed by Codex review 4).
- Driver: [`check9/run-check9.sh`](check9/run-check9.sh). Recovery verifier: [`check9/invariants.py`](check9/invariants.py).
  9.1 boundary checker: [`check9/boundaries9.py`](check9/boundaries9.py). Load generator: [`check9/load9.py`](check9/load9.py).
  Guest probe: [`check9/probe9.py`](check9/probe9.py). Engine probe: [`check9/halt/`](check9/halt). Harness notes,
  per-check evidence list and carry-forward: [`check9/README.md`](check9/README.md).
- Earlier runs, kept:
  - [`m5-run1`](evidence/m5-run1): old debs, before harness round 3. 9.1–9.6 and 9.8 passed. 9.7 and 9.9 failed on
    harness bugs: `os.pidfd_open` is missing from the standalone CPython, and a non-JSON log line broke parsing.
  - [`m5-run2`](evidence/m5-run2): 8 of 9 passed. 9.7 failed because the test mount's root was root-owned, so the
    filler got `EACCES` instead of ENOSPC. Codex review 3 read this run.
  - [`m5-run3-9.7`](evidence/m5-run3-9.7): 9.7 alone, passed.
  - [`m5-run5-aborted`](evidence/m5-run5-aborted): aborted after the first cut by harness bug 2 (finding M5-2).
  - [`m5-run7-9.8`](evidence/m5-run7-9.8): 9.8 alone, passed (0 of 30 failed; 2,937 prepares, 2,913 approvals) with
    the earlier marker, which Codex review 4 found was written before the CLI's version preflight.

| # | What was shown | Key evidence |
|---|---|---|
| 9.1 | All 12 named boundaries, each killed with `SIGKILL` once: 6 in the gateway and 6 in the worker, from outbox commit through takeover terminal. For the 8 command-chain boundaries, the checker identifies the command that fired the hook. It checks that command's receipt, event sequence, order status and outbox state at the kill. It also checks that the **whole** committed journal prefix survives recovery, not only the target's rows (`journal_prefix_preserved`). The 2 terminal boundaries check for exactly one terminal and seal, unchanged by repair. The 2 publish boundaries check that the sealed journal and the published prefix are unchanged across the kill. Every case checks that recovery leaves no duplicate dispatch, fill or cancel. Gateway kills never acknowledged the target approval. Kills before the worker's receipt commit replied with no receipt. | `boundaries.txt`, `9.1-*/boundary-verdict.json`, `fired.json`, `verdict.json` |
| 9.2 | Gateway killed at `gw_after_receipt_reply`, then restarted after the dispatch TTL. With the worker live, and again after takeover, the row ends `receipted` by lookup, with exactly one delivery attempt and never `expired_undelivered`. A control ID with no receipt ends `expired_undelivered` with zero attempts. | `9.2-*/recovered.json` |
| 9.3 | Same command ID, changed digest, sent on the private worker socket: `conflict`, `journaled: true`. One `command_conflict` event; the original command and order are unchanged. A wrong generation gets `generation_mismatch`, and a non-controller login gets `not_controller_login`. A replay after the seal also gets `conflict`. | `9.3-conflict/conflict-reply.json`, `sealed-conflict.json` |
| 9.4 | Strategy fills with the gateway down; the worker ends while offline. The sealed offline snapshot is the oracle. All **297** offline journal events are in the recovered journal and appear once, in order, in the native published feed (5 pages). | `9.4-outage/ended-offline.json`, `feed-recovered-after-*.json` |
| 9.5 | Both crash paths, `wk_after_terminal_commit` and `gw_after_takeover_terminal`, leave a sealed journal with a stale `app.db`. Two gateway restarts follow. There is one terminal and one seal, and the copied head matches. `app.db` status and timestamps are unchanged by the second repair. | `9.5-*/` |
| 9.6 | On a real sealed journal with a filled order, INSERT, UPDATE and DELETE on all ten ledger tables, `seal` included: all 30 abort with `journal sealed` (`SQLITE_CONSTRAINT_TRIGGER`). | `9.6-seal/seal-attempts.json` |
| 9.7 | 2 GB data filesystem filled while the worker commits, in two layouts: the data directory on its own disk, and the state directory on the same disk. In both, the 8 MiB reserve is used and the worker seals `stopped` / `storage_full`. A session-list timeline sampled through the pressure shows the seal before the first `ended`. In the shared layout, a prepare gets a handled, retryable `503 storage_failure`, then `200` once space is freed. | `9.7-*/pressure-timeline.jsonl`, `recovered.json`, `prepare-*-pressure.json` |
| 9.8 | 30 hard power-offs (`virsh destroy`) at random 3–15 s into sustained approvals and strategy fills. In all 30, the host ledger's last frame was a write request (25 approve, 5 prepare) fully written to the service socket with no reply (80% required). In 21 of the 25 approve cuts, the in-flight approval had already reached app.db's outbox (recovered `receipted` or `expired_undelivered`); 4 recovered still `pending`. After each reboot, every host-acknowledged prepare (5,084) and approval with receipt (5,059) is in the recovered databases. Takeover writes `interrupted` / `reboot` and strategy fills are present. `integrity_check` is `ok` on `app.db` and every journal. | `9.8-activity-summary.json`, `9.8-iteration-*/verdict.json`, `integrity.json` |
| 9.9 | Three halt entry points: the MCP stdio tool, the grant-bearing CLI (`--as-mcp`), and the controller's own CLI halt. Each latches the halt. A pre-halt ID with no receipt becomes `expired_by_halt`; a queued submit is `withdrawn` (a replay gets the same withdrawn receipt). A working order still fills while halted, and a controller cancel is accepted. Re-enable from a non-controller login is refused (`403 not_controller`), and a withdrawn ID stays withdrawn after re-enable. Both grant paths check scope denial. The engine probe, run separately on NautilusTrader's paper `LiveNode`, passes (a)–(d) and records (e) under D36. (a) `on_stop` is not called at halt, and working orders fill. (b) A delayed submit is `withdrawn_by_halt`. (c) The halt-versus-dispatch race resolves consistently: 240 iterations, 116 dispatched then filled, 124 withdrawn, 0 inconsistent. (d) Strategy gating and controller actions behave as specified. (e) Upstream `HALTED` cannot be set from Python on rc9; per the pinned Rust source, a submit is `OrderDenied` and a modify is `OrderModifyDenied` (`TRADING_HALTED`), while cancels bypass risk. A lifecycle stop is the positive control: `on_stop` is called once. | `9.9-mcp-stdio/`, `9.9-mcp-cli/`, `9.9-human-cli/`, `9.9-engine/engine-halt.json` |

### Independent review (Codex, four passes)

Each pass got the spec, the code, the harness and the raw evidence. Prompts and outputs are in
`~/vms/clipper-0b/reviews/codex-review-m5-review{1,2,3,4}*.md`.

| Pass | Outcome |
|---|---|
| 1 (code) | Blocking product defects. (1) A refused cancel against a queued submit could later execute under the same ID. (2) The disk-full recovery path could hang with no terminal or `finalization_pending`. (3) A changed-digest replay returned `session_ending` during the exit grace period, not `conflict`. (4) A stale adoption could overwrite `ended` with `running`. (5) Storage reasons could override `reboot` or `logout_timeout`. (6) 8.3's foreign-submit probe was bypassed by the new generation check. (7) MCP halt had no service path. Fixed in `cb25310`; the 8.3 probe now passes the generation. |
| 2 (code + harness) | Two product items left. (1) The MCP stdio tool could escape its grant through an unescaped session ID, or fall back to the adapter's human login when the grant file vanished. (2) A persisted logout could still lose to `storage_full`. Fixed in `25fa6ce`. Harness gaps found in 9.1, 9.7 (expected a 500 where the product's handled 503 is correct), 9.8 and 9.9 (the stdio tool and controller halt were never invoked). All were addressed in harness round 3. |
| 3 (run 2 evidence) | No product defects. 9.2, 9.3, 9.5 and 9.6 meet their criteria. It held full sign-off on five evidence gaps: 9.1 checked only the target's event prefix; 9.4 had no offline oracle; 9.7 cannot rule out a terminal claim made between `COMMIT` and the follow-up read; 9.8's activity proxy could pass with idle writers; 9.9's race ran only in the engine probe. **Since then:** 9.1 checks the whole committed prefix, 9.4 uses the sealed offline snapshot as its oracle, and 9.8 requires a request outstanding at the cut. The 9.7 and 9.9 gaps are carried forward (below). |
| 4 (final harness, runs 4–7, checks 7/8 regression) | No product defects. 9.1–9.6 meet their criteria; the 9.1 and 9.4 gaps are closed, and run 4 still stands for 9.1–9.7 after the later fixes. Checks 7 and 8 stand; the check 7 harness fixes weaken no criterion. Holds full sign-off on 9.7 commit order, 9.9's service-path race and 9.8 cut overlap: the `sending` marker preceded the CLI's read-only version preflight, and failed requests reached only stderr, so a cut could count before any write was sent. Asked for the M5-2, M5-4 and M5-5 wording and carry-forward 3 corrections (made). **Since then:** run 8 with the marker after the send. Not reviewed again. |

### Findings (M5)

| ID | Finding |
|---|---|
| M5-1 | **The engine's native latency queue cannot be withdrawn.** With sandbox latency at 250 ms, a submit already in the native queue at halt reaches `ACCEPTED` and fills. The Rust source shows the same even with upstream `HALTED` set. The withdrawable queue must therefore live in Clipper, before engine dispatch (D36). |
| M5-2 | **Harness setup must be flushed before a power cut.** In run 5, the first cut came 11 s after the observer was provisioned, and SSH as the observer then timed out ([log](evidence/m5-run5-aborted/check9-run.log)). On the guest, its `authorized_keys` was a 0-byte file, which fits ext4 delayed allocation of an unsynced write; that inspection was not saved as evidence. Each power case now runs `sync` first. The load starts after that, so the product's durability still rests on its own fsyncs. |
| M5-3 | **A summary line hid every 9.8 iteration failure in runs 4 and 6.** `invariants.py` read `sequence` from the request markers added for the activity measure, so every 9.8 verdict failed with `invalid evidence` before it compared anything. The result line printed only the activity count. The parser is fixed, and the line now reports failed iterations too. Replayed offline, all 30 of run 6's verdicts pass with the fix. Run 7 is the clean VM result. |
| M5-4 | **Cuts that miss a request likely come from the client's pacing, not the system.** In run 4, all 7 cuts without an outstanding request followed an `approved` frame, which is consistent with the load's 10 ms pause after each reply; the evidence cannot time the cuts to that window. With no pause, run 7 had 30 of 30. |
| M5-5 | **Logs are not durable.** In run 2, `worker.log` held a run of NUL bytes after a power cut: an unsynced append. No check 9 assertion relies on the logs (check 7 does read worker logs). |

**Carried forward** (details in [the harness notes](check9/README.md#review-carry-forward)):
Items 1, 4 and 6 held full sign-off of 9.7, 9.9 and 9.8 (Codex review 4). The maintainer **accepted them as known
limits** of proof 0B (2026-12-12): what they leave unshown rests on code properties (the terminal commit order in
`write_terminal`, the worker's dispatch lock against halt) and on SQLite's `synchronous=FULL`, not on proof 0B evidence.
The rest are non-blocking.

1. **Known limit (accepted). 9.7 commit order** is checked from outside the worker. A terminal claim made between `COMMIT` starting and the
   follow-up journal read cannot be told apart, because `terminal.t` is assigned before `COMMIT`. The ordering is a
   code property of `write_terminal`.
2. **9.7 `finalization_pending`** was never reached: both layouts sealed using the reserve.
3. **9.7**: under shared-disk pressure, `GET /v1/sessions` returned `500 service_io_error` three times in run 3 and twice in run 4.
   Only the write path's handled 503 is asserted.
4. **Known limit (accepted). 9.9 race through the service's halt entry point** is untested. The service cases stage the receipt before
   halting; the race is shown only in the engine probe.
5. **9.9 `expired_by_halt`** for an ID the worker never saw exists only in `app.db`. A same-UID caller on the private
   worker socket could replay it after re-enable and before its TTL. The gateway never retries it.
6. **Known limit (accepted). 9.8's activity measure** shows a native request outstanding at the cut, not an fsync in flight. Run 8 tightened it: the
   marker is written once the write request is on the service socket (it was written before the CLI's version
   preflight), and an unacknowledged request writes `request_closed`. Run 7 (30 of 30 under the old marker) is kept.
   This narrows the gap but does not show a commit in progress at the cut; no Codex pass has read run 8.
7. **9.2**: the checker could also compare the looked-up receipt's event ID with the pre-restart snapshot (Codex
   review 3).
8. **Regression, checks 7 and 8 on 0.0.5** (2026-12-10). Check 8: 13 of 13 on the first run
   ([`m5-regress-check8`](evidence/m5-regress-check8)). Check 7: 18 of 18 ([`m5-regress-check7`](evidence/m5-regress-check7))
   after three harness fixes. All three come from M4's changes, not M5's: check 7 had last run on 0.0.3.
   - It started sessions from one-shot SSH commands. Each is its own login, and under M4's controller model it ends
     the session as soon as the command returns (`controller_logout`, 0.28 s later). That broke 14 of 18:
     [`m5-regress-check7-sshcontroller`](evidence/m5-regress-check7-sshcontroller). Session start, launch and end
     now run in the seat0 graphical login through `systemd-run` with its display variables, as in 8.0.
   - It passed a bare duration where the worker now takes a JSON config (M4), so its hand-started workers crashed
     before the lease checks (7.6b, 7.6d). They now pass `{}`.
   - After 7.8's reboot no graphical login was left to control 7.8b's session. The harness logs in at the greeter
     again. Kept run: [`m5-regress-check7-run2`](evidence/m5-regress-check7-run2), 15 of 18.

## Maintainer answers (2026-12-01)

1. **Guest OS: Pop!_OS 24.04** from System76's ISO, for the closest match to the reference. If the
   installer can't be scripted, the maintainer does the one-time install in `virt-manager`; the steps are
   recorded.
2. **Independent security review of check 6: a fresh Claude reviewer.** It is given the code, the spec and
   the raw evidence only, not this README's conclusions or verdicts.
3. **Reference confirmation: yes.** If a check-6 webview result may depend on the WebKitGTK version, the
   maintainer runs a one-time install of the packages on the workstation (needs `sudo`) for the webview
   checks only. Until then that result is reported from the guest, marked *pending reference confirmation*.
