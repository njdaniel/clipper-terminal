// Proof 0B spike shell (M1 scope): one window, a tray icon, single instance per login (session D-Bus via
// tauri-plugin-single-instance). Closing the last window hides it and keeps the tray (overview §4).
// The shell never spawns the service as a child: it has no sidecar and no shell plugin.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{Manager, WindowEvent};

fn show_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            eprintln!("clipper-shell: second launch, focusing the existing instance");
            show_main(app);
        }))
        .setup(|app| {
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
                // detach: keep running in the tray
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running clipper-shell");
}
