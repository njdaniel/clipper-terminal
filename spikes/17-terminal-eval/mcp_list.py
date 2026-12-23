#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Start an MCP stdio server, send initialize + tools/list, print tool names. Usage: mcp_list.py CMD..."""
import json, subprocess, sys, time
p = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
def send(o): p.stdin.write(json.dumps(o) + "\n"); p.stdin.flush()
def recv():
    line = p.stdout.readline()
    return json.loads(line) if line else None
send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e17-probe", "version": "0"}}})
init = recv()
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
tl = recv()
p.terminate()
print(json.dumps({"server": (init or {}).get("result", {}).get("serverInfo"), "protocol": (init or {}).get("result", {}).get("protocolVersion"),
                  "tools": [t["name"] for t in (tl or {}).get("result", {}).get("tools", [])]}))
