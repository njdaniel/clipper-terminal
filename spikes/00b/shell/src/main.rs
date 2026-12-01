// Proof 0B spike shell (M1 packaging + M2 channels, overview §4, ADR-016).
//
// * Single instance per login (session D-Bus); closing the last window hides it and keeps the tray.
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
const APP_JS: &[u8] = include_bytes!("../ui/app.js");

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
    let mut s = UnixStream::connect(socket_path()).map_err(|e| format!("service_not_running: {e}"))?;
    let uid = peer_uid(&s).map_err(|e| format!("peercred: {e}"))?;
    let me = unsafe { libc::getuid() };
    if uid != me {
        return Err(format!("wrong_uid_server: socket served by uid {uid}, expected {me}"));
    }
    s.set_read_timeout(Some(Duration::from_secs(10))).ok();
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
    if start_service {
        ensure_service();
    }
    let hello = native_call("GET", "/v1/hello", "")?;
    let pv = hello.get("protocol_version").and_then(|v| v.as_u64()).unwrap_or(0);
    if pv != PROTOCOL_VERSION {
        return Err(format!("wrong_version: service speaks {pv}, shell speaks {PROTOCOL_VERSION}"));
    }
    let attach_key = format!("shell-{}", std::env::var("XDG_SESSION_ID").unwrap_or_else(|_| "nosession".into()));
    let v = native_call("POST", "/v1/bootstrap/webview", &serde_json::json!({ "attach_key": attach_key }).to_string())?;
    serde_json::from_value(v).map_err(|e| format!("bootstrap json: {e}"))
}

fn csp_for(port: u16) -> String {
    format!(
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; \
         connect-src http://127.0.0.1:{port} ws://127.0.0.1:{port} ipc: http://ipc.localhost; \
         object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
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

fn show_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn main() {
    tauri::Builder::default()
        .manage(AppState::default())
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            eprintln!("clipper-shell: second launch, focusing the existing instance");
            show_main(app);
        }))
        .register_uri_scheme_protocol("clipper", |ctx, request| {
            let state = ctx.app_handle().state::<AppState>();
            let port = state.boot.lock().unwrap().as_ref().map(|b| b.port).unwrap_or(0);
            let path = request.uri().path().to_string();
            let (body, ctype, code): (&[u8], &str, u16) = match path.as_str() {
                "/" | "/index.html" => (INDEX_HTML, "text/html; charset=utf-8", 200),
                "/app.js" => (APP_JS, "text/javascript; charset=utf-8", 200),
                _ => (b"not found", "text/plain", 404),
            };
            let csp = csp_for(port);
            state.served.lock().unwrap().push(serde_json::json!({ "path": path, "status": code, "csp": csp }));
            tauri::http::Response::builder()
                .status(code)
                .header("Content-Type", ctype)
                .header("Content-Security-Policy", csp)
                .header("X-Content-Type-Options", "nosniff")
                .body(body.to_vec())
                .unwrap()
        })
        .invoke_handler(tauri::generate_handler![bootstrap, rebootstrap, report])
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
            for (label, url, w, h) in [("main", "clipper://localhost/index.html", 900.0, 600.0),
                                       ("detached", "clipper://localhost/index.html?role=detached", 420.0, 240.0)] {
                let nav_handle = app.handle().clone();
                let win_handle = app.handle().clone();
                WebviewWindowBuilder::new(app, label, WebviewUrl::CustomProtocol(url.parse().expect("url")))
                    .title(if label == "main" { "Clipper (0B spike)" } else { "Clipper detached (0B spike)" })
                    .inner_size(w, h)
                    .focused(label == "main")
                    // navigation only within the bundled content (overview §4)
                    .on_navigation(move |u| {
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
                    .build()?;
            }
            if let Some(m) = app.get_webview_window("main") {
                let _ = m.set_focus();
            }
            let open = MenuItem::with_id(app, "open", "Open Clipper", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit shell", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            TrayIconBuilder::with_id("clipper")
                .icon(app.default_window_icon().cloned().expect("window icon"))
                .tooltip("Clipper (0B spike)")
                .menu(&menu)
                .on_menu_event(|app, ev| match ev.id().as_ref() {
                    "open" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running clipper-shell");
}
