// NovelSummary — Tauri desktop shell.
//
// Responsibilities (Phase 0 skeleton):
//   1. Spawn the Python sidecar (PyInstaller exe declared as `externalBin` in
//      tauri.conf.json).
//   2. Parse its handshake line and verify the HTTP API answers.
//   3. Publish {port, token} to the WebView (`window.__NOVEL_SUMMARY__`) and
//      announce progress on the "sidecar-status" Tauri event.
//   4. Kill the sidecar on app exit.
//
// If any of that fails, the app CONTINUES: the frontend detects the missing
// bootstrap global / "connected": false event and runs on mock data. A missing
// sidecar must never panic or exit the shell.

// Hide the console window in release builds (keep it in dev for stderr logs).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::collections::VecDeque;
use std::io::Write;
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

static SIDECAR_SPAWNING: AtomicBool = AtomicBool::new(false);

#[derive(Default)]
struct ActiveJobState {
    has_active_jobs: bool,
}

#[tauri::command]
fn set_has_active_jobs(
    state: tauri::State<'_, Mutex<ActiveJobState>>,
    active: bool,
) {
    let mut s = lock_or_recover(&state);
    s.has_active_jobs = active;
}

#[tauri::command]
fn get_sidecar_status(
    state: tauri::State<'_, Mutex<Option<SidecarStatus>>>,
) -> Option<SidecarStatus> {
    lock_or_recover(&state).clone()
}

#[tauri::command]
fn retry_sidecar(app: tauri::AppHandle) {
    if SIDECAR_SPAWNING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }
    kill_child(&app);
    {
        let boot = app.state::<Mutex<Option<Bootstrap>>>();
        *lock_or_recover(&boot) = None;
    }
    {
        let status = app.state::<Mutex<Option<SidecarStatus>>>();
        *lock_or_recover(&status) = None;
    }
    tauri::async_runtime::spawn(async move {
        let res = spawn_sidecar(&app).await;
        if let Err(reason) = res {
            eprintln!("[shell] sidecar retry failed: {reason}");
            record_and_emit_status(&app, false, None, Some(reason));
        }
        SIDECAR_SPAWNING.store(false, Ordering::SeqCst);
    });
}

/// The sidecar writes EXACTLY one stdout line with this prefix followed by a
/// JSON object {"port": int, "token": string, "pid": int}. This is the frozen
/// handshake contract with sidecar/main.py — keep both sides in sync.
const HANDSHAKE_PREFIX: &str = "NOVEL_SUMMARY_HANDSHAKE ";

/// Must match `bundle.externalBin` in tauri.conf.json (without target triple;
/// the Tauri CLI appends `-x86_64-pc-windows-msvc` to the file name on disk).
const SIDECAR_NAME: &str = "novel-summary-sidecar";

/// /api/health is the only unauthenticated sidecar route; we poll it until
/// uvicorn is actually listening (the handshake is printed before startup).
const HEALTH_TIMEOUT: Duration = Duration::from_secs(10);

/// Round 1 boot-time: the FIRST poll starts 25 ms after the handshake so the
/// window is interactive as soon as uvicorn binds, then the interval backs
/// off (25 -> 50 -> 100 -> 150 ms) to keep the probe cheap when the sidecar
/// is slow. uvicorn binds AFTER the handshake line, so the first probes are
/// expected to fail; the fast start only removes the old fixed-150 ms lag.
const HEALTH_POLL_START: Duration = Duration::from_millis(25);
const HEALTH_POLL_MAX: Duration = Duration::from_millis(150);
const HEALTH_POLL_STEP: Duration = Duration::from_millis(25);

/// Per-request socket timeout for health probes (localhost, so generous).
const HTTP_TIMEOUT: Duration = Duration::from_millis(500);

/// Hand-rolled HTTP/1.1 GET — one localhost round trip, so a raw TcpStream
/// avoids pulling in an HTTP client dependency (no reqwest on purpose).
const HEALTH_REQUEST: &[u8] = b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";

/// Connection info published by the sidecar's handshake line.
#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
struct Bootstrap {
    port: u16,
    token: String,
    // Not used by the shell yet; kept for parity with the frozen handshake
    // contract (and useful in debug logs if the sidecar is ever misbehaving).
    #[allow(dead_code)]
    pid: u32,
}

fn lock_or_recover<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| {
        eprintln!("[shell] recovering from poisoned mutex");
        poisoned.into_inner()
    })
}

/// Parse one complete stdout line from the sidecar.
///
/// Returns:
/// - `Ok(Some(bootstrap))` when the line matches `NOVEL_SUMMARY_HANDSHAKE {...}` with valid JSON
/// - `Ok(None)` when the line does not carry the handshake prefix (noise ignored by contract)
/// - `Err(reason)` when the handshake prefix is present but the JSON payload is malformed
fn parse_handshake_line(line: &str) -> Result<Option<Bootstrap>, String> {
    let trimmed = line.trim_end_matches('\r');
    let Some(json) = trimmed.strip_prefix(HANDSHAKE_PREFIX) else {
        return Ok(None);
    };
    serde_json::from_str::<Bootstrap>(json)
        .map(Some)
        .map_err(|err| format!("malformed handshake line: {err}"))
}

/// Append a stdout byte chunk into `buffer`, drain complete `\n`-terminated lines,
/// and return the first valid `Bootstrap` handshake found.
fn feed_handshake_bytes(buffer: &mut Vec<u8>, chunk: &[u8]) -> Option<Bootstrap> {
    buffer.extend_from_slice(chunk);
    while let Some(pos) = buffer.iter().position(|&b| b == b'\n') {
        let line_bytes: Vec<u8> = buffer.drain(..=pos).collect();
        let line = String::from_utf8_lossy(&line_bytes[..pos]);
        match parse_handshake_line(&line) {
            Ok(Some(bootstrap)) => return Some(bootstrap),
            Ok(None) => {}
            Err(err) => eprintln!("[shell] ignoring {err}"),
        }
    }
    None
}

fn is_http_200_response(response: &str) -> bool {
    let Some(status_line) = response.lines().next() else {
        return false;
    };
    status_line.starts_with("HTTP/") && status_line.contains(" 200")
}

fn format_bootstrap_js(bootstrap: &Bootstrap) -> Option<String> {
    let payload = serde_json::json!({ "port": bootstrap.port, "token": bootstrap.token });
    serde_json::to_string(&payload)
        .ok()
        .map(|json| format!("window.__NOVEL_SUMMARY__ = {json};"))
}

/// Payload for the "sidecar-status" Tauri event. Optional fields are omitted
/// so success payloads are exactly {"connected": true, "port": N} and failure
/// payloads exactly {"connected": false, "reason": "..."}.
#[derive(Debug, Clone, Serialize)]
struct SidecarStatus {
    connected: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    port: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<String>,
}

fn install_panic_hook() {
    std::panic::set_hook(Box::new(|info| {
        let location = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "unknown location".into());
        let payload = if let Some(s) = info.payload().downcast_ref::<&str>() {
            (*s).to_string()
        } else if let Some(s) = info.payload().downcast_ref::<String>() {
            s.clone()
        } else {
            "Box<dyn Any>".to_string()
        };
        eprintln!("[shell-panic] Rust panic at {location}: {payload}");

        if let Ok(appdata) = std::env::var("APPDATA") {
            let log_dir = std::path::Path::new(&appdata).join("NovelSummary").join("logs");
            let _ = std::fs::create_dir_all(&log_dir);
            let panic_file = log_dir.join("panic.log");
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let content = format!(
                "\n--- RUST SHELL PANIC (epoch: {now}) ---\nLocation: {location}\nMessage: {payload}\n"
            );
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(panic_file) {
                let _ = f.write_all(content.as_bytes());
            }
        }
    }));
}

fn main() {
    install_panic_hook();

    // Two-step builder so the dev-only MCP bridge can be cfg-gated: the
    // #[cfg] attribute cannot sit mid-method-chain, so the base plugins are
    // built first and the optional plugin is added by feature-conditional
    // rebinding (mirrors tauri-plugin-mcp-bridge's own README pattern).
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build());

    #[cfg(feature = "mcp")]
    let builder = builder.plugin(
        tauri_plugin_mcp_bridge::Builder::new()
            .bind_address("127.0.0.1")
            .build(),
    );

    builder
        .manage(Mutex::new(ActiveJobState::default()))
        .manage(Mutex::new(None::<Bootstrap>))
        .manage(Mutex::new(None::<CommandChild>))
        .manage(Mutex::new(None::<SidecarStatus>))
        .invoke_handler(tauri::generate_handler![
            set_has_active_jobs,
            get_sidecar_status,
            retry_sidecar
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let state = window.state::<Mutex<ActiveJobState>>();
                let has_active = lock_or_recover(&state).has_active_jobs;
                if has_active {
                    api.prevent_close();
                    let _ = window.hide();
                    eprintln!("[shell] active jobs in progress; minimized window to system tray");
                }
            }
        })
        .setup(|app| {

            // System tray setup
            let show_i = MenuItem::with_id(app, "show", "Show Window", true, None::<&str>)?;
            let quit_i = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_i, &quit_i])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(main) = app.get_webview_window("main") {
                            let _ = main.show();
                            let _ = main.unminimize();
                            let _ = main.set_focus();
                        }
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(main) = app.get_webview_window("main") {
                            let _ = main.show();
                            let _ = main.unminimize();
                            let _ = main.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }

            let _ = tray_builder.build(app)?;

            // Round 1 boot-time: the main window becomes visible IMMEDIATELY
            // (target < 500 ms) and runs in parallel with the sidecar boot —
            // the frontend owns a sidecar connection gate, so an early,
            // not-yet-connected window is a supported state. The splashscreen
            // stays on top of it until the sidecar is ready (or failed), so
            // the user still sees one coherent boot surface.
            if let Some(main) = app.get_webview_window("main") {
                let _ = main.show();
            }

            // Spawn + handshake + health check run on the async runtime; setup
            // must return immediately so the window opens without delay.
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let _ = SIDECAR_SPAWNING.compare_exchange(
                    false,
                    true,
                    Ordering::SeqCst,
                    Ordering::SeqCst,
                );
                let res = spawn_sidecar(&handle).await;

                // Once sidecar is ready or failed, close the splashscreen and
                // focus the (already visible) main window.
                if let Some(splash) = handle.get_webview_window("splashscreen") {
                    let _ = splash.close();
                }
                if let Some(main) = handle.get_webview_window("main") {
                    let _ = main.set_focus();
                }

                if let Err(reason) = res {
                    // Missing binary, crash, health timeout -> mock mode.
                    // Log + notify the UI, never panic or exit the app.
                    eprintln!("[shell] sidecar unavailable, UI will run in mock mode: {reason}");
                    record_and_emit_status(&handle, false, None, Some(reason));
                }
                SIDECAR_SPAWNING.store(false, Ordering::SeqCst);
            });
            Ok(())
        })
        .on_page_load(|webview, payload| {
            // Re-inject the bootstrap after every navigation / dev-server
            // reload: the startup injection can race with the first page load,
            // so this hook is the reliable path. Frontend also polls for the
            // global, making injection best-effort by contract.
            if matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                if let Some(state) = webview.try_state::<Mutex<Option<Bootstrap>>>() {
                    let bootstrap = lock_or_recover(&state).clone();
                    if let Some(bootstrap) = bootstrap {
                        inject_bootstrap(webview, &bootstrap);
                    }
                }
            }
        })
        // tauri 2.x: Builder::run takes ONLY the context (app.rs
        // `pub fn run(self, context: Context<R>) -> crate::Result<()>`); the
        // RunEvent callback lives on App::run(callback) after .build(). This
        // is the canonical pattern from App::run's own doc example.
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            // Kill the sidecar on exit. NOTE: on Windows CommandChild::kill()
            // is TerminateProcess — no SIGTERM, no flush, no cleanup. The
            // sidecar's NOVEL_SUMMARY_PARENT_PID watchdog (it polls whether we
            // are still alive) is the graceful shutdown path; this is only the
            // hard-stop fallback (e.g. watchdog thread already dead). Both
            // ExitRequested and Exit are handled because ExitRequested can be
            // vetoed by the frontend (api.prevent_exit()).
            if matches!(event, tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit) {
                kill_child(app_handle);
            }
        });
}

/// Append a diagnostic line to `%APPDATA%/NovelSummary/logs/sidecar-launcher.log`
/// (falling back to `<app_data_dir>/logs/sidecar-launcher.log`).
fn append_launcher_log<R: tauri::Runtime>(handle: &tauri::AppHandle<R>, line: &str) {
    let log_dir = std::env::var("APPDATA")
        .ok()
        .map(|appdata| std::path::PathBuf::from(appdata).join("NovelSummary").join("logs"))
        .or_else(|| handle.path().app_data_dir().ok().map(|d| d.join("logs")));

    if let Some(dir) = log_dir {
        if std::fs::create_dir_all(&dir).is_ok() {
            if let Ok(mut file) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join("sidecar-launcher.log"))
            {
                let _ = writeln!(file, "{line}");
            }
        }
    }
}

fn push_stderr_line<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
    stderr_tail: &mut VecDeque<String>,
    line: String,
) {
    let trimmed = line.trim_end_matches(&['\r', '\n'][..]).to_string();
    if trimmed.is_empty() {
        return;
    }
    eprintln!("[sidecar] {trimmed}");
    append_launcher_log(handle, &format!("[stderr] {trimmed}"));
    if stderr_tail.len() >= 40 {
        stderr_tail.pop_front();
    }
    stderr_tail.push_back(trimmed);
}

/// Resolve the sidecar command. Prefers onedir bundle shipped as Tauri resources,
/// then local onedir dist directory, and falls back to externalBin.
fn resolve_sidecar_command<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
) -> Result<tauri_plugin_shell::process::Command, String> {
    // 1. Check if resource directory contains the onedir bundle
    if let Ok(res_dir) = handle.path().resource_dir() {
        let candidates = [
            res_dir.join("resources").join("sidecar").join("novel-summary-sidecar.exe"),
            res_dir.join("sidecar").join("novel-summary-sidecar.exe"),
            res_dir.join("novel-summary-sidecar.exe"),
        ];
        for candidate in &candidates {
            if candidate.is_file() {
                return Ok(handle.shell().command(candidate.to_string_lossy().to_string()));
            }
        }
    }

    // 2. Check local dev build onedir paths
    let dev_candidates = [
        "../sidecar/dist/novel-summary-sidecar/novel-summary-sidecar.exe",
        "sidecar/dist/novel-summary-sidecar/novel-summary-sidecar.exe",
        "src-tauri/resources/sidecar/novel-summary-sidecar.exe",
    ];
    for dev_path in &dev_candidates {
        let p = std::path::PathBuf::from(dev_path);
        if p.is_file() {
            if let Ok(abs) = p.canonicalize() {
                return Ok(handle.shell().command(abs.to_string_lossy().to_string()));
            }
            return Ok(handle.shell().command(p.to_string_lossy().to_string()));
        }
    }

    // 3. Fallback to externalBin lookup
    handle
        .shell()
        .sidecar(SIDECAR_NAME)
        .map_err(|err| format!("failed to resolve sidecar binary '{SIDECAR_NAME}': {err}"))
}

/// Resolve + launch the sidecar, wait for the handshake, verify HTTP health,
/// and publish the bootstrap to managed state + WebView + event bus.
/// Any failure returns Err(reason) so the caller can switch the UI to mock mode.
async fn spawn_sidecar<R: tauri::Runtime>(handle: &tauri::AppHandle<R>) -> Result<(), String> {
    let command = resolve_sidecar_command(handle)?
        // Pass our PID so the sidecar's parent watchdog exits when we die
        // (that watchdog is the sidecar's graceful-shutdown path; see the
        // RunEvent handler for the hard-stop one).
        .env("NOVEL_SUMMARY_PARENT_PID", std::process::id().to_string());

    // NOTE: Command::spawn is SYNC in tauri-plugin-shell 2.x
    // (`pub fn spawn(self) -> crate::Result<(Receiver<CommandEvent>,
    // CommandChild)>`) — no .await here. The event Receiver it returns is the
    // tokio-based tauri::async_runtime::Receiver, so rx.recv() below IS async.
    let (mut rx, child) = command
        .spawn()
        .map_err(|err| format!("failed to spawn sidecar: {err}"))?;

    // Track the child immediately (even before a successful handshake) so the
    // process is still cleaned up on exit if bootstrapping later fails.
    {
        let state = handle.state::<Mutex<Option<CommandChild>>>();
        *lock_or_recover(&state) = Some(child);
    }

    // Read stdout until the handshake line arrives. stdout chunks are not
    // guaranteed line-aligned, so buffer and split on newlines ourselves.
    let mut buffer: Vec<u8> = Vec::new();
    let mut stderr_tail: VecDeque<String> = VecDeque::with_capacity(40);
    let mut handshake: Option<Bootstrap> = None;
    while handshake.is_none() {
        let Some(event) = rx.recv().await else {
            break; // stdout closed without a handshake
        };
        match event {
            CommandEvent::Stdout(bytes) => {
                if let Some(bootstrap) = feed_handshake_bytes(&mut buffer, &bytes) {
                    handshake = Some(bootstrap);
                }
            }
            // Child stderr arrives on CommandEvent::Stderr(bytes); shell/UTF-8
            // errors arrive on CommandEvent::Error(line).
            CommandEvent::Stderr(bytes) => {
                let text = String::from_utf8_lossy(&bytes);
                for line in text.lines() {
                    push_stderr_line(handle, &mut stderr_tail, line.to_string());
                }
            }
            CommandEvent::Error(line) => {
                push_stderr_line(handle, &mut stderr_tail, format!("[shell-error] {line}"));
            }
            CommandEvent::Terminated(payload) => {
                let exit_desc = match (payload.code, payload.signal) {
                    (Some(code), _) => format!("exit code {code}"),
                    (None, Some(sig)) => format!("signal {sig}"),
                    (None, None) => "unknown status".to_string(),
                };
                let msg = if stderr_tail.is_empty() {
                    format!("sidecar process exited ({exit_desc}) before the handshake arrived")
                } else {
                    let tail = stderr_tail.make_contiguous().join("\n");
                    format!(
                        "sidecar process exited ({exit_desc}) before the handshake arrived.\nLast stderr:\n{tail}"
                    )
                };
                append_launcher_log(handle, &format!("[terminated] {msg}"));
                return Err(msg);
            }
            _ => {}
        }
    }

    let Some(bootstrap) = handshake else {
        let msg = if stderr_tail.is_empty() {
            "sidecar stdout closed before the handshake arrived".to_string()
        } else {
            let tail = stderr_tail.make_contiguous().join("\n");
            format!("sidecar stdout closed before the handshake arrived.\nLast stderr:\n{tail}")
        };
        append_launcher_log(handle, &format!("[closed] {msg}"));
        return Err(msg);
    };

    // Wait for uvicorn to accept connections. The poll loop uses
    // std::thread::sleep, so run it on the blocking pool instead of stalling
    // an async runtime worker thread.
    let port = bootstrap.port;
    match tauri::async_runtime::spawn_blocking(move || poll_health(port)).await {
        Ok(Ok(())) => {}
        Ok(Err(reason)) => return Err(format!("sidecar health check failed: {reason}")),
        Err(err) => return Err(format!("sidecar health check task failed: {err}")),
    }

    // Publish the bootstrap: managed state (for the on_page_load hook), an
    // immediate injection attempt for the possibly already-loaded page, and a
    // status event for the UI.
    {
        let state = handle.state::<Mutex<Option<Bootstrap>>>();
        *lock_or_recover(&state) = Some(bootstrap.clone());
    }
    record_and_emit_status(handle, true, Some(bootstrap.port), None);
    if let Some(webview) = handle.get_webview_window("main") {
        // WebviewWindow does NOT implement Deref to Webview in tauri 2.x — it
        // implements AsRef<Webview<R>> instead (its only AsRef, so .as_ref()
        // is unambiguous). Note Manager::get_webview() is NOT a substitute:
        // it is gated behind the non-default "unstable" feature.
        inject_bootstrap(webview.as_ref(), &bootstrap);
    }
    Ok(())
}

/// Poll GET /api/health until it answers 200 or the timeout elapses.
/// Runs on a blocking thread (see spawn_blocking above).
///
/// Adaptive interval (Round 1): starts at 25 ms and backs off to 150 ms so
/// `sidecar-status` lands within milliseconds of uvicorn's bind instead of
/// lagging a fixed poll behind it.
fn poll_health(port: u16) -> Result<(), String> {
    let deadline = Instant::now() + HEALTH_TIMEOUT;
    let mut interval = HEALTH_POLL_START;
    loop {
        if health_ok(port) {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(format!(
                "GET http://127.0.0.1:{port}/api/health did not return 200 within {}s",
                HEALTH_TIMEOUT.as_secs()
            ));
        }
        std::thread::sleep(interval);
        interval = (interval + HEALTH_POLL_STEP).min(HEALTH_POLL_MAX);
    }
}

/// One health probe: connect, send HEALTH_REQUEST, look for " 200" in the
/// response. Any failure just means "not ready yet" and is retried by poll_health.
fn health_ok(port: u16) -> bool {
    use std::io::{Read, Write};
    use std::net::SocketAddr;

    let Ok(address) = format!("127.0.0.1:{port}").parse::<SocketAddr>() else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, HTTP_TIMEOUT) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(HTTP_TIMEOUT));
    let _ = stream.set_write_timeout(Some(HTTP_TIMEOUT));

    if stream.write_all(HEALTH_REQUEST).is_err() {
        return false;
    }
    let mut response = String::new();
    match stream.read_to_string(&mut response) {
        Ok(_) => is_http_200_response(&response),
        Err(_) => false,
    }
}

/// Eval the bootstrap global into the WebView:
/// `window.__NOVEL_SUMMARY__ = {"port": <port>, "token": "<token>"};`
/// and re-announce "sidecar-status" so a freshly (re)loaded page also learns
/// the port. Best-effort by contract — the frontend polls the global too.
fn inject_bootstrap<R: tauri::Runtime>(webview: &tauri::Webview<R>, bootstrap: &Bootstrap) {
    let Some(js) = format_bootstrap_js(bootstrap) else {
        return;
    };
    match webview.eval(&js) {
        Ok(()) => emit_status(webview, true, Some(bootstrap.port), None),
        Err(err) => eprintln!("[shell] bootstrap injection failed: {err}"),
    }
}

fn record_and_emit_status<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
    connected: bool,
    port: Option<u16>,
    reason: Option<String>,
) {
    if let Some(state) = handle.try_state::<Mutex<Option<SidecarStatus>>>() {
        *lock_or_recover(&state) = Some(SidecarStatus {
            connected,
            port,
            reason: reason.clone(),
        });
    }
    emit_status(handle, connected, port, reason);
}

/// Emit "sidecar-status". Generic over `Emitter` so both the app handle and a
/// webview can announce status. CAUTION: bound must be Emitter, NOT Manager —
/// tauri 2.x implements Emitter<R> per concrete type (App/AppHandle/Window/
/// Webview/WebviewWindow) with NO blanket impl over Manager, so an
/// `M: Manager<R>` bound does not prove `M: Emitter<R>` and would not compile.
fn emit_status<R: tauri::Runtime, M: tauri::Emitter<R>>(
    emitter: &M,
    connected: bool,
    port: Option<u16>,
    reason: Option<String>,
) {
    if let Err(err) = emitter.emit(
        "sidecar-status",
        SidecarStatus {
            connected,
            port,
            reason,
        },
    ) {
        eprintln!("[shell] failed to emit sidecar-status: {err}");
    }
}

/// Take the sidecar child out of managed state and kill it. Idempotent: the
/// Option is emptied on first call, later calls (ExitRequested then Exit) no-op.
fn kill_child<R: tauri::Runtime>(handle: &tauri::AppHandle<R>) {
    let state = handle.state::<Mutex<Option<CommandChild>>>();
    let child = lock_or_recover(&state).take();
    if let Some(child) = child {
        // Windows: TerminateProcess — no graceful shutdown here. The sidecar's
        // parent-PID watchdog is the graceful path (see the RunEvent handler).
        let _ = child.kill();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_handshake_line_accepts_valid_payload() {
        let line = "NOVEL_SUMMARY_HANDSHAKE {\"port\":51234,\"token\":\"tok_abc\",\"pid\":4242}\r";
        let parsed = parse_handshake_line(line).expect("valid line should not error");
        assert_eq!(
            parsed,
            Some(Bootstrap {
                port: 51234,
                token: "tok_abc".into(),
                pid: 4242,
            })
        );
    }

    #[test]
    fn parse_handshake_line_ignores_non_handshake_stdout() {
        assert_eq!(parse_handshake_line("INFO: something else"), Ok(None));
        assert_eq!(parse_handshake_line(""), Ok(None));
    }

    #[test]
    fn parse_handshake_line_reports_malformed_json() {
        let err = parse_handshake_line("NOVEL_SUMMARY_HANDSHAKE {not-json")
            .expect_err("malformed json should return Err");
        assert!(err.contains("malformed handshake line"));
    }

    #[test]
    fn feed_handshake_bytes_handles_chunked_and_noisy_stdout() {
        let mut buf = Vec::new();
        assert_eq!(feed_handshake_bytes(&mut buf, b"booting...\r\nNOVEL_SUMMARY_"), None);
        assert_eq!(
            feed_handshake_bytes(&mut buf, b"HANDSHAKE {bad}\nNOVEL_SUMMARY_HANDSHAKE "),
            None
        );
        let found = feed_handshake_bytes(
            &mut buf,
            b"{\"port\":8123,\"token\":\"secret\",\"pid\":99}\r\n",
        );
        assert_eq!(
            found,
            Some(Bootstrap {
                port: 8123,
                token: "secret".into(),
                pid: 99,
            })
        );
    }

    #[test]
    fn is_http_200_response_checks_status_line_only() {
        assert!(is_http_200_response("HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}"));
        assert!(!is_http_200_response("HTTP/1.1 500 Internal Error\r\n\r\n200"));
        assert!(!is_http_200_response(""));
        assert!(!is_http_200_response("not-http 200"));
    }

    #[test]
    fn format_bootstrap_js_emits_expected_assignment() {
        let js = format_bootstrap_js(&Bootstrap {
            port: 9001,
            token: "abc".into(),
            pid: 1,
        })
        .expect("json serialization");
        assert!(js.starts_with("window.__NOVEL_SUMMARY__ = "));
        assert!(js.contains("\"port\":9001"));
        assert!(js.contains("\"token\":\"abc\""));
    }
}
