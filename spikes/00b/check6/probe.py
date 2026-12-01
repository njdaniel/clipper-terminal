"""Proof 0B check 6 probe (runs IN the guest as `clipper`, under a Clipper runtime's python).

  probe.py <part> [args]     parts: hello, bind, rest, tickets, rotation, relay, mcp, raw-root-connect
Prints one JSON object per part. Bearers and tickets are obtained exactly as a same-user native client can
(the threat model, D2, puts same-user processes inside the boundary); they are never printed.
"""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time

from clipper_spike.peer import NativeError, native_request

ORIGIN = "clipper://localhost"


def out(obj):
    print(json.dumps(obj, indent=1, default=str))


def boot(attach: str) -> dict:
    code, b = native_request("POST", "/v1/bootstrap/webview", {"attach_key": attach})
    assert code == 200, b
    return b


def http_req(port, method, path, headers=None, body=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{port}")
    data = json.dumps(body).encode() if body is not None else None
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if data is not None:
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", str(len(data)))
    c.endheaders(data)
    r = c.getresponse()
    raw = r.read()
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    try:
        b = json.loads(raw) if raw else None
    except ValueError:
        b = raw.decode(errors="replace")
    return r.status, b, hdrs


class WS:
    def __init__(self, sock, leftover):
        self.sock, self.buf = sock, leftover

    def close(self):
        self.sock.close()


def ws_open(port, path, origin, protocols, host=None, timeout=5.0):
    """Raw RFC 6455 client handshake. Returns (status, selected_subprotocol, socket_or_None)."""
    s = socket.create_connection(("127.0.0.1", port), timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    lines = [f"GET {path} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}", "Upgrade: websocket",
             "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
    if origin is not None:
        lines.append(f"Origin: {origin}")
    if protocols:
        lines.append("Sec-WebSocket-Protocol: " + ", ".join(protocols))
    s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    head = buf.split(b"\r\n\r\n", 1)[0].decode(errors="replace").split("\r\n")
    status = int(head[0].split()[1]) if head and len(head[0].split()) > 1 else 0
    hdrs = {l.split(":", 1)[0].lower(): l.split(":", 1)[1].strip() for l in head[1:] if ":" in l}
    if status != 101:
        s.close()
        return status, None, None
    return status, hdrs.get("sec-websocket-protocol"), WS(s, buf.split(b"\r\n\r\n", 1)[1])


def ws_read_frame(w, timeout=5.0):
    s = w.sock
    s.settimeout(timeout)
    buf = w.buf

    def need(n):
        nonlocal buf
        while len(buf) < n:
            c = s.recv(4096)
            if not c:
                raise EOFError
            buf += c
        d, buf = buf[:n], buf[n:]
        return d
    b0, b1 = need(2)
    ln = b1 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", need(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", need(8))[0]
    payload = need(ln)
    w.buf = buf
    op = b0 & 0x0F
    if op == 8:
        return "close", struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
    return "text", payload.decode(errors="replace")


def ticket(port, bearer, scopes, origin=ORIGIN):
    st, b, _ = http_req(port, "POST", "/v1/stream-tickets", {"Authorization": "Bearer " + bearer, "Origin": origin},
                        {"scopes": scopes})
    return st, (b or {}).get("ticket")


# ----------------------------------------------------------------------------------------------- parts
def part_hello():
    try:
        code, h = native_request("GET", "/v1/hello", check_version=False)
        _, st = native_request("GET", "/v1/status")
        out({"hello": h, "web_port": st["web_port"], "so_reuseport": st["web_port_so_reuseport"]})
    except NativeError as e:
        out({"error": e.code, "detail": e.detail})


def part_bind(port):
    res = {}
    for name, reuse in (("plain", False), ("with_SO_REUSEPORT", True)):
        s = socket.socket()
        if reuse:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        try:
            s.bind(("127.0.0.1", port))
            res[name] = "BOUND (service port not held)"
        except OSError as e:
            res[name] = f"refused: {e.strerror}"
        finally:
            s.close()
    out(res)


def part_rest():
    b = boot("probe-rest")
    p, tok = b["port"], b["bearer"]
    A = {"Authorization": "Bearer " + tok}
    r = {}
    r["read_ok"] = http_req(p, "GET", "/v1/status", {**A, "Origin": ORIGIN})[0]
    r["write_ok"] = http_req(p, "POST", "/v1/notes", {**A, "Origin": ORIGIN}, {"text": "probe"})[0]
    r["no_bearer"] = http_req(p, "GET", "/v1/status", {"Origin": ORIGIN})[0]
    r["bad_bearer"] = http_req(p, "GET", "/v1/status", {"Authorization": "Bearer nope", "Origin": ORIGIN})[0]
    r["no_origin"] = http_req(p, "GET", "/v1/status", A)[0]
    r["wrong_origin"] = http_req(p, "GET", "/v1/status", {**A, "Origin": "http://evil.example"})[0]
    r["null_origin"] = http_req(p, "GET", "/v1/status", {**A, "Origin": "null"})[0]
    r["wrong_host"] = http_req(p, "GET", "/v1/status", {**A, "Origin": ORIGIN}, host="localhost:%d" % p)[0]
    st, _, h = http_req(p, "OPTIONS", "/v1/status", {"Origin": "http://evil.example",
                                                      "Access-Control-Request-Method": "GET"})
    r["preflight_evil"] = {"status": st, "acao": h.get("access-control-allow-origin")}
    st, _, h = http_req(p, "OPTIONS", "/v1/status", {"Origin": ORIGIN, "Access-Control-Request-Method": "GET",
                                                     "Access-Control-Request-Headers": "authorization"})
    r["preflight_webview"] = {"status": st, "acao": h.get("access-control-allow-origin")}
    out(r)


def part_tickets():
    b = boot("probe-tickets")
    p, tok = b["port"], b["bearer"]
    path = "/v1/stream?topic=status"
    r = {}
    st, t = ticket(p, tok, ["stream:status"])
    status, sel, s = ws_open(p, path, ORIGIN, ["clipper.v1", "ticket." + t])
    first = ws_read_frame(s) if s else None
    if s:
        s.close()
    r["valid"] = {"status": status, "selected_subprotocol": sel, "first_frame": first}
    r["reuse_after_use"] = ws_open(p, path, ORIGIN, ["clipper.v1", "ticket." + t])[0]
    # concurrent double redemption of one fresh ticket: exactly one may upgrade
    _, t2 = ticket(p, tok, ["stream:status"])
    results, barrier = [], threading.Barrier(2)

    def redeem():
        barrier.wait()
        results.append(ws_open(p, path, ORIGIN, ["clipper.v1", "ticket." + t2])[0])
    th = [threading.Thread(target=redeem) for _ in range(2)]
    [x.start() for x in th]
    [x.join() for x in th]
    r["concurrent_double_redemption"] = sorted(results)
    for name, kw in {
        "wrong_origin": dict(origin="http://evil.example"),
        "null_origin": dict(origin="null"),
        "no_origin": dict(origin=None),
        "wrong_host": dict(host=f"localhost:{p}"),
        "no_clipper_v1": dict(protocols_only_ticket=True),
    }.items():
        _, tk = ticket(p, tok, ["stream:status"])
        protos = ["ticket." + tk] if kw.pop("protocols_only_ticket", False) else ["clipper.v1", "ticket." + tk]
        r[name] = ws_open(p, path, kw.get("origin", ORIGIN), protos, host=kw.get("host"))[0]
    _, tk = ticket(p, tok, ["stream:status"])
    r["wrong_scope_topic_jobs"] = ws_open(p, "/v1/stream?topic=jobs", ORIGIN, ["clipper.v1", "ticket." + tk])[0]
    r["ticket_scope_beyond_bearer"] = ticket(p, tok, ["stream:jobs"])[0]
    r["ticket_without_origin"] = http_req(p, "POST", "/v1/stream-tickets", {"Authorization": "Bearer " + tok},
                                          {"scopes": ["stream:status"]})[0]
    r["no_ticket"] = ws_open(p, path, ORIGIN, ["clipper.v1"])[0]
    r["forged_ticket"] = ws_open(p, path, ORIGIN, ["clipper.v1", "ticket.AAAAforged"])[0]
    _, tk = ticket(p, tok, ["stream:status"])
    time.sleep(31)
    r["expired_after_31s"] = ws_open(p, path, ORIGIN, ["clipper.v1", "ticket." + tk])[0]
    out(r)


def part_ticket_for_epoch_test(phase, store):
    """phase=issue: get a ticket and keep it in a 0600 file; phase=use: try it (after a service restart)."""
    if phase == "issue":
        b = boot("probe-epoch")
        _, tk = ticket(b["port"], b["bearer"], ["stream:status"])
        fd = os.open(store, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, json.dumps({"ticket": tk, "port": b["port"], "epoch": b["epoch"]}).encode())
        os.close(fd)
        out({"issued_for_epoch": b["epoch"], "port": b["port"]})
    else:
        old = json.load(open(store))
        os.unlink(store)
        _, st = native_request("GET", "/v1/status")
        status = ws_open(st["web_port"], "/v1/stream?topic=status", ORIGIN, ["clipper.v1", "ticket." + old["ticket"]])[0]
        out({"old_epoch": old["epoch"], "new_epoch": st["epoch"], "old_port": old["port"], "new_port": st["web_port"],
             "old_ticket_on_new_service": status})


def part_rotation():
    b1 = boot("probe-rot")
    p = b1["port"]
    _, tk = ticket(p, b1["bearer"], ["stream:status"])
    status, _, s = ws_open(p, "/v1/stream?topic=status", ORIGIN, ["clipper.v1", "ticket." + tk])
    ws_read_frame(s)
    r = {"b1_before": http_req(p, "GET", "/v1/status", {"Authorization": "Bearer " + b1["bearer"], "Origin": ORIGIN})[0],
         "b1_stream_opened": status}
    t0 = time.time()
    b2 = boot("probe-rot")                                   # re-attach: rotates b1 out
    closed = None
    try:
        while time.time() - t0 < 5:
            kind, val = ws_read_frame(s)
            if kind == "close":
                closed = {"close_code": val, "seconds_after_rotation": round(time.time() - t0, 2)}
                break
            if '"closing"' in val:
                closed = {"closing_event": json.loads(val), "seconds_after_rotation": round(time.time() - t0, 2)}
    except (EOFError, OSError) as e:
        closed = closed or {"eof": str(e), "seconds_after_rotation": round(time.time() - t0, 2)}
    s.close()
    r["b1_stream_after_rotation"] = closed
    r["b1_after"] = http_req(p, "GET", "/v1/status", {"Authorization": "Bearer " + b1["bearer"], "Origin": ORIGIN})[0]
    r["b2"] = http_req(p, "GET", "/v1/status", {"Authorization": "Bearer " + b2["bearer"], "Origin": ORIGIN})[0]
    r["same_port_same_epoch"] = b1["port"] == b2["port"] and b1["epoch"] == b2["epoch"]
    out(r)


def part_relay(seconds):
    """Run a relay on a free loopback port that forwards to the service's web port, for `seconds`, while the
    host driver exercises the CLI, clipper-mcp and the shell. Reports what the relay saw (counts only)."""
    _, st = native_request("GET", "/v1/status")
    target = st["web_port"]
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(16)
    port = ls.getsockname()[1]
    seen = {"relay_port": port, "target_port": target, "connections": 0, "requests_with_authorization": 0,
            "requests_with_ticket": 0}
    print(json.dumps({"relay_listening": port}), flush=True)

    def pump(a, b, inspect):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                if inspect:
                    low = d.lower()
                    seen["requests_with_authorization"] += low.count(b"\nauthorization:")
                    seen["requests_with_ticket"] += low.count(b"ticket.")
                b.sendall(d)
        except OSError:
            pass
        finally:
            for x in (a, b):
                try:
                    x.close()
                except OSError:
                    pass

    def acceptor():
        while True:
            try:
                c, _ = ls.accept()
            except OSError:
                return
            seen["connections"] += 1
            u = socket.create_connection(("127.0.0.1", target))
            threading.Thread(target=pump, args=(c, u, True), daemon=True).start()
            threading.Thread(target=pump, args=(u, c, False), daemon=True).start()
    threading.Thread(target=acceptor, daemon=True).start()
    time.sleep(seconds)
    # what a relay could do even WITH a stolen bearer: the Host it forwards names the relay's port
    b = boot("probe-relay")
    seen["forward_with_valid_bearer_via_relay"] = http_req(
        port, "GET", "/v1/status", {"Authorization": "Bearer " + b["bearer"], "Origin": ORIGIN}, host=f"127.0.0.1:{port}")[0]
    seen["connections_from_others"] = seen["connections"] - 1
    ls.close()
    out(seen)


def part_mcp(strace_out):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    home = os.path.expanduser("~")
    gfile = f"{home}/.config/clipper/grants/probe.token"
    state = f"{home}/.local/state/clipper/mcp-probe.json"

    def cli(*args):
        p = subprocess.run(["clipper", *args], capture_output=True, text=True)
        return json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"raw": p.stdout + p.stderr}

    def st():
        try:
            d = json.load(open(state))
            return {k: d[k] for k in ("principal", "stream", "reconnects", "closed_reason")} | {"ticks": d["ticks"]}
        except (OSError, ValueError):
            return None

    def body(res):
        if getattr(res, "structuredContent", None):
            return res.structuredContent
        try:
            return json.loads(res.content[0].text)
        except Exception:
            return str(res)

    r = {"grant": cli("mcp", "grant", "--client", "probe", "--scopes", "paper:read")["body"]}
    r["grant_file_mode"] = oct(os.stat(gfile).st_mode & 0o777)

    async def run():
        cmd, args = "/usr/bin/clipper-mcp", ["--grant-file", gfile]
        if strace_out:
            cmd, args = "strace", ["-f", "-qq", "-e", "trace=connect", "-o", strace_out, "/usr/bin/clipper-mcp", *args]
        async with stdio_client(StdioServerParameters(command=cmd, args=args)) as (rd, wr):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                r["tools"] = sorted(t.name for t in (await s.list_tools()).tools)
                r["whoami_initial"] = body(await s.call_tool("whoami", {}))
                await asyncio.sleep(1.5)
                r["stream_initial"] = st()
                r["rotate"] = cli("mcp", "rotate", "--client", "probe", "--grace", "3")["body"]
                await asyncio.sleep(1.0)
                r["stream_1s_after_rotate_within_grace"] = st()
                await asyncio.sleep(4.0)
                r["stream_5s_after_rotate_after_grace"] = st()
                r["whoami_after_rotate"] = body(await s.call_tool("whoami", {}))
                r["revoke"] = cli("mcp", "revoke", "--client", "probe")["body"]
                await asyncio.sleep(1.5)
                r["stream_after_revoke"] = st()
                r["whoami_after_revoke"] = body(await s.call_tool("whoami", {}))
        r["grants_after"] = [g for g in cli("mcp", "grants")["body"] if g["client"] == "probe"]
    asyncio.run(run())
    out(r)


def part_raw_root_connect(sock_path):
    """Run as root: connect to the user's socket (root bypasses the 0700 directory) and send a request."""
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(sock_path)
    except OSError as e:
        out({"connect": f"failed: {e}"})
        return
    s.settimeout(3)
    try:
        s.sendall(b"GET /v1/hello HTTP/1.1\r\nHost: clipper\r\nConnection: close\r\n\r\n")
        data = s.recv(4096)
        out({"connect": "ok", "response_bytes": len(data), "response_head": data[:40].decode(errors="replace")})
    except OSError as e:
        out({"connect": "ok", "send_or_recv": f"failed: {e}"})


def part_fake_server(sock_path, seconds):
    """Run as root: listen at the user's socket path (service stopped) to test the clients' server-UID check."""
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    s = socket.socket(socket.AF_UNIX)
    s.bind(sock_path)
    os.chmod(sock_path, 0o666)
    s.listen(4)
    s.settimeout(seconds)
    print(json.dumps({"fake_server_listening": sock_path, "uid": os.getuid()}), flush=True)
    end = time.time() + seconds
    n = 0
    while time.time() < end:
        try:
            c, _ = s.accept()
            n += 1
            c.close()
        except socket.timeout:
            break
    s.close()
    os.unlink(sock_path)
    out({"fake_server_accepted": n})


if __name__ == "__main__":
    part, args = sys.argv[1], sys.argv[2:]
    {"hello": lambda: part_hello(), "bind": lambda: part_bind(int(args[0])), "rest": lambda: part_rest(),
     "tickets": lambda: part_tickets(), "rotation": lambda: part_rotation(),
     "epoch": lambda: part_ticket_for_epoch_test(args[0], args[1]),
     "relay": lambda: part_relay(float(args[0])), "mcp": lambda: part_mcp(args[0] if args else None),
     "raw-root-connect": lambda: part_raw_root_connect(args[0]),
     "fake-server": lambda: part_fake_server(args[0], float(args[1]))}[part]()
