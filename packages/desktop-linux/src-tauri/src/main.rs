// Aethyros for Linux: the window. The work happens in the Aethyros host (`python -m aethyros.host`), which starts the
// engine and the service and serves the interface on a loopback port; this shell starts it, shows a splash while it
// comes up, opens its interface, sends links to other sites to the system browser, and stops it when the window closes.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};

use tauri::{Manager, RunEvent, WebviewWindowBuilder};

struct HostProcess(Arc<Mutex<Option<Child>>>);

fn resources(app: &tauri::AppHandle) -> PathBuf {
    if let Ok(dir) = std::env::var("AETHYROS_RESOURCES") {
        return PathBuf::from(dir);
    }
    app.path().resource_dir().expect("resource folder").join("resources")
}

fn js_string(text: &str) -> String {
    serde_json::to_string(text).unwrap_or_else(|_| "\"\"".into())
}

fn stop(child: &Arc<Mutex<Option<Child>>>) {
    if let Some(mut process) = child.lock().unwrap().take() {
        // SIGTERM: the host stops the engine and the service (and PostgreSQL) before it exits.
        unsafe { libc::kill(process.id() as i32, libc::SIGTERM) };
        for _ in 0..100 {
            if let Ok(Some(_)) = process.try_wait() {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        let _ = process.kill();
    }
}

fn main() {
    let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let held = child.clone();
    let app = tauri::Builder::default()
        .setup(move |app| {
            let handle = app.handle().clone();
            let window = WebviewWindowBuilder::from_config(&handle, &app.config().app.windows[0])?
                .on_navigation(|url| {
                    // The interface is on 127.0.0.1; anything else opens in the system browser.
                    let local = matches!(url.host_str(), Some("127.0.0.1") | Some("localhost"))
                        || url.scheme() == "tauri"
                        || url.scheme() == "about";
                    if !local && (url.scheme() == "http" || url.scheme() == "https") {
                        let _ = Command::new("xdg-open").arg(url.as_str()).spawn();
                        return false;
                    }
                    true
                })
                .build()?;
            let dir = resources(&handle);
            let python = dir.join("python/bin/python3.12");
            let spawned = Command::new(&python)
                .args(["-E", "-s", "-B", "-m", "aethyros.host", "--resources"])
                .arg(&dir)
                .current_dir(&dir)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::inherit())
                .spawn();
            let mut process = match spawned {
                Ok(process) => process,
                Err(error) => {
                    let message = format!("The Aethyros host could not start ({}): {}", python.display(), error);
                    let _ = window.eval(&format!("window.aethyrosFailed({})", js_string(&message)));
                    return Ok(());
                }
            };
            let stdout = process.stdout.take().expect("host output");
            *held.lock().unwrap() = Some(process);
            std::thread::spawn(move || {
                for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                    if let Some(text) = line.strip_prefix("AETHYROS_STATUS ") {
                        let _ = window.eval(&format!("window.aethyrosStatus && window.aethyrosStatus({})", js_string(text)));
                    } else if let Some(address) = line.strip_prefix("AETHYROS_READY ") {
                        match url::Url::parse(&format!("{}&shell=1", address.trim())) {
                            Ok(url) => {
                                let _ = window.navigate(url);
                            }
                            Err(error) => {
                                let _ = window.eval(&format!("window.aethyrosFailed({})", js_string(&error.to_string())));
                            }
                        }
                    } else if let Some(text) = line.strip_prefix("AETHYROS_FAILED ") {
                        let _ = window.eval(&format!("window.aethyrosFailed({})", js_string(text)));
                    }
                }
            });
            Ok(())
        })
        .manage(HostProcess(child.clone()))
        .build(tauri::generate_context!())
        .expect("error while building Aethyros");
    app.run(move |handle, event| {
        if let RunEvent::Exit = event {
            let state = handle.state::<HostProcess>();
            stop(&state.0);
        }
    });
}
