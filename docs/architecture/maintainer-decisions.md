# Maintainer decisions on the alpha architecture review

**Date:** 2026-11-25
**Tracking:** issue #1, PR #2
**Decided by:** the maintainer for Whalesback Systems LLC

These answer the six open questions in
[`claude-review.md`](claude-review.md#unresolved-questions-for-the-maintainer).
They were inputs to reconciliation, which has since been applied to the
proposal documents (revisions 2 and 3). The decisions themselves are unchanged.
Where a consequence was worded too strongly, it is corrected inline and marked
*Corrected after the Codex review*.

## D1. Paper trading in alpha is session-scoped, and there is no live trading

**Decision:** alpha paper trading is session-scoped. A session ends when its
worker stops for any reason, including a crash, reboot or upgrade. Alpha has
no live trading: no real-money order routing, and no execution adapter able to
reach a real account. Persistence that lets a session resume after a restart
is wanted later, not in alpha.

**Required in alpha: trade logging.** Every paper session keeps a durable
journal that survives the worker exiting. The journal records:

- commands and approvals, with actor, reason and policy revision
- order submissions, acceptances, rejections, modifications and cancellations
- fills, with price, quantity, fees and the timestamp of the data that drove them
- account cash and positions after each change
- how the session started and ended (stopped by the user, emergency stop, worker crash, feed failure)

The journal is the session's ledger of record. It can be exported, and it
stays readable after the session ends. A worker that dies mid-session leaves
the session marked *interrupted* with its log intact. A new session starts only
when the user asks for one; Clipper never resets funds silently.

**Deferred:** resuming a session after a restart. The review's option B
(replaying recorded data and commands) and option C (adding a state snapshot to
the Nautilus sandbox upstream) are the candidates. The alpha journal schema
must keep this possible, which means recording a command ID and data timestamp
for every event.

**Interpretation to confirm:** "no live trading" is read here as *no
real-money execution*. Paper sessions driven by a live market-data feed remain
in scope for Alpha-P, after paper sessions driven by replayed data (see D4 and
D5).

## D2. Strong AI authorization is a future requirement, not an alpha one

**Decision:** issue #1's acceptance criterion is reworded. In alpha, approvals
guard against agent *mistakes*. They do not hold against a same-user agent that
has shell access. Future releases must support approvals that such an agent
cannot produce.

**Alpha:**
- Order-changing actions from AI still need explicit human approval in the
  Clipper UI or CLI.
- The server refuses approval and policy routes for the MCP token.
- Each approval is bound to a hash of the exact intent.
  *Corrected after the Codex review:* the approval envelope is versioned now,
  with an explicit evidence type, so a future WebAuthn evidence type can be
  added without changing the intent binding. The exact future API is left
  open, and a protected verifier and confirmation display are still required
  (ADR-007).
- The docs publish the local threat model. Same-user agents can read Clipper's
  files, its API token and the data-provider keys.
- The audit journal is hash-chained.
  *Corrected after the Codex review:* this is a local integrity check. It
  detects corruption, edits to individual rows and truncation relative to the
  recorded head. It does **not** detect a consistent rewrite by a process that
  can write both stores (ADR-015).

**Future (required before real-money trading, Clipper Cloud, or running
strategies from unknown sources):**
- Approvals require proof of human presence that an agent cannot produce, for
  example WebAuthn with user verification over the intent hash.
- Credentials are isolated from agents.

**Machine note:** the reference user is in the `docker` group (see D6), and
access to the Docker socket is root-equivalent. Running Clipper as a separate
OS user would not keep a same-user agent out on this machine. That is one more
reason to prefer human-presence proof over OS user separation in the future.

## D3. Licensing: AGPL core, dual-licensing rights kept, CLA before the first outside contribution

**Decision:**
- The self-hosted core stays open source under AGPL-3.0-or-later.
- Clipper Cloud may be proprietary.
- Whalesback Systems LLC keeps the ability to dual-license Clipper Terminal.
- A Contributor License Agreement is required before the first external
  contribution is accepted.
- **The CLA text must go through legal review before it is adopted.** Until
  then, no external contribution is merged.

**Consequences:**
- `CONTRIBUTING.md` now states the CLA requirement and the merge hold.
- Counsel should confirm that the CLA grants Whalesback Systems LLC enough
  rights to relicense or sublicense contributions, covers contributions made
  for an employer (a corporate CLA), and is compatible with the existing DCO
  sign-off.
- Possible starting points to hand counsel: Apache-style individual and
  corporate CLAs, and the Harmony agreements. These are suggestions, not
  recommendations.
- Choosing CLA signing tooling, such as a GitHub CLA bot, is part of adoption.
- Third-party code keeps its own licenses (NautilusTrader under LGPL-3.0,
  Lightweight Charts under Apache-2.0, and the rest). Dual-licensing covers
  only code Whalesback Systems LLC owns or has been granted rights to.
  Proprietary distribution still has to comply with every dependency's terms.

## D4. Phasing: research first with MCP established first, then paper

**Decision:** split alpha into **Alpha-R** (research), then **Alpha-P** (paper).
In Alpha-R, the MCP interface comes first.

**Alpha-R order:**
1. Foundation: locked dependencies, CI, domain DTOs, application services and
   the engine spike.
2. **MCP vertical slice:** import a synthetic or user-supplied dataset, check
   its coverage, run a backtest as a job, poll its status, fetch the results
   and the trade log. Everything goes through the application services, from
   Claude Code and Codex, with no web UI required.
3. CLI on the same services.
4. Web UI against the same services: chart, results and trade markers.

**Alpha-P order:**
1. Paper sessions driven by replayed data: approvals, journal, stop, cancel,
   emergency stop, plus MCP tools to prepare orders and view state.
2. A live-feed paper session with one provider (see D5).

The MCP tool contracts are therefore the first public interface to stabilize.
The web UI must not need any application capability that MCP lacks, except
human approval.

## D5. Data: no budget yet; Databento is the leading paid candidate, and free options must work

**Decision:** no data budget is set. Databento is the leading paid candidate.
Its adapter exists in both Nautilus release lines. Free options must be
first-class, so Clipper is usable without paying for data.

**Consequences:**
- Synthetic fixtures and user-supplied CSV or Parquet import are the free path
  and the default for CI. Alpha-R must be fully usable with them.
- Alpha-P's first paper mode uses replayed catalog data, so it needs no paid
  feed either.
- The provider spike compares Databento (historical and live US equities,
  current pricing, any new-account credit, licence terms for local use and for
  *recording* a live stream, which D1's future resume needs) against free or
  low-cost sources.
- Every source is checked against its terms of service before adoption.
  Sources that forbid automated access or redistribution are excluded, and so
  is scraping unofficial endpoints.
- Nothing ships with provider credentials or licensed data, and CI never uses
  paid keys.
- A data budget is set after the spike reports actual costs.

## D6. The reference machine is the maintainer's workstation

Recorded from the machine on 2026-11-25:

| Item | Value |
|---|---|
| OS | Pop!_OS 24.04 LTS, kernel 7.0.11, x86-64 |
| glibc | 2.39 (meets the `manylinux_2_34` floor of the Nautilus v2 wheels) |
| CPU / RAM | AMD Ryzen 7 7700X (8 cores, 16 threads), 61 GiB |
| GPU | NVIDIA RTX 4090, proprietary driver 580.159.03 (added 2026-11-25 for the desktop review) |
| Storage | Local NVMe SSDs |
| Desktop | COSMIC. The session reports Wayland, with XWayland on `DISPLAY=:1`; the maintainer runs applications under X11. |
| Init | systemd user session available, so `systemd-run --user` workers are possible |
| Python | System 3.12.3. The project uses a uv-managed CPython 3.13, which is not installed yet. |
| Node | 24.18.0 through nvm |
| Isolation tools | bubblewrap 0.11.0, Docker 29.6.1 |
| Privileges | User is in `sudo` and `docker` (see D2) |

**Consequences:**
- Performance targets are measured on this machine.
- Headed browser and Playwright tests run against the X11/XWayland display.
  CI runs headless on Ubuntu 24.04.
- The browser UI does not depend on the display server. Nothing in alpha may
  require Wayland-only or X11-only APIs.

## Reconciliation list (historical; applied in revisions 2 and 3)

These were the tasks for the draft author, and they have been carried out. The
current state is in the ADR file. P1–P8 were decided in D13–D21. Anything still
open is listed in the ADR file under "Open items".

- **ADR-002:** v2 line, exact RC pin, CPython 3.13 (review P0-1; no
  maintainer objection was raised).
- **ADR-007:** split into an alpha form and a future form, per D2.
- **ADR-008:** session-scoped paper trading, the journal as ledger of record,
  resume deferred, and Nautilus cache database backing forbidden for sandbox
  accounts (D1, review P0-2 and P1-3).
- **ADR-010:** "trusted" means a workspace file at a hash the human
  acknowledged; OS sandboxing is deferred (review P1-2).
- **ADR-011:** add the dual-licensing goal and the CLA gate, and add ADR-014
  for contributor licensing (D3).
- **ADR-012:** free data path first, Databento as candidate, budget after the
  spike (D5).
- **Implementation plan:** Alpha-R (MCP first), then Alpha-P (replay, then
  live feed); the dependency pin table; red-team and kill-test gates. Drop the
  3–5 week figure until the Phase 1 spike reports (D4, review P1-6).
- **Overview:** reference machine (D6), local threat model (D2), and
  trade-log requirements (D1).

## Follow-up decisions from the second review (2026-11-25)

These answer the questions in
[`claude-review-2.md`](claude-review-2.md#questions-for-the-maintainer).

### D7. XWayland is the default display mode on Linux

**Decision:** approved. Clipper runs under XWayland (`GDK_BACKEND=x11`) by
default, so detached windows can be placed and restored. Native Wayland stays
a tested secondary mode.

**Consequence:** under X11, any same-user program can read the screen and
inject input into Clipper's windows. This is accepted for alpha under D2 and
ADR-015. Future approvals must rely on proof of human presence.
*Corrected after the Codex review:* whether that holds under either display
mode is unverified, and depends on a protected verifier and confirmation
display (ADR-007).

### D8. MCP is the primary AI control interface

**Decision:** AI agents control Clipper through MCP tools. Driving the UI by
input injection, screenshots or computer use is not a supported control path.

**Consequences:**
- Every capability an agent needs is exposed as an MCP tool. The one exception
  is human approval, which stays out of MCP.
- Tool documentation and host setup guides tell agents to use MCP and not to
  automate the UI.
- In alpha this is a policy and design rule, not an enforced boundary: under
  X11 (D7), Clipper cannot technically prevent UI automation.

### D9. No in-app code editor in alpha

**Decision:** Monaco is removed from alpha. Strategies are workspace files
edited with the user's or agent's own tools. The UI shows the source read-only,
with its hash.

### D10. Phase 0 may evaluate Tauri 3 with the CEF runtime

**Decision:** if WebKitGTK fails the chart targets on the reference GPU, Phase 0
may evaluate Tauri 3 with the CEF (Chromium) runtime.

**Consequence:** evaluating it is allowed. Adopting it is not decided: it
would mean taking on an alpha dependency, and it needs an amendment to
ADR-017 after the evidence is reviewed.

### D11. Alpha-R ships as a `.deb` only

**Decision:** Alpha-R packaging is a single `.deb` for the reference platform.
AppImage and Flatpak are deferred.

### D12. Codex reviews the reconciled design

**Decision:** Codex performs the independent review of the reconciled
documents. Claude wrote them, so Claude's reviews are not independent of that
text. The review is written to `docs/architecture/codex-review.md`.

## Decisions on the Codex review questions (2026-11-25)

These answer pending items P1–P8 in the ADR file, and settle the open
reference to an external orchestration product.

### D13 (P1). D1 stands: the paper-only artifact gate is not relaxed

**Decision:** D1 is not amended. Paper trading comes first, so alpha ships a
**simulation-only NautilusTrader build**: built from the exact upstream tag,
with only the sandbox and Databento adapters, and with no execution factory
that can reach a real account. If Phase 0 shows the restricted build is not
feasible, the evidence comes back to the maintainer. Relaxing D1 is not a
fallback.

### D14 (P2). Execution timing and fixtures

**Decision:**
- `after_watermark` is the default: an order fills on the first eligible
  matching event after the decision's data watermark.
- `signal_close` is available only as an explicitly named, labelled option.
- The fee schedule is a configurable, versioned broker specification. Fixture
  values come from a published broker schedule.
- Cost basis is FIFO.
- Splits fail closed.

### D15 (P3). MCP can halt, not cancel

**Decision:** the MCP `paper:halt` grant only latches off new exposure and
stops the strategy. Cancel, flatten and re-enable are human-only. The human
grants and revokes `paper:halt` through the CLI.

### D16 (P4). Logout ends local paper sessions; upgrades wait

**Decision (alpha):**
- Logging out of the desktop session **ends the local paper session**.
- The end procedure **cancels open orders** and **preserves the history**: the
  journal is sealed with reason `logout`, stays readable, and can be exported.
- Package upgrades wait until all sessions have stopped. The service does not
  switch versions while a session is active.

**Later:** Clipper Cloud may run sessions independently of a desktop login.
That is out of scope for local alpha.

### D17 (P5). XWayland first; escalate on failure

**Decision:** XWayland is the priority display mode. If it fails the Phase 0
targets, **escalate to the maintainer** before trying alternatives.

**Consequence:** this narrows D10. Evaluating Tauri 3 with CEF, or relying on
native Wayland, happens only at the maintainer's direction after escalation,
not automatically.

### D18 (P6). Durability states and terminal records

**Decision:** approved as proposed.
- The UI shows three states, *received*, *venue response* and *filled*, and
  publishes each one only after its commit.
- On a clean end, the worker writes the terminal record. On interruption, the
  service writes it through fenced takeover.
- Either way there is one sealed ledger.

### D19 (P7). Market-data retention

**Decision:** approved as proposed.
- The journal always records feed identity, sequence and timestamps.
- It stores the driving market data only where the provider licence allows,
  and flags it (`driving_data_retained=false`) otherwise.
- Exports follow the same rule.

### D20 (P8). Licensing workflow: approved with conditions

**Decision:**
- NautilusTrader stays **replaceable** by the recipient, through the tested
  engine-override path.
- Source is published **only as required by the applicable licences**. Legal
  review determines what each release must provide. Expected candidates are
  the source of the modified LGPL engine build and Clipper's AGPL corresponding
  source for conveyed builds.
- **Every release requires maintainer and legal review** before it ships.

### D21. No named orchestration product in alpha

**Decision:** the orchestration product that earlier drafts named is out of
alpha scope, and alpha documents do not name it. They use the generic term
**"external AI orchestration tools"**: Clipper works with such tools only
through its public APIs and MCP, and never depends on one.

## Decisions on the Codex follow-up questions (2026-11-25)

These answer questions 1–3 of [`codex-review-2.md`](codex-review-2.md#6-remaining-open-questions-for-the-maintainer).
Questions 4 and 5 are still open. Revision 4 carries proposed defaults for
them, P9 and P10 in the ADR file.

### D22. Execution-timing enforcement: test both, prefer native support

**Decision:** Phase 0 tests two ways of enforcing `after_watermark` (D14):

- **(a) Native.** An upstream-supported rc9 configuration, constrained so that
  timers and end-of-feed drains cannot release orders against stale book
  state. If an upstream next-event settlement mode or hook can be added, that
  counts as native too.
- **(b) Clipper gate.** A narrow eligibility gate on the matching path: an
  order may match only against a book update derived from a new feed event for
  its own instrument.

**Native support is preferred.** Clipper adopts (b) only if (a) cannot pass
the counterexample suite. Proposing a native mode upstream is part of either
outcome.

### D23. Runtime versions install side by side

**Decision:** each release's runtime (CPython, engine, service code) installs
**side by side** with earlier ones, as a separately versioned package. A newer
runtime activates only once no paper session or job is using the old one. Old
runtimes are removed only by an explicit cleanup that checks they are unused.
This replaces "one package with versioned directories": Codex showed dpkg
deletes the old version's files from that layout during upgrade.

### D24. Logout timeout, supervised shutdown, and one controller per session

**Logout:**
- When a session's controlling login ends, the worker gets a **30-second
  graceful end**: halt the strategy, cancel open orders, record the outcomes,
  write the terminal record (`logout`) and seal the journal.
- If that runs past 30 s, a **supervised shutdown** stops the worker. It
  **preserves the history** and marks the session `interrupted` (reason
  `logout_timeout`), with whatever was committed.

**Multiple logins:**
- Multiple windows, including windows in different logins of the same user,
  may view a paper session.
- Each local paper session has **exactly one active controller**. Only the
  controller can issue human order-changing actions: approve, cancel, flatten,
  re-enable and stop.
- Control moves only by an **explicit control transfer**, which is recorded in
  the journal.
- The session's lifetime follows its **controller's** login. Logging out of a
  non-controlling login does not end the session.

### D25. Phase 0 fixture data, retention and export

**Decision:**
- Phase 0 uses **synthetic data**: OHLCV bars **plus bid/ask quotes**, with
  full **provenance** (generator, seed, version, declared corporate-action
  coverage).
- For all data, Clipper stores or exports market data **only when the licence
  allows**. Otherwise it records that the data was withheld and flags it
  (`driving_data_retained=false`, export field withheld).

### D26. Initial performance and memory targets

**Decision (initial targets, to be revisited after measurement):**
- **Chart interaction:** at least **30 FPS sustained**, with a **target of
  60 FPS**.
- ~~**Desktop memory:** under **1 GB**.~~ *Superseded by D27: no fixed
  memory cap.*
- **NautilusTrader memory** is measured **separately**, and its **peak usage
  is reported**. No limit is set yet.

*The earlier interpretation question about what "desktop" includes is moot
under D27.*

### D27. No fixed memory cap; require smooth operation and no leaks

**Decision (supersedes D26's 1 GB desktop limit):**
- There is **no fixed memory cap** for the desktop or the service.
- Clipper must **run smoothly**. D26's interaction target is unchanged: at
  least 30 FPS sustained, target 60.
- Clipper must **not leak memory**.
- NautilusTrader memory is still measured separately, and its peak is
  reported.

**How "no leaks" is tested.** These are initial criteria, adjustable after
Phase 0. Claude proposed the thresholds; the maintainer may change them.

- **Soak run.** A 2-hour scripted workload with two windows open. It pans and
  zooms, switches symbols and timeframes, opens and closes detached windows
  every 10 minutes, reconnects streams, and repeats fixture backtests.
  Memory (PSS) is sampled every 60 s for each process group: the shell, the
  webview processes, the service, and the NautilusTrader workers.
- **Steady state.** After a 15-minute warm-up, each group's memory must
  plateau. Growth over the rest of the run must stay under 5% of its
  post-warm-up level, and must not keep rising across repeated cycles.
- **Release.** Closing the detached windows and finishing the jobs must
  bring the shell, webview and service memory back to within 10% of the
  baseline taken before the cycle. No webview processes may be left
  orphaned.
- **Engine.** Twenty sequential fixture backtests in fresh workers must show
  no rise in per-run peak. A 2-hour replay-fed paper session must reach a
  plateau.
- **Reporting.** Peak and steady-state memory are reported for every group.

### D28. Architectural direction approved

**Decision (2026-11-25):** the maintainer approves the architectural direction
of revision 4, as amended by D27.

**What this approves:** the direction set out in the overview and ADR-001 to
ADR-020.

**What stays gated on Phase 0 evidence** (implementation plan, Epic 00E):
- accepting each ADR, or amending it;
- merging PR #2 and closing issue #1;
- creating the implementation backlog.

The numbered epics in the implementation plan (`fbcaf6a`) are the provisional
roadmap.

## Phase 0 rulings (issue #4)

### D29. Real-data exception for the F4 extension

**Decision:** a narrow exception to D25 for the F4 extension of proof 0A. The
Leviathan 2026-07-15 MES MBO development fixture may be read **locally**,
under these limits:

- stock PyPI `nautilus_trader==2.0.0rc9` only, with no engine changes;
- no data purchases and no Databento API calls;
- the STRAT-004 May lockbox (`glbx-mes-mbo-may2026`) is never opened;
- only aggregates are published: code, configuration, counts, unitless ratios
  and verdicts, the input's SHA-256, the contract and the date. No prices,
  sizes, timestamps, order IDs, tick-level data or charts.

*Approved before the 2026-11-27 run and first recorded in the
[spike README](../../spikes/00a/README.md); added here on 2026-12-01 so the
log stays complete.*

### D30. F4 ruling: Clipper size cap and conservative fill settings

**Decision (2026-12-01):** option 1 of the F4 ruling on issue #4. NautilusTrader
is **not** modified or forked. The evidence is in the spike README, in F4,
F4-real and stages A–C.

**Clipper rules, enforced by the gate** (ADR-013 mechanism (b)):
- **Size cap.** The gate releases an aggressive order for at most **3× the
  aggregate displayed size** of the opposite best level at release. It slices
  larger intents across later eligible events. On the real MES tape, 3× was
  exact on all 60 probes at L2 and L3, and 5× was not (stage C).
- **Pinned engine settings:** `liquidity_consumption=True` and
  `queue_position=True`. Consumption never over-fills the synthetic fixtures
  and made no difference on the real tape. Queue position is exact for
  passive orders at every level.
- **Trade ordering.** Trades are supplied ahead of the book updates they
  cause. For Databento MBO they come from an independent decoder, because the
  rc9 MBO decode drops them (F12).
- **Labelling.** Under these settings, partial fills that fall short of the
  displayed liquidity are reported as **conservative under-fills**, not as
  exact simulation.

**Upstream.** Clipper reports identity-blind liquidity consumption to
NautilusTrader with the synthetic fixtures. The maintainer reviews the draft
before it is filed.

**Proof 0A.** This ruling resolves the 0A escalation, and **0B may start**.
- Check 3 stays recorded as **FAIL** on `partial_fills`, as a known engine
  limitation. Nothing is relaxed, and D1 and D13 are unchanged. Under D30's
  settings, that fixture fills 100 of the documented 300 in both backtest and
  sandbox. It under-fills consistently instead of over-filling.
- **Backtest-to-paper partial-fill parity** is an open Alpha-R release gate.

**Known limits:**
- The evidence covers one contract-day, horizons of 5 s or less, and L2/L3
  data. On L1, decisions differ from truth and even 3× is not exact (28 of 30),
  so fill quantities from L1 data (including free sources under D5) are
  indicative only.
- The cap is revisited when more licensed data or longer horizons are tested.
- Recording the cap and settings in ADR-013 is part of Epic 00E (D28).
- F2, F9 and F10–F13 bind on the implementation (Epic 02), not on this ruling.

### D31. Proof 0B runs in a disposable VM

**Decision (2026-12-01):** proof 0B (issue #5) runs in a disposable libvirt/KVM
guest running **Pop!_OS 24.04**, not on the reference machine. Builds run in an
Ubuntu 22.04 container. Nothing is installed on the workstation. The plan is in
[`spikes/00b/README.md`](../../spikes/00b/README.md).

**Why:** checks 5–9 install packages, add a second login, log out, reboot, cut
power and fill disks. A guest with snapshots keeps all of that off the
maintainer's machine and makes each test repeatable.

**Limits and conditions:**
- Each check records the guest's OS, kernel, systemd, WebKitGTK and SQLite
  versions next to the reference values (§13).
- If a check-6 webview result may depend on the WebKitGTK version, the
  maintainer confirms it with a one-time install on the workstation. Until then
  it is reported as *pending reference confirmation*.
- GPU, display and memory stay on the reference machine in 0C.
- Check 6 gets an independent security review by a fresh Claude reviewer,
  given the code, spec and raw evidence only.

### D32. Build-provenance SBOMs are kept

**Decision (2026-12-01):** CycloneDX SBOMs shipped in wheel metadata
(`*.dist-info/sboms/`) stay in the runtime, even though they record the
directory each wheel was built in. That covers both the engine built for
Clipper and third-party wheels.

**Scope:** this is an explicit exception to "no leftover build paths" (check 5.2, ADR-017). It applies only
to build-provenance metadata that nothing reads at runtime. Any build path in code, interpreters, launchers,
`pyvenv.cfg`, sysconfig, `direct_url.json` or binaries Clipper builds is still a failure. The 0B verifier lists
the SBOMs as a named exception.

### D33. The webview origin is the shell's own `clipper://localhost`

**Decision (2026-12-01):** the webview loads its bundled content from the
shell's own `clipper://` protocol handler, so its origin is
**`clipper://localhost`** on Linux. It is not Tauri's default
`tauri://localhost`. Webview bearers and stream tickets are bound to that exact
origin.

**Why:** the overview's CSP design needs the shell to serve the bundled assets
itself, with a header that names the service's current port. A shell-owned
protocol is the way to do that. Proof 0B check 6 (issue #5, M2) showed the
following on WebKitGTK 2.52.6:
- HTTP and WebSocket requests carry a real `Origin: clipper://localhost`. It
  is not opaque, so the Rust-bridge fallback isn't needed.
- The CSP arrives with every response and is enforced. `connect-src` blocks
  other ports and the internet, including after a restart moves the port, so
  the fixed-port fallback isn't needed either.

**Spec change:** overview §4 ("Origin and Host") and the platform table say
`tauri://localhost`. Both change to `clipper://localhost` when the ADRs are
amended in Epic 00E (D28). The Windows origin is still to be determined.
Bearers still require the exact origin, Host is still validated, and CORS
still never uses a wildcard.

**Pending:** the result is confirmed on the reference machine's WebKitGTK
(2.52.3) under D31. If the origin there is opaque, this decision is reopened.

### D34. An orderly reboot ends a paper session through its stop procedure

**Decision (2026-12-02):** on an orderly reboot or shutdown the user manager
stops the worker unit with `SIGTERM`, and the worker runs its stop procedure.
Its **stop budget** is the earlier of the unit's `TimeoutStopSec` and the user
manager's own stop timeout, whose clock can start before the worker receives
`SIGTERM` (5 s on Ubuntu and Pop!_OS; see "Measured budget" below). If the
procedure completes within that budget, the session ends with the
worker's own clean terminal record, `stopped` with reason `system_shutdown`.
The next start only repairs `app.db`; there is nothing to take over. Only a
stop procedure that overruns the budget (and is `SIGKILL`ed), a worker crash
or a power loss leaves the session without a terminal record. The next start
then takes it over and records `interrupted`, with reason `reboot` when the
boot ID has changed.

**Why:** overview §4 said both that a reboot ends the session as `interrupted`
and that `SIGTERM` runs the stop procedure. On an orderly reboot systemd sends
`SIGTERM` first, so both cannot hold. Proof 0B check 7 (issue #5, M3) showed
the worker sealing a clean `stopped` about one second after `systemctl reboot`.
The amendment keeps §7's rule that only takeover writes `interrupted`, and
clean ends are written by the worker.

**Spec change** (applied when the ADRs are amended in Epic 00E, D28):
- §4 "How a session ends": *"A worker crash or a reboot ends it as
  `interrupted`"* becomes *"A worker crash or a power loss ends it as
  `interrupted`. An orderly reboot or shutdown runs the stop procedure: if it
  completes in time the session ends `stopped` (reason `system_shutdown`),
  otherwise it ends `interrupted` on the next start."*
- §4 "Reboot or power loss": becomes *"**Reboot.** An orderly reboot stops the
  worker with `SIGTERM`, which runs the stop procedure within its stop budget
  (the earlier of the unit's `TimeoutStopSec` and the user manager's stop
  timeout). A procedure that completes leaves the worker's clean
  terminal record; one that overruns is killed, and takeover on the next start
  records `interrupted` (reason `reboot`). **Power loss.** Takeover on the next
  start records `interrupted`. logind's shutdown delay inhibitors are short
  (`InhibitDelayMaxSec`), so Clipper still promises no orderly cancel on
  reboot: the stop procedure is best effort, bounded by the stop timeout."*
- §7 "Clean end": the worker's clean statuses include `stopped` with reason
  `system_shutdown`. (What the user manager stopping at the last logout writes
  stays D24's `logout`, tested by check 8.)

**Verified by:** proof 0B check 7.8 (the stop procedure completes) and 7.8o (it
overruns its budget), both on an orderly `systemctl reboot` of the test guest;
7.8b covers power loss with a hard reset.

**Measured budget (check 7, run 7):** on an orderly reboot the stop procedure
gets about **5 s**, not the unit's `TimeoutStopSec=30`. Ubuntu's (and Pop!_OS's)
`systemd` package ships `user@.service.d/timeout.conf` with
`TimeoutStopSec=5` for the user manager. The reference workstation has the same
file. When the system stops `user@<uid>.service`, it kills the user manager
and every process still in it after 5 s, before a unit's own timeout can fire.
The effective budget is the smaller of the two. D34's outcome is unchanged: an
overrun still ends `interrupted` on the next start. The same 5 s bound applies
whenever the user manager itself stops, which matters for D24's 30-second logout
drain at a last logout with lingering off. That is open for check 8.

### D35. At the last logout without lingering, the logout end gets what the user manager allows

**Decision (2026-12-04):** this amends D24. A logout end keeps its **30-second
budget** whenever the user manager outlives the logout: with lingering on, or
when the user keeps another login. At the user's **last logout with lingering
off**, the end is bounded by the user manager's own lifetime instead. That is
logind's `UserStopDelaySec` after the login is removed, plus the user manager's
stop timeout (10 s + 5 s on Ubuntu and Pop!_OS). The outcome past either bound is
D24's: the session ends `interrupted` with reason `logout_timeout`, with its
history kept. Clipper changes nothing system-wide, and it does not enable
lingering for the user.

**Why:** proof 0B check 8 (issue #5, M4, finding M4-2) measured the last-logout
end at 15.2 to 29.5 s over six runs (15 s plus the time COSMIC takes to remove
the login). A normal logout end took 0.6–0.77 s, so only a slow venue is
affected. The alternatives were rejected:
- enabling lingering while a paper session exists keeps a user manager running
  from boot;
- shipping `logind.conf.d` or `user@.service.d` drop-ins changes every user's
  logout and shutdown.

A logind inhibitor cannot help, because delay inhibitors cover shutdown and
sleep, not logout.

**Spec change** (applied when the ADRs are amended in Epic 00E, D28):
- §4 "Logout of the controller's login", step 2: *"with a 30-second budget"*
  becomes *"with a 30-second budget, or, at the user's last logout with lingering
  off, whatever the user manager's stop allows (about 15 s on Ubuntu and
  Pop!_OS)"*.
- §4, the `ExecStop` paragraph: add *"The user manager then kills the worker
  `UserStopDelaySec` plus its stop timeout after the last login is removed.
  An end that has not sealed by then is taken over as `interrupted` /
  `logout_timeout` on the next start."*
- ADR-016 and the implementation plan's logout item say "within 30 s". Both
  gain the same last-logout bound.
- Lingering off also does not guarantee that the user manager stops at the last
  logout. logind can keep an emptied login `closing` indefinitely (M4-4), so the
  session can outlive the logout. The worker's own budget still ends it within
  30 s of the observed logout.

**Verified by:** proof 0B checks 8.7a (a clean `logout` seal at the last logout
without lingering) and 8.5o (a stalled end there is killed with the user manager
before 30 s and taken over as `logout_timeout`).

### D36. MCP halt relies on the Clipper gate; upstream `HALTED` only where the engine exposes it

**Decision (2026-12-04):** this amends the MCP `paper:halt` rules in overview §7 ("Limits, stops and halt", D15).
- **The Clipper gate is the halt.** While halted, the gate refuses every
  strategy-originated submit, modify and cancel. That does not depend on the
  engine's trading state.
- **Upstream `HALTED`** is set as well **only where the pinned engine's Python API
  can set it**. NautilusTrader 2.0.0rc9's Python API cannot: it exposes the
  `TradingState` enum but no setter, and `RiskEngineConfig` has no such option.
  So on the current pin, halt is the Clipper gate alone.
- **The withdrawable latency queue is Clipper's own**, in front of the engine.
  The engine's sandbox latency model stays at zero for paper sessions. An order
  already in the engine's own latency queue cannot be withdrawn: rc9 accepted
  one even with `HALTED` set. The spec's "commands receipted but still in the
  sandbox latency queue" therefore means Clipper's queue.

**Why:** proof 0B check 9.9 (issue #5, M5) ran on the pinned engine build. The
gate's results all passed:
- `on_stop` was not invoked at halt;
- working orders stayed live and filled afterwards;
- a delayed submit was withdrawn as `withdrawn_by_halt`;
- 240 halt-versus-dispatch races each resolved to exactly one outcome.

A Rust probe against the same build showed what native `HALTED` does: it
denies submits and modifies, and lets cancels through. It would add defence in
depth only. The maintainer chose this option over:
- patching a setter into Clipper's engine build;
- waiting for upstream.

Asking upstream for a Python setter stays open as a later improvement.

**Spec change** (applied when the ADRs are amended in Epic 00E, D28):
- §7, "Upstream `HALTED`. It is set as well…" becomes *"Upstream `HALTED` is set as
  well where the pinned engine exposes it (not on 2.0.0rc9); the Clipper gate's
  refusal does not depend on it"*.
- §7, "The latch" becomes *"commands receipted but still in Clipper's dispatch
  queue (in front of the engine, whose own sandbox latency is zero), which are not
  yet working orders, are withdrawn"*.

### D37. Alpha charting adds RMI, VWAP, volume delta and basic drawings

**Decision (2026-12-22):** this amends the alpha chart scope (overview §"Charts",
Epic 07) and moves part of Epic 10 into alpha.
- **Indicators in alpha:** EMA and RSI (already in scope), plus **RMI** and
  **VWAP**. All are service-computed, so the chart and the agent see identical
  values. VWAP resets at a declared session anchor (regular-hours open by
  default), which depends on the Epic 03 calendar.
- **Volume delta in alpha.** True delta needs trade-level data (aggressor side,
  or trades classified against the bid/ask). Where only bars are available, the
  series is a bar-based estimate and is labelled as one; it never presents an
  estimate as measured delta. This commits alpha to at least one data path with
  trades or quotes (D5 provider check; D25 still governs Phase 0 fixtures).
- **Basic drawings in alpha:** trend line, horizontal line, ray and rectangle.
  They are stored in the service's workspace state, so they survive restarts
  and stay in step across docked and detached windows. This replaces "No
  drawing tools or editor in alpha"; the editor stays out of alpha.
- **Epic 10 keeps** further indicator families and further drawing tools.

**Why:** the maintainer wants the everyday TradingView set (indicators and
trendlines) available in alpha, after the side-by-side comparison of 12-22.

**Open:** which drawing plugin base to use (Lightweight Charts' plugin
examples include a trend line), and the volume-delta data source. Phase 0
proofs are unchanged; 0C's chart benchmarks should add an indicator load
closer to this set before results are final.

### D38. Tick-level data (trades and quotes) through NautilusTrader; Databento first

**Decision (2026-12-22):** this amends ADR-012 (data) and D5.
- **NautilusTrader for all of it.** The engine, backtests, sandbox paper
  sessions and the data catalog stay on NautilusTrader (D1, D13). Paper trading
  is Nautilus's sandbox simulating fills inside Clipper, not a broker's paper
  account; providers only supply market data.
- **Tick-level data is the standard** for paper sessions and short-horizon
  backtests: trades and top-of-book quotes, stored as Nautilus `TradeTick` and
  `QuoteTick` in the catalog. Fills then match real quote updates (ADR-013's
  `after_watermark` rule), and volume delta comes from classified trades (D37).
- **Bars stay** for charts and long backtests. Where ticks exist, bars are
  aggregated from them so a chart and the ticks agree; daily and minute bars
  from a provider remain valid on their own where no ticks are held.
- **First source: Databento**, through the existing Nautilus adapter. Its
  trades-with-best-bid-and-offer schema is the input the classification needs,
  and the new-account credit covers development on a few symbols. Interactive
  Brokers (Nautilus adapter) is the candidate for live data later. Sources
  without a Nautilus adapter (Alpaca) come in only through import.
- **Order-book depth (L2/L3) is not required.** D30 stands: fill quantities on
  top-of-book data are indicative only, and say so.

**Why:** the maintainer wants Nautilus throughout and tick-level data. The
provider check (`docs/architecture/data-provider-check.md`, 2026-12-22) found
Databento the best fit for trades with quotes per dollar, with a Nautilus
adapter.

**Consequences:**
- Size and cost grow: ticks are far larger than bars (Databento bills per GB;
  disk and backtest time grow too). The D5 budget decision still comes after
  real costs are measured.
- Licences: each dataset records its provider and licence, so exports are
  filtered (D25) and data is purged when a licence ends.
- Phase 0 is unchanged: synthetic fixtures (bars plus quotes, D25) remain the
  Phase 0 data. Real ticks start with Epic 03.

**Spec change:** ADR-012 is updated in the same change as this decision (at the
maintainer's request), rather than waiting for Epic 00E.

**Amendment (2026-12-22): strategies may use ticks too.** Strategies can
subscribe to trade and quote ticks as well as bars, through NautilusTrader's
own handlers, in backtests and paper sessions. This removes "tick-level
strategies" from the overview's out-of-scope list. ADR-013's matching rule is
unchanged: an order still fills only on a new feed event after the decision
watermark. Read tools gain tick access (`get_ticks`, `research:read`).


### D39. Binance public trades as development data

**Decision (2026-12-22):** the maintainer approved using Binance's free public
data (`data.binance.vision`) to develop tick handling while US-equity data
waits on a provider account (D38). Scope:
- **Development and testing only.** Crypto stays outside ADR-012's alpha
  scope; nothing here adds crypto as a product market.
- **Through NautilusTrader.** Trades are imported as `TradeTick` into a
  Parquet catalog and read back from it; bars and volume delta are built from
  the read-back ticks, which also exercises D38's catalog round trip and
  bars-from-ticks evidence on real data.
- **Exchange-flagged aggressor side.** Binance marks each trade's taker
  (`is_buyer_maker`), so delta needs no Lee–Ready inference; the classifier
  stays for feeds without a flag.
- **Licence:** CC BY-NC-SA 4.0 with Binance's terms (personal,
  non-commercial, attribution "Binance Vision"). Raw files, the catalog and
  derived bars stay outside the public repo; evidence holds counts, hashes and
  check results only. The UI badge and credit line name the source when it is
  shown.
- **No quotes.** Spot public data has trades and klines but no top-of-book
  history, so fills against real quotes still wait on D38's equity source.

### D40. Continue Clipper; reuse open-source terminals selectively

**Decision (2026-12-23):** the maintainer accepted the issue #17 recommendation
(`docs/architecture/terminal-evaluation.md` on `spike/17-terminal-eval`,
a7a514e): keep building Clipper on its current architecture. No candidate
(DegenView, Opentern, Sandchart, OpenCharts, or the nine others checked) is
adopted or forked. Designs may be borrowed, and permissively licensed code
reused case by case, each with its licence recorded. Reasons: no candidate
integrates NautilusTrader or Databento (D1, D13, D38), none has Clipper's
grants, approvals, controller model or MCP halt, and the named projects are
weeks old with one dominant author. No ADR or Phase 0 gate changes.

Still open from the evaluation: GPL/AGPL imports (recommended: never, for
D3), a native chart surface as the named fallback if #14 and #10 both fail,
Opentern's indicator outputs as a test oracle, and Lightweight Charts 5.4.0
in Epic 07.

### D41. No GPL or AGPL imports; Lightweight Charts 5.4.0

**Decision (2026-12-23), from the issue #17 evaluation:**
- **No third-party GPL or AGPL code** (any version) is copied, vendored or
  shipped with Clipper, although both are compatible with Clipper's AGPLv3:
  importing it would block dual licensing (D3). `CONTRIBUTING.md` lists them
  as not accepted. This rules out reusing DegenView's code (GPL-3.0-only);
  its designs can still be studied.
- **Lightweight Charts moves from 5.3.0 to 5.4.0** (released 2026-12-09,
  Apache-2.0). The spike's vendored copy is upgraded on `spike/d37-charting`
  and re-tested there; Epic 07 builds on 5.4.0.
