# Check 6 webview confirmation on the reference workstation (answer 3)

> **Not needed (2026-12-13).** The reference machine now runs WebKitGTK 2.52.6
> (`libwebkit2gtk-4.1-0 2.52.6-0ubuntu0.24.04.2`), the version the guest passed 6.6, 6.7 and 6.9 on. The maintainer
> recorded the confirmation as resolved by the version match. The steps below are kept in case a later WebKitGTK
> update makes the versions differ again.

**Purpose:** confirm 6.6, 6.7 and 6.9 on the reference machine's WebKitGTK (2.52.3). The guest ran 2.52.6.
**Who:** the maintainer, once, by hand. It needs `sudo` for the install and the removal.
**Time:** about 10 minutes. Nothing stays installed afterwards.

## Steps

1. **Install** the M2 packages: `clipper-runtime-0.0.2` and `clipper` 0.0.2. They are built by
   `build/build-packages22.sh` into `~/vms/clipper-0b/build/debs/`.
   ```bash
   sudo apt-get install ~/vms/clipper-0b/build/debs/clipper-runtime-0.0.2_0.0.2_amd64.deb \
                        ~/vms/clipper-0b/build/debs/clipper_0.0.2_amd64.deb
   ```
2. **Launch** the shell in the desktop session, under XWayland (D7):
   ```bash
   GDK_BACKEND=x11 clipper-shell
   ```
   The shell starts `clipper.service` itself.
3. **Wait for the report.** After about 40 s, the window shows the probe result and the shell writes
   `~/.local/state/clipper/webview-report.json`. Press a key in the main window once; that runs the gesture test.
4. **Check** the report:
   ```bash
   python3 - <<'EOF'
   import json, os, urllib.parse
   d = json.load(open(os.path.expanduser("~/.local/state/clipper/webview-report.json")))
   s = d["page"]["steps"]; p = d["page"]["bootstrap"]["port"]
   print("6.6 HTTP origin/host:", s["rest_read"]["body"]["seen_origin"], s["rest_read"]["body"]["seen_host"], "(port", p, ")")
   print("6.6 WS origin/host:  ", s["ws"]["first_message"]["seen_origin"], s["ws"]["first_message"]["seen_host"])
   print("6.7 CSP violations:  ", sorted({v["blocked_uri"].split(":")[0] + ":" + v["directive"] for v in d["page"]["csp_violations"]}))
   print("6.7 CSP names port:  ", all(f"127.0.0.1:{p}" in x["csp"] for x in d["shell_served"]))
   print("6.9 navigation:      ", s["navigation_away"], "| denied:", sorted({x["kind"] for x in d["shell_denied"]}))
   print("6.9 detached window: ", urllib.parse.unquote((d["detached_window_url"] or "").split("#")[-1]))
   print("WebKit:", d["page"]["user_agent"])
   EOF
   ```
   **Expected:**
   - both origins `clipper://localhost`, and both hosts `127.0.0.1:<port>`;
   - CSP violations `['http:connect-src', 'https:connect-src', 'ws:connect-src']`;
   - "CSP names port" `True`;
   - navigation `stayed on bundled content`;
   - denied `['navigation', 'new_window']`, once the key has been pressed;
   - the detached window shows `detached=denied&error=Command bootstrap not allowed by ACL`.

   An origin of `null` here would be a **FAIL** of 6.6 on the reference WebKitGTK, and the Rust-bridge
   diagnostic would apply.
5. **Clean up:**
   ```bash
   systemctl --user stop clipper.service
   sudo apt-get purge clipper clipper-runtime-0.0.2
   ```
   User data under `~/.local/state/clipper` and `~/.config/clipper` is kept. Delete it by hand if you don't
   want it.
