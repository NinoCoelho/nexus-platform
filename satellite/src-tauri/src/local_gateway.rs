// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Standalone app: starts, watches and stops the bundled gateway
//! (`python -m nexus_platform_server.standalone`; the protocol is described there).

use crate::core::Core;
use crate::flavor;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};

/// Fixed: the Keychain item and the web page's storage are tied to the address. Not 18990: that is the
/// default of the MCP server the user can turn on inside this same app.
pub const PORT: u16 = 18930;
const READY_TIMEOUT: Duration = Duration::from_secs(120);
/// `backup.boot.RESTART_EXIT_CODE`
const RESTART_EXIT: i32 = 75;

#[derive(Debug, Clone, Default, serde::Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum State {
    #[default]
    Starting,
    Ready,
    /// `code` is one of the gateway's error codes, or `timeout` / `spawn` / `crashed`.
    Failed { code: String, detail: String },
}

#[derive(Default)]
pub struct Gateway {
    state: Mutex<State>,
    secret: Mutex<Option<String>>,
    /// Closing the child's stdin is what stops it.
    stdin: tokio::sync::Mutex<Option<tokio::process::ChildStdin>>,
    stopped: tokio::sync::Notify,
    quitting: std::sync::atomic::AtomicBool,
}

pub fn url() -> String {
    let port = std::env::var("NEXUS_STANDALONE_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(PORT);
    format!("http://127.0.0.1:{port}")
}

fn random_secret() -> String {
    use rand::RngCore;
    let mut raw = [0u8; 32];
    rand::rng().fill_bytes(&mut raw);
    raw.iter().map(|b| format!("{b:02x}")).collect()
}

fn runtime_dir(app: &AppHandle) -> PathBuf {
    // Dev only: run against a runtime that is not inside the .app
    if let Some(p) = std::env::var_os("NEXUS_STANDALONE_RUNTIME") {
        return p.into();
    }
    app.path().resource_dir().unwrap_or_default().join("platform")
}

fn home_dir() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default()
}

/// Environment of the gateway: built from scratch, so nothing in the user's shell (PYTHONPATH,
/// NEXUS_*, provider keys) changes how the app behaves.
fn environment(runtime: &Path) -> Vec<(String, String)> {
    let mut env: Vec<(String, String)> = ["HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "SHELL"]
        .iter()
        .filter_map(|k| std::env::var(k).ok().map(|v| (k.to_string(), v)))
        .collect();
    let mut set = |k: &str, v: String| env.push((k.into(), v));
    // Finder gives apps a bare PATH; optional tools (git, ffmpeg, node) usually come from Homebrew.
    set("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin".into());
    set("PYTHONDONTWRITEBYTECODE", "1".into()); // the bundle is signed: never write into it
    set("PYTHONUNBUFFERED", "1".into());
    set("NEXUS_PLATFORM_HOME", crate::config::standalone_home().to_string_lossy().into_owned());
    set(
        "NEXUS_PLATFORM_CACHE_DIR",
        home_dir().join("Library/Caches").join(flavor::BUNDLE_ID).to_string_lossy().into_owned(),
    );
    set("NEXUS_BUILTIN_SKILLS_DIR", runtime.join("core/skills").to_string_lossy().into_owned());
    env
}

impl Gateway {
    pub fn state(&self) -> State {
        self.state.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    fn set_state(&self, app: &AppHandle, s: State) {
        if let State::Failed { code, detail } = &s {
            crate::warn!("local server: {code}: {detail}");
        }
        *self.state.lock().unwrap_or_else(|e| e.into_inner()) = s.clone();
        let _ = app.emit("local-server", s);
    }

    /// `POST /auth/local/{what}`, authenticated by the launch secret.
    pub async fn local_post(&self, what: &str) -> Result<Value, String> {
        let secret = self.secret.lock().unwrap_or_else(|e| e.into_inner()).clone().ok_or("local server not running")?;
        let r = reqwest::Client::new()
            .post(format!("{}/auth/local/{what}", url()))
            .header("X-Nexus-Local-Secret", secret)
            .timeout(Duration::from_secs(10))
            .send()
            .await
            .map_err(|e| e.to_string())?;
        if !r.status().is_success() {
            return Err(format!("http {}", r.status().as_u16()));
        }
        r.json().await.map_err(|e| e.to_string())
    }

    /// Starts the gateway and waits for its first line. `Ok` = it is serving.
    async fn launch(&self, app: &AppHandle) -> Result<tokio::process::Child, (String, String)> {
        let runtime = runtime_dir(app);
        let _ = std::fs::create_dir_all(crate::config::standalone_home());
        let logs = crate::config::logs_dir(&crate::config::default_data_dir());
        let _ = std::fs::create_dir_all(&logs);
        let log = std::fs::File::create(logs.join("server.log")).map_err(|e| ("spawn".to_string(), e.to_string()))?;
        let port = url().rsplit(':').next().unwrap_or_default().to_string();
        let mut child = tokio::process::Command::new(runtime.join("python/bin/python3"))
            .args(["-m", "nexus_platform_server.standalone", "--port", &port])
            .env_clear()
            .envs(environment(&runtime))
            .current_dir(&runtime)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(log)
            .spawn()
            .map_err(|e| ("spawn".to_string(), e.to_string()))?;
        let secret = random_secret();
        let mut stdin = child.stdin.take().expect("piped");
        let _ = stdin.write_all(format!("{secret}\n").as_bytes()).await;
        *self.stdin.lock().await = Some(stdin);
        let mut lines = BufReader::new(child.stdout.take().expect("piped")).lines();
        let line = match tokio::time::timeout(READY_TIMEOUT, lines.next_line()).await {
            Ok(Ok(Some(l))) => l,
            Ok(_) => return Err(("crashed".into(), "exited before it was ready".into())),
            Err(_) => {
                let _ = child.kill().await;
                return Err(("timeout".into(), "did not start in time".into()));
            }
        };
        let v: Value = serde_json::from_str(&line).unwrap_or_default();
        if v["ready"] != true {
            let text = |k: &str| v[k].as_str().unwrap_or("unknown").to_string();
            return Err((text("error"), text("detail")));
        }
        *self.secret.lock().unwrap_or_else(|e| e.into_inner()) = Some(secret);
        Ok(child)
    }

    fn is_quitting(&self) -> bool {
        self.quitting.load(std::sync::atomic::Ordering::SeqCst)
    }

    /// Asks the gateway to stop and waits a little; it also stops by itself if this app dies.
    pub async fn stop(&self) {
        self.quitting.store(true, std::sync::atomic::Ordering::SeqCst);
        let was_running = self.stdin.lock().await.take().is_some();
        if was_running && self.state() == State::Ready {
            let _ = tokio::time::timeout(Duration::from_secs(8), self.stopped.notified()).await;
        }
    }
}

/// Delay before the next start: grows with quick failures, resets after a stable run.
fn backoff(failures: u32) -> Duration {
    Duration::from_secs(1u64 << failures.min(6))
}

/// Runs for the life of the app.
pub async fn run(app: AppHandle, core: Arc<Core>) {
    let gw = app.state::<Arc<Gateway>>().inner().clone();
    if !core.settings().local_access_applied {
        core.update_settings(|s| s.apply_local_access(&home_dir().to_string_lossy()));
    }
    let mut failures = 0u32;
    while !gw.is_quitting() {
        gw.set_state(&app, State::Starting);
        let started = Instant::now();
        match gw.launch(&app).await {
            Ok(mut child) => {
                gw.set_state(&app, State::Ready);
                if !core.settings().onboarded {
                    // first run: the welcome screen (licence, model) lives in the window
                    if let Err(e) = crate::nexus_window::open(&app, &gw).await {
                        crate::warn!("welcome window: {e}");
                    }
                }
                crate::info!("local server ready in {:.1}s", started.elapsed().as_secs_f32());
                let code = tokio::select! {
                    status = child.wait() => status.ok().and_then(|s| s.code()),
                    _ = keep_paired(&gw, &core) => unreachable!("never returns"),
                };
                *gw.secret.lock().unwrap_or_else(|e| e.into_inner()) = None;
                gw.stopped.notify_one();
                if gw.is_quitting() {
                    return;
                }
                if code == Some(RESTART_EXIT) {
                    failures = 0;
                    crate::info!("local server asked to restart");
                    crate::nexus_window::reset(&app); // a restored database does not know the open session
                    continue;
                }
                if started.elapsed() > Duration::from_secs(60) {
                    failures = 0;
                }
                gw.set_state(&app, State::Failed { code: "crashed".into(), detail: format!("exit code {code:?}") });
            }
            Err((code, detail)) => gw.set_state(&app, State::Failed { code, detail }),
        }
        tokio::time::sleep(backoff(failures)).await;
        failures += 1;
    }
}

/// The built-in satellite is paired without asking: first run, revoked credential, restored backup.
async fn keep_paired(gw: &Gateway, core: &Arc<Core>) {
    loop {
        let s = core.settings();
        let ok = s.server.as_deref() == Some(url().as_str()) && core.tokens.get(&url()).is_some();
        if !ok {
            let code = gw.local_post("pair-code").await.map(|v| v["code"].as_str().unwrap_or_default().to_string());
            let done = match code {
                Ok(c) => crate::pairing::pair(core, &url(), &c).await,
                Err(e) => Err(e),
            };
            if let Err(e) = done {
                crate::warn!("local pairing failed: {e}");
            }
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}

#[tauri::command]
pub fn local_server_state(gw: tauri::State<'_, Arc<Gateway>>) -> State {
    gw.state()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_are_long_and_unique() {
        let (a, b) = (random_secret(), random_secret());
        assert_eq!(a.len(), 64);
        assert_ne!(a, b);
    }

    #[test]
    fn backoff_grows_and_is_capped() {
        assert_eq!(backoff(0), Duration::from_secs(1));
        assert_eq!(backoff(3), Duration::from_secs(8));
        assert_eq!(backoff(60), Duration::from_secs(64));
    }

    #[test]
    fn the_environment_is_built_from_scratch() {
        std::env::set_var("PYTHONPATH", "/evil");
        std::env::set_var("OPENAI_API_KEY", "k");
        let env = environment(Path::new("/r"));
        let has = |k: &str| env.iter().any(|(n, _)| n == k);
        assert!(!has("PYTHONPATH") && !has("OPENAI_API_KEY"));
        assert!(has("NEXUS_PLATFORM_HOME") && has("PYTHONDONTWRITEBYTECODE"));
    }
}
