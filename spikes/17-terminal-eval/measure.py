#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issue #17: run one desktop app on the VM's private Xvfb (:90) and measure it with the same input gesture.

  python3 -I measure.py --name NAME --out DIR [--settle 25] [--gesture 60] [--soak-min 0]
                        [--cgroup GLOB ...] [--hctl-bench] -- CMD ARGS...

Measures (all on software rendering, Xvfb + llvmpipe, 4 vCPU guest; diagnostic only, never D26 results):
- time from spawn to the first mapped client window of the app's process tree;
- X DAMAGE updates per second on that window (one count per damage report, subtracted after each:
  a proxy for presented frames that works for GL, wgpu and WebKitGTK windows alike), idle and under the gesture;
- CPU seconds of the process tree (plus named cgroups), PSS of the tree (smaps_rollup) and of the cgroups;
- the gesture: XTEST input inside the window only (private display): --zoom-notches wheel-down notches to zoom out,
  then for --gesture seconds alternating 1.5 s wheel zoom (in, then back out) and a 300 px drag pan left and right;
- soak: --soak-min minutes of the same gesture, PSS every 30 s, liveness.
Writes DIR/NAME.json and DIR/NAME-*.png (root-window screenshots).
"""
import argparse, glob, json, os, signal, statistics, subprocess, sys, threading, time

from Xlib import X, display
from Xlib.ext import damage, xtest

DISPLAY = ":90"
_started = set()


def tree_pids(root_pid):
    kids = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as f:
                s = f.read()
            ppid = int(s[s.rfind(")") + 2:].split()[1])
            kids.setdefault(ppid, []).append(int(d))
        except (OSError, ValueError):
            pass
    out, todo = [], [root_pid]
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(kids.get(p, []))
    return out


def cgroup_pids(globs):
    pids = []
    for g in globs:
        for path in glob.glob(g):
            try:
                with open(os.path.join(path, "cgroup.procs")) as f:
                    pids += [int(x) for x in f.read().split()]
            except OSError:
                pass
    return pids


def pss_kib(pids):
    tot = 0
    for p in pids:
        try:
            with open(f"/proc/{p}/smaps_rollup") as f:
                for line in f:
                    if line.startswith("Pss:"):
                        tot += int(line.split()[1])
                        break
        except OSError:
            pass
    return tot


def cpu_s(pids):
    tck = os.sysconf("SC_CLK_TCK")
    tot = 0
    for p in pids:
        try:
            with open(f"/proc/{p}/stat") as f:
                s = f.read()
            fields = s[s.rfind(")") + 2:].split()
            tot += int(fields[11]) + int(fields[12])
        except (OSError, ValueError, IndexError):
            pass
    return tot / tck


def comms(pids):
    out = {}
    for p in pids:
        try:
            with open(f"/proc/{p}/comm") as f:
                c = f.read().strip()
            out[c] = out.get(c, 0) + 1
        except OSError:
            pass
    return out


def client_windows(d):
    root = d.screen().root
    atom = d.intern_atom("_NET_CLIENT_LIST")
    pid_atom = d.intern_atom("_NET_WM_PID")
    prop = root.get_full_property(atom, X.AnyPropertyType)
    res = []
    for wid in (prop.value if prop else []):
        w = d.create_resource_object("window", wid)
        try:
            pp = w.get_full_property(pid_atom, X.AnyPropertyType)
            g = w.get_geometry()
            name = w.get_wm_name() or ""
            res.append((w, pp.value[0] if pp else None, g.width * g.height, name))
        except Exception:
            pass
    return res


class DamageCounter(threading.Thread):
    def __init__(self, wid):
        super().__init__(daemon=True)
        self.d = display.Display(DISPLAY)
        self.d.damage_query_version()
        self.w = self.d.create_resource_object("window", wid)
        self.dmg = self.w.damage_create(damage.DamageReportNonEmpty)
        self.d.flush()
        self.times = []
        self.stop = False

    def run(self):
        ev_type = self.d.extension_event.DamageNotify
        while not self.stop:
            n = self.d.pending_events()
            if not n:
                time.sleep(0.002)
                continue
            for _ in range(n):
                e = self.d.next_event()
                if e.type == ev_type:
                    self.times.append(time.monotonic())
                    self.d.damage_subtract(self.dmg, 0, 0)
            self.d.flush()

    def rate(self, t0, t1):
        n = sum(1 for t in self.times if t0 <= t < t1)
        return n / max(t1 - t0, 1e-9)

    def per_second(self, t0, t1):
        secs = int(t1 - t0)
        return [sum(1 for t in self.times if t0 + i <= t < t0 + i + 1) for i in range(secs)]


class Gesture:
    def __init__(self, geom):
        self.d = display.Display(DISPLAY)
        x, y, w, h = geom
        self.cx, self.cy = x + w // 2, y + int(h * 0.45)

    def move(self, x, y):
        xtest.fake_input(self.d, X.MotionNotify, x=x, y=y)
        self.d.sync()

    def click(self, button):
        xtest.fake_input(self.d, X.ButtonPress, button)
        xtest.fake_input(self.d, X.ButtonRelease, button)
        self.d.sync()

    def wheel(self, button, n, gap=0.05):
        self.move(self.cx, self.cy)
        for _ in range(n):
            self.click(button)
            time.sleep(gap)

    def drag(self, dx, steps=30, gap=0.016):
        self.move(self.cx, self.cy)
        xtest.fake_input(self.d, X.ButtonPress, 1)
        self.d.sync()
        for i in range(1, steps + 1):
            self.move(self.cx + dx * i // steps, self.cy)
            time.sleep(gap)
        xtest.fake_input(self.d, X.ButtonRelease, 1)
        self.d.sync()

    def run(self, seconds):
        end = time.monotonic() + seconds
        k = 0
        while time.monotonic() < end:
            phase = k % 4
            if phase == 0:
                self.wheel(4, 15, 0.1)   # zoom in 1.5 s (from the zoomed-out start)
            elif phase == 1:
                self.drag(300)
                self.drag(-300)
            elif phase == 2:
                self.wheel(5, 15, 0.1)   # zoom back out 1.5 s
            else:
                self.drag(-300)
                self.drag(300)
            k += 1


def shot(path):
    subprocess.run(["import", "-display", DISPLAY, "-window", "root", path], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--settle", type=float, default=25)
    ap.add_argument("--gesture", type=float, default=60)
    ap.add_argument("--soak-min", type=float, default=0)
    ap.add_argument("--cgroup", action="append", default=[])
    ap.add_argument("--hctl", default="")
    ap.add_argument("--window-timeout", type=float, default=90)
    ap.add_argument("--no-zoomout", action="store_true")
    ap.add_argument("--zoom-button", type=int, default=5, help="wheel button that zooms out (4 up, 5 down)")
    ap.add_argument("--zoom-notches", type=int, default=40)
    ap.add_argument("--pre", action="append", default=[],
                    help="after settle: 'sleep N' or xdotool arguments, e.g. 'mousemove 800 593 click 1'")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    os.makedirs(a.out, exist_ok=True)
    env = dict(os.environ, DISPLAY=DISPLAY)
    log = open(os.path.join(a.out, f"{a.name}.log"), "w")
    R = {"name": a.name, "cmd": cmd, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    t_spawn = time.monotonic()
    proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    R["pid"] = proc.pid
    _started.add(proc.pid)
    d = display.Display(DISPLAY)
    win = None
    while time.monotonic() - t_spawn < a.window_timeout:
        pids = set(tree_pids(proc.pid))
        cands = [c for c in client_windows(d) if c[1] in pids and c[2] > 200 * 200]
        if cands:
            win = max(cands, key=lambda c: c[2])
            break
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    if win is None:
        R["error"] = "no window" if proc.poll() is None else f"exited rc={proc.returncode}"
        R["window_s"] = None
        shot(os.path.join(a.out, f"{a.name}-nowindow.png"))
        finish(a, R, proc)
        return
    R["window_s"] = round(time.monotonic() - t_spawn, 2)
    R["window_name"] = win[3] if isinstance(win[3], str) else win[3].decode(errors="replace")
    wid = win[0].id
    subprocess.run(["xdotool", "windowmove", str(wid), "0", "0"], env=env)
    subprocess.run(["xdotool", "windowsize", str(wid), "1600", "900"], env=env)
    dc = DamageCounter(wid)
    dc.start()
    time.sleep(a.settle)
    g = win[0].get_geometry()
    tr = win[0].translate_coords(d.screen().root, 0, 0)
    geom = (-tr.x, -tr.y, g.width, g.height)
    R["geometry"] = geom

    def sample():
        tp = tree_pids(proc.pid)
        cg = cgroup_pids(a.cgroup)
        return {"t": round(time.monotonic() - t_spawn, 1), "tree_pss_mib": round(pss_kib(tp) / 1024, 1),
                "cgroup_pss_mib": round(pss_kib(cg) / 1024, 1), "procs": len(tp) + len(cg)}

    for step in a.pre:
        if step.startswith("sleep "):
            time.sleep(float(step.split()[1]))
        else:
            subprocess.run(["xdotool"] + step.split(), env=env)
    if a.pre:
        R["pre"] = a.pre
        shot(os.path.join(a.out, f"{a.name}-pre.png"))
    R["after_settle"] = sample()
    R["procs"] = comms(tree_pids(proc.pid) + cgroup_pids(a.cgroup))
    shot(os.path.join(a.out, f"{a.name}-settled.png"))
    t0 = time.monotonic()
    time.sleep(10)
    R["idle_updates_per_s"] = round(dc.rate(t0, time.monotonic()), 2)
    ge = Gesture(geom)
    if not a.no_zoomout:
        ge.wheel(a.zoom_button, a.zoom_notches, 0.05)
        time.sleep(2)
        shot(os.path.join(a.out, f"{a.name}-zoomedout.png"))
    allp = lambda: tree_pids(proc.pid) + cgroup_pids(a.cgroup)
    c0 = cpu_s(allp())
    t0 = time.monotonic()
    ge.run(a.gesture)
    t1 = time.monotonic()
    c1 = cpu_s(allp())
    ps = dc.per_second(t0, t1)
    R["gesture"] = {"seconds": round(t1 - t0, 1), "updates_per_s_mean": round(dc.rate(t0, t1), 2),
                    "updates_per_s_median": statistics.median(ps) if ps else None,
                    "updates_per_s_p5": sorted(ps)[max(0, len(ps) // 20)] if ps else None,
                    "cpu_cores_mean": round((c1 - c0) / (t1 - t0), 2)}
    R["after_gesture"] = sample()
    shot(os.path.join(a.out, f"{a.name}-gesture.png"))
    if a.hctl:
        try:
            out = subprocess.run(["python3", "-I", a.hctl, "bench", "main", "30", "10000"], capture_output=True,
                                 text=True, timeout=90, env=env)
            R["hctl_bench"] = out.stdout.strip()[:4000]
            tb0 = time.monotonic()
            time.sleep(36)
            R["hctl_bench_damage_updates_per_s"] = round(dc.rate(tb0, tb0 + 31), 2)
            rp = os.path.expanduser("~/.local/state/clipper/chart-reports.jsonl")
            reps = [json.loads(l) for l in open(rp) if '"pan_zoom"' in l]
            R["hctl_bench_report"] = reps[-1] if reps else None
        except Exception as e:
            R["hctl_bench"] = f"error {e}"
    if a.soak_min > 0:
        S = []
        end = time.monotonic() + a.soak_min * 60
        while time.monotonic() < end and proc.poll() is None:
            ge.run(30)
            S.append(sample())
        R["soak"] = S
    R["alive_at_end"] = proc.poll() is None
    R["final"] = sample()
    dc.stop = True
    finish(a, R, proc)


def finish(a, R, proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
    R["rc"] = proc.returncode
    with open(os.path.join(a.out, f"{a.name}.json"), "w") as f:
        json.dump(R, f, indent=1)
    print(json.dumps({k: v for k, v in R.items() if k not in ("soak",)}, indent=1))


if __name__ == "__main__":
    try:
        main()
    finally:
        # Never leave an app we started behind, even if it detached into its own session.
        me = os.getpid()
        for p in os.listdir("/proc"):
            if p.isdigit() and int(p) in _started:
                try:
                    os.kill(int(p), signal.SIGKILL)
                except OSError:
                    pass
