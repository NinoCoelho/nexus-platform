// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Integration: REAL gateway (free port, temporary data) + the
//! satellite binary in `--headless`. Dispatches `terminal` and `terminal_job` via
//! `/internal/bridge/dispatch`. Skipped (without failing) if `uv`/the server do not exist
//! or with NEXUS_SATELLITE_SKIP_INTEGRATION=1.

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

struct Gateway {
    child: Child,
    port: u16,
    device_token: String,
}

impl Drop for Gateway {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        std::thread::sleep(Duration::from_millis(300));
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn repo_server() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server")
}

fn start_gateway(min_version: Option<&str>) -> Option<Gateway> {
    if std::env::var_os("NEXUS_SATELLITE_SKIP_INTEGRATION").is_some() {
        eprintln!("SKIP: NEXUS_SATELLITE_SKIP_INTEGRATION definido");
        return None;
    }
    if !repo_server().join("pyproject.toml").exists() || Command::new("uv").arg("--version").output().is_err() {
        eprintln!("SKIP: uv or the server/ directory is not available");
        return None;
    }
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/support/serve_test_gateway.py");
    let mut cmd = Command::new("uv");
    cmd.current_dir(repo_server())
        .args(["run", "python"])
        .arg(script)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    if let Some(v) = min_version {
        cmd.env("NEXUS_PLATFORM_SATELLITE_MIN_VERSION", v);
    }
    let mut child = cmd.spawn().ok()?;
    let mut line = String::new();
    let mut rd = BufReader::new(child.stdout.take()?);
    rd.read_line(&mut line).ok()?;
    // continua drenando: o servidor imprime no stdout e um pipe fechado derrubaria o relay
    std::thread::spawn(move || {
        let mut sink = String::new();
        while rd.read_line(&mut sink).unwrap_or(0) > 0 {
            sink.clear();
        }
    });
    let v: Value = serde_json::from_str(line.trim()).ok()?;
    Some(Gateway {
        child,
        port: v["port"].as_u64()? as u16,
        device_token: v["device_token"].as_str()?.to_string(),
    })
}

struct Satellite {
    child: Child,
    states: mpsc::Receiver<String>,
}

impl Drop for Satellite {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn start_satellite(gw: &Gateway, data: &std::path::Path, allow: &std::path::Path) -> Satellite {
    let mut child = Command::new(env!("CARGO_BIN_EXE_nexus-satellite"))
        .args(["--headless", "--server", &format!("http://127.0.0.1:{}", gw.port)])
        .arg("--data-dir")
        .arg(data)
        .arg("--allow-dir")
        .arg(allow)
        .arg("--auto-approve")
        .env("NEXUS_SATELLITE_AUTH_RECHECK_SECS", "2")
        .env("NEXUS_SATELLITE_CHROME_HEADLESS", "1")
        // the code goes via env, never in argv
        .env("NEXUS_SATELLITE_CODE", &gw.device_token)
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("spawn satellite");
    let out = child.stdout.take().unwrap();
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for l in BufReader::new(out).lines().map_while(Result::ok) {
            let _ = tx.send(l);
        }
    });
    Satellite { child, states: rx }
}

fn wait_state(sat: &Satellite, want: &str, secs: u64) -> bool {
    let end = Instant::now() + Duration::from_secs(secs);
    while Instant::now() < end {
        if let Ok(l) = sat.states.recv_timeout(Duration::from_millis(200)) {
            if l.trim() == format!("STATE {want}") {
                return true;
            }
        }
    }
    false
}

async fn dispatch(gw: &Gateway, tool: &str, args: Value, timeout_ms: u64) -> (u16, Value) {
    let r = reqwest::Client::new()
        .post(format!("http://127.0.0.1:{}/internal/bridge/dispatch", gw.port))
        .bearer_auth("inst-tok")
        .json(&json!({"tool": tool, "args": args, "timeout_ms": timeout_ms}))
        .timeout(Duration::from_secs(60))
        .send()
        .await
        .expect("dispatch");
    (r.status().as_u16(), r.json().await.unwrap_or(Value::Null))
}

#[tokio::test(flavor = "multi_thread")]
async fn pairs_headless_and_runs_terminal_and_terminal_job() {
    let Some(gw) = start_gateway(None) else { return };
    let dir = tempfile::tempdir().unwrap();
    let work = dir.path().join("work");
    std::fs::create_dir_all(&work).unwrap();
    let work_s = work.canonicalize().unwrap().to_string_lossy().into_owned();
    let sat = start_satellite(&gw, &dir.path().join("data"), &work);
    assert!(wait_state(&sat, "connected", 60), "satellite did not connect");

    // terminal: ok + output + cwd
    let (st, v) = dispatch(&gw, "terminal", json!({"command": "echo olá-nexus; pwd", "cwd": work_s}), 20000).await;
    assert_eq!(st, 200, "{v}");
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(v["result"]["exit_code"], 0);
    let out = v["result"]["stdout"].as_str().unwrap();
    assert!(out.contains("olá-nexus") && out.contains(&work_s), "{out}");
    assert_eq!(v["result"]["executed_on"]["kind"], "satellite");

    // exit code != 0 is a result, not a protocol error
    let (_, v) = dispatch(&gw, "terminal", json!({"command": "echo err >&2; exit 3", "cwd": work_s}), 20000).await;
    assert_eq!(v["ok"], true);
    assert_eq!(v["result"]["exit_code"], 3);
    assert!(v["result"]["stderr"].as_str().unwrap().contains("err"));

    // cwd outside the allowed folder is refused
    let (_, v) = dispatch(&gw, "terminal", json!({"command": "ls", "cwd": "/etc"}), 20000).await;
    assert_eq!(v["ok"], false, "{v}");
    assert_eq!(v["error"]["code"], "execution_failed");

    // timeout: the gateway (504) and/or the satellite (code=timeout) end it, and the process TREE dies
    let t0 = Instant::now();
    let n = 90000 + std::process::id() % 9000; // unique marker: does not match other processes
    let cmd = format!("sh -c 'sleep {n}' & sleep {n}");
    let (st, v) = dispatch(&gw, "terminal", json!({"command": cmd, "cwd": work_s}), 800).await;
    assert!(st == 504 || v["error"]["code"] == "timeout", "{st} {v}");
    assert!(t0.elapsed() < Duration::from_secs(15), "timeout demorou demais");
    tokio::time::sleep(Duration::from_secs(4)).await;
    let ps = Command::new("ps").args(["-axo", "command"]).output().unwrap();
    let alive: Vec<String> =
        String::from_utf8_lossy(&ps.stdout).lines().filter(|l| l.contains(&format!("sleep {n}"))).map(String::from).collect();
    assert!(alive.is_empty(), "processo filho sobreviveu ao timeout: {alive:?}");

    // terminal_job: start -> list -> logs (cursor idempotente) -> stop
    let (st, v) = dispatch(&gw, "terminal_job", json!({"action": "start", "command": "echo job-pronto; sleep 60", "cwd": work_s}), 20000).await;
    assert_eq!((st, v["ok"].clone()), (200, json!(true)), "{v}");
    let job_id = v["result"]["job_id"].as_str().unwrap().to_string();
    assert_eq!(v["result"]["state"], "running");

    let (_, v) = dispatch(&gw, "terminal_job", json!({"action": "list"}), 20000).await;
    let jobs = v["result"]["jobs"].as_array().unwrap();
    assert!(jobs.iter().any(|j| j["job_id"] == job_id.as_str() && j["state"] == "running"), "{v}");

    let mut logs = Value::Null;
    for _ in 0..20 {
        let (_, l) = dispatch(&gw, "terminal_job", json!({"action": "logs", "job_id": job_id, "since": 0}), 20000).await;
        logs = l;
        if logs["result"]["output"].as_str().is_some_and(|o| o.contains("job-pronto")) {
            break;
        }
        tokio::time::sleep(Duration::from_millis(300)).await;
    }
    assert!(logs["result"]["output"].as_str().unwrap().contains("job-pronto"), "{logs}");
    let (_, again) = dispatch(&gw, "terminal_job", json!({"action": "logs", "job_id": job_id, "since": 0}), 20000).await;
    assert_eq!(again["result"]["output"], logs["result"]["output"]);
    assert_eq!(again["result"]["next_since"], logs["result"]["next_since"]);

    let (_, v) = dispatch(&gw, "terminal_job", json!({"action": "stop", "job_id": job_id}), 20000).await;
    assert_eq!(v["result"]["state"], "stopped", "{v}");
    let (_, v) = dispatch(&gw, "terminal_job", json!({"action": "logs", "job_id": "job-inexistente"}), 20000).await;
    assert_eq!(v["ok"], false);
    assert_eq!(v["error"]["code"], "job_not_found");

    // filesystem: writes/reads inside, denies outside
    let f = format!("{work_s}/nota.txt");
    let (_, v) = dispatch(&gw, "filesystem", json!({"action": "write", "path": f, "content": "oi"}), 20000).await;
    assert_eq!(v["ok"], true, "{v}");
    let (_, v) = dispatch(&gw, "filesystem", json!({"action": "read", "path": f}), 20000).await;
    assert_eq!(v["result"]["content"], "oi");
    let (_, v) = dispatch(&gw, "filesystem", json!({"action": "read", "path": "/etc/hosts"}), 20000).await;
    assert_eq!(v["ok"], false, "{v}");
}

#[tokio::test(flavor = "multi_thread")]
async fn outdated_app_is_told_to_update() {
    let Some(gw) = start_gateway(Some("99.0.0")) else { return };
    let dir = tempfile::tempdir().unwrap();
    let sat = start_satellite(&gw, &dir.path().join("data"), dir.path());
    assert!(wait_state(&sat, "update_required", 60), "esperava update_required");
}

#[tokio::test(flavor = "multi_thread")]
async fn remote_revocation_returns_to_unpaired() {
    let Some(mut gw) = start_gateway(None) else { return };
    let dir = tempfile::tempdir().unwrap();
    let sat = start_satellite(&gw, &dir.path().join("data"), dir.path());
    assert!(wait_state(&sat, "connected", 60), "satellite did not connect");
    writeln!(gw.child.stdin.as_mut().unwrap(), "revoke").unwrap();
    gw.child.stdin.as_mut().unwrap().flush().unwrap();
    // reconnection fails with 401/403 and the app goes back to "unpaired" (via token re-check)
    assert!(wait_state(&sat, "unpaired", 90), "expected unpaired after revocation");
}

const LOGIN_PAGE: &str = "<!doctype html><title>login</title><form onsubmit='return false'>\
<input id='u' type='text'><input id='p' type='password'></form>\
<script>p.addEventListener('input',()=>{document.title='len:'+p.value.length});</script>";

fn serve_login_page() -> u16 {
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        use std::io::Read;
        for mut s in l.incoming().flatten() {
            let mut buf = [0u8; 2048];
            let _ = s.read(&mut buf);
            let head = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{LOGIN_PAGE}",
                LOGIN_PAGE.len()
            );
            let _ = s.write_all(head.as_bytes());
        }
    });
    port
}

#[tokio::test(flavor = "multi_thread")]
async fn credential_fill_uses_single_use_ticket_and_never_leaks_the_secret() {
    if nexus_satellite_lib::tools::browser::find_chrome("").is_none() {
        eprintln!("SKIP: Chrome not found");
        return;
    }
    let Some(gw) = start_gateway(None) else { return };
    let dir = tempfile::tempdir().unwrap();
    let data = dir.path().join("data");
    let sat = start_satellite(&gw, &data, dir.path());
    assert!(wait_state(&sat, "connected", 60), "satellite did not connect");
    let page_port = serve_login_page();
    let site = format!("http://127.0.0.1:{page_port}/login");

    let (_, v) = dispatch(&gw, "browser", json!({"action": "navigate", "url": site}), 60000).await;
    assert_eq!(v["ok"], true, "{v}");
    let (_, v) = dispatch(&gw, "site_credentials", json!({"action": "fill", "site": site}), 60000).await;
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(v["result"]["filled"], json!(["username", "password"]));
    let raw = v.to_string();
    assert!(!raw.contains("S3nha-Integr@cao"), "the result must not contain the password");
    // the page received the password (16 characters) without it leaving the satellite
    let (_, v) = dispatch(&gw, "browser", json!({"action": "read"}), 60000).await;
    assert_eq!(v["result"]["title"], "len:16", "{v}");

    // wrong domain: the ticket belongs to the call's domain and the current page must match
    let (_, v) = dispatch(&gw, "site_credentials", json!({"action": "fill", "site": "https://outro.exemplo.com"}), 60000).await;
    assert_eq!(v["ok"], false, "{v}");

    // nada de segredo em disco/log
    let log = std::fs::read_to_string(data.join("logs/satellite.log")).unwrap_or_default();
    assert!(!log.contains("S3nha-Integr@cao"), "password leaked into the log");
    let _ = dispatch(&gw, "browser", json!({"action": "close"}), 20000).await;
}
