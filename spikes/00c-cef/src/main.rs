// Disposable single-window proof. Reuses the 0C page and native service bootstrap.
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;
use tauri::{State, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_runtime_cef::{Cef, SandboxPolicy, SecretStorage};

const ORIGIN: &str = "http://clipper.localhost";
const INDEX: &[u8] = include_bytes!("../../00b/shell/ui/index.html");
const CHART: &[u8] = include_bytes!("../../00b/shell/ui/chart.js");
const STYLE: &[u8] = include_bytes!("../../00b/shell/ui/style.css");
const LWC: &[u8] = include_bytes!("../../00b/shell/ui/vendor/lightweight-charts-5.3.0.standalone.production.js");

struct Session {
    socket: PathBuf,
    port: u16,
    reports: PathBuf,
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
    let mut cred = libc::ucred { pid: 0, uid: 0, gid: 0 };
    let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let rc = unsafe {
        libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED,
            (&mut cred as *mut libc::ucred).cast(), &mut len)
    };
    if rc != 0 || cred.uid != unsafe { libc::getuid() } {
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

fn bootstrap(socket: &PathBuf) -> Result<Bootstrap, String> {
    let hello = native_call(socket, "GET", "/v1/hello", "")?;
    if hello["protocol_version"].as_u64() != Some(1) {
        return Err("incompatible service protocol".into());
    }
    let reply = native_call(socket, "POST", "/v1/bootstrap/webview", r#"{"attach_key":"cef-viability-main"}"#)?;
    let boot: Bootstrap = serde_json::from_value(reply).map_err(|e| e.to_string())?;
    if boot.protocol_version != 1 || boot.expected_origins != [ORIGIN] {
        return Err("service must be configured for the private CEF origin only".into());
    }
    Ok(boot)
}

#[tauri::command]
fn chart_bootstrap(window: WebviewWindow, session: State<'_, Session>) -> Result<serde_json::Value, String> {
    let boot = bootstrap(&session.socket)?;
    if boot.port != session.port {
        return Err("service port changed during viability test".into());
    }
    Ok(serde_json::json!({"port": boot.port, "epoch": boot.epoch, "bearer": boot.bearer,
        "bearer_id": boot.bearer_id, "label": window.label()}))
}

#[tauri::command]
fn chart_report(window: WebviewWindow, payload: serde_json::Value, session: State<'_, Session>) -> Result<(), String> {
    let mut file = std::fs::OpenOptions::new().append(true).create(true).open(&session.reports)
        .map_err(|e| e.to_string())?;
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs_f64();
    writeln!(file, "{}", serde_json::json!({"t":t,"window":window.label(),"shell_pid":std::process::id(),"report":payload}))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn chart_state(symbol: String, timeframe: String) -> Result<(), String> {
    // The main window has no detached layout record (same behavior as the baseline).
    if [symbol, timeframe].iter().any(|s| s.is_empty() || s.len() > 16 || !s.chars().all(|c| c.is_ascii_alphanumeric())) {
        return Err("invalid series".into());
    }
    Ok(())
}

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
    let boot = bootstrap(&socket).expect("private service bootstrap failed");
    let port = boot.port;
    tauri::Builder::default()
        .runtime(Cef::default().sandbox(SandboxPolicy::Required).secret_storage(SecretStorage::Mock))
        .manage(Session { socket, port, reports: state.join("clipper/chart-reports.jsonl") })
        .register_uri_scheme_protocol("clipper", move |_ctx, request| {
            let (body, content_type, code): (&[u8], &str, u16) = match request.uri().path() {
                "/" | "/index.html" => (INDEX, "text/html; charset=utf-8", 200),
                "/chart.js" => (CHART, "text/javascript; charset=utf-8", 200),
                "/style.css" => (STYLE, "text/css; charset=utf-8", 200),
                "/vendor/lightweight-charts-5.3.0.standalone.production.js" => (LWC, "text/javascript; charset=utf-8", 200),
                _ => (b"not found", "text/plain", 404),
            };
            let csp = format!("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src http://127.0.0.1:{port} ws://127.0.0.1:{port} ipc: http://ipc.localhost; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
            tauri::http::Response::builder().status(code).header("Content-Type", content_type)
                .header("Content-Security-Policy", csp).header("X-Content-Type-Options", "nosniff")
                .body(body.to_vec()).unwrap()
        })
        .invoke_handler(tauri::generate_handler![chart_bootstrap, chart_report, chart_state])
        .setup(|app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::CustomProtocol(format!("{ORIGIN}/index.html").parse()?))
                .title("Clipper (0C CEF viability)")
                .inner_size(1280.0, 800.0)
                .on_navigation(|url| url.origin().ascii_serialization() == ORIGIN)
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("CEF shell failed");
}
