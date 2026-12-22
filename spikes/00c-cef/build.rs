fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["chart_bootstrap", "chart_report", "chart_state", "detach_chart"]),
        ),
    ).expect("tauri-build failed");
}
