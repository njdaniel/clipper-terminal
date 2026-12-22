#!/usr/bin/env python3
"""Proof 0C checks 10.1-10.3: launch matrix and pan/zoom benchmark, with no synthetic input.

  python3 -I spikes/00c/harness/perf.py <build_dir> --out <run_dir> [--modes 0,1] [--launches 10]
         [--bench-runs 5] [--bench-seconds 30] [--launch-cmd CMD] [--timeout 30]

For each WEBKIT_DISABLE_DMABUF_RENDERER mode ("0": DMABUF renderer; "1": not; "unset": the shell's own default,
which is "1" since 2026-12-15 and was the DMABUF renderer before), GDK_BACKEND=x11 (D7):
  launches   <launches> cold + <launches> warm launches, interleaved (cold i, then warm i). Cold: the shell binary's
             and WebKitGTK's file pages are evicted with posix_fadvise(DONTNEED) and the shell's WebKit cache is
             cleared first (no reboot, no root; pages another process has mapped stay resident, so residency after
             eviction is recorded with mincore). Warm: launched straight after the previous launch exited.
             Each launch: wall time from spawn to the main window's first_chart report (10.3), the page's own
             fetch/total times, a screenshot of the main window read with ImageMagick `import` and the pixel
             standard deviation of its chart area (10.1: no report within --timeout, or a uniform chart area, is
             blank; tests/test_blank.py), and which GPU
             devices the WebKit processes hold open (Q3), next to the page's WebGL renderer string.
  bench      one launch with CLIPPER_HARNESS=1: <bench-runs> benchmarks in the main window, then a detached window
             (opened through the harness socket) and <bench-runs> benchmarks there, then it is closed (10.2).
The shell is started by --launch-cmd (default: spikes/00c/dev-run.sh <build_dir>, which execs the shell and puts
its state in <build_dir>/sandbox). Refuses to start while a shell already runs in this session (single instance
would swallow the launches). Writes <run_dir>/env.json, launches.jsonl, bench.jsonl, summary.json and screenshots.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import glob
import json
import mmap
import os
import re
import select
import shlex
import shutil
import signal
import statistics as st
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
import hctl  # noqa: E402

LIB = "/usr/lib/x86_64-linux-gnu"
WEBKIT_FILES = [f"{LIB}/libwebkit2gtk-4.1.so.0", f"{LIB}/libjavascriptcoregtk-4.1.so.0",
                *glob.glob(f"{LIB}/webkit2gtk-4.1/WebKit*Process")]
BLANK_STDDEV = 0.01          # ImageMagick standard_deviation in 0..1; a rendered chart is far above this
PCI_VENDOR = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}

libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def resident_fraction(path: str) -> float | None:
    """Share of a file's pages in the page cache: mincore over a read-only mapping made with libc's mmap."""
    libc.mmap.restype = ctypes.c_void_p
    libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
    libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    try:
        size = os.path.getsize(path)
        if not size:
            return None
        fd = os.open(path, os.O_RDONLY)
        try:
            addr = libc.mmap(None, size, mmap.PROT_READ, mmap.MAP_SHARED, fd, 0)
            if addr in (None, ctypes.c_void_p(-1).value):
                return None
            try:
                n = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
                vec = (ctypes.c_ubyte * n)()
                if libc.mincore(addr, size, vec) != 0:
                    return None
                return round(sum(v & 1 for v in vec) / n, 3)
            finally:
                libc.munmap(addr, size)
        finally:
            os.close(fd)
    except OSError:
        return None


def evict(paths: list[str]) -> dict:
    out = {}
    for p in paths:
        try:
            fd = os.open(p, os.O_RDONLY)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)
        except OSError:
            pass
        out[os.path.basename(p)] = resident_fraction(p)
    return out


def shells_in_this_session(runtime: str = "webkit") -> list[int]:
    me = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    pids = []
    for d in glob.glob("/proc/[0-9]*"):
        try:
            if Path(d, "comm").read_text().strip() != ("clipper-shell" if runtime == "webkit" else "clipper-cef-spi"):
                continue
            if runtime == "cef" and b"--type=" in Path(d, "cmdline").read_bytes():
                continue
            env = dict(kv.split("=", 1) for kv in Path(d, "environ").read_bytes().decode(errors="replace").split("\0")
                       if "=" in kv)
            if env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}") == me and env.get("DISPLAY") == os.environ.get("DISPLAY"):
                pids.append(int(d.rsplit("/", 1)[1]))
        except OSError:
            continue
    return pids


def children(pid: int) -> list[int]:
    kids = []
    for d in glob.glob("/proc/[0-9]*/stat"):
        try:
            s = Path(d).read_text()
            if int(s[s.rindex(")") + 2:].split()[1]) == pid:
                kids.append(int(d.split("/")[2]))
        except (OSError, ValueError):
            continue
    return kids


def descendants(pid: int) -> list[int]:
    out, stack = [], [pid]
    while stack:
        for c in children(stack.pop()):
            out.append(c); stack.append(c)
    return out


def gpu_devices(pids: list[int], runtime: str = "webkit") -> dict:
    """GPU device nodes each WebKit process holds open, with the render node's PCI vendor."""
    out = {}
    for pid in pids:
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
        except OSError:
            continue
        if runtime == "webkit" and not comm.startswith("WebKit"):
            continue
        devs = set()
        for fd in glob.glob(f"/proc/{pid}/fd/*"):
            try:
                t = os.readlink(fd)
            except OSError:
                continue
            m = re.match(r"/dev/dri/(renderD\d+|card\d+)$", t)
            if m:
                v = Path(f"/sys/class/drm/{m.group(1)}/device/vendor")
                devs.add(f"{m.group(1)}:{PCI_VENDOR.get(v.read_text().strip(), '?') if v.exists() else '?'}")
            elif t.startswith("/dev/nvidia"):
                devs.add(t.rsplit("/", 1)[1])
        out.setdefault(comm, set()).update(devs)
    return {k: sorted(v) for k, v in out.items()}


def window_id(title: str) -> str | None:
    tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
    for line in tree.splitlines():
        m = re.match(r'\s*(0x[0-9a-f]+) "([^"]*)"', line)
        if m and m.group(2) == title:
            return m.group(1)
    return None


def screenshot(title: str, path: Path) -> float | None:
    wid = window_id(title)
    if not wid:
        return None
    if subprocess.run(["import", "-window", wid, str(path)], capture_output=True).returncode != 0:
        return None
    # Measure the chart area only (the middle of the window, clear of toolbar, axes and footer): a window whose
    # toolbar drew but whose chart did not scores higher over the whole window than a real chart does.
    r = subprocess.run(["convert", str(path), "-gravity", "center", "-crop", "80%x65%+0+0", "+repage", "-format",
                        "%[fx:standard_deviation]", "info:"], capture_output=True, text=True)
    try:
        return round(float(r.stdout.strip()), 4)
    except ValueError:
        return None


class Reports:
    """Follows a JSONL file from its current end."""
    def __init__(self, path: Path):
        self.path, self.pos = path, path.stat().st_size if path.exists() else 0

    def wait(self, pred, timeout: float) -> dict | None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.path.exists():
                with open(self.path) as f:
                    f.seek(self.pos)
                    for line in f:
                        if not line.endswith("\n"):
                            break
                        self.pos += len(line.encode())
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        if pred(rec):
                            return rec
            time.sleep(0.1)
        return None


class Run:
    def __init__(self, a):
        self.a = a
        self.build = Path(a.build_dir).resolve()
        self.state = self.build / "sandbox/state/clipper"
        self.cache = self.build / "sandbox/cache"
        self.out = Path(a.out).resolve()
        (self.out / "shots").mkdir(parents=True, exist_ok=True)
        self.runtime = getattr(a, "runtime", "webkit")
        self.diagnostic = getattr(a, "vdesk_diagnostic", False)
        self.shell_bin = getattr(a, "shell_exe", None) or str(self.build / "shell" /
                         ("clipper-shell" if self.runtime == "webkit" else "clipper-cef-spike"))
        self.launch_cmd = shlex.split(a.launch_cmd) if a.launch_cmd else [str(REPO / "spikes/00c/dev-run.sh"), str(self.build)]

    def spawn(self, mode: str, harness: bool) -> subprocess.Popen:
        env = dict(os.environ, GDK_BACKEND="x11", XDG_CACHE_HOME=str(self.cache))
        env.pop("WEBKIT_DISABLE_DMABUF_RENDERER", None)
        if mode != "unset":
            env["WEBKIT_DISABLE_DMABUF_RENDERER"] = mode
        if harness:
            env["CLIPPER_HARNESS"] = "1"
        else:
            env.pop("CLIPPER_HARNESS", None)
        log = open(self.out / "launch-output.log", "a")
        return subprocess.Popen(self.launch_cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def shell_pid(self, proc: subprocess.Popen, rec: dict | None) -> int | None:
        return rec.get("shell_pid") if rec else None

    def stop_diagnostic(self, pid: int | None, proc: subprocess.Popen) -> dict:
        # The vdesk launcher execs a private binary. Use Popen for that child and
        # pidfds for its descendants, so PID reuse cannot signal another process.
        if pid is not None and pid != proc.pid:
            raise RuntimeError("diagnostic launcher must exec the measured shell")
        handles = {}
        try:
            if proc.poll() is None:
                for child in descendants(proc.pid):
                    try:
                        fd = os.pidfd_open(child)
                    except ProcessLookupError:
                        continue
                    if child in descendants(proc.pid):
                        handles[child] = fd
                    else:
                        os.close(fd)
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            poller = select.poll()
            for fd in handles.values():
                poller.register(fd, select.POLLIN)
            end = time.monotonic() + 10
            running = set(handles.values())
            while running and time.monotonic() < end:
                for fd, _ in poller.poll(200):
                    running.discard(fd)
                    poller.unregister(fd)
            live = [child for child, fd in handles.items() if fd in running]
            zombies = []
            for child, fd in handles.items():
                if fd in running:
                    try:
                        signal.pidfd_send_signal(fd, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                else:
                    try:
                        status = Path(f"/proc/{child}/stat").read_text()
                        if status[status.rindex(")") + 2:].split()[0] == "Z":
                            zombies.append(child)
                    except OSError:
                        pass
            # Give only the observed live helpers a chance to exit, then reap
            # the diagnostic process tree without signalling a reused PID.
            end = time.monotonic() + 5
            while running and time.monotonic() < end:
                for fd, _ in poller.poll(200):
                    running.discard(fd)
                    poller.unregister(fd)
            for fd in running:
                try:
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            return {"exit": proc.returncode, "helpers_left_after_10s": live, "webkit_left_after_10s": live,
                    "zombie_children_after_10s": zombies}
        finally:
            for fd in handles.values():
                os.close(fd)

    def stop(self, pid: int | None, proc: subprocess.Popen) -> dict:
        if self.diagnostic:
            return self.stop_diagnostic(pid, proc)
        pid = pid or proc.pid                         # the default launcher execs the shell, so this is the shell
        webkit = descendants(pid)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL); proc.wait()
        end = time.monotonic() + 10
        while time.monotonic() < end and any(Path(f"/proc/{p}").exists() for p in webkit):
            time.sleep(0.2)
        left = [p for p in webkit if Path(f"/proc/{p}").exists()]
        return {"exit": proc.returncode, "webkit_left_after_10s": left}

    def launch(self, mode: str, kind: str, i: int) -> dict:
        row = {"mode": mode, "kind": kind, "i": i, "loadavg": [round(x, 2) for x in os.getloadavg()]}
        if kind == "cold":
            shutil.rmtree(self.cache, ignore_errors=True)
            runtime_files = WEBKIT_FILES if self.runtime == "webkit" else [str(Path(self.shell_bin).with_name("libcef.so"))]
            row["resident_after_evict"] = evict([self.shell_bin, *runtime_files])
        reports = Reports(self.state / "chart-reports.jsonl")
        t0 = time.time()                              # compared with the shell's own report timestamp
        proc = self.spawn(mode, harness=False)
        rec = reports.wait(lambda r: r.get("window") == "main" and r["report"].get("kind") == "first_chart",
                           self.a.timeout)
        row["wall_to_first_chart_ms"] = round(1000 * (rec["t"] - t0)) if rec else None
        pid = self.shell_pid(proc, rec)
        if rec:
            r = rec["report"]
            row.update({k: r.get(k) for k in ("total_ms", "fetch_ms", "bars", "gl_vendor", "gl_renderer", "gl",
                                              "device_pixel_ratio", "viewport")}, monitor=rec.get("monitor"))
            time.sleep(0.5)
            shot = self.out / "shots" / f"{mode}-{kind}-{i}.png"
            row["screenshot"] = shot.name
            row["stddev"] = screenshot("Clipper (0C spike)", shot)
            row["gpu_devices"] = gpu_devices(descendants(pid), self.runtime) if pid else {}
        # blank: no first chart, a screenshot with no structure in the chart area, or a chart with no data
        if self.diagnostic:
            row["diagnostic"] = "vdesk software rendering, not a check 10 result"
            row["harness_socket_present"] = Path(os.environ["XDG_RUNTIME_DIR"], "clipper/harness.sock").exists()
        row["blank"] = rec is None or row.get("stddev") is None or row["stddev"] < BLANK_STDDEV or not row.get("bars")
        row.update(self.stop(pid, proc))
        return row

    def bench(self, mode: str) -> list[dict]:
        rows = []
        reports = Reports(self.state / "chart-reports.jsonl")
        proc = self.spawn(mode, harness=True)
        rec = reports.wait(lambda r: r.get("window") == "main" and r["report"].get("kind") == "first_chart", self.a.timeout)
        if not rec:
            self.stop(None, proc)
            return [{"mode": mode, "error": "no first_chart in the bench launch"}]
        pid = rec["shell_pid"]

        def runs(label: str):
            for k in range(self.a.bench_runs):
                rep = hctl.call({"cmd": "bench", "label": label, "seconds": self.a.bench_seconds})
                got = reports.wait(lambda r: r.get("window") == label and r["report"].get("trigger") == "harness"
                                   and r["report"].get("kind") in ("pan_zoom", "pan_zoom_error"),
                                   self.a.bench_seconds + 60)
                row = {"mode": mode, "window": label, "run": k + 1, "monitor": got and got.get("monitor"),
                       "loadavg": [round(x, 2) for x in os.getloadavg()]}
                row.update(got["report"] if got else {"error": "no report", "hctl": rep})
                if self.diagnostic:
                    row["diagnostic"] = "vdesk software rendering, not a check 10 result"
                rows.append(row)

        try:
            runs("main")
            d = hctl.call({"cmd": "detach", "symbol": "SYNB", "timeframe": "5m"})
            if d.get("ok"):
                label = d["label"]
                if reports.wait(lambda r: r.get("window") == label and r["report"].get("kind") == "first_chart", self.a.timeout):
                    runs(label)
                    if self.diagnostic and self.runtime == "cef":
                        # Diagnostic security probe after measurement, before closing the chart.
                        probe = hctl.call({"cmd": "probe", "label": label})
                        got = reports.wait(lambda r: r.get("window") == label and
                                           r["report"].get("kind") == "privilege_probe", self.a.timeout)
                        denied = hctl.call({"cmd": "denied"})
                        (self.out / "probe.json").write_text(json.dumps({
                            "diagnostic": "vdesk software rendering, not a check 10 result",
                            "dispatch": probe, "report": got, "denied": denied,
                            "windows": hctl.call({"cmd": "windows"})}, indent=2))
                else:
                    rows.append({"mode": mode, "window": label, "error": "detached window: no first_chart"})
                hctl.call({"cmd": "close", "label": label})
                time.sleep(1)
            else:
                rows.append({"mode": mode, "error": "detach failed", "hctl": d})

        finally:
            self.stop(pid, proc)
        return rows


def avg_fps(r: dict) -> float:
    secs = (r.get("elapsed_ms") or 0) / 1000 or r.get("seconds") or 0
    return r["frames"] / secs if secs and r.get("frames") else 0.0


def sustained(r: dict) -> float:
    return min(x for x in (avg_fps(r), r.get("p5_fps") or 0, r.get("min_1s_fps")) if x is not None)


def summarize(launches: list[dict], bench: list[dict], modes: list[str]) -> dict:
    out = {}
    for mode in modes:
        L = [r for r in launches if r["mode"] == mode]
        B = [r for r in bench if r.get("mode") == mode and "median_fps" in r]
        Berr = [r for r in bench if r.get("mode") == mode and "median_fps" not in r]
        fc = lambda kind: [r["wall_to_first_chart_ms"] for r in L if r["kind"] == kind and r["wall_to_first_chart_ms"]]
        m = {"launches": len(L), "blank": sum(r["blank"] for r in L),
             "10.1": "NOT RUN" if not L else ("FAIL" if any(r["blank"] for r in L) else "PASS"),
             "10.3_first_chart_ms": {k: {"median": st.median(v), "max": max(v), "n": len(v)} if v else None
                                     for k in ("cold", "warm") for v in [fc(k)]},
             "bench_runs": len(B), "bench_errors": len(Berr),
             "bench": [{"window": r["window"], "run": r["run"], "monitor": r.get("monitor"),
                        "avg_fps": round(avg_fps(r), 1), "median_fps": round(r["median_fps"], 1),
                        "p5_fps": round(r["p5_fps"], 1), "min_1s_fps": r.get("min_1s_fps"),
                        "p99_frame_ms": r.get("p99_frame_ms")} for r in B],
             "gpu_devices": sorted({d for r in L for v in (r.get("gpu_devices") or {}).values() for d in v}),
             "gl_renderer": sorted({r.get("gl_renderer") or r.get("gl") or "?" for r in L if "wall_to_first_chart_ms" in r})}
        if not B or Berr:
            m["10.2"] = "NOT RUN" if not B else "FAIL"
        else:
            # "sustained": frames over elapsed time >= 30, and the slow tail too (p5 of per-frame rate, or the worst
            # 1 s window when the page reports it); the median alone hides a run that stalls (review, 2026-12-14)
            m["10.2"] = "PASS" if all(sustained(r) >= 30 for r in B) else "FAIL"
            m["10.2_target_60_met"] = all(avg_fps(r) >= 57 and sustained(r) >= 50 for r in B)   # vsync jitter
            m["10.2_rule"] = "min(avg fps, p5 fps, worst 1 s window) >= 30 in every run; target: avg >= 57, that >= 50"
        out[mode] = m
    return out


def write_summary(out: Path, summary: dict, diagnostic: bool) -> int:
    if diagnostic:
        label = "vdesk software rendering, not a check 10 result"
        print(label)
        failed = any(m["blank"] or m["bench_errors"] for m in summary.values())
        for m in summary.values():
            m["first_chart_ms"] = m.pop("10.3_first_chart_ms")
            for key in list(m):
                if key.startswith("10."):
                    del m[key]
            m["diagnostic"] = label
        (out / "summary.json").write_text(json.dumps(summary, indent=1))
        return int(failed)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    for mode, m in summary.items():
        print(f"DMABUF={mode}: 10.1 {m['10.1']} ({m['blank']}/{m['launches']} blank)  10.2 {m['10.2']}  "
              f"10.3 {json.dumps(m['10.3_first_chart_ms'])}  gpu {m['gpu_devices']}  gl {m['gl_renderer']}")
    return 1 if any("FAIL" in (m["10.1"], m["10.2"]) for m in summary.values()) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("build_dir", nargs="?")
    ap.add_argument("--summarize-only", action="store_true", help="recompute summary.json from <out>'s jsonl files")
    ap.add_argument("--out", required=True)
    ap.add_argument("--modes")
    ap.add_argument("--runtime", choices=("webkit", "cef"), default="webkit")
    ap.add_argument("--shell-exe")
    ap.add_argument("--vdesk-diagnostic", action="store_true")
    ap.add_argument("--launches", type=int, default=10)
    ap.add_argument("--bench-runs", type=int, default=5)
    ap.add_argument("--bench-seconds", type=float, default=30)
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--launch-cmd")
    a = ap.parse_args()
    modes = [m.strip() for m in (a.modes or ("0,1" if a.runtime == "webkit" else "unset")).split(",") if m.strip()]
    if a.vdesk_diagnostic and not a.summarize_only:
        runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"))
        display = os.environ.get("DISPLAY", "")
        if (not re.fullmatch(r":9[0-9]", display) or os.environ.get("WAYLAND_DISPLAY") or
                not (runtime_dir / "display").is_file() or (runtime_dir / "display").read_text().strip() != display):
            ap.error("--vdesk-diagnostic requires a private :90–:99 vdesk")
        if not a.launch_cmd:
            ap.error("--vdesk-diagnostic requires a private --launch-cmd")
    if a.runtime == "cef" and (modes != ["unset"] or not a.launch_cmd and not a.summarize_only):
        ap.error("CEF uses --modes unset and requires a private --launch-cmd")
    if any(m not in ("unset", "0", "1") for m in modes):
        sys.exit("modes: 0, 1 and/or unset")
    if a.summarize_only:
        out = Path(a.out)
        rd = lambda n: [json.loads(l) for l in open(out / n) if l.strip()] if (out / n).exists() else []
        summary = summarize(rd("launches.jsonl"), rd("bench.jsonl"), modes)
        if a.vdesk_diagnostic:
            return write_summary(out, summary, True)
        (out / "summary.json").write_text(json.dumps(summary, indent=1))
        for mode, m in summary.items():
            print(f"DMABUF={mode}: 10.1 {m['10.1']} ({m['blank']}/{m['launches']} blank)  10.2 {m['10.2']}  "
                  f"target 60 {m.get('10.2_target_60_met')}  first chart {m['10.3_first_chart_ms']}")
        return 1 if any("FAIL" in (m["10.1"], m["10.2"]) for m in summary.values()) else 0
    if not a.build_dir:
        sys.exit("build_dir is required")
    if (running := shells_in_this_session(a.runtime)):
        sys.exit(f"perf: a clipper-shell already runs in this session (pids {running}); stop it first")
    run = Run(a)
    if not a.launch_cmd:   # start the service up front, so no measured launch includes service start-up
        subprocess.run([str(REPO / "spikes/00c/dev-run.sh"), str(run.build)], env=dict(os.environ, CLIPPER_NO_SHELL="1"),
                       check=True, stdout=subprocess.DEVNULL)
    (run.out / "env.json").write_text(subprocess.run([str(HERE / "env.sh"), run.shell_bin], capture_output=True,
                                                     text=True).stdout)
    layout = run.state / "layout.json"
    saved_layout = layout.read_bytes() if layout.exists() else None
    if layout.exists():
        layout.unlink()                               # no restored chart windows during the matrix
    launches, bench = [], []
    try:
        for mode in modes:
            for i in range(1, a.launches + 1):
                for kind in ("cold", "warm"):
                    row = run.launch(mode, kind, i)
                    launches.append(row)
                    with open(run.out / "launches.jsonl", "a") as f:
                        f.write(json.dumps(row) + "\n")
                    print(f"{mode:5} {kind} {i:2}: first chart {row['wall_to_first_chart_ms']} ms, "
                          f"stddev {row.get('stddev')}, blank {row['blank']}, gpu {row.get('gpu_devices')}", flush=True)
            if a.bench_runs:
                rows = run.bench(mode)
                bench += rows
                with open(run.out / "bench.jsonl", "a") as f:
                    for r in rows:
                        f.write(json.dumps(r) + "\n")
                for r in rows:
                    print(f"{mode:5} bench {r.get('window')} {r.get('run')}: median {r.get('median_fps')} "
                          f"p5 {r.get('p5_fps')} {r.get('error', '')}", flush=True)
    finally:
        if saved_layout is not None:
            layout.write_bytes(saved_layout)
        elif layout.exists():
            layout.unlink()
    summary = summarize(launches, bench, modes)
    return write_summary(run.out, summary, a.vdesk_diagnostic)

if __name__ == "__main__":
    sys.exit(main())
