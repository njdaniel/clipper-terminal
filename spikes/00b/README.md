# Phase 0 · proof 0B: packages, channels, lifecycle and durability (plan)

**Status:** plan approved 2026-12-01 (D31). **M0 complete**; M1 next.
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
| 7.8 | Reboot the guest with a session running | Next start takes over and records `interrupted` |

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
| WebKitGTK 4.1 | **2.52.6** | **2.52.3** | guest newer; check 6 webview results get workstation confirmation (answer 3) |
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

## Maintainer answers (2026-12-01)

1. **Guest OS: Pop!_OS 24.04** from System76's ISO, for the closest match to the reference. If the
   installer can't be scripted, the maintainer does the one-time install in `virt-manager`; the steps are
   recorded.
2. **Independent security review of check 6: a fresh Claude reviewer.** It is given the code, the spec and
   the raw evidence only, not this README's conclusions or verdicts.
3. **Reference confirmation: yes.** If a check-6 webview result may depend on the WebKitGTK version, the
   maintainer runs a one-time install of the packages on the workstation (needs `sudo`) for the webview
   checks only. Until then that result is reported from the guest, marked *pending reference confirmation*.
