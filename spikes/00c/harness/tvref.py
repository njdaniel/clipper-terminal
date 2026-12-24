#!/usr/bin/env python3
"""Proof 0C reference run: TradingView Desktop measured the way 0C measures Clipper (a reference for D27, not a
pass/fail check). The workloads differ: TradingView loads live data over the network into its own chart engine,
while Clipper reads fixtures, so the numbers say what a commercial Chromium-based charting app costs on the same
machine, not which is faster at the same job.

  python3 -I spikes/00c/harness/tvref.py --profile <copy of ~/.config/TradingView> --out <run_dir>
         [--tv /opt/TradingView/tradingview] [--display :91] [--symbols NASDAQ:AAPL,NASDAQ:MSFT,...]
         [--bench-runs 5] [--bench-seconds 30] [--visible 300] [--switches 50] [--idle 300] [--interval 20]
         [--soak 0] [--cycle 600] [--timeout 120]

Never touches the real profile: --profile must be a copy (the script refuses ~/.config/TradingView itself and any
path inside the repository, since the profile holds session cookies). Electron's single-instance lock lives in the
user-data directory, so the copy does not collide with a TradingView the user has open.

Steps (one launch):
  startup   spawn → the chart API (window.TradingViewApi / tvWidget) answers and the series has bars; the page's
            own navigation timing is recorded too. Then --idle seconds idle (memory sampled).
  bench     --bench-runs runs of a scripted pan/zoom over --bench-seconds, the same gesture as Clipper's
            panZoomBenchmark (chart.js): width = visible x (1 + 0.2 sin(2 pi t/6)), centre swept across the loaded
            bars with period 15 s, applied once per animation frame through the time scale (setBarSpacing +
            setRightOffset; the site API's setVisibleRange throws "Not implemented"); frame times from requestAnimationFrame
            in the page; the same statistics (median/p5/p1 FPS, p99/max frame ms, worst 1 s window).
  switch    --switches symbol changes round-robin over --symbols: setSymbol's callback, then until the new series
            has bars and two animation frames have passed (time to drawn).
  soak      optional (--soak seconds): repeat bench + 10 switches every --cycle seconds, memory sampled throughout
            (10.8-style evidence, whole tree; judged by eye or memreport-style analysis afterwards).
Memory: every --interval s, PSS + SwapPss (smaps_rollup) per process of TradingView's tree, grouped by Chromium
process type (browser, gpu-process, renderer, utility, zygote, crashpad), written to mem.jsonl.
Writes env.json, events.jsonl, mem.jsonl, bench.jsonl, switches.jsonl, summary.json.

The DevTools port is bound to 127.0.0.1 (Chromium's default) on a free port, and the process group is stopped at
exit. No input is injected; everything goes through the page's own chart API.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import socket
import statistics as st
import struct
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import memsample as ms  # noqa: E402  (mem(), procs(), descendants(), gpu_used_mib())

REPO = os.path.realpath(os.path.join(HERE, "..", "..", ".."))
REAL_PROFILE = os.path.realpath(os.path.expanduser("~/.config/TradingView"))


# ------------------------------------------------------------------ minimal CDP client (stdlib, RFC 6455, no TLS)
class CDP:
    def __init__(self, ws_url: str, timeout: float = 60):
        assert ws_url.startswith("ws://127.0.0.1:") or ws_url.startswith("ws://localhost:"), ws_url
        hostport, path = ws_url[5:].split("/", 1)
        host, port = hostport.split(":")
        self.s = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.s.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake: connection closed")
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket handshake failed: " + resp.split(b"\r\n", 1)[0].decode(errors="replace"))
        self.buf = resp.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, text: str):
        data = text.encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv_msg(self) -> dict:
        parts = []
        while True:
            b0, b1 = self._recv_exact(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)          # server frames are not masked
            op = b0 & 0x0F
            if op == 0x8:
                raise ConnectionError("websocket closed by peer")
            if op == 0x9:                            # ping: answer with pong
                self.s.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op in (0x1, 0x0):
                parts.append(payload)
                if b0 & 0x80:
                    return json.loads(b"".join(parts))

    def call(self, method: str, **params):
        self.next_id += 1
        mid = self.next_id
        self._send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            m = self._recv_msg()
            if m.get("id") == mid:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})

    def eval(self, expr: str, timeout_ms: int = 120_000):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True, timeout=timeout_ms)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            raise RuntimeError("page exception: " + str(d.get("exception", {}).get("description") or d.get("text")))
        return r.get("result", {}).get("value")


# ------------------------------------------------------------------ page-side snippets
API = "(window.TradingViewApi || window.tvWidget || (window.TradingView && window.TradingView.widget) || null)"
BARS = f"""(() => {{ const api = {API}; if (!api || typeof api.activeChart !== 'function') return -1;
  const d = api.activeChart().getSeries?.()?.data?.(); if (!d) return 0;
  if (typeof d.size === 'function') return d.size(); let n = 0; if (typeof d.each === 'function') d.each(() => {{ n++; }});
  else if (Array.isArray(d)) n = d.length; return n; }})()"""
TIMES = f"""(() => {{ const api = {API}; const d = api.activeChart().getSeries().data(); const t = [];
  if (typeof d.each === 'function') d.each((_i, v) => {{ t.push(Array.isArray(v) ? v[0] : (typeof v.time === 'number' ? v.time : Date.parse(v.time) / 1000)); }});
  else for (const b of d) t.push(typeof b.time === 'number' ? b.time : Date.parse(b.time) / 1000);
  return t.map((x) => x > 1e12 ? x / 1000 : x); }})()"""


def bench_js(seconds: float, visible: int) -> str:
    # the same gesture and statistics as Clipper's panZoomBenchmark (spikes/00b/shell/ui/chart.js). TradingView's
    # site API has setVisibleRange but it throws "Not implemented" (Desktop 3.5.1), so the gesture drives the time
    # scale instead: zoom = setBarSpacing(width_px / visible bars), pan = setRightOffset(right edge - last bar), which
    # is the same logical range Clipper sets with setVisibleLogicalRange. The user's spacing/offset are restored.
    return f"""(async () => {{
  const api = {API}; const chart = api.activeChart(); const tsc = chart.getTimeScale();
  const total = {BARS}; const visible = Math.min({visible}, Math.max(10, total - 1));
  const saved = {{ spacing: tsc.barSpacing(), offset: tsc.rightOffset() }};
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const q = (s, p) => s[Math.min(s.length - 1, Math.max(0, Math.floor(p * (s.length - 1))))];
  const dts = []; const start = performance.now(); let prev = start; let errors = 0; let lastErr = null;
  for (;;) {{
    const now = await frame(); const el = (now - start) / 1000; if (el >= {seconds}) break;
    dts.push(now - prev); prev = now;
    const width = visible * (1 + 0.2 * Math.sin(2 * Math.PI * el / 6));
    const centre = visible / 2 + (total - visible) * (0.5 - 0.5 * Math.cos(2 * Math.PI * el / 15));
    try {{ tsc.setBarSpacing(tsc.width() / width); tsc.setRightOffset(centre + width / 2 - (total - 1)); }}
    catch (e) {{ errors++; lastErr = String(e); }}
  }}
  const elapsed = prev - start; let t = 0, w = 0, worst = Infinity; const ends = [];
  for (const dt of dts) {{ t += dt; ends.push(t); }}
  for (let lo = 0; lo + 1000 <= elapsed; lo += 250) {{
    while (w < ends.length && ends[w] < lo) w++;
    let n = 0; for (let j = w; j < ends.length && ends[j] < lo + 1000; j++) n++; worst = Math.min(worst, n); }}
  const fps = dts.slice(1).map((dt) => 1000 / dt).sort((a, b) => a - b); const ms = dts.slice(1).sort((a, b) => a - b);
  try {{ tsc.setBarSpacing(saved.spacing); tsc.setRightOffset(saved.offset); }} catch (e) {{}}
  return {{ kind: 'pan_zoom', method: 'timescale', seconds: {seconds}, elapsed_ms: elapsed,
    min_1s_fps: Number.isFinite(worst) ? worst : null, visible_bars: visible, loaded_bars: total, frames: fps.length,
    median_fps: q(fps, 0.5), p5_fps: q(fps, 0.05), p1_fps: q(fps, 0.01), max_frame_ms: ms[ms.length - 1],
    p99_frame_ms: q(ms, 0.99), set_range_errors: errors, last_error: lastErr, symbol: chart.symbol(),
    resolution: String(chart.resolution()), device_pixel_ratio: window.devicePixelRatio, viewport: [innerWidth, innerHeight] }};
}})()"""


def switch_js(symbol: str, timeout_ms: int) -> str:
    return f"""(async () => {{
  const api = {API}; const chart = api.activeChart(); const frame = () => new Promise((r) => requestAnimationFrame(r));
  const count = () => {{ const d = chart.getSeries?.()?.data?.(); if (!d) return 0; if (typeof d.size === 'function') return d.size();
    let n = 0; if (typeof d.each === 'function') d.each(() => {{ n++; }}); else if (Array.isArray(d)) n = d.length; return n; }};
  const t0 = performance.now(); let cb = null;
  await new Promise((resolve) => {{ chart.setSymbol({json.dumps(symbol)}, () => {{ cb = performance.now(); resolve(); }});
    setTimeout(resolve, {timeout_ms}); }});
  while (count() === 0 && performance.now() - t0 < {timeout_ms}) await frame();
  await frame(); await frame(); const drawn = performance.now();
  return {{ symbol: chart.symbol(), requested: {json.dumps(symbol)}, callback_ms: cb === null ? null : cb - t0,
    drawn_ms: drawn - t0, bars: count(), timed_out: cb === null || drawn - t0 >= {timeout_ms} }};
}})()"""


# ------------------------------------------------------------------ process tree memory
def ptype(cmd: str) -> str:
    for tok in cmd.split():
        if tok.startswith("--type="):
            return tok.split("=", 1)[1]
    return "crashpad" if "crashpad" in cmd else "browser"


def sample(root: int) -> dict:
    table = ms.procs()
    pids = ({root} | ms.descendants(root, table)) & set(table)
    groups: dict[str, dict] = {}
    for pid in sorted(pids):
        m = ms.mem(pid)
        if not m:
            continue
        g = groups.setdefault(ptype(table[pid]["cmd"]), {"pss_kib": 0, "swap_pss_kib": 0, "rss_kib": 0, "n": 0, "pids": []})
        g["pss_kib"] += m[0]; g["rss_kib"] += m[1]; g["swap_pss_kib"] += m[2]; g["n"] += 1; g["pids"].append(pid)
    tot = sum(g["pss_kib"] + g["swap_pss_kib"] for g in groups.values())
    return {"t": round(time.time(), 3), "groups": groups, "footprint_kib": tot, "gpu_used_mib": ms.gpu_used_mib(),
            "mem_available_kib": int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("MemAvailable")))}


# ------------------------------------------------------------------ run
def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def check_profile(path: str) -> str:
    p = os.path.realpath(path)
    if p == REAL_PROFILE or p.startswith(REAL_PROFILE + os.sep):
        sys.exit("refusing: --profile is the real TradingView profile; pass a copy (cp -a ~/.config/TradingView <dir>)")
    if p == REPO or p.startswith(REPO + os.sep):
        sys.exit("refusing: --profile is inside the repository (it holds session cookies)")
    if not os.path.isdir(p):
        sys.exit(f"--profile {p}: not a directory")
    for lock in ("SingletonLock", "SingletonSocket", "SingletonCookie"):   # stale locks copied from a running app
        try:
            os.unlink(os.path.join(p, lock))
        except OSError:
            pass
    return p


def page_target(port: int, deadline: float, proc=None) -> dict:
    last = None
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:   # it exited: say so now, not after the timeout
            raise RuntimeError(f"TradingView exited with {proc.returncode} before a page target appeared (see tv.log)")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                ts = json.load(r)
            last = [t.get("url") for t in ts]
            for t in ts:
                if t.get("type") == "page" and "tradingview.com" in t.get("url", "") and t.get("webSocketDebuggerUrl"):
                    return t
        except OSError:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"no TradingView page target on port {port}; targets seen: {last}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tv", default="/opt/TradingView/tradingview")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--display", default=os.environ.get("DISPLAY"))
    ap.add_argument("--symbols", default="NASDAQ:AAPL,NASDAQ:MSFT,NASDAQ:NVDA,NYSE:JPM,AMEX:SPY")
    ap.add_argument("--bench-runs", type=int, default=5)
    ap.add_argument("--bench-seconds", type=float, default=30)
    ap.add_argument("--visible", type=int, default=300)
    ap.add_argument("--switches", type=int, default=50)
    ap.add_argument("--idle", type=float, default=300)
    ap.add_argument("--interval", type=float, default=20)
    ap.add_argument("--soak", type=float, default=0)
    ap.add_argument("--cycle", type=float, default=600)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--extra-arg", action="append", default=[], help="extra TradingView/Chromium switch (repeatable)")
    a = ap.parse_args()
    if not a.display:
        sys.exit("no --display and no DISPLAY")
    profile = check_profile(a.profile)
    os.makedirs(a.out, exist_ok=True)
    symbols = [s for s in a.symbols.split(",") if s]
    port = free_port()
    files = {k: open(os.path.join(a.out, f"{k}.jsonl"), "a") for k in ("events", "mem", "bench", "switches")}

    def log(kind: str, rec: dict):
        files[kind].write(json.dumps(rec) + "\n"); files[kind].flush()

    def event(name: str, **kw):
        log("events", {"event": name, "t": round(time.time(), 3), **kw}); print(time.strftime("%H:%M:%S"), name, kw, flush=True)

    # X11 on the given display only: Electron otherwise follows the session's Wayland hints (and exits on a virtual
    # X display with "Failed to connect to Wayland display"), or would open on the real Wayland desktop.
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY",)}
    env.update(DISPLAY=a.display, XDG_SESSION_TYPE="x11", GDK_BACKEND="x11", ELECTRON_OZONE_PLATFORM_HINT="x11")
    cmd = [a.tv, f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
           "--remote-debugging-address=127.0.0.1", "--ozone-platform=x11", *a.extra_arg]
    envrec = {"tv": a.tv, "tv_version": (subprocess.run(["dpkg-query", "-W", "-f=${Version}", "tradingview"],
                                                       capture_output=True, text=True).stdout or None),
              "display": a.display, "args": vars(a) | {"profile": "<copy>"},
              "session": {k: os.environ.get(k) for k in ("XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "GDK_BACKEND")},
              "swap": {"swappiness": ms.read("/proc/sys/vm/swappiness").strip()}}
    json.dump(envrec, open(os.path.join(a.out, "env.json"), "w"), indent=1)

    t_spawn = time.time()
    proc = subprocess.Popen(cmd, env=env, stdout=open(os.path.join(a.out, "tv.log"), "w"), stderr=subprocess.STDOUT,
                            start_new_session=True)
    event("spawned", pid=proc.pid)
    summary: dict = {"reference_only": True}
    last_sample = 0.0

    def maybe_sample(force=False):
        nonlocal last_sample
        if force or time.time() - last_sample >= a.interval:
            log("mem", sample(proc.pid)); last_sample = time.time()

    try:
        deadline = t_spawn + a.timeout
        tgt = page_target(port, deadline, proc)
        cdp = CDP(tgt["webSocketDebuggerUrl"])
        while True:
            maybe_sample()
            try:
                n = cdp.eval(BARS)
            except RuntimeError:
                n = -1
            if isinstance(n, int) and n > 0:
                break
            if time.time() > deadline:
                shot = cdp.call("Page.captureScreenshot", format="png").get("data")
                if shot:
                    open(os.path.join(a.out, "not-ready.png"), "wb").write(base64.b64decode(shot))
                raise TimeoutError(f"chart API not ready after {a.timeout} s (bars={n}); see not-ready.png "
                                   "(signed out? the copy may need the real profile's session)")
            time.sleep(0.25)
        ready = time.time() - t_spawn
        nav = cdp.eval("(() => { const n = performance.getEntriesByType('navigation')[0];"
                       " return n ? {dcl_ms: n.domContentLoadedEventEnd, load_ms: n.loadEventEnd} : null; })()")
        state = cdp.eval(f"(() => {{ const c = {API}.activeChart(); return {{symbol: c.symbol(), resolution: String(c.resolution())}}; }})()")
        summary["startup"] = {"spawn_to_chart_s": round(ready, 3), "navigation": nav, "chart": state, "bars": n}
        event("chart_ready", **summary["startup"])
        shot = cdp.call("Page.captureScreenshot", format="png").get("data")
        open(os.path.join(a.out, "ready.png"), "wb").write(base64.b64decode(shot))

        end = time.time() + a.idle                                   # idle: memory only
        event("idle_start", seconds=a.idle)
        while time.time() < end:
            maybe_sample(); time.sleep(1)
        maybe_sample(force=True)

        def bench_round(runs: int, tag: str):
            out = []
            for i in range(runs):
                r = cdp.eval(bench_js(a.bench_seconds, a.visible), timeout_ms=int((a.bench_seconds + 60) * 1000))
                r.update(run=i + 1, phase=tag, loadavg=list(os.getloadavg())); log("bench", r); out.append(r)
                event("bench", median_fps=r["median_fps"], p5_fps=r["p5_fps"], p99_frame_ms=r["p99_frame_ms"],
                      errors=r["set_range_errors"]); maybe_sample()
            return out

        def switch_round(count: int, tag: str, k0: int = 0):
            out = []
            for i in range(count):
                sym = symbols[(k0 + i + 1) % len(symbols)]
                r = cdp.eval(switch_js(sym, int(a.timeout * 1000)), timeout_ms=int(a.timeout * 1000) + 10_000)
                r.update(n=k0 + i + 1, phase=tag); log("switches", r); out.append(r); maybe_sample()
            event("switches", phase=tag, n=count, median_drawn_ms=med([r["drawn_ms"] for r in out]),
                  timed_out=sum(r["timed_out"] for r in out))
            return out

        def med(xs):
            xs = [x for x in xs if x is not None]
            return round(st.median(xs), 1) if xs else None

        b = bench_round(a.bench_runs, "bench")
        summary["bench"] = {k: med([r[k] for r in b]) for k in ("median_fps", "p5_fps", "p1_fps", "p99_frame_ms",
                                                                 "max_frame_ms", "min_1s_fps")}
        summary["bench"]["runs"] = len(b)
        s = switch_round(a.switches, "switch")
        summary["switch"] = {"n": len(s), "median_drawn_ms": med([r["drawn_ms"] for r in s]),
                             "p95_drawn_ms": (round(sorted(r["drawn_ms"] for r in s)[int(0.95 * (len(s) - 1))], 1) if s else None),
                             "median_callback_ms": med([r["callback_ms"] for r in s]),
                             "timed_out": sum(r["timed_out"] for r in s)}
        if a.soak > 0:
            end, k = time.time() + a.soak, a.switches
            cyc = 0
            while time.time() < end:
                cyc += 1; c0 = time.time(); event("cycle_start", cycle=cyc)
                bench_round(1, f"soak-{cyc}"); switch_round(10, f"soak-{cyc}", k); k += 10
                while time.time() < min(end, c0 + a.cycle):
                    maybe_sample(); time.sleep(1)
            summary["soak_cycles"] = cyc
        maybe_sample(force=True)
        samples = [json.loads(l) for l in open(os.path.join(a.out, "mem.jsonl"))]
        after_ready = [x for x in samples if x["t"] >= t_spawn + ready]
        summary["memory_mib"] = {
            "peak_footprint": round(max(x["footprint_kib"] for x in samples) / 1024, 1),
            "steady_footprint_median": round(st.median(x["footprint_kib"] for x in after_ready) / 1024, 1) if after_ready else None,
            "by_type_last": {g: round((v["pss_kib"] + v["swap_pss_kib"]) / 1024, 1) for g, v in samples[-1]["groups"].items()},
            "processes_last": sum(v["n"] for v in samples[-1]["groups"].values())}
        event("done")
    except Exception as e:                                           # record and still stop the app
        summary["error"] = f"{type(e).__name__}: {e}"
        event("error", error=summary["error"])
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=15)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
        print(json.dumps(summary, indent=1))
    sys.exit(1 if "error" in summary else 0)


if __name__ == "__main__":
    main()
