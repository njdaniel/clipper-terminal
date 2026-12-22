#!/usr/bin/env python3
"""Check the unchanged service's Host/Origin/bearer gates on the private CEF vdesk.
The disposable bearer stays in memory; only statuses and CORS headers are emitted.
"""
import http.client
import json
import os
from pathlib import Path
import socket
import struct

runtime = Path(os.environ["XDG_RUNTIME_DIR"])
display = os.environ["DISPLAY"]
assert display in (":96", ":97", ":98", ":99")
assert not os.environ.get("WAYLAND_DISPLAY")
assert (runtime / "cef-viability-marker").is_file()
assert (runtime / "display").read_text().strip() == display
origin = "http://clipper.localhost"

# Native UDS bootstrap: the exact private service and same peer UID as the shell.
body = b'{"attach_key":"cef-stage2-negative-probe"}'
with socket.socket(socket.AF_UNIX) as conn:
    conn.settimeout(10)
    conn.connect(str(runtime / "clipper/service.sock"))
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    assert uid == os.getuid()
    conn.sendall(b"POST /v1/bootstrap/webview HTTP/1.1\r\nHost: clipper\r\nContent-Type: application/json\r\n"
                 + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    with conn.makefile("rb") as reply:
        header, payload = reply.read().split(b"\r\n\r\n", 1)
    assert header.split()[1] == b"200"
    session = json.loads(payload)
assert session["expected_origins"] == [origin] and session["protocol_version"] == 1
port = session["port"]
host = f"127.0.0.1:{port}"
auth = "Bearer " + session["bearer"]

results = []
for name, method, headers, expected, cors in [
    ("app origin preflight", "OPTIONS", {"Origin": origin}, 204, origin),
    ("foreign origin preflight", "OPTIONS", {"Origin": "http://unrelated.localhost"}, 403, None),
    ("app origin with bearer", "GET", {"Origin": origin, "Authorization": auth}, 200, origin),
    ("app origin without bearer", "GET", {"Origin": origin}, 401, origin),
    ("foreign origin even with bearer", "GET", {"Origin": "http://unrelated.localhost", "Authorization": auth}, 403, None),
    ("wrong Host even with bearer", "GET", {"Origin": origin, "Authorization": auth, "Host": "unrelated.localhost"}, 421, None),
]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, "/v1/status", headers=headers)
        response = connection.getresponse()
        allow = response.getheader("Access-Control-Allow-Origin")
        response.read()
        results.append({"case": name, "status": response.status, "expected": expected,
                        "allow_origin": allow, "ok": response.status == expected and allow == cors})
    finally:
        connection.close()

print(json.dumps({"diagnostic": "vdesk software rendering, not a check 10 result",
                  "host": host, "checks": results}, indent=2))
raise SystemExit(0 if all(check["ok"] for check in results) else 1)
