// Proof 0B check 6 webview probe (probe.html; the main page when CLIPPER_SHELL_PAGE=probe). Runs at every load inside the installed shell's webview.
// * main window: REST, stream tickets (happy path, reuse, simultaneous double redemption, wrong scope, expiry),
//   CSP, navigation and new-window refusal; then reports through the shell's `report` command and keeps a
//   1 s heartbeat. If the heartbeat fails (service restarted: new port, new epoch, old bearer dead) it asks the
//   shell to re-bootstrap; the shell then reloads the window, and this script runs again on the new port.
// * detached window (?role=detached): has no capability; tries the main window's commands and leaves the result
//   in its URL fragment, which the shell reads (it cannot call `report` itself).
// Secrets are never put in a report.
"use strict";
const inv = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args || {});
const out = document.getElementById("out");
const role = new URLSearchParams(location.search).get("role") || "main";
const wait = (ms) => new Promise((res) => setTimeout(res, ms));

async function detached() {
  const res = {};
  for (const cmd of ["bootstrap", "report"]) {
    try { await inv(cmd, cmd === "report" ? { payload: {} } : {}); res[cmd] = "ALLOWED"; }
    catch (e) { res[cmd] = "denied"; res[cmd + "_error"] = String(e).slice(0, 120); }
  }
  out.textContent = JSON.stringify(res, null, 1);
  location.hash = "detached=" + (res.bootstrap === "denied" && res.report === "denied" ? "denied" : "ALLOWED") +
                  "&error=" + encodeURIComponent(res.bootstrap_error || "");
}

const r = { role, page_href: location.href, page_origin: location.origin, user_agent: navigator.userAgent,
            steps: {}, csp_violations: [], started: Date.now() };
document.addEventListener("securitypolicyviolation", (e) =>
  r.csp_violations.push({ blocked_uri: e.blockedURI, directive: e.violatedDirective, disposition: e.disposition }));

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
  catch (e) { r.bootstrap_error = String(e); return null; }
  r.bootstrap = { port: b.port, epoch: b.epoch, bearer_id: b.bearer_id, expected_origins: b.expected_origins };
  const base = `http://127.0.0.1:${b.port}`;
  const auth = { Authorization: "Bearer " + b.bearer };
  const ticket = async (scopes) => {
    const x = await fetch(base + "/v1/stream-tickets", { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
                                                         body: JSON.stringify({ scopes }) });
    return { status: x.status, ...(await x.json()) };
  };
  const wsUrl = (topic) => `ws://127.0.0.1:${b.port}/v1/stream?topic=${topic}`;

  // 6.4 REST read and write
  let x = await fetch(base + "/v1/status", { headers: auth });
  r.steps.rest_read = { status: x.status, body: await x.json() };
  x = await fetch(base + "/v1/status");
  r.steps.rest_read_without_bearer = { status: x.status };
  x = await fetch(base + "/v1/notes", { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
                                         body: JSON.stringify({ text: "written by the installed webview" }) });
  r.steps.rest_write = { status: x.status, body: await x.json() };

  // 6.5 tickets from the installed webview
  let t = await ticket(["stream:status"]);
  r.steps.ticket = { status: t.status, expires_in: t.expires_in, scopes: t.scopes };
  r.steps.ws = await openWs(wsUrl("status"), ["clipper.v1", "ticket." + t.ticket]);
  r.steps.ws_reuse_same_ticket = await openWs(wsUrl("status"), ["clipper.v1", "ticket." + t.ticket]);
  t = await ticket(["stream:status"]);
  const pair = await Promise.all([openWs(wsUrl("status"), ["clipper.v1", "ticket." + t.ticket]),
                                  openWs(wsUrl("status"), ["clipper.v1", "ticket." + t.ticket])]);
  r.steps.ws_simultaneous_double_redemption = pair.map((p) => p.opened);
  t = await ticket(["stream:status"]);
  r.steps.ws_wrong_scope_topic_jobs = await openWs(wsUrl("jobs"), ["clipper.v1", "ticket." + t.ticket]);
  r.steps.ticket_scope_beyond_bearer = { status: (await ticket(["stream:jobs"])).status };
  t = await ticket(["stream:status"]);
  await wait(31000);
  r.steps.ws_expired_ticket_after_31s = await openWs(wsUrl("status"), ["clipper.v1", "ticket." + t.ticket]);

  // 6.7 CSP: connections to any other port, and to the internet, must be blocked by the shell-served policy
  try { await fetch(`http://127.0.0.1:${b.port + 1}/v1/status`); r.steps.csp_fetch_other_port = "NOT BLOCKED"; }
  catch (e) { r.steps.csp_fetch_other_port = "failed: " + e; }
  r.steps.csp_ws_other_port = await openWs(`ws://127.0.0.1:${b.port + 1}/v1/stream`, ["clipper.v1"], 3000);
  try { await fetch("https://example.com/"); r.steps.csp_fetch_external = "NOT BLOCKED"; }
  catch (e) { r.steps.csp_fetch_external = "failed: " + e; }

  // §4 webview security: new windows refused; navigation away from the bundled content refused
  let w = null;
  try { w = window.open("https://example.com/", "_blank"); } catch (e) { r.steps.new_window_error = String(e); }
  r.steps.new_window_returned = w === null ? "null" : "a window object";
  const before = location.href;
  try { location.assign("https://example.com/"); } catch (e) { r.steps.navigation_error = String(e); }
  await wait(1500);
  r.steps.navigation_away = location.href === before ? "stayed on bundled content" : "NAVIGATED: " + location.href;
  return b;
}

async function heartbeat(b) {
  // Watches the learned port. A response counts as healthy ONLY if the service echoes the epoch and bearer id it
  // issued to this page: anyone else who later holds the old port (another user, once it is free) cannot know them,
  // so impersonation is detected and recorded, never trusted (review defect A). After 3 consecutive failures
  // the page also asks the shell to re-bootstrap over its socket, every second, until that succeeds; the shell
  // then reloads the window on the new port. The shell never restarts a stopped service here (review defect B).
  let failures = 0, impersonations = 0;
  for (;;) {
    await wait(1000);
    let state = "fail";
    try {
      const x = await fetch(`http://127.0.0.1:${b.port}/v1/status`, { headers: { Authorization: "Bearer " + b.bearer } });
      if (x.status === 200) {
        const body = await x.json();
        state = (body.epoch === b.epoch && body.bearer_id === b.bearer_id) ? "ok" : "impersonated";
      }
    } catch (e) { state = "fail"; }
    if (state === "impersonated") {
      impersonations += 1;
      try { await inv("report", { payload: { kind: "event", event: "impersonation_detected", port: b.port,
                                              count: impersonations, at: Date.now() } }); } catch (e) { /* ignore */ }
    }
    failures = state === "ok" ? 0 : failures + 1;
    if (failures >= 3) {
      try { await inv("rebootstrap"); return; } catch (e) { /* service still down: keep watching */ }
    }
  }
}

if (role === "detached") {
  detached();
} else {
  main()
    .catch((e) => { r.error = String(e); return null; })
    .then(async (b) => {
      r.finished = Date.now();
      await wait(300); // let violation events arrive
      out.textContent = JSON.stringify(r, null, 1);
      try { await inv("report", { payload: r }); } catch (e) { out.textContent += "\nreport failed: " + e; }
      // a REAL user gesture (a key press, sent by the test driver through the VM console) may open a window:
      // WebKit lets that request through to the shell, whose on_new_window handler must refuse it
      document.addEventListener("keydown", async () => {
        let w2 = null;
        try { w2 = window.open("https://example.com/gesture", "_blank"); } catch (e) { r.steps.gesture_new_window_error = String(e); }
        r.steps.gesture_new_window = w2 === null ? "null" : "a window object";
        await wait(500);
        try { await inv("report", { payload: r }); } catch (e) { /* ignore */ }
      }, { once: true });
      if (b) heartbeat(b);
    });
}
