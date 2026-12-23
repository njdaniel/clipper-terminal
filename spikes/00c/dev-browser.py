#!/usr/bin/env python3
"""Proof 0C dev tool: the chart page in an ordinary browser, for fast UI iteration. NEVER SHIPPED.

    python3 -I spikes/00c/dev-browser.py [--port 5174]      then open http://127.0.0.1:5174/

* Serves spikes/00b/shell/ui/ straight from disk on every request (no cache), so an edit to chart.js,
  style.css or index.html shows on a browser reload: no shell rebuild.
* Injects /dev-shim.js before chart.js. It stands in for the Tauri commands the page calls
  (chart_bootstrap, chart_report, chart_state, detach_chart), so chart.js runs unchanged.
* Proxies only the chart's routes (fixtures, bars, indicators, trades, workspace) to the running dev service. The proxy itself gets a webview
  bearer over the service's Unix socket (peer UID checked, as the shell does) and sends the shell's origin;
  the bearer never reaches the browser. The service's own Host/Origin/bearer checks are unchanged.
* Binds 127.0.0.1 only and refuses any Host header other than its own (DNS-rebinding guard).
* Browser reports go to <state>/clipper/chart-reports-browser.jsonl, apart from the shell's reports:
  browser numbers measure a different engine and do not count for checks 10 and 12.

Needs the dev service (spikes/00c/dev-run.sh starts it; this tool does not). Python stdlib only.
"""
import argparse
import http.client
import json
import os
import re
import socket
import struct
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UI = REPO / "spikes/00b/shell/ui"
SOCK = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "clipper/service.sock"
PROTOCOL_VERSION = 1
PROXIED = ("/v1/fixtures", "/v1/bars", "/v1/indicators", "/v1/trades", "/v1/workspace/changes", "/v1/symbols/search",
           "/v1/replay/ticks", "/v1/replay/provisional", "/v1/replay/at")
WS_CHART = re.compile(r"/v1/workspace/charts/(main|chart-[0-9]{1,6}|b[0-9]{1,6})")   # GET and POST
WS_DRAW = re.compile(r"/v1/workspace/(drawings(/d[0-9a-f]{12})?|templates|layouts|windows)")   # GET and POST (D37, E2)
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".md": "text/plain; charset=utf-8"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'")   # E3: grid cells are same-origin frames

SHIM = r"""// dev-browser shim (spikes/00c/dev-browser.py): stands in for the shell's Tauri commands. Never shipped.
"use strict";
(() => {
  let n = 0;
  const post = (path, body) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(body) });
  const cmds = {
    // the proxy holds the real bearer; the page only needs a port (this server) and something to send
    chart_bootstrap: async () => ({ port: +location.port, bearer: "dev-proxy", epoch: "dev", bearer_id: "dev" }),
    chart_report: async ({ payload }) => { await post("/dev/report", payload); },
    chart_state: async () => {},
    detach_chart: async ({ symbol, timeframe }) => {
      n += 1;
      const u = `/?chart=b${n}&symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`;
      window.open(u, `chart-b${n}`, "width=960,height=600");
    },
  };
  window.__TAURI_INTERNALS__ = { invoke: (cmd, args) => {
    const f = cmds[cmd];
    return f ? f(args || {}) : Promise.reject(new Error(`dev-browser: no stand-in for ${cmd}`));
  } };
  document.title += " (browser dev)";
})();
"""


class Service:
    """Bearer and port from the dev service's native socket, renewed on demand."""

    def __init__(self):
        self.port = None
        self.bearer = None
        self.origin = None

    def _native(self, method: str, path: str, body: dict | None = None) -> dict:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(str(SOCK))
        _pid, uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                           struct.calcsize("3i")))
        if uid != os.getuid():
            s.close()
            raise RuntimeError(f"socket served by uid {uid}, expected {os.getuid()}")
        data = json.dumps(body).encode() if body is not None else b""
        s.sendall(f"{method} {path} HTTP/1.1\r\nHost: clipper\r\nContent-Type: application/json\r\n"
                  f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
        raw = b""
        while chunk := s.recv(65536):
            raw += chunk
        s.close()
        head, _, payload = raw.partition(b"\r\n\r\n")
        status = int(head.split()[1])
        if status != 200:
            raise RuntimeError(f"{path}: http {status}: {payload[:200]!r}")
        return json.loads(payload)

    def renew(self):
        hello = self._native("GET", "/v1/hello")
        if hello.get("protocol_version") != PROTOCOL_VERSION:
            raise RuntimeError(f"service speaks protocol {hello.get('protocol_version')}, expected {PROTOCOL_VERSION}")
        b = self._native("POST", "/v1/bootstrap/webview", {"attach_key": "dev-browser"})
        self.port, self.bearer, self.origin = b["port"], b["bearer"], b["expected_origins"][0]

    def get(self, path_qs: str, method: str = "GET", body: bytes | None = None) -> tuple[int, bytes]:
        for attempt in range(2):
            if self.bearer is None or attempt:
                self.renew()
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
                hdr = {"Authorization": "Bearer " + self.bearer, "Origin": self.origin}
                if body is not None:
                    hdr["Content-Type"] = "application/json"
                c.request(method, path_qs, body=body, headers=hdr)
                r = c.getresponse()
                body = r.read()
                c.close()
            except OSError:
                if attempt:
                    raise
                continue                                   # service restarted on a new port: renew and retry
            if r.status == 401 and not attempt:
                continue
            return r.status, body
        raise RuntimeError("unreachable")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=5174)
    ap.add_argument("--state", default=os.path.expanduser("~/vms/clipper-0b/build-0c/sandbox/state"),
                    help="where chart-reports-browser.jsonl goes (default: the dev-run sandbox)")
    a = ap.parse_args()
    svc = Service()
    reports = Path(a.state) / "clipper/chart-reports-browser.jsonl"
    reports.parent.mkdir(parents=True, exist_ok=True)
    hosts = {f"127.0.0.1:{a.port}", f"localhost:{a.port}"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            sys.stderr.write("dev-browser: " + (fmt % args) + "\n")

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):   # the page went away mid-response (e.g. a long poll)
                pass

        def _host_ok(self) -> bool:
            if self.headers.get("Host") in hosts:
                return True
            self._send(403, b'{"error":"host_not_allowed"}')
            return False

        def do_GET(self):
            if not self._host_ok():
                return
            path = self.path.split("?", 1)[0]
            if path.startswith(PROXIED) or path.startswith("/v1/"):
                if path not in PROXIED and not WS_CHART.fullmatch(path) and not WS_DRAW.fullmatch(path):
                    return self._send(404, b'{"error":"not_found"}')
                try:
                    code, body = svc.get(self.path)
                except Exception as e:                      # noqa: BLE001 - dev tool: show the reason
                    return self._send(502, json.dumps({"error": "service_unreachable", "detail": str(e)}).encode())
                return self._send(code, body)
            if path == "/dev-shim.js":
                return self._send(200, SHIM.encode(), TYPES[".js"])
            rel = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
            f = (UI / rel).resolve()
            if UI not in f.parents or not f.is_file() or f.suffix not in TYPES or f.name.startswith("probe"):
                return self._send(404, b'{"error":"not_found"}')
            body = f.read_bytes()
            if rel == "index.html":
                body = body.replace(b'<script src="chart.js"', b'<script src="dev-shim.js" defer></script>\n'
                                                               b'<script src="chart.js"', 1)
            self._send(200, body, TYPES[f.suffix])

        def do_POST(self):
            if not self._host_ok():
                return
            same_origin = self.headers.get("Origin") in {f"http://{h}" for h in hosts}
            if not same_origin or (self.path != "/dev/report" and not WS_CHART.fullmatch(self.path)
                                   and not WS_DRAW.fullmatch(self.path)):
                return self._send(404, b'{"error":"not_found"}')
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                return self._send(413, b'{"error":"too_large"}')
            if self.path != "/dev/report":                  # workspace change: pass through to the service
                try:
                    code, body = svc.get(self.path, "POST", self.rfile.read(n))
                except Exception as e:                      # noqa: BLE001
                    return self._send(502, json.dumps({"error": "service_unreachable", "detail": str(e)}).encode())
                return self._send(code, body)
            try:
                payload = json.loads(self.rfile.read(n))
            except ValueError:
                return self._send(400, b'{"error":"bad_json"}')
            rec = {"t": time.time(), "engine": "browser", "user_agent": self.headers.get("User-Agent"),
                   "report": payload}
            with reports.open("a") as fh:
                fh.write(json.dumps(rec) + "\n")
            self._send(200, b'{"ok":true}')

    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print(f"dev-browser: http://127.0.0.1:{a.port}/  (UI from {UI}; reports to {reports}; Ctrl-C to stop)",
          flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
