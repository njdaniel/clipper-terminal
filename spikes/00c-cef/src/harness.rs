// The same local JSON-line protocol as the 0B shell. No arbitrary eval or main-window close.
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::{fs::PermissionsExt, net::UnixListener};
use std::path::Path;
use std::time::Duration;
use serde_json::{Value, json};
use tauri::{AppHandle, Manager};

pub fn start(app: AppHandle, path: &Path) -> std::io::Result<()> {
    let listener = UnixListener::bind(path)?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    std::thread::spawn(move || {
        for connection in listener.incoming() {
            let Ok(mut stream) = connection else { continue };
            if !super::same_uid(&stream) {
                continue;
            }
            let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
            let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));
            let mut line = String::new();
            if BufReader::new(&stream).take(8192).read_line(&mut line).is_err() {
                continue;
            }
            let reply = match serde_json::from_str(&line) {
                Ok(req) => call(&app, &req),
                Err(_) => json!({"ok": false, "error": "bad request"}),
            };
            let _ = writeln!(stream, "{reply}");
        }
    });
    Ok(())
}

fn call(app: &AppHandle, req: &Value) -> Value {
    let arg = |key| req.get(key).and_then(Value::as_str);
    let label = arg("label").unwrap_or("main");
    let result: Result<Value, String> = (|| {
        match arg("cmd").unwrap_or("") {
            "windows" => {
                let windows: Vec<_> = app.webview_windows().into_iter().map(|(label, w)| json!({
                    "label": label, "visible": w.is_visible().ok(),
                    "position": w.outer_position().ok().map(|p| [p.x, p.y]),
                    "size": w.inner_size().ok().map(|s| [s.width, s.height]),
                    "monitor": w.current_monitor().ok().flatten().and_then(|m| m.name().cloned()),
                    "scale_factor": w.scale_factor().ok(),
                })).collect();
                Ok(json!({"ok": true, "windows": windows}))
            }
            "detach" => {
                let symbol = arg("symbol").unwrap_or("SYNB").to_string();
                let timeframe = arg("timeframe").unwrap_or("5m").to_string();
                let label = tauri::async_runtime::block_on(super::detach_chart(app.clone(), symbol, timeframe))?;
                Ok(json!({"ok": true, "label": label}))
            }
            "close" if label.starts_with("chart-") => {
                let window = app.get_webview_window(label).ok_or("no such window")?;
                window.close().map_err(|e| e.to_string())?;
                Ok(json!({"ok": true}))
            }
            "close" => Err("only chart-* windows can be closed".into()),
            "denied" => {
                let state = app.state::<super::Session>();
                let denied = state.denied.lock().map_err(|_| "denied history lock poisoned")?;
                Ok(json!({"ok": true, "denied": &*denied}))
            }
            "bench" | "reconnect" | "probe" => {
                let window = app.get_webview_window(label).ok_or("no such window")?;
                let script = match arg("cmd") {
                    Some("bench") => {
                        let secs = req.get("seconds").and_then(Value::as_f64).unwrap_or(30.0).clamp(1.0, 600.0);
                        let visible = req.get("visible").and_then(Value::as_u64).unwrap_or(10_000).clamp(10, 1_000_000);
                        format!("window.__clipperHarness && window.__clipperHarness.bench({secs}, {visible})")
                    }
                    Some("reconnect") => "window.__clipperHarness && window.__clipperHarness.reconnect()".into(),
                    Some("probe") if label.starts_with("chart-") => "window.__clipperHarness && window.__clipperHarness.probe()".into(),
                    _ => return Err("probe runs in chart-* windows only".into()),
                };
                window.eval(script).map_err(|e| e.to_string())?;
                let response = match arg("cmd") {
                    Some("bench") => json!({"ok": true, "started": true, "report": "chart-reports.jsonl kind pan_zoom"}),
                    Some("probe") => json!({"ok": true, "started": true, "report": "chart-reports.jsonl kind privilege_probe"}),
                    _ => json!({"ok": true}),
                };
                Ok(response)
            }
            _ => Err("unknown command".into()),
        }
    })();
    result.unwrap_or_else(|error| json!({"ok": false, "error": error}))
}
