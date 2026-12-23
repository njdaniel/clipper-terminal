// Proof 0B spike shell (M1 packaging + M2 channels, overview §4, ADR-016).
//
// * Single instance per login (session D-Bus); closing the last window hides it and keeps the tray.
// * Tray "Stop service…" (M3, check 7.7): native confirmation, then the service's drain over the socket; the
//   service admits no new work, drains, reports and exits. Lifecycle events go to shell-events.jsonl.
// * Never spawns the service as a child: if the socket is absent it asks the user service manager
//   (`systemctl --user start clipper.service`) and waits for the socket.
// * Bootstrap over $XDG_RUNTIME_DIR/clipper/service.sock, checking the server's UID (SO_PEERCRED) and the
//   protocol version, BEFORE the window exists. The service returns its loopback port, epoch and a
//   short-lived webview bearer; a new bootstrap for the same attach key rotates (revokes) older bearers.
// * Bundled assets are served by the shell's own `clipper://` protocol handler with a CSP header that names
//   the current port (connect-src http://127.0.0.1:<port> ws://127.0.0.1:<port>), on every response.
// * Navigation is limited to clipper://localhost; every new window is refused. Commands: bootstrap,
//   rebootstrap, report (declared through the app manifest; granted to the main window only). A second,
//   "detached" window has no capability, to test that it is denied the main window's commands.
//
// Proof 0C additions (desktop-validation.md checks 10 and 13):
// * The main window is the chart workspace (index.html: Lightweight Charts 5.3 over synthetic service data).
//   CLIPPER_SHELL_PAGE=probe restores the 0B probe page in the main window plus the probe's "detached" window.
// * `detach_chart` (main window only) opens a chart window `chart-<n>`. Chart windows hold the `chart` capability
//   only: `chart_bootstrap` (their own bearer, per-window attach key), `chart_report`, `chart_state`; they are
//   denied the main window's commands.
// * Chart windows' monitor, position, size and series are saved to layout.json as they change, and restored at
//   launch. A window whose monitor is gone, or whose saved rectangle no longer intersects it, is placed on the
//   primary (or first) monitor instead, and the fallback is recorded in shell-events.jsonl.
// * Draft issue E2 (saved layouts): `chart_windows` and `arrange_windows` (main window only). The page lists the
//   open windows (label, outer position, inner size, monitor) to save a layout, and on a layout apply asks the shell
//   to make the windows match: chart-* windows not in the layout close (the user's close path), missing ones open
//   through the detach path with the layout's chart id, and every window listed is moved and sized.
// * CLIPPER_HARNESS=1 only: the harness socket ($XDG_RUNTIME_DIR/clipper/harness.sock, same UID) for measured runs
//   without synthetic input: windows, detach, close chart-*, bench, reconnect, probe (checks 13.2/13.3), denied. See `start_harness`.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{Manager, State, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const PROTOCOL_VERSION: u64 = 1;
const INDEX_HTML: &[u8] = include_bytes!("../ui/index.html");
const CHART_JS: &[u8] = include_bytes!("../ui/chart.js");
const DRAWINGS_JS: &[u8] = include_bytes!("../ui/drawings.js");   // D37 drawings
const REPLAY_JS: &[u8] = include_bytes!("../ui/replay.js");       // F2 tick replay
const GRID_JS: &[u8] = include_bytes!("../ui/grid.js");           // E3 multi-chart grid
const STYLE_CSS: &[u8] = include_bytes!("../ui/style.css");
const LWC_JS: &[u8] = include_bytes!("../ui/vendor/lightweight-charts-5.3.0.standalone.production.js");
const PROBE_HTML: &[u8] = include_bytes!("../ui/probe.html");
const PROBE_JS: &[u8] = include_bytes!("../ui/probe.js");

#[derive(Clone, Serialize, Deserialize, Debug)]
struct Bootstrap {
    protocol_version: u64,
    port: u16,
    epoch: String,
    instance: String,
    bearer: String,
    bearer_id: String,
    expected_origins: Vec<String>,
}

#[derive(Default)]
struct AppState {
    boot: Mutex<Option<Bootstrap>>,
    boot_error: Mutex<Option<String>>,
    served: Mutex<Vec<serde_json::Value>>, // what the protocol handler served (path, CSP header)
    denied: Mutex<Vec<serde_json::Value>>, // navigations and new windows the shell refused
    layout: Mutex<Layout>,                  // detached chart windows (proof 0C)
}

#[derive(Clone, Serialize, Deserialize, Debug, Default)]
struct Layout {
    next_id: u64,
    charts: Vec<ChartRec>,
}

#[derive(Clone, Serialize, Deserialize, Debug)]
struct ChartRec {
    id: String,
    symbol: String,
    timeframe: String,
    monitor: Option<String>,
    x: Option<i32>,
    y: Option<i32>,
    w: u32,
    h: u32,
}

#[derive(Clone, Serialize, Debug)]
struct ChartSession {
    port: u16,
    epoch: String,
    bearer: String,
    bearer_id: String,
    label: String,
}

fn runtime_dir() -> String {
    std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| format!("/run/user/{}", unsafe { libc::getuid() }))
}

fn state_dir() -> std::path::PathBuf {
    let base = std::env::var("XDG_STATE_HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|_| std::path::PathBuf::from(std::env::var("HOME").unwrap_or_default()).join(".local/state"));
    base.join("clipper")
}

fn socket_path() -> String {
    format!("{}/clipper/service.sock", runtime_dir())
}

fn peer_uid(s: &UnixStream) -> std::io::Result<u32> {
    let mut cred = libc::ucred { pid: 0, uid: 0, gid: 0 };
    let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let rc = unsafe {
        libc::getsockopt(s.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED,
                         &mut cred as *mut _ as *mut libc::c_void, &mut len)
    };
    if rc != 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(cred.uid)
}

/// One HTTP/1.1 request over the native socket; refuses a server running under another UID.
fn native_call(method: &str, path: &str, body: &str) -> Result<serde_json::Value, String> {
    native_call_t(method, path, body, 10)
}

fn native_call_t(method: &str, path: &str, body: &str, secs: u64) -> Result<serde_json::Value, String> {
    let mut s = UnixStream::connect(socket_path()).map_err(|e| format!("service_not_running: {e}"))?;
    let uid = peer_uid(&s).map_err(|e| format!("peercred: {e}"))?;
    let me = unsafe { libc::getuid() };
    if uid != me {
        return Err(format!("wrong_uid_server: socket served by uid {uid}, expected {me}"));
    }
    s.set_read_timeout(Some(Duration::from_secs(secs))).ok();
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: clipper\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    s.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).map_err(|e| e.to_string())?;
    let text = String::from_utf8_lossy(&raw);
    let (head, payload) = text.split_once("\r\n\r\n").ok_or("malformed response")?;
    let status: u16 = head.split_whitespace().nth(1).and_then(|c| c.parse().ok()).unwrap_or(0);
    let v: serde_json::Value = serde_json::from_str(payload).map_err(|e| format!("json: {e}"))?;
    if status != 200 {
        return Err(format!("http {status}: {v}"));
    }
    Ok(v)
}

fn ensure_service() {
    if UnixStream::connect(socket_path()).is_ok() {
        return;
    }
    eprintln!("clipper-shell: service socket absent; starting clipper.service via the user service manager");
    let _ = std::process::Command::new("systemctl").args(["--user", "start", "clipper.service"]).status();
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline && UnixStream::connect(socket_path()).is_err() {
        std::thread::sleep(Duration::from_millis(100));
    }
}

fn do_bootstrap(start_service: bool) -> Result<Bootstrap, String> {
    do_bootstrap_key(start_service, None)
}

/// `window`: a per-window attach key, so a chart window's (re)bootstrap rotates only its own bearer.
fn do_bootstrap_key(start_service: bool, window: Option<&str>) -> Result<Bootstrap, String> {
    if start_service {
        ensure_service();
    }
    let hello = native_call("GET", "/v1/hello", "")?;
    let pv = hello.get("protocol_version").and_then(|v| v.as_u64()).unwrap_or(0);
    if pv != PROTOCOL_VERSION {
        return Err(format!("wrong_version: service speaks {pv}, shell speaks {PROTOCOL_VERSION}"));
    }
    let mut attach_key = format!("shell-{}", std::env::var("XDG_SESSION_ID").unwrap_or_else(|_| "nosession".into()));
    if let Some(w) = window {
        attach_key.push('-');
        attach_key.push_str(w);
    }
    let v = native_call("POST", "/v1/bootstrap/webview", &serde_json::json!({ "attach_key": attach_key }).to_string())?;
    serde_json::from_value(v).map_err(|e| format!("bootstrap json: {e}"))
}

// E3: frame-ancestors 'self' lets a window lay out grid cells as frames of its own pages (clipper://localhost only);
// frames from anywhere else stay refused by default-src 'self'.
fn csp_for(port: u16) -> String {
    format!(
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; \
         connect-src http://127.0.0.1:{port} ws://127.0.0.1:{port} ipc: http://ipc.localhost; \
         object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
    )
}

#[tauri::command]
fn bootstrap(state: State<'_, AppState>) -> Result<Bootstrap, String> {
    if let Some(b) = state.boot.lock().unwrap().clone() {
        return Ok(b);
    }
    Err(state.boot_error.lock().unwrap().clone().unwrap_or_else(|| "no bootstrap".into()))
}

/// Re-learn port, epoch and bearer (e.g. after a service restart), then reload every window so each page
/// is served again with a CSP naming the new port (overview §4: "re-learns them and reloads its windows").
#[tauri::command]
fn rebootstrap(app: tauri::AppHandle, state: State<'_, AppState>) -> Result<Bootstrap, String> {
    // never (re)start the service from here: a user who stopped it meant it (review defect B)
    let b = do_bootstrap(false)?;
    eprintln!("clipper-shell: rebootstrap ok (port {}, epoch {}); reloading windows", b.port, b.epoch);
    *state.boot.lock().unwrap() = Some(b.clone());
    *state.boot_error.lock().unwrap() = None;
    for w in app.webview_windows().values() {
        let _ = w.reload();
    }
    Ok(b)
}

#[tauri::command]
fn report(app: tauri::AppHandle, payload: serde_json::Value, state: State<'_, AppState>) -> Result<String, String> {
    let dir = state_dir();
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    if payload.get("kind").and_then(|k| k.as_str()) == Some("event") {
        // heartbeat events: history only, never overwrite the full report
        let mut hist = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("webview-reports.jsonl"))
            .map_err(|e| e.to_string())?;
        writeln!(hist, "{}", serde_json::json!({ "event": payload })).map_err(|e| e.to_string())?;
        return Ok("event".into());
    }
    let served = state.served.lock().unwrap().clone();
    // the detached window has no capability, so it cannot call `report`; it leaves its result in its URL
    // fragment, which the shell reads here
    let detached = app.get_webview_window("detached").and_then(|w| w.url().ok()).map(|u| u.to_string());
    let denied = state.denied.lock().unwrap().clone();
    let doc = serde_json::json!({ "page": payload, "shell_served": served, "shell_pid": std::process::id(),
                                  "detached_window_url": detached, "shell_denied": denied });
    let path = dir.join("webview-report.json");
    std::fs::write(&path, serde_json::to_vec_pretty(&doc).unwrap()).map_err(|e| e.to_string())?;
    let mut hist = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("webview-reports.jsonl"))
        .map_err(|e| e.to_string())?;
    writeln!(hist, "{}", serde_json::to_string(&doc).unwrap()).map_err(|e| e.to_string())?;
    eprintln!("clipper-shell: webview report written to {}", path.display());
    Ok(path.display().to_string())
}

// ------------------------------------------------------------------------------------------- proof 0C: charts
fn layout_path() -> std::path::PathBuf {
    state_dir().join("layout.json")
}

fn load_layout() -> Layout {
    std::fs::read(layout_path()).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
}

fn save_layout(l: &Layout) {
    let dir = state_dir();
    let _ = std::fs::create_dir_all(&dir);
    let tmp = dir.join("layout.json.tmp");
    if std::fs::write(&tmp, serde_json::to_vec_pretty(l).unwrap()).is_ok() {
        let _ = std::fs::rename(&tmp, layout_path());
    }
}

fn valid_series_name(s: &str) -> bool {
    !s.is_empty() && s.len() <= 16 && s.chars().all(|c| c.is_ascii_alphanumeric())
}

/// A chart page's own webview bearer. Any window may ask, for itself only (the label comes from the shell).
/// If the service came back on a new port, every window is reloaded so its CSP names the new port.
#[tauri::command]
fn chart_bootstrap(app: tauri::AppHandle, window: tauri::WebviewWindow, state: State<'_, AppState>)
                   -> Result<ChartSession, String> {
    let label = window.label().to_string();
    let b = do_bootstrap_key(false, Some(&label))?;
    let old_port = state.boot.lock().unwrap().as_ref().map(|x| x.port);
    if old_port != Some(b.port) {
        eprintln!("clipper-shell: service port changed ({old_port:?} -> {}); reloading windows", b.port);
        *state.boot.lock().unwrap() = Some(b.clone());
        *state.boot_error.lock().unwrap() = None;
        let h = app.clone();
        std::thread::spawn(move || {
            for w in h.webview_windows().values() {
                let _ = w.reload();
            }
        });
    }
    Ok(ChartSession { port: b.port, epoch: b.epoch, bearer: b.bearer, bearer_id: b.bearer_id, label })
}

/// Measurements from chart pages (first chart, pan/zoom FPS): one JSON line per report, with the window label.
#[tauri::command]
fn chart_report(window: tauri::WebviewWindow, payload: serde_json::Value) -> Result<(), String> {
    let dir = state_dir();
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut f = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("chart-reports.jsonl"))
        .map_err(|e| e.to_string())?;
    let monitor = window.current_monitor().ok().flatten().and_then(|m| m.name().cloned());
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    writeln!(f, "{}", serde_json::json!({ "t": t, "window": window.label(), "monitor": monitor,
                                          "shell_pid": std::process::id(), "report": payload }))
        .map_err(|e| e.to_string())
}

/// A chart window's series changed: persist it so relaunch restores the same symbol and timeframe.
#[tauri::command]
fn chart_state(window: tauri::WebviewWindow, symbol: String, timeframe: String, state: State<'_, AppState>)
               -> Result<(), String> {
    if !valid_series_name(&symbol) || !valid_series_name(&timeframe) {
        return Err("invalid series".into());
    }
    let label = window.label().to_string();
    let mut l = state.layout.lock().unwrap();
    if let Some(r) = l.charts.iter_mut().find(|r| format!("chart-{}", r.id) == label) {
        r.symbol = symbol;
        r.timeframe = timeframe;
        save_layout(&l);
    }
    Ok(())
}

/// Main window only: open a detached chart window.
#[tauri::command]
async fn detach_chart(app: tauri::AppHandle, symbol: String, timeframe: String) -> Result<String, String> {
    if !valid_series_name(&symbol) || !valid_series_name(&timeframe) {
        return Err("invalid series".into());
    }
    let rec = {
        let state = app.state::<AppState>();
        let mut l = state.layout.lock().unwrap();
        l.next_id += 1;
        let rec = ChartRec { id: l.next_id.to_string(), symbol, timeframe, monitor: None, x: None, y: None,
                             w: 960, h: 600 };
        l.charts.push(rec.clone());
        save_layout(&l);
        rec
    };
    let w = open_chart_window(&app, &rec).map_err(|e| e.to_string())?;
    record_geometry(&w);
    shell_event("chart_detached", serde_json::json!({ "id": rec.id, "symbol": rec.symbol, "timeframe": rec.timeframe }));
    Ok(w.label().to_string())
}

/// E2: one window of a layout, as the main window's page asks for it (label = chart id: main or chart-N).
#[derive(Clone, Deserialize, Debug)]
struct WinSpec {
    label: String,
    symbol: Option<String>,
    timeframe: Option<String>,
    x: Option<i32>,
    y: Option<i32>,
    w: Option<u32>,
    h: Option<u32>,
}

fn window_info(l: &str, w: &tauri::WebviewWindow) -> serde_json::Value {
    serde_json::json!({ "label": l, "visible": w.is_visible().ok(),
        "position": w.outer_position().ok().map(|p| [p.x, p.y]),
        "size": w.inner_size().ok().map(|s| [s.width, s.height]),
        "monitor": w.current_monitor().ok().flatten().and_then(|m| m.name().cloned()) })
}

/// Main window only (E2): the main and chart windows open now, for saving a layout.
#[tauri::command]
fn chart_windows(app: tauri::AppHandle) -> Vec<serde_json::Value> {
    let mut ws: Vec<(String, tauri::WebviewWindow)> = app.webview_windows().into_iter()
        .filter(|(l, _)| l == "main" || l.starts_with("chart-")).collect();
    ws.sort_by_key(|(l, _)| (l != "main", l.strip_prefix("chart-").and_then(|n| n.parse::<u64>().ok())));
    ws.iter().map(|(l, w)| window_info(l, w)).collect()
}

/// Main window only (E2): make the open windows match a layout. Charts already hold their saved state (the service
/// applied it); this only opens, closes and places windows.
#[tauri::command]
async fn arrange_windows(app: tauri::AppHandle, windows: Vec<WinSpec>) -> Result<serde_json::Value, String> {
    let id_of = |l: &str| l.strip_prefix("chart-").filter(|n| !n.is_empty() && n.len() <= 6
                                                          && n.bytes().all(|b| b.is_ascii_digit())).map(str::to_string);
    if windows.len() > 16 || windows.iter().any(|w| w.label != "main" && id_of(&w.label).is_none()) {
        return Err("windows: up to 16, each main or chart-N".into());
    }
    let (mut opened, mut closed, mut placed) = (vec![], vec![], vec![]);
    for (l, w) in app.webview_windows() {
        if l.starts_with("chart-") && !windows.iter().any(|s| s.label == l) {
            w.close().map_err(|e| e.to_string())?;     // CloseRequested drops it from layout.json, as a user close
            closed.push(l);
        }
    }
    for s in &windows {
        let w = match app.get_webview_window(&s.label) {
            Some(w) => w,
            None => {
                let id = id_of(&s.label).expect("checked");
                let (sym, tf) = (s.symbol.clone().unwrap_or_else(|| "SYNA".into()), s.timeframe.clone().unwrap_or_else(|| "1m".into()));
                if !valid_series_name(&sym) || !valid_series_name(&tf) {
                    return Err(format!("{}: invalid series", s.label));
                }
                let rec = {
                    let state = app.state::<AppState>();
                    let mut l = state.layout.lock().unwrap();
                    l.next_id = l.next_id.max(id.parse().unwrap_or(0));   // detach never reuses a layout's id
                    let rec = ChartRec { id: id.clone(), symbol: sym, timeframe: tf, monitor: None, x: None, y: None,
                                         w: s.w.unwrap_or(960), h: s.h.unwrap_or(600) };
                    l.charts.retain(|r| r.id != id);
                    l.charts.push(rec.clone());
                    save_layout(&l);
                    rec
                };
                let w = open_chart_window(&app, &rec).map_err(|e| e.to_string())?;
                opened.push(s.label.clone());
                w
            }
        };
        if let (Some(x), Some(y), Some(ww), Some(hh)) = (s.x, s.y, s.w, s.h) {
            let _ = w.unmaximize();
            let _ = w.set_size(tauri::PhysicalSize::new(ww, hh));
            let _ = w.set_position(tauri::PhysicalPosition::new(x, y));
            record_geometry(&w);
            placed.push(s.label.clone());
        }
    }
    let r = serde_json::json!({ "opened": opened, "closed": closed, "placed": placed });
    shell_event("layout_arranged", r.clone());
    Ok(r)
}

fn harden<'a, R: tauri::Runtime, M: Manager<R>>(app: &tauri::AppHandle, b: WebviewWindowBuilder<'a, R, M>)
                                                -> WebviewWindowBuilder<'a, R, M> {
    let nav_handle = app.clone();
    let win_handle = app.clone();
    // navigation only within the bundled content (overview §4)
    b.on_navigation(move |u| {
        let ok = u.scheme() == "clipper" && u.host_str() == Some("localhost");
        if !ok {
            eprintln!("clipper-shell: navigation refused: {u}");
            nav_handle.state::<AppState>().denied.lock().unwrap()
                .push(serde_json::json!({ "kind": "navigation", "url": u.to_string() }));
        }
        ok
    })
    // every new window is refused (overview §4)
    .on_new_window(move |u, _features| {
        eprintln!("clipper-shell: new window refused: {u}");
        win_handle.state::<AppState>().denied.lock().unwrap()
            .push(serde_json::json!({ "kind": "new_window", "url": u.to_string() }));
        tauri::webview::NewWindowResponse::Deny
    })
}

fn open_chart_window(app: &tauri::AppHandle, rec: &ChartRec) -> tauri::Result<tauri::WebviewWindow> {
    let url = format!("clipper://localhost/index.html?chart={}&symbol={}&timeframe={}", rec.id, rec.symbol, rec.timeframe);
    let b = WebviewWindowBuilder::new(app, format!("chart-{}", rec.id),
                                      WebviewUrl::CustomProtocol(url.parse().expect("url")))
        .title(format!("Clipper chart {} (0C spike)", rec.id))
        .inner_size(rec.w as f64, rec.h as f64)
        .visible(false);
    let w = harden(app, b).build()?;
    place_chart_window(app, &w, rec);
    w.show()?;
    Ok(w)
}

// WebKitGTK 2.52.6 on GTK3 leaves its KeyBindingTranslator's hidden GtkTextView
// parented on dispose (issue #11): about 22 KiB leaked per closed chart window.
// Release the parent reference just before close. On by default (maintainer
// decision 2026-12-22); CLIPPER_WEBKIT_UNPARENT_WORKAROUND=0 turns it off for A/B runs.
// Remove when WebKitGTK unparents the view itself (see the WebKit leak reproducer).
#[cfg(target_os = "linux")]
fn unparent_webkit_text_view(window: &tauri::WebviewWindow) {
    use gtk::prelude::*;

    if std::env::var("CLIPPER_WEBKIT_UNPARENT_WORKAROUND").as_deref() == Ok("0") {
        return;
    }
    if let Err(e) = window.with_webview(|platform| {
        let view = platform.inner();
        view.forall(|child| {
            if child.is::<gtk::TextView>() && child.parent().as_ref() == Some(view.upcast_ref::<gtk::Widget>()) {
                child.unparent();
            }
        });
    }) {
        eprintln!("clipper-shell: WebKitGTK unparent workaround failed: {e}");
    }
}

/// Restore a saved placement when its monitor exists and the saved rectangle still intersects it; otherwise fall
/// back to the primary (or first) monitor. Positions are physical pixels on the X11 (XWayland) root.
fn place_chart_window(app: &tauri::AppHandle, w: &tauri::WebviewWindow, rec: &ChartRec) {
    let monitors = app.available_monitors().unwrap_or_default();
    let names: Vec<Option<String>> = monitors.iter().map(|m| m.name().cloned()).collect();
    let (Some(x), Some(y)) = (rec.x, rec.y) else {
        return; // new window: the window manager places it
    };
    let saved = rec.monitor.as_ref().and_then(|n| monitors.iter().find(|m| m.name() == Some(n)));
    let intersects = |m: &tauri::Monitor| {
        let (p, s) = (m.position(), m.size());
        x < p.x + s.width as i32 && x + rec.w as i32 > p.x && y < p.y + s.height as i32 && y + rec.h as i32 > p.y
    };
    match saved.filter(|m| intersects(m)) {
        Some(_) => {
            let _ = w.set_position(tauri::PhysicalPosition::new(x, y));
            shell_event("chart_restored", serde_json::json!({ "id": rec.id, "monitor": rec.monitor, "x": x, "y": y,
                                                              "w": rec.w, "h": rec.h, "monitors": names }));
        }
        None => {
            let target = app.primary_monitor().ok().flatten().or_else(|| monitors.first().cloned());
            if let Some(m) = target {
                let (p, s) = (m.position(), m.size());
                let (nw, nh) = (rec.w.min(s.width.saturating_sub(80)), rec.h.min(s.height.saturating_sub(80)));
                let _ = w.set_size(tauri::PhysicalSize::new(nw, nh));
                let _ = w.set_position(tauri::PhysicalPosition::new(p.x + 40, p.y + 40));
                shell_event("chart_restore_fallback", serde_json::json!({
                    "id": rec.id, "saved_monitor": rec.monitor, "saved": [x, y, rec.w, rec.h],
                    "placed_monitor": m.name(), "placed": [p.x + 40, p.y + 40, nw, nh], "monitors": names }));
            }
        }
    }
}

/// Persist a chart window's monitor, outer position and inner size after it moves or resizes.
fn record_geometry(w: &tauri::WebviewWindow) {
    let label = w.label().to_string();
    let Some(id) = label.strip_prefix("chart-").map(str::to_string) else { return };
    let (Ok(pos), Ok(size)) = (w.outer_position(), w.inner_size()) else { return };
    let monitor = w.current_monitor().ok().flatten().and_then(|m| m.name().cloned());
    let state = w.state::<AppState>();
    let mut l = state.layout.lock().unwrap();
    if let Some(r) = l.charts.iter_mut().find(|r| r.id == id) {
        r.x = Some(pos.x);
        r.y = Some(pos.y);
        r.w = size.width;
        r.h = size.height;
        r.monitor = monitor;
        save_layout(&l);
    }
}

/// Lifecycle evidence for check 7 (no secrets): one JSON line per event.
fn shell_event(kind: &str, detail: serde_json::Value) {
    let dir = state_dir();
    let _ = std::fs::create_dir_all(&dir);
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("shell-events.jsonl")) {
        let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
        let _ = writeln!(f, "{}", serde_json::json!({ "t": t, "event": kind, "shell_pid": std::process::id(), "detail": detail }));
    }
    eprintln!("clipper-shell: {kind} {detail}");
}

fn show_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn main_window_state(app: &tauri::AppHandle) -> serde_json::Value {
    match app.get_webview_window("main") {
        Some(w) => serde_json::json!({ "visible": w.is_visible().ok(), "focused": w.is_focused().ok(),
                                       "minimized": w.is_minimized().ok() }),
        None => serde_json::json!(null),
    }
}

/// "Stop service": native confirmation first; only then the drain over the socket (overview §4).
fn stop_service(app: &tauri::AppHandle) {
    use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
    shell_event("stop_service_requested", serde_json::json!({}));
    app.dialog()
        .message("Stop the Clipper service? It admits no new work, cancels backtests and ends paper sessions \
                  through their end procedure, then exits.")
        .title("Stop Clipper service")
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom("Stop service".into(), "Cancel".into()))
        .show({
          let app = app.clone();
          move |confirmed| {
            shell_event("stop_service_confirmation", serde_json::json!({ "confirmed": confirmed }));
            if !confirmed {
                return;
            }
            std::thread::spawn(move || {
                match native_call_t("POST", "/v1/service/drain", "{}", 300) {
                    Ok(r) => {
                        let sessions: Vec<serde_json::Value> = r.get("paper_sessions").and_then(|p| p.as_array())
                            .map(|a| a.iter().map(|x| serde_json::json!({
                                "session": x.get("session"),
                                "terminal": x.pointer("/takeover/terminal/status"),
                                "reason": x.pointer("/takeover/terminal/reason"),
                                "drained": x.get("drained").and_then(|d| d.as_bool()).unwrap_or(false) })).collect())
                            .unwrap_or_default();
                        // count what actually happened, not how many entries the report has (run 4: a quarantined
                        // session that could not be ended was counted as "ended")
                        let not_ended: Vec<String> = sessions.iter()
                            .filter(|x| !x["drained"].as_bool().unwrap_or(false))
                            .map(|x| x["session"].as_str().unwrap_or("?").to_string()).collect();
                        let n_ended = sessions.len() - not_ended.len();
                        let n_cancelled = r.get("backtests_cancelled").and_then(|b| b.as_array())
                            .map(|a| a.iter().filter(|j| j.get("outcome").and_then(|o| o.as_str()) == Some("cancelled")).count())
                            .unwrap_or(0);
                        let outcome = r.get("outcome").and_then(|o| o.as_str()).unwrap_or("unknown").to_string();
                        shell_event("stop_service_report", serde_json::json!({
                            "outcome": outcome, "paper_sessions": sessions, "backtests_cancelled": n_cancelled }));
                        // the outcome is reported to the user, not only logged (review M10)
                        let mut text = format!("Clipper service stopped: {outcome}.\n{n_ended} of {} paper session(s) ended through \
                                                their end procedure; {n_cancelled} backtest(s) cancelled.", sessions.len());
                        if !not_ended.is_empty() {
                            text.push_str(&format!("\nNot ended (needs attention): {}.", not_ended.join(", ")));
                        }
                        let kind = if not_ended.is_empty() { MessageDialogKind::Info } else { MessageDialogKind::Warning };
                        app.dialog().message(text).title("Clipper service stopped").kind(kind)
                            .show(|_| shell_event("stop_service_report_acknowledged", serde_json::json!({})));
                    }
                    Err(e) => {
                        shell_event("stop_service_failed", serde_json::json!({ "error": e }));
                        app.dialog().message(format!("Stopping the Clipper service failed: {e}"))
                            .title("Clipper service").kind(MessageDialogKind::Error).show(|_| {});
                    }
                }
            });
          }
        });
}

/// Proof 0C harness channel (maintainer answer Q1). Only with CLIPPER_HARNESS=1: a same-UID Unix socket at
/// $XDG_RUNTIME_DIR/clipper/harness.sock (0600, in the 0700 clipper runtime dir). It drives what a user could do by
/// hand (detach, close a chart window, start a page's benchmark) and lists windows, so measured runs need no
/// synthetic input. One JSON request line per connection, one JSON reply line. Absent otherwise (check 13.6).
fn harness_path() -> String {
    format!("{}/clipper/harness.sock", runtime_dir())
}

fn start_harness(app: tauri::AppHandle) {
    use std::io::BufRead;
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::net::UnixListener;
    let path = harness_path();
    let _ = std::fs::create_dir_all(format!("{}/clipper", runtime_dir()));
    let _ = std::fs::remove_file(&path);
    let listener = match UnixListener::bind(&path) {
        Ok(l) => l,
        Err(e) => {
            shell_event("harness_failed", serde_json::json!({ "error": e.to_string() }));
            return;
        }
    };
    let _ = std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600));
    shell_event("harness_listening", serde_json::json!({ "socket": path }));
    std::thread::spawn(move || {
        for conn in listener.incoming() {
            let Ok(mut s) = conn else { continue };
            if peer_uid(&s).ok() != Some(unsafe { libc::getuid() }) {
                shell_event("harness_refused_peer", serde_json::json!({}));
                continue;
            }
            let _ = s.set_read_timeout(Some(Duration::from_secs(5)));
            let mut line = String::new();
            if std::io::BufReader::new(&s).read_line(&mut line).is_err() {
                continue;
            }
            let reply = match serde_json::from_str::<serde_json::Value>(&line) {
                Ok(req) => harness_call(&app, &req),
                Err(e) => serde_json::json!({ "ok": false, "error": format!("bad request: {e}") }),
            };
            let _ = writeln!(s, "{reply}");
        }
    });
}

fn harness_call(app: &tauri::AppHandle, req: &serde_json::Value) -> serde_json::Value {
    use serde_json::json;
    let arg = |k: &str| req.get(k).and_then(|v| v.as_str()).map(str::to_string);
    let cmd = arg("cmd").unwrap_or_default();
    let label = arg("label").unwrap_or_else(|| "main".into());
    shell_event("harness_command", json!({ "cmd": cmd, "label": label }));
    match cmd.as_str() {
        "windows" => {
            let ws: Vec<serde_json::Value> = app.webview_windows().into_iter().map(|(l, w)| {
                let mut v = window_info(&l, &w);
                v["scale_factor"] = json!(w.scale_factor().ok());
                v
            }).collect();
            json!({ "ok": true, "windows": ws })
        }
        "detach" => {
            let (sym, tf) = (arg("symbol").unwrap_or_else(|| "SYNB".into()), arg("timeframe").unwrap_or_else(|| "5m".into()));
            match tauri::async_runtime::block_on(detach_chart(app.clone(), sym, tf)) {
                Ok(l) => json!({ "ok": true, "label": l }),
                Err(e) => json!({ "ok": false, "error": e }),
            }
        }
        // the same path as a user closing the window: CloseRequested removes it from the layout
        "close" if label.starts_with("chart-") => match app.get_webview_window(&label) {
            Some(w) => match w.close() {
                Ok(()) => json!({ "ok": true }),
                Err(e) => json!({ "ok": false, "error": e.to_string() }),
            },
            None => json!({ "ok": false, "error": "no such window" }),
        },
        "close" => json!({ "ok": false, "error": "only chart-* windows can be closed" }),
        "bench" => {
            let secs = req.get("seconds").and_then(|v| v.as_f64()).unwrap_or(30.0).clamp(1.0, 600.0);
            let visible = req.get("visible").and_then(|v| v.as_u64()).unwrap_or(10_000).clamp(10, 1_000_000);
            // E3: in a grid window, "cells": "focused" benchmarks the focused cell only (default: every cell at once)
            let cells = if req.get("cells").and_then(|v| v.as_str()) == Some("focused") { "focused" } else { "all" };
            match app.get_webview_window(&label) {
                Some(w) => match w.eval(format!("window.__clipperHarness && window.__clipperHarness.bench({secs}, {visible}, \"{cells}\")")) {
                    Ok(()) => json!({ "ok": true, "started": true, "report": "chart-reports.jsonl kind pan_zoom" }),
                    Err(e) => json!({ "ok": false, "error": e.to_string() }),
                },
                None => json!({ "ok": false, "error": "no such window" }),
            }
        }
        // D27 "reconnects streams": the page drops its live workspace connection and renews its bearer
        "reconnect" => match app.get_webview_window(&label) {
            Some(w) => match w.eval("window.__clipperHarness && window.__clipperHarness.reconnect()") {
                Ok(()) => json!({ "ok": true }),
                Err(e) => json!({ "ok": false, "error": e.to_string() }),
            },
            None => json!({ "ok": false, "error": "no such window" }),
        },
        // Check 13.2/13.3: a detached chart window tries the main window's commands, window.open and a
        // navigation; the page reports what happened (chart-reports.jsonl kind privilege_probe). Chart windows only:
        // in the main window those commands are allowed and would act.
        "probe" => {
            if !label.starts_with("chart-") {
                return json!({ "ok": false, "error": "the probe runs in chart-* windows only" });
            }
            match app.get_webview_window(&label) {
                Some(w) => match w.eval("window.__clipperHarness && window.__clipperHarness.probe()") {
                    Ok(()) => json!({ "ok": true, "started": true, "report": "chart-reports.jsonl kind privilege_probe" }),
                    Err(e) => json!({ "ok": false, "error": e.to_string() }),
                },
                None => json!({ "ok": false, "error": "no such window" }),
            }
        }
        // the navigations and new windows the shell refused so far (on_navigation / on_new_window)
        "denied" => json!({ "ok": true, "denied": app.state::<AppState>().denied.lock().unwrap().clone() }),
        _ => json!({ "ok": false, "error": "unknown command",
                     "commands": ["windows", "detach", "close", "bench", "reconnect", "probe", "denied"] }),
    }
}

/// Default to WebKitGTK's non-DMABUF renderer. With the DMABUF renderer on the NVIDIA driver, every web process keeps
/// each GPU fence (`anon_inode:sync_file`) it creates, about 450 a second while a chart animates, and stops rendering
/// when it reaches the open-files limit (0C soak 3: frozen charts after 52 minutes). An explicit value in the
/// environment wins, so `WEBKIT_DISABLE_DMABUF_RENDERER=0` still selects the DMABUF renderer for comparison runs.
/// Returns the value in effect and whether the shell chose it. Must run before any thread starts.
fn default_dmabuf_renderer() -> (String, bool) {
    match std::env::var("WEBKIT_DISABLE_DMABUF_RENDERER") {
        Ok(v) => (v, false),
        Err(_) => {
            std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
            ("1".into(), true)
        }
    }
}

fn main() {
    let (dmabuf, dmabuf_defaulted) = default_dmabuf_renderer();
    shell_event("renderer", serde_json::json!({
        "WEBKIT_DISABLE_DMABUF_RENDERER": dmabuf, "set_by_shell": dmabuf_defaulted }));
    tauri::Builder::default()
        .manage(AppState::default())
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            let before = main_window_state(app);
            show_main(app);
            let handle = app.clone();
            // focus is applied asynchronously by the compositor: record the state a moment later
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(800));
                shell_event("second_launch_focused_existing", serde_json::json!({
                    "argv": argv, "before": before, "after": main_window_state(&handle) }));
            });
        }))
        .plugin(tauri_plugin_dialog::init())
        .register_uri_scheme_protocol("clipper", |ctx, request| {
            let state = ctx.app_handle().state::<AppState>();
            let port = state.boot.lock().unwrap().as_ref().map(|b| b.port).unwrap_or(0);
            let path = request.uri().path().to_string();
            let (body, ctype, code): (&[u8], &str, u16) = match path.as_str() {
                "/" | "/index.html" => (INDEX_HTML, "text/html; charset=utf-8", 200),
                "/chart.js" => (CHART_JS, "text/javascript; charset=utf-8", 200),
                "/drawings.js" => (DRAWINGS_JS, "text/javascript; charset=utf-8", 200),
                "/replay.js" => (REPLAY_JS, "text/javascript; charset=utf-8", 200),
                "/grid.js" => (GRID_JS, "text/javascript; charset=utf-8", 200),
                "/style.css" => (STYLE_CSS, "text/css; charset=utf-8", 200),
                "/vendor/lightweight-charts-5.3.0.standalone.production.js" =>
                    (LWC_JS, "text/javascript; charset=utf-8", 200),
                "/probe.html" => (PROBE_HTML, "text/html; charset=utf-8", 200),
                "/probe.js" => (PROBE_JS, "text/javascript; charset=utf-8", 200),
                _ => (b"not found", "text/plain", 404),
            };
            let csp = csp_for(port);
            {
                // Keep only the most recent loads: every window load adds entries, and the 0C soak counts any
                // steady rise in shell memory against D27.
                let mut served = state.served.lock().unwrap();
                served.push(serde_json::json!({ "path": path, "status": code, "csp": csp }));
                if served.len() > 256 { let extra = served.len() - 256; served.drain(..extra); }
            }
            tauri::http::Response::builder()
                .status(code)
                .header("Content-Type", ctype)
                .header("Content-Security-Policy", csp)
                .header("X-Content-Type-Options", "nosniff")
                .body(body.to_vec())
                .unwrap()
        })
        .invoke_handler(tauri::generate_handler![bootstrap, rebootstrap, report, chart_bootstrap, chart_report,
                                                 chart_state, detach_chart, chart_windows, arrange_windows])
        .setup(|app| {
            let state = app.state::<AppState>();
            match do_bootstrap(true) {
                Ok(b) => {
                    eprintln!("clipper-shell: bootstrap ok (port {}, epoch {}, bearer id {})", b.port, b.epoch, b.bearer_id);
                    *state.boot.lock().unwrap() = Some(b);
                }
                Err(e) => {
                    eprintln!("clipper-shell: bootstrap failed: {e}");
                    *state.boot_error.lock().unwrap() = Some(e);
                }
            }
            let probe = std::env::var("CLIPPER_SHELL_PAGE").as_deref() == Ok("probe");
            let mut windows = vec![("main", if probe { "clipper://localhost/probe.html" } else { "clipper://localhost/index.html" },
                                    if probe { 900.0 } else { 1280.0 }, if probe { 600.0 } else { 800.0 })];
            if probe {
                windows.push(("detached", "clipper://localhost/probe.html?role=detached", 420.0, 240.0));
            }
            for (label, url, w, h) in windows {
                let b = WebviewWindowBuilder::new(app, label, WebviewUrl::CustomProtocol(url.parse().expect("url")))
                    .title(if label == "main" { "Clipper (0C spike)" } else { "Clipper detached (0B spike)" })
                    .inner_size(w, h)
                    .focused(label == "main");
                harden(app.handle(), b).build()?;
            }
            if !probe {
                let saved = load_layout();
                *state.layout.lock().unwrap() = saved.clone();
                for rec in &saved.charts {
                    if let Err(e) = open_chart_window(app.handle(), rec) {
                        shell_event("chart_restore_failed", serde_json::json!({ "id": rec.id, "error": e.to_string() }));
                    }
                }
            }
            if let Some(m) = app.get_webview_window("main") {
                let _ = m.set_focus();
            }
            let open = MenuItem::with_id(app, "open", "Open Clipper", true, None::<&str>)?;
            let stop = MenuItem::with_id(app, "stop", "Stop service…", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit shell", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &stop, &quit])?;
            TrayIconBuilder::with_id("clipper")
                .icon(app.default_window_icon().cloned().expect("window icon"))
                .tooltip("Clipper (0B spike)")
                .menu(&menu)
                .on_menu_event(|app, ev| match ev.id().as_ref() {
                    "open" => show_main(app),
                    "stop" => stop_service(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            shell_event("shell_started", serde_json::json!({ "tray": "clipper" }));
            if std::env::var("CLIPPER_HARNESS").as_deref() == Ok("1") {
                start_harness(app.handle().clone());
            } else {
                let _ = std::fs::remove_file(harness_path());  // no stale socket left from an earlier harness run (13.6)
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            let label = window.label().to_string();
            if label.starts_with("chart-") {
                match event {
                    WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
                        if let Some(w) = window.app_handle().get_webview_window(&label) {
                            record_geometry(&w);
                        }
                    }
                    WindowEvent::CloseRequested { .. } => {
                        // Both native close and harness close arrive here on the UI thread,
                        // before Tauri destroys the chart window. Main/probe windows are hidden.
                        #[cfg(target_os = "linux")]
                        if let Some(w) = window.app_handle().get_webview_window(&label) {
                            unparent_webkit_text_view(&w);
                        }
                        // a closed chart window is gone from the layout (it is not restored at relaunch)
                        let state = window.app_handle().state::<AppState>();
                        let mut l = state.layout.lock().unwrap();
                        l.charts.retain(|r| format!("chart-{}", r.id) != label);
                        save_layout(&l);
                        shell_event("chart_closed", serde_json::json!({ "label": label }));
                    }
                    _ => {}
                }
                return;
            }
            if let WindowEvent::CloseRequested { api, .. } = event {
                // closing windows never stops work: hide, keep the process and the tray (overview §4)
                api.prevent_close();
                let _ = window.hide();
                let handle = window.app_handle().clone();
                let label = window.label().to_string();
                std::thread::spawn(move || {
                    // hide() is applied asynchronously: read visibility a moment later
                    std::thread::sleep(Duration::from_millis(500));
                    let visible: Vec<String> = handle.webview_windows().iter()
                        .filter(|(_, w)| w.is_visible().unwrap_or(false)).map(|(l, _)| l.clone()).collect();
                    shell_event("window_close_requested", serde_json::json!({
                        "label": label, "hidden": true, "still_visible": visible }));
                });
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running clipper-shell");
}
