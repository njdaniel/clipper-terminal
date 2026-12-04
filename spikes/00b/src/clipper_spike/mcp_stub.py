"""`clipper-mcp`: MCP server over stdio (official SDK, `mcp` 2.3) for the proof 0B spike.

  clipper-mcp --grant-file ~/.config/clipper/grants/<client>.token     (host configuration names only this)
  clipper-mcp --runtime-info

The adapter reaches the service only over the Unix socket, presenting its grant token in a header. It keeps
one event stream open (the "connection" whose behaviour under rotation and revocation check 6.8 tests):
* on rotation the old token keeps working for the grace period; when the stream closes the adapter re-reads
  the grant file and reconnects with the new token, and the principal stays the same;
* on revocation the stream closes and stays closed; tools return `grant_invalid`.
Stream state is written to <state>/mcp-<client>.json for the harness. Logs go to stderr (§8).
The halt_session tool accepts canonical session IDs. Requests require a nonempty grant file, and the service
enforces paper:halt.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time

from . import paths
from .peer import NativeConnection, NativeError, native_request


class GrantSession:
    def __init__(self, grant_file: str):
        self.grant_file = grant_file
        self.client = os.path.basename(grant_file).removesuffix(".token")
        self.status = {"client": self.client, "principal": None, "stream": "not_started", "reconnects": 0,
                       "ticks": 0, "closed_reason": None, "events": []}
        self._lock = threading.Lock()

    def token(self) -> str | None:
        try:
            with open(self.grant_file) as f:
                return f.read().strip() or None
        except (OSError, UnicodeError):
            return None

    def _save(self, event: str, **kw) -> None:
        with self._lock:
            self.status["events"].append({"t": time.time(), "event": event, **kw})
            self.status["events"] = self.status["events"][-50:]
            f = paths.state_dir() / f"mcp-{self.client}.json"
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.status))
            os.replace(tmp, f)
        print(f"clipper-mcp[{self.client}]: {event} {kw}", file=sys.stderr, flush=True)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        token = self.token()
        if not token:
            return 401, {"error": "grant_invalid"}
        return native_request(method, path, body, headers={"X-Clipper-Grant": token})

    def stream_forever(self) -> None:
        while True:
            token = self.token()
            if not token:
                self.status["stream"] = "closed"
                self._save("stream_stopped", reason="no_grant_file")
                return
            try:
                c = NativeConnection(timeout=None)
                c.request("GET", "/v1/mcp/stream", headers={"X-Clipper-Grant": token})
                r = c.getresponse()
            except NativeError as e:
                self._save("stream_error", error=e.code)
                time.sleep(1)
                continue
            if r.status != 200:
                self.status["stream"] = "closed"
                self.status["closed_reason"] = "grant_invalid"
                self._save("stream_refused", http_status=r.status)
                return
            self.status["stream"] = "open"
            self._save("stream_opened")
            last = None
            for line in r:
                ev = json.loads(line)
                last = ev
                if ev.get("event") == "tick":
                    self.status["ticks"] += 1
                    self.status["principal"] = ev["principal"]
                    if self.status["ticks"] % 8 == 0:
                        self._save("ticks", n=self.status["ticks"])
            c.close()
            self.status["stream"] = "closed"
            self.status["closed_reason"] = (last or {}).get("reason", "eof")
            self._save("stream_closed", reason=self.status["closed_reason"])
            # rotation: a new token may be in the grant file; reconnect once with it
            new = self.token()
            if new and new != token:
                self.status["reconnects"] += 1
                self._save("reconnecting_with_rotated_token")
                continue
            return


def main() -> int:
    if "--runtime-info" in sys.argv:
        from .cli import out, runtime_info
        out(runtime_info())
        return 0
    if "--grant-file" not in sys.argv:
        print("usage: clipper-mcp --grant-file PATH | --runtime-info", file=sys.stderr)
        return 2
    grant_file = os.path.expanduser(sys.argv[sys.argv.index("--grant-file") + 1])
    session = GrantSession(grant_file)
    try:
        code, who = session.call("GET", "/v1/mcp/whoami")
    except NativeError as e:
        print(f"clipper-mcp: refused: {e.code}: {e.detail}", file=sys.stderr)
        return 3
    if code != 200:
        print(f"clipper-mcp: grant rejected ({code}): {who}", file=sys.stderr)
        return 1
    session.status["principal"] = who["principal"]
    threading.Thread(target=session.stream_forever, daemon=True).start()

    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="clipper", version="0b-spike")

    @server.tool()
    def whoami() -> dict:
        """The principal this adapter acts as (derived on the server from the grant)."""
        code, body = session.call("GET", "/v1/mcp/whoami")
        return body if code == 200 else {"error": "grant_invalid", "http_status": code}

    @server.tool()
    def stream_state() -> dict:
        """State of this adapter's event stream to the Clipper service."""
        return {k: v for k, v in session.status.items() if k != "events"}

    @server.tool()
    def halt_session(session_id: str, reason: str = "") -> dict:
        """Suspend a paper session's strategy and new submits while leaving working orders live."""
        if not isinstance(session_id, str) or re.fullmatch(r"[0-9a-f]{12}", session_id) is None:
            return {"error": "invalid_session_id"}
        target = f"/v1/sessions/{session_id}/halt"
        code, body = session.call("POST", target, {"reason": reason})
        return body if code == 200 else {**body, "http_status": code}

    server.run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
