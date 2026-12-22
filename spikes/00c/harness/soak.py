#!/usr/bin/env python3
"""Proof 0C checks 10.8-10.11: the D27 two-hour two-window soak, with no synthetic input.

  python3 -I spikes/00c/harness/soak.py <build_dir> --out <run_dir> [--duration 7200] [--cycle 600]
         [--interval 60] [--backtests-per-cycle 2] [--bench-seconds 30] [--paper] [--seed 20261214]
         [--cli CMD] [--launch-cmd CMD] [--shell-exe PATH] [--service-pid PID] [--report-args "..."]
         [--runtime webkit|cef] [--vdesk-diagnostic --window-churn-only]

The shell is started with CLIPPER_HARNESS=1 (Q1). Two windows stay open all run: the main window and one detached
chart window. memsample.py samples every --interval seconds. Each --cycle seconds:
  cycle_start, release_baseline   (events.jsonl; memreport.py reads them)
  open a second, transient detached window
  until the cycle's work time is up, repeat: pan/zoom benchmark in the main window; switch the main chart's symbol
  and timeframe through the CLI (the page follows the workspace); the same for the persistent detached window and a
  benchmark there; reconnect both pages' live connections (harness `reconnect`, which also renews the bearer);
  one fixture backtest (job kind backtest), waited for, while the cycle has backtests left
  close the transient window, wait for jobs to finish, settle 30 s, release_after; idle until the cycle ends
--direct-backtest PYTHON (rehearsals before the packages are installed): run the same worker as a
clipper-job-<id>.service user unit with PYTHON (an interpreter that has the pinned engine) instead of through the
service; memsample sees it as a worker either way.
--paper starts a paper session for the whole run (its unit is judged by memreport's 10.10 paper check).
At the end: stop the sampler, end the paper session, stop the shell and record WebKit processes still alive 10 s
later (shell_stopped), restore the saved layout, then run memreport.py -> report.json and verdicts.
The default CLI and launcher are the from-source ones (spikes/00c/dev-clipper, dev-run.sh <build_dir>).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import hctl  # noqa: E402
import perf  # noqa: E402

SYMBOLS = ["SYNA", "SYNB", "SYNC", "SYND"]
TIMEFRAMES = ["1m", "5m", "15m", "1h", "1d"]


class Soak:
    def __init__(self, a):
        self.a = a
        self.rng = random.Random(a.seed)
        self.out = Path(a.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.build = Path(a.build_dir).resolve()
        self.state = self.build / "sandbox/state/clipper"
        self.cli = shlex.split(a.cli) if a.cli else [str(REPO / "spikes/00c/dev-clipper")]
        self.cli_env = dict(os.environ, CLIPPER_DEV_BUILD=str(self.build))
        self.run = perf.Run(argparse.Namespace(build_dir=str(self.build), out=str(self.out), launch_cmd=a.launch_cmd,
                                               timeout=60, runtime=a.runtime, shell_exe=a.shell_exe, vdesk_diagnostic=a.vdesk_diagnostic))
        self.reports = perf.Reports(self.state / "chart-reports.jsonl")
        self.backtests_ok = True
        self.bt_run = 0
        self.series: dict[str, tuple] = {}          # window -> (symbol, timeframe) last set
        # Warm-up priming: the service caches fixture series and indicators per symbol and timeframe (bounded
        # lru_caches, about 60 MiB per combination). The first switches visit every combination once, so the caches
        # fill inside D27's warm-up instead of showing as growth whenever the random walk first reaches one.
        self.prime = [(s, tf) for s in SYMBOLS for tf in TIMEFRAMES]
        self.rng.shuffle(self.prime)

    # -- records -------------------------------------------------------------------------------------------------
    def event(self, name: str, **kw) -> None:
        rec = {"t": round(time.time(), 3), "event": name, **kw}
        if self.a.vdesk_diagnostic:
            rec["diagnostic"] = "vdesk software rendering, not a check 10 result"
        with open(self.out / "events.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"{time.strftime('%H:%M:%S')} {name} {json.dumps(kw) if kw else ''}", flush=True)

    def clip(self, *args) -> tuple[int, dict]:
        r = subprocess.run([*self.cli, *args], capture_output=True, text=True, env=self.cli_env, timeout=120)
        try:
            body = json.loads(r.stdout) if r.stdout.strip() else {}
        except ValueError:
            body = {"raw": r.stdout[-500:]}
        if isinstance(body, dict) and "http_status" in body and "body" in body:   # the CLI's reply envelope
            return (0 if body["http_status"] == 200 else 1), body["body"]
        return r.returncode, body

    def wait_report(self, window: str, kinds: tuple, timeout: float, harness: bool = False) -> dict | None:
        return self.reports.wait(lambda r: r.get("window") == window and r["report"].get("kind") in kinds
                                 and (not harness or r["report"].get("trigger") == "harness"), timeout)

    # -- workload steps ------------------------------------------------------------------------------------------
    def bench(self, label: str) -> None:
        reply = hctl.call({"cmd": "bench", "label": label, "seconds": self.a.bench_seconds})
        if self.a.vdesk_diagnostic and not reply.get("ok"):
            raise RuntimeError(f"benchmark dispatch failed: {label}")
        got = self.wait_report(label, ("pan_zoom", "pan_zoom_error"), self.a.bench_seconds + 60, harness=True)
        r = got["report"] if got else {}
        self.event("bench", window=label, median_fps=r.get("median_fps"), p5_fps=r.get("p5_fps"),
                   p99_frame_ms=r.get("p99_frame_ms"), loadavg=[round(x, 2) for x in os.getloadavg()],
                   error=None if got else "no report")
        if self.a.vdesk_diagnostic and (not got or r.get("kind") == "pan_zoom_error"):
            raise RuntimeError(f"benchmark failed: {label}")

    def switch(self, label: str) -> None:
        chart_id = "main" if label == "main" else label
        priming = bool(self.prime)
        cur = self.series.get(label)
        while True:
            sym, tf = self.prime.pop() if self.prime else (self.rng.choice(SYMBOLS), self.rng.choice(TIMEFRAMES))
            if (sym, tf) != cur:              # the same series is no change: nothing would re-render
                break
            if self.prime:
                self.prime.insert(0, (sym, tf))
        self.series[label] = (sym, tf)
        code, body = self.clip("chart", "set", chart_id, "--symbol", sym, "--timeframe", tf)
        got = self.wait_report(label, ("first_chart",), 60) if code == 0 else None
        self.event("switch", window=label, symbol=sym, timeframe=tf, ok=code == 0, rendered=bool(got),
                   priming=priming, error=None if code == 0 else body)

    def reconnect(self, labels: list[str]) -> None:
        for label in labels:
            r = hctl.call({"cmd": "reconnect", "label": label})
            # the eval is only dispatched: ok means the page itself reported the reconnect
            seen = self.wait_report(label, ("reconnect",), 15, harness=True) if r.get("ok") else None
            self.event("reconnect", window=label, ok=bool(r.get("ok") and seen), dispatched=r.get("ok"))

    def prime_caches(self, persistent: str) -> None:
        """Visit every symbol/timeframe once before the cycles, so the service's bounded caches fill early."""
        windows = ["main", persistent]
        i = 0
        while self.prime:
            self.switch(windows[i % 2]); i += 1
        self.event("priming_done", switches=i)

    def direct_job(self, sym: str, tf: str) -> str | None:
        job = "d" + os.urandom(6).hex()
        spec = json.dumps({"symbol": sym, "timeframe": tf})
        boot = ("import sys; sys.path.insert(0, sys.argv[1]); sys.argv = ['w', *sys.argv[2:]]; "
                "from clipper_spike.backtest_worker import main; sys.exit(main())")
        r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit=clipper-job-{job}.service",
                            f"--setenv=XDG_STATE_HOME={self.build / 'sandbox/state'}", "--",
                            self.a.direct_backtest, "-I", "-c", boot, str(REPO / "spikes/00b/src"), job, spec],
                           capture_output=True, text=True, env=self.user_manager_env())
        return job if r.returncode == 0 else None

    @staticmethod
    def user_manager_env() -> dict:
        """systemd-run --user must reach the real user manager, also from the vdesk (private runtime dir and bus)."""
        run = f"/run/user/{os.getuid()}"
        return dict(os.environ, XDG_RUNTIME_DIR=run, DBUS_SESSION_BUS_ADDRESS=f"unix:path={run}/bus")

    def backtest(self) -> None:
        if not self.backtests_ok:
            return
        # always the same backtest: 10.10 compares per-run peaks, and peaks differ by series (193-204 MiB)
        sym, tf = "SYNA", "1m"
        if self.a.direct_backtest:
            job, code, body = self.direct_job(sym, tf), 0, {"error": "systemd-run failed"}
        else:
            code, body = self.clip("job", "start", "--backtest", "--symbol", sym, "--timeframe", tf)
            job = body.get("job_id") if code == 0 and isinstance(body, dict) else None
        if not job:
            self.backtests_ok = False                     # e.g. no installed runtime: stop trying, record why
            self.event("backtest_unavailable", error=body)
            return
        res, end = None, time.monotonic() + 600
        path = self.state / "jobs" / f"{job}.json"
        while time.monotonic() < end:
            try:
                res = json.loads(path.read_text())
                if res.get("state") in ("finished", "failed"):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.5)
        self.bt_run += 1
        if res and res.get("state") == "finished":
            self.event("backtest_end", run=self.bt_run, job_id=job, direct=bool(self.a.direct_backtest), symbol=sym, timeframe=tf, peak_kib=res["peak_rss_kib"],
                       bars=res.get("bars"), signals_match=res.get("signals_match"), elapsed_s=res.get("elapsed_s"))
        else:
            self.event("backtest_failed", run=self.bt_run, job_id=job, state=res and res.get("state"),
                       error=res and res.get("error"))

    def jobs_running(self) -> bool:
        if self.a.direct_backtest:                       # direct jobs are waited for in backtest()
            return False
        code, body = self.clip("jobs")
        rows = body if isinstance(body, list) else []
        return any(isinstance(j, dict) and j.get("state") == "running"
                   and (j.get("unit_state") or {}).get("ActiveState") in ("active", "activating") for j in rows)

    # -- the run -------------------------------------------------------------------------------------------------
    def place_vdesk_window(self, label: str, x: int, y: int) -> None:
        """Use the existing guarded vdesk WM move helper to avoid occlusion in the matched run."""
        if not self.a.window_churn_only:
            return
        title = "Clipper (0C spike)" if label == "main" else f"Clipper chart {label.removeprefix('chart-')} (0C spike)"
        result = subprocess.run([str(self.build / "dev-venv/bin/python"), "-I", str(HERE / "vdesk/xdrive.py"),
                                 "move", title, str(x), str(y)], capture_output=True, text=True, check=True)
        self.event("vdesk_placement", window=label, geometry=result.stdout.strip())

    def cycle(self, k: int, persistent: str, cycle_end: float) -> None:
        self.event("cycle_start", cycle=k)
        self.event("release_baseline", cycle=k)
        d = hctl.call({"cmd": "detach", "symbol": self.rng.choice(SYMBOLS), "timeframe": self.rng.choice(TIMEFRAMES)})
        transient = d.get("label")
        if self.a.vdesk_diagnostic and not d.get("ok"):
            raise RuntimeError("transient detach failed")
        if transient:
            rendered = self.wait_report(transient, ("first_chart",), 60)
            if self.a.vdesk_diagnostic and not rendered:
                raise RuntimeError("transient window: no first_chart")
        self.event("transient_opened", label=transient, ok=d.get("ok"))
        if transient:
            self.place_vdesk_window(transient, 1320, 680)
        work_end = cycle_end - self.a.settle - self.a.idle
        left = self.a.backtests_per_cycle
        if self.a.window_churn_only:
            # A fixed sequence per cycle for a matched short software-rendering comparison.
            self.bench("main")
            self.bench(persistent)
            self.reconnect(["main", persistent])
        while not self.a.window_churn_only and time.monotonic() < work_end:
            for step in (lambda: self.bench("main"), lambda: self.switch("main"), lambda: self.switch(persistent),
                         lambda: self.bench(persistent), lambda: self.reconnect(["main", persistent])):
                if time.monotonic() >= work_end:
                    break
                step()
            if left and time.monotonic() < work_end:
                self.backtest(); left -= 1
        if transient:
            r = hctl.call({"cmd": "close", "label": transient})
            self.event("transient_closed", label=transient, ok=r.get("ok"))
            if self.a.vdesk_diagnostic and not r.get("ok"):
                raise RuntimeError("transient close failed")
        end = time.monotonic() + 300
        while not self.a.window_churn_only and self.jobs_running() and time.monotonic() < end:
            time.sleep(2)
        time.sleep(self.a.settle)
        self.event("release_after", cycle=k)
        while time.monotonic() < cycle_end:
            time.sleep(1)

    def main(self) -> int:
        a = self.a
        if (running := perf.shells_in_this_session(a.runtime)):
            sys.exit(f"soak: a clipper-shell already runs in this session (pids {running}); stop it first")
        if not a.launch_cmd:
            subprocess.run([str(REPO / "spikes/00c/dev-run.sh"), str(self.build)],
                           env=dict(os.environ, CLIPPER_NO_SHELL="1"), check=True, stdout=subprocess.DEVNULL)
        service_pid = a.service_pid or int((self.build / "sandbox/service.pid").read_text())
        shell_exe = self.run.shell_bin
        (self.out / "env.json").write_text(subprocess.run([str(HERE / "env.sh"), shell_exe], capture_output=True,
                                                          text=True).stdout)
        (self.out / "args.json").write_text(json.dumps(vars(a), indent=1))
        layout = self.state / "layout.json"
        saved = layout.read_bytes() if layout.exists() else None
        if layout.exists():
            layout.unlink()
        sampler = proc = shell_pid = paper = None
        try:
            proc = self.run.spawn(a.dmabuf, harness=True)
            rec = self.wait_report("main", ("first_chart",), 60)
            if not rec:
                raise RuntimeError("main window: no first_chart")
            shell_pid = rec["shell_pid"]
            self.event("shell_started", shell_pid=shell_pid, service_pid=service_pid, dmabuf=a.dmabuf)
            d = hctl.call({"cmd": "detach", "symbol": "SYNB", "timeframe": "5m"})
            persistent = d["label"]
            self.series["main"] = ("SYNA", "1m")              # what a fresh workspace shows; refined by the first set
            self.series[persistent] = ("SYNB", "5m")
            rendered = self.wait_report(persistent, ("first_chart",), 60)
            if a.vdesk_diagnostic and not rendered:
                self.event("workload_aborted", error="persistent window: no first_chart")
                raise RuntimeError("persistent window: no first_chart")
            self.event("persistent_opened", label=persistent)
            self.place_vdesk_window("main", 10, 40)
            self.place_vdesk_window(persistent, 1320, 40)
            sampler = subprocess.Popen([sys.executable, "-I", str(HERE / "memsample.py"), "--out", str(self.out / "mem.jsonl"),
                                        "--interval", str(a.interval), "--shell-exe", shell_exe,
                                        "--service-pid", str(service_pid), "--runtime", a.runtime,
                                        *(["--vdesk-diagnostic"] if a.vdesk_diagnostic else [])])
            if a.paper:
                code, body = self.clip("session", "start", "--seconds", str(int(a.duration + 600)))
                paper = body.get("session") if code == 0 and isinstance(body, dict) else None
                status = None
                for _ in range(20):                   # the session counts once the service reports it running
                    if not paper:
                        break
                    time.sleep(1)
                    _, rows = self.clip("sessions")
                    status = next((r.get("status") for r in rows if isinstance(r, dict) and r.get("session") == paper),
                                  None) if isinstance(rows, list) else None
                    if status == "running":
                        break
                c2, st = (0, {}) if status == "running" else (1, {"status": status})
                if paper and c2 != 0:                 # created but its worker did not come up: end it, record why
                    self.clip("session", "end", paper)
                    self.event("paper_unavailable", session=paper, error=st)
                    paper = None
                else:
                    self.event("paper_started" if paper else "paper_unavailable", session=paper,
                               error=None if paper else body)
            if not a.window_churn_only:
                self.prime_caches(persistent)
            t_start = time.monotonic()
            k = 0
            try:
                while (k < int(a.duration // a.cycle) if a.window_churn_only else
                       time.monotonic() - t_start + a.cycle <= a.duration + 1):
                    k += 1
                    self.cycle(k, persistent, t_start + k * a.cycle)
                self.event("workload_done", cycles=k)
            except Exception as exc:  # noqa: BLE001 - e.g. the shell crashed: record it, clean up, still report
                alive = shell_pid is not None and Path(f"/proc/{shell_pid}").exists()
                self.event("workload_aborted", cycle=k, error=repr(exc)[:300], shell_alive=alive)
        finally:
            # each step on its own: one failure must not leave the shell running or the layout unrestored
            def step(name, fn):
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001 - recorded, cleanup continues
                    self.event("cleanup_error", step=name, error=repr(exc)[:300])

            def stop_sampler():
                sampler.send_signal(signal.SIGTERM)
                try:
                    sampler.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    sampler.kill(); sampler.wait(timeout=10)

            def end_paper():
                code, _ = self.clip("session", "end", paper)
                self.event("paper_ended", session=paper, ok=code == 0)

            def stop_shell():
                stopped = self.run.stop(shell_pid, proc)
                self.event("shell_stopped", webkit_left=stopped["webkit_left_after_10s"], exit=stopped["exit"],
                           **({"zombie_children_after_10s": stopped.get("zombie_children_after_10s", [])} if a.vdesk_diagnostic else {}))

            def restore_layout():
                if saved is not None:
                    layout.write_bytes(saved)
                elif layout.exists():
                    layout.unlink()

            if sampler:
                step("sampler", stop_sampler)
            if paper:
                step("paper", end_paper)
            if proc:
                step("shell", stop_shell)
            step("layout", restore_layout)
        rep = subprocess.run([sys.executable, "-I", str(HERE / "memreport.py"), str(self.out / "mem.jsonl"),
                              "--events", str(self.out / "events.jsonl"), "--json", str(self.out / "report.json"),
                              *(["--vdesk-diagnostic"] if a.vdesk_diagnostic else []),
                              *shlex.split(a.report_args or "")], capture_output=True, text=True)
        (self.out / "report.txt").write_text(rep.stdout + rep.stderr)
        print(rep.stdout + rep.stderr, end="")
        return rep.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("build_dir")
    ap.add_argument("--out", required=True)
    ap.add_argument("--duration", type=float, default=7200)
    ap.add_argument("--cycle", type=float, default=600)
    ap.add_argument("--interval", type=float, default=60)
    ap.add_argument("--settle", type=float, default=30)
    ap.add_argument("--idle", type=float, default=150, help="seconds after release_after before the next cycle")
    ap.add_argument("--backtests-per-cycle", type=int, default=2)
    ap.add_argument("--bench-seconds", type=float, default=30)
    ap.add_argument("--dmabuf", default="unset", choices=["unset", "0", "1"],
                    help="WEBKIT_DISABLE_DMABUF_RENDERER; unset = the shell's default (1 since 2026-12-15)")
    ap.add_argument("--paper", action=argparse.BooleanOptionalAction, default=True,
                    help="keep a paper session up all run (D27; default on)")
    ap.add_argument("--direct-backtest", metavar="PYTHON", help="run backtest workers as user units with PYTHON")
    ap.add_argument("--seed", type=int, default=20261214)
    ap.add_argument("--cli")
    ap.add_argument("--launch-cmd")
    ap.add_argument("--shell-exe")
    ap.add_argument("--runtime", choices=("webkit", "cef"), default="webkit")
    ap.add_argument("--vdesk-diagnostic", action="store_true")
    ap.add_argument("--window-churn-only", action="store_true",
                    help="fixed detach, one benchmark per long-lived window, reconnect, close per cycle")
    ap.add_argument("--service-pid", type=int)
    ap.add_argument("--report-args", help='extra memreport.py options, e.g. "--warmup 60" for a short trial')
    a = ap.parse_args()
    if a.runtime == "cef" and (not a.launch_cmd or a.dmabuf != "unset"):
        ap.error("CEF requires a private --launch-cmd and --dmabuf unset")
    if a.vdesk_diagnostic:
        display_file = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")) / "display"
        display = os.environ.get("DISPLAY", "")
        if (display not in tuple(f":{n}" for n in range(90, 100)) or os.environ.get("WAYLAND_DISPLAY") or
                not display_file.is_file() or display_file.read_text().strip() != display):
            ap.error("--vdesk-diagnostic requires a private :90–:99 vdesk")
    if a.vdesk_diagnostic and (a.paper or a.backtests_per_cycle or a.direct_backtest or not a.service_pid or not a.launch_cmd):
        ap.error("vdesk diagnostic requires own service/launcher, --no-paper and --backtests-per-cycle 0")
    if a.window_churn_only and not a.vdesk_diagnostic:
        ap.error("--window-churn-only is for the vdesk comparison")
    if a.cycle < a.settle + a.idle + 60:
        sys.exit("soak: --cycle must leave at least 60 s of work after --settle and --idle")
    return Soak(a).main()


if __name__ == "__main__":
    sys.exit(main())
