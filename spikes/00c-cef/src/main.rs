// Disposable comparison shell. Reuses the 0C page and native service bootstrap.
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::collections::VecDeque;
use std::sync::Mutex;
use std::time::Duration;
use tauri::{Manager, State, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_runtime_cef::{Cef, SandboxPolicy, SecretStorage, WebviewCefExt};
use tauri_runtime_cef::cef::{CefString, ContentSettingTypes, ContentSettingValues, ImplBrowser, ImplBrowserHost, ImplRequestContext};

const ORIGIN: &str = "http://clipper.localhost";
const INDEX: &[u8] = include_bytes!("../../00b/shell/ui/index.html");
const CHART: &[u8] = include_bytes!("../../00b/shell/ui/chart.js");
const STYLE: &[u8] = include_bytes!("../../00b/shell/ui/style.css");
const LWC: &[u8] = include_bytes!("../../00b/shell/ui/vendor/lightweight-charts-5.3.0.standalone.production.js");

struct Session {
    socket: PathBuf,
    port: u16,
    reports: PathBuf,
    report_lock: Mutex<()>,
    denied: Mutex<VecDeque<serde_json::Value>>,
    next_id: std::sync::atomic::AtomicU64,
}

#[derive(Deserialize, Serialize)]
struct Bootstrap {
    protocol_version: u64,
    port: u16,
    epoch: String,
    bearer: String,
    bearer_id: String,
    expected_origins: Vec<String>,
}

// Same SO_PEERCRED + HTTP-over-UDS discovery as 0B/0C. Never start systemd services.
fn native_call(socket: &PathBuf, method: &str, path: &str, body: &str) -> Result<serde_json::Value, String> {
    let mut stream = UnixStream::connect(socket).map_err(|e| e.to_string())?;
    if !same_uid(&stream) {
        return Err("service peer UID verification failed".into());
    }
    stream.set_read_timeout(Some(Duration::from_secs(10))).map_err(|e| e.to_string())?;
    write!(stream, "{method} {path} HTTP/1.1\r\nHost: clipper\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len())
        .map_err(|e| e.to_string())?;
    let mut response = String::new();
    stream.read_to_string(&mut response).map_err(|e| e.to_string())?;
    let (head, payload) = response.split_once("\r\n\r\n").ok_or("malformed response")?;
    if head.split_whitespace().nth(1) != Some("200") {
        return Err(format!("service request failed: {method} {path}"));
    }
    serde_json::from_str(payload).map_err(|e| e.to_string())
}

fn same_uid(stream: &UnixStream) -> bool {
    let mut cred = libc::ucred { pid: 0, uid: 0, gid: 0 };
    let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let rc = unsafe {
        libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED,
            (&mut cred as *mut libc::ucred).cast(), &mut len)
    };
    rc == 0 && cred.uid == unsafe { libc::getuid() }
}

fn bootstrap(socket: &PathBuf, label: &str) -> Result<Bootstrap, String> {
    let hello = native_call(socket, "GET", "/v1/hello", "")?;
    if hello["protocol_version"].as_u64() != Some(1) {
        return Err("incompatible service protocol".into());
    }
    let reply = native_call(socket, "POST", "/v1/bootstrap/webview", &serde_json::json!({"attach_key": label}).to_string())?;
    let boot: Bootstrap = serde_json::from_value(reply).map_err(|e| e.to_string())?;
    if boot.protocol_version != 1 || boot.expected_origins != [ORIGIN] {
        return Err("service must be configured for the private CEF origin only".into());
    }
    Ok(boot)
}

#[tauri::command]
async fn chart_bootstrap(window: WebviewWindow, session: State<'_, Session>) -> Result<serde_json::Value, String> {
    // The page cannot fetch until its native bootstrap returns. Apply the setting
    // on CEF's UI thread to this window's request context, then verify the
    // exact origin and an unrelated origin before returning the bearer.
    let (tx, rx) = std::sync::mpsc::sync_channel(1);
    window.with_cef_webview(move |view| {
        let result = (|| {
            let context = view.browser().host().and_then(|host| host.request_context())
                .ok_or("CEF request context unavailable")?;
            let origin = CefString::from(ORIGIN);
            let other = CefString::from("http://unrelated.localhost");
            let kind = ContentSettingTypes::LOOPBACK_NETWORK;
            let other_port = CefString::from("http://clipper.localhost:8080");
            context.set_content_setting(Some(&origin), Some(&origin), kind, ContentSettingValues::ALLOW);
            if context.content_setting(Some(&origin), Some(&origin), kind) != ContentSettingValues::ALLOW
                || context.content_setting(Some(&other), Some(&other), kind) == ContentSettingValues::ALLOW
                || context.content_setting(Some(&other_port), Some(&other_port), kind) == ContentSettingValues::ALLOW
                || context.content_setting(Some(&origin), Some(&origin), ContentSettingTypes::LOCAL_NETWORK) == ContentSettingValues::ALLOW
                || context.content_setting(None, None, kind) == ContentSettingValues::ALLOW {
                return Err("CEF loopback permission scope verification failed");
            }
            Ok(())
        })();
        let _ = tx.send(result);
    }).map_err(|e| e.to_string())?;
    rx.recv_timeout(Duration::from_secs(10)).map_err(|e| e.to_string())??;
    let boot = bootstrap(&session.socket, window.label())?;
    if boot.port != session.port {
        return Err("service port changed during viability test".into());
    }
    Ok(serde_json::json!({"port": boot.port, "epoch": boot.epoch, "bearer": boot.bearer,
        "bearer_id": boot.bearer_id, "label": window.label()}))
}

#[tauri::command]
fn chart_report(window: WebviewWindow, payload: serde_json::Value, session: State<'_, Session>) -> Result<(), String> {
    let _guard = session.report_lock.lock().map_err(|_| "chart report lock poisoned")?;
    let mut file = std::fs::OpenOptions::new().append(true).create(true).open(&session.reports)
        .map_err(|e| e.to_string())?;
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs_f64();
    writeln!(file, "{}", serde_json::json!({"t":t,"window":window.label(),"shell_pid":std::process::id(),"report":payload}))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn chart_state(symbol: String, timeframe: String) -> Result<(), String> {
    // This diagnostic shell keeps no persisted geometry or layout record.
    if [symbol, timeframe].iter().any(|s| s.is_empty() || s.len() > 16 || !s.chars().all(|c| c.is_ascii_alphanumeric())) {
        return Err("invalid series".into());
    }
    Ok(())
}


fn record_denial(app: &tauri::AppHandle, kind: &str, url: &tauri::Url) {
    let state = app.state::<Session>();
    let mut denied = state.denied.lock().unwrap();
    if denied.len() == 256 {
        denied.pop_front();
    }
    // Paths in the built-in probe are useful evidence; never retain the query or fragment.
    denied.push_back(serde_json::json!({"kind": kind, "url": format!("{}{}", url.origin().ascii_serialization(), url.path())}));
}

fn open_window(app: &tauri::AppHandle, label: &str, url: String, title: String,
               width: f64, height: f64) -> tauri::Result<WebviewWindow> {
    let navigation_app = app.clone();
    let popup_app = app.clone();
    let window = WebviewWindowBuilder::new(app, label, WebviewUrl::CustomProtocol(url.parse().expect("valid app URL")))
        .title(title)
        .inner_size(width, height)
        .visible(label == "main")
        .on_permission_request(|_, _| tauri::webview::PermissionResponse::Deny)
        .on_navigation(move |url| {
            let allowed = url.origin().ascii_serialization() == ORIGIN;
            if !allowed {
                record_denial(&navigation_app, "navigation", url);
            }
            allowed
        })
        .on_new_window(move |url, _| {
            record_denial(&popup_app, "new_window", &url);
            tauri::webview::NewWindowResponse::Deny
        })
        .build()?;
    if label != "main" {
        window.show()?;
    }
    Ok(window)
}

#[tauri::command]
async fn detach_chart(app: tauri::AppHandle, symbol: String, timeframe: String) -> Result<String, String> {
    chart_state(symbol.clone(), timeframe.clone())?;
    let id = app.state::<Session>().next_id.fetch_add(1, std::sync::atomic::Ordering::Relaxed) + 1;
    let label = format!("chart-{id}");
    open_window(&app, &label, format!("{ORIGIN}/index.html?chart={id}&symbol={symbol}&timeframe={timeframe}"),
                format!("Clipper chart {id} (0C spike)"), 960.0, 600.0)
        .map_err(|e| e.to_string())?;
    Ok(label)
}

mod harness;

#[tauri_runtime_cef::cef_entry_point]
fn main() {
    // The launch script establishes the private runtime directory and display first.
    let run = PathBuf::from(std::env::var_os("XDG_RUNTIME_DIR").expect("private runtime dir required"));
    let state = PathBuf::from(std::env::var_os("XDG_STATE_HOME").expect("private state dir required"));
    let display = std::env::var("DISPLAY").expect("virtual X display required");
    assert!(display.len() == 3 && display.starts_with(":9") && display.as_bytes()[2].is_ascii_digit());
    assert!(std::env::var_os("WAYLAND_DISPLAY").is_none());
    assert!(run.join("cef-viability-marker").is_file(), "use the private smoke launcher");
    let socket = run.join("clipper/service.sock");
    let boot = bootstrap(&socket, "main").expect("private service bootstrap failed");
    let port = boot.port;
    tauri::Builder::default()
        .runtime(Cef::default().sandbox(SandboxPolicy::Required).secret_storage(SecretStorage::Mock))
        .manage(Session { socket, port, reports: state.join("clipper/chart-reports.jsonl"), report_lock: Mutex::new(()),
                          denied: Mutex::new(VecDeque::new()), next_id: 0.into() })
        .register_uri_scheme_protocol("clipper", move |_ctx, request| {
            let (body, content_type, code): (&[u8], &str, u16) = match request.uri().path() {
                "/" | "/index.html" => (INDEX, "text/html; charset=utf-8", 200),
                "/chart.js" => (CHART, "text/javascript; charset=utf-8", 200),
                "/style.css" => (STYLE, "text/css; charset=utf-8", 200),
                "/vendor/lightweight-charts-5.3.0.standalone.production.js" => (LWC, "text/javascript; charset=utf-8", 200),
                _ => (b"not found", "text/plain", 404),
            };
            let csp = format!("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src http://127.0.0.1:{port} ws://127.0.0.1:{port} ipc: http://ipc.localhost; frame-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
            tauri::http::Response::builder().status(code).header("Content-Type", content_type)
                .header("Content-Security-Policy", csp).header("X-Content-Type-Options", "nosniff")
                .body(body.to_vec()).unwrap()
        })
        .invoke_handler(tauri::generate_handler![chart_bootstrap, chart_report, chart_state, detach_chart])
        .setup(move |app| {
            open_window(app.handle(), "main", format!("{ORIGIN}/index.html"),
                        "Clipper (0C spike)".into(), 1280.0, 800.0)?;
            let path = run.join("clipper/harness.sock");
            if path.exists() {
                std::fs::remove_file(&path)?;
            }
            if std::env::var("CLIPPER_HARNESS").as_deref() == Ok("1") {
                harness::start(app.handle().clone(), &path)?;
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("CEF shell failed");
}
