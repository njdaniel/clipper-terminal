// Commands are declared through the app manifest so capabilities can grant them per window (overview §4).
fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(&["bootstrap", "rebootstrap", "report"])),
    )
    .expect("failed to run tauri-build");
}
