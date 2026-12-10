fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&[
                "get_bootstrap_state",
                "clear_saved_config",
                "probe_server",
                "begin_connect",
                "mimi_consume_pending_auth",
                "mimi_auth_succeeded",
                "mimi_auth_failed",
                "mimi_switch_server",
            ]),
        ),
    )
    .expect("failed to run tauri-build");
}
