// Proof 0B check 6 webview probe. Runs once at load inside the installed shell's webview and reports, via the
// shell's `report` command, what the webview could and could not do. Secrets are never put in the report.
"use strict";
const inv = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args || {});
const out = document.getElementById("out");
const r = { page_href: location.href, page_origin: location.origin, user_agent: navigator.userAgent,
            steps: {}, csp_violations: [], started: Date.now() };
document.addEventListener("securitypolicyviolation", (e) =>
  r.csp_violations.push({ blocked_uri: e.blockedURI, directive: e.violatedDirective, disposition: e.disposition }));

const wait = (ms) => new Promise((res) => setTimeout(res, ms));

function openWs(url, protocols, ms) {
  return new Promise((res) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; res(v); } };
    let ws;
    try { ws = new WebSocket(url, protocols); } catch (e) { return finish({ opened: false, error: String(e) }); }
    ws.onmessage = (e) => { finish({ opened: true, protocol: ws.protocol, first_message: JSON.parse(e.data) }); ws.close(); };
    ws.onerror = () => finish({ opened: false, error: "error event" });
    ws.onclose = (e) => finish({ opened: false, close_code: e.code });
    setTimeout(() => finish({ opened: false, error: "timeout" }), ms || 5000);
  });
}

async function main() {
  let b;
  try { b = await inv("bootstrap"); }
  catch (e) { r.bootstrap_error = String(e); return; }
  r.bootstrap = { port: b.port, epoch: b.epoch, bearer_id: b.bearer_id, expected_origins: b.expected_origins };
  const base = `http://127.0.0.1:${b.port}`;
  const auth = { Authorization: "Bearer " + b.bearer };

  // 6.4 REST read and write
  let x = await fetch(base + "/v1/status", { headers: auth });
  r.steps.rest_read = { status: x.status, body: await x.json() };
  x = await fetch(base + "/v1/status");
  r.steps.rest_read_without_bearer = { status: x.status };
  x = await fetch(base + "/v1/notes", { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
                                         body: JSON.stringify({ text: "written by the installed webview" }) });
  r.steps.rest_write = { status: x.status, body: await x.json() };

  // 6.5 stream ticket and WebSocket (happy path), then reuse of the same ticket
  x = await fetch(base + "/v1/stream-tickets", { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
                                                  body: JSON.stringify({ scopes: ["stream:status"] }) });
  const t = await x.json();
  r.steps.ticket = { status: x.status, expires_in: t.expires_in, scopes: t.scopes };
  const wsUrl = `ws://127.0.0.1:${b.port}/v1/stream?topic=status`;
  r.steps.ws = await openWs(wsUrl, ["clipper.v1", "ticket." + t.ticket]);
  r.steps.ws_reuse_same_ticket = await openWs(wsUrl, ["clipper.v1", "ticket." + t.ticket]);

  // 6.7 CSP: connections to any other port must be blocked by the shell-served policy
  try { await fetch(`http://127.0.0.1:${b.port + 1}/v1/status`); r.steps.csp_fetch_other_port = "NOT BLOCKED"; }
  catch (e) { r.steps.csp_fetch_other_port = "failed: " + e; }
  r.steps.csp_ws_other_port = await openWs(`ws://127.0.0.1:${b.port + 1}/v1/stream`, ["clipper.v1"], 3000);
  try { await fetch("https://example.com/"); r.steps.csp_fetch_external = "NOT BLOCKED"; }
  catch (e) { r.steps.csp_fetch_external = "failed: " + e; }
  await wait(300); // let violation events arrive
}

main()
  .catch((e) => { r.error = String(e); })
  .finally(async () => {
    r.finished = Date.now();
    out.textContent = JSON.stringify(r, null, 1);
    try { r.report_path = await inv("report", { payload: r }); } catch (e) { out.textContent += "\nreport failed: " + e; }
  });
