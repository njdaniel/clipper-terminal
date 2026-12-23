#!/usr/bin/env python3
"""Proof 0C: send one command to the shell's harness socket (shell started with CLIPPER_HARNESS=1).

  python3 -I hctl.py windows
  python3 -I hctl.py detach [symbol] [timeframe]
  python3 -I hctl.py close chart-<n>
  python3 -I hctl.py bench [label=main] [seconds=30] [visible=10000] [cells=all|focused]   (cells: E3 grid windows)
  python3 -I hctl.py reconnect [label=main]
  python3 -I hctl.py probe chart-<n>        (checks 13.2/13.3; report kind privilege_probe)
  python3 -I hctl.py denied                 (navigations and new windows the shell refused)
Prints the JSON reply; exit 1 if it is not ok. The socket is $XDG_RUNTIME_DIR/clipper/harness.sock.
"""
import json, os, socket, sys

def call(req: dict, timeout: float = 30) -> dict:
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "clipper", "harness.sock")
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout); s.connect(path)
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk: break
            buf += chunk
    return json.loads(buf)

def main(argv):
    if not argv: sys.exit(__doc__)
    cmd, rest = argv[0], argv[1:]
    req = {"cmd": cmd}
    if cmd == "detach":
        req.update(dict(zip(("symbol", "timeframe"), rest)))
    elif cmd in ("close", "probe"):
        req["label"] = rest[0]
    elif cmd == "reconnect":
        req["label"] = rest[0] if rest else "main"
    elif cmd == "bench":
        req["label"] = rest[0] if rest else "main"
        if rest[1:]: req["seconds"] = float(rest[1])
        if rest[2:]: req["visible"] = int(rest[2])
        if rest[3:]: req["cells"] = rest[3]
    r = call(req)
    print(json.dumps(r))
    return 0 if r.get("ok") else 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
