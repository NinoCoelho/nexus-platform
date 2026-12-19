// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Testes do despacho/tools sem rede: um `Core` real, frames capturados num canal.

use base64::Engine;
use nexus_satellite_lib::config::{MemoryStore, Settings};
use nexus_satellite_lib::core::{Core, Decision};
use nexus_satellite_lib::dispatch::{self, Origin};
use nexus_satellite_lib::protocol::ToolCall;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::mpsc;

struct Rig {
    core: Arc<Core>,
    rx: mpsc::UnboundedReceiver<String>,
    work: std::path::PathBuf,
    _dir: tempfile::TempDir,
}

fn rig(confirm_live: bool) -> Rig {
    let dir = tempfile::tempdir().unwrap();
    let work = dir.path().join("work").canonicalize().unwrap_or_else(|_| {
        std::fs::create_dir_all(dir.path().join("work")).unwrap();
        dir.path().join("work").canonicalize().unwrap()
    });
    let settings = Settings {
        allowed_dirs: vec![work.to_string_lossy().into_owned()],
        confirm_live_mutable: confirm_live,
        ..Settings::default()
    };
    let core = Core::new(dir.path().join("data"), settings, Box::new(MemoryStore::default()), true);
    core.set_server_info(None, Some(vec!["terminal".into(), "terminal_job".into(), "filesystem".into()]));
    let (tx, rx) = mpsc::unbounded_channel();
    core.set_out(Some(tx));
    Rig { core, rx, work, _dir: dir }
}

fn call(id: &str, tool: &str, args: Value) -> ToolCall {
    ToolCall::from_value(&json!({"call_id": id, "tool": tool, "args": args, "timeout_ms": 20000, "mutable": true, "msg_id": "m1"}))
        .unwrap()
}

async fn next_frame(rx: &mut mpsc::UnboundedReceiver<String>, kind: &str) -> Value {
    let end = Instant::now() + Duration::from_secs(20);
    while Instant::now() < end {
        if let Ok(Some(f)) = tokio::time::timeout(Duration::from_millis(200), rx.recv()).await {
            let v: Value = serde_json::from_str(&f).unwrap();
            if v["type"] == kind {
                return v;
            }
        }
    }
    panic!("frame '{kind}' never arrived");
}

fn drain(rx: &mut mpsc::UnboundedReceiver<String>) -> Vec<Value> {
    let mut v = vec![];
    while let Ok(f) = rx.try_recv() {
        v.push(serde_json::from_str(&f).unwrap());
    }
    v
}

#[tokio::test]
async fn cancel_kills_the_whole_process_tree() {
    let mut r = rig(false);
    let n = 80000 + std::process::id() % 9000;
    let cmd = format!("sh -c 'sleep {n}' & sleep {n}");
    let c = call("c-cancel", "terminal", json!({"command": cmd, "cwd": r.work}));
    let h = tokio::spawn(dispatch::handle(r.core.clone(), c, Origin::Live));
    tokio::time::sleep(Duration::from_millis(700)).await;
    assert!(r.core.cancel("c-cancel"));
    let res = next_frame(&mut r.rx, "tool_result").await;
    h.await.unwrap();
    assert_eq!(res["ok"], false);
    assert_eq!(res["error"]["code"], "cancelled");
    tokio::time::sleep(Duration::from_millis(500)).await;
    let ps = std::process::Command::new("ps").args(["-axo", "command"]).output().unwrap();
    assert!(!String::from_utf8_lossy(&ps.stdout).contains(&format!("sleep {n}")), "process tree survived the cancel");
}

#[tokio::test]
async fn large_output_streams_in_chunks_and_spills_over_1mib() {
    let mut r = rig(false);
    let c = call("c-big", "terminal", json!({"command": "head -c 3000000 /dev/zero | tr '\\0' a", "cwd": r.work}));
    dispatch::handle(r.core.clone(), c, Origin::Live).await;
    let frames = drain(&mut r.rx);
    let progress: Vec<&Value> = frames.iter().filter(|f| f["type"] == "tool_progress").collect();
    let chunks: Vec<&&Value> = progress.iter().filter(|f| f.get("chunk_b64").is_some()).collect();
    assert!(!chunks.is_empty());
    let mut total = 0usize;
    let mut last_seq = -1i64;
    for ch in &chunks {
        let raw = base64::engine::general_purpose::STANDARD.decode(ch["chunk_b64"].as_str().unwrap()).unwrap();
        assert!(raw.len() <= 256 * 1024, "chunk acima de 256 KiB");
        let seq = ch["seq"].as_i64().unwrap();
        assert!(seq > last_seq, "seq must be monotonic");
        last_seq = seq;
        total += raw.len();
    }
    // >= : the user's login profile may add noise to stderr
    assert!(total >= 3_000_000);
    let spill = progress.iter().find(|f| f.get("output_ref").is_some()).expect("output_ref (spill)");
    assert!(spill["total_bytes"].as_u64().unwrap() >= 3_000_000);
    let res = frames.iter().find(|f| f["type"] == "tool_result").unwrap();
    assert_eq!(res["ok"], true);
    assert_eq!(res["result"]["truncated"], true);
    assert!(res["result"]["stdout"].as_str().unwrap().len() < 100_000);
    assert!(res["result"]["output_ref"].as_str().unwrap().starts_with("satellite://"));
}

#[tokio::test]
async fn same_call_id_never_executes_twice_and_replays_cached_result() {
    let mut r = rig(false);
    let marker = r.work.join("count.txt");
    let c = call("c-idem", "terminal", json!({"command": "echo x >> count.txt; echo feito", "cwd": r.work}));
    dispatch::handle(r.core.clone(), c.clone(), Origin::Live).await;
    let first = next_frame(&mut r.rx, "tool_result").await;
    dispatch::handle(r.core.clone(), c, Origin::Live).await;
    let second = next_frame(&mut r.rx, "tool_result").await;
    assert_eq!(first, second, "the cached result must be resent identically");
    assert_eq!(std::fs::read_to_string(marker).unwrap().lines().count(), 1, "executou duas vezes");
}

#[tokio::test]
async fn undelivered_result_is_cached_when_socket_is_down() {
    let r = rig(false);
    r.core.set_out(None);
    let c = call("c-offline", "terminal", json!({"command": "echo oi", "cwd": r.work}));
    dispatch::handle(r.core.clone(), c, Origin::Live).await;
    assert_eq!(r.core.calls.lock().unwrap().undelivered().len(), 1);
}

#[tokio::test]
async fn local_confirmation_shows_literal_command_deny_and_always() {
    let mut r = rig(true);
    let literal = "echo 'a  b'; rm -rf ./nada && echo \"fim\"";
    let c = call("c-conf", "terminal", json!({"command": literal, "cwd": r.work}));
    let h = tokio::spawn(dispatch::handle(r.core.clone(), c, Origin::Live));
    let end = Instant::now() + Duration::from_secs(10);
    while r.core.list_confirms().is_empty() && Instant::now() < end {
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let pending = r.core.list_confirms();
    assert_eq!(pending.len(), 1);
    assert_eq!(pending[0].command, literal, "o comando deve aparecer LITERALMENTE");
    assert_eq!(pending[0].cwd.as_deref(), Some(r.work.to_str().unwrap()));
    assert!(pending[0].can_trust);
    assert!(r.core.resolve_confirm(&pending[0].id, Decision::Deny));
    h.await.unwrap();
    let res = next_frame(&mut r.rx, "tool_result").await;
    assert_eq!(res["error"]["code"], "rejected_by_device");
    assert!(!r.work.join("nada").exists());

    // "Always in this folder": approves, and the next call in the folder no longer asks
    let c2 = call("c-conf2", "terminal", json!({"command": "echo ok1", "cwd": r.work}));
    let h2 = tokio::spawn(dispatch::handle(r.core.clone(), c2, Origin::Live));
    let end = Instant::now() + Duration::from_secs(10);
    while r.core.list_confirms().is_empty() && Instant::now() < end {
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let id = r.core.list_confirms()[0].id.clone();
    r.core.resolve_confirm(&id, Decision::Always);
    h2.await.unwrap();
    assert_eq!(next_frame(&mut r.rx, "tool_result").await["ok"], true);
    assert_eq!(r.core.settings().trusted_dirs, vec![r.work.to_string_lossy().into_owned()]);
    let c3 = call("c-conf3", "terminal", json!({"command": "echo ok2", "cwd": r.work}));
    dispatch::handle(r.core.clone(), c3, Origin::Live).await;
    assert!(r.core.list_confirms().is_empty());
    assert_eq!(next_frame(&mut r.rx, "tool_result").await["result"]["stdout"], "ok2\n");
}

#[tokio::test]
async fn parked_mutable_op_always_asks_even_in_trusted_folder_and_rejection_uses_pending_ack() {
    let mut r = rig(false);
    r.core.update_settings(|s| s.trusted_dirs.push(r.work.to_string_lossy().into_owned()));
    let c = call("op-1", "terminal", json!({"command": "echo nao-deve-rodar > x.txt", "cwd": r.work}));
    let origin = Origin::Pending { op_id: "op-1".into(), parked_at: chrono::Utc::now().to_rfc3339(), server_requires: true };
    let h = tokio::spawn(dispatch::handle(r.core.clone(), c, origin));
    let end = Instant::now() + Duration::from_secs(10);
    while r.core.list_confirms().is_empty() && Instant::now() < end {
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let p = r.core.list_confirms();
    assert_eq!(p.len(), 1, "a parked mutating op MUST ask for confirmation");
    assert!(!p[0].can_trust && p[0].queued_offline);
    r.core.resolve_confirm(&p[0].id, Decision::Deny);
    h.await.unwrap();
    let frames = drain(&mut r.rx);
    let ack = frames.iter().find(|f| f["type"] == "pending_ack").expect("pending_ack");
    assert_eq!(ack["decision"], "rejected");
    assert_eq!(ack["op_id"], "op-1");
    assert!(frames.iter().all(|f| f["type"] != "tool_result"));
    assert!(!r.work.join("x.txt").exists());
}

#[tokio::test]
async fn read_only_pending_op_executes_without_confirmation() {
    let mut r = rig(true);
    std::fs::write(r.work.join("a.txt"), "dados").unwrap();
    let mut c = call("op-2", "filesystem", json!({"action": "read", "path": r.work.join("a.txt")}));
    c.mutable = false;
    let origin = Origin::Pending { op_id: "op-2".into(), parked_at: chrono::Utc::now().to_rfc3339(), server_requires: false };
    dispatch::handle(r.core.clone(), c, origin).await;
    let frames = drain(&mut r.rx);
    assert_eq!(frames.iter().find(|f| f["type"] == "pending_ack").unwrap()["decision"], "executing");
    assert_eq!(frames.iter().find(|f| f["type"] == "tool_result").unwrap()["result"]["content"], "dados");
}

#[tokio::test]
async fn tools_outside_catalog_or_unimplemented_fail_with_unknown_tool() {
    let mut r = rig(false);
    for t in ["page", "socket", "terminal_job_x"] {
        dispatch::handle(r.core.clone(), call(&format!("c-{t}"), t, json!({})), Origin::Live).await;
        assert_eq!(next_frame(&mut r.rx, "tool_result").await["error"]["code"], "unknown_tool", "{t}");
    }
    // implemented, but outside this device's catalog
    r.core.set_server_info(None, Some(vec!["terminal".into()]));
    dispatch::handle(r.core.clone(), call("c-fs", "filesystem", json!({"action":"list","path": r.work})), Origin::Live).await;
    assert_eq!(next_frame(&mut r.rx, "tool_result").await["error"]["code"], "unknown_tool");
}

#[tokio::test]
async fn filesystem_never_leaves_allowed_folders() {
    let mut r = rig(false);
    let outside = tempfile::tempdir().unwrap();
    std::fs::write(outside.path().join("segredo.txt"), "s").unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(outside.path(), r.work.join("atalho")).unwrap();
    for (i, path) in [
        outside.path().join("segredo.txt").to_string_lossy().into_owned(),
        format!("{}/../fora.txt", r.work.display()),
        format!("{}/atalho/segredo.txt", r.work.display()),
    ]
    .iter()
    .enumerate()
    {
        for action in ["read", "write", "list", "stat"] {
            let id = format!("fs-{i}-{action}");
            dispatch::handle(r.core.clone(), call(&id, "filesystem", json!({"action": action, "path": path, "content": "x"})), Origin::Live).await;
            let res = next_frame(&mut r.rx, "tool_result").await;
            assert_eq!(res["ok"], false, "{action} {path}: {res}");
        }
    }
    assert!(!outside.path().join("fora.txt").exists());
}

#[tokio::test]
async fn detached_job_survives_cancel_and_is_listed_in_hello() {
    let mut r = rig(false);
    let c = call("job-start", "terminal_job", json!({"action": "start", "command": "echo vivo; sleep 120", "cwd": r.work}));
    dispatch::handle(r.core.clone(), c, Origin::Live).await;
    let res = next_frame(&mut r.rx, "tool_result").await;
    let job_id = res["result"]["job_id"].as_str().unwrap().to_string();
    // cancelling the call (or repeating the start with the same call_id) does not affect the job
    r.core.cancel("job-start");
    assert_eq!(r.core.jobs.hello_jobs().len(), 1);
    assert_eq!(r.core.jobs.hello_jobs()[0]["job_id"], job_id.as_str());
    // idempotency: same call_id => same job_id, no new process
    let again = r.core.jobs.start(
        &r.core,
        nexus_satellite_lib::tools::jobs::JobSpec {
            kind: "terminal".into(),
            launch: nexus_satellite_lib::tools::jobs::Launch::Shell("echo outro".into()),
            display: "x".into(),
            cwd: r.work.clone(),
            call_id: "job-start".into(),
            watchdog: Duration::from_secs(5),
        },
    );
    assert_eq!(again.unwrap().job_id, job_id);
    let stopped = r.core.jobs.stop(&r.core, &job_id).await.unwrap();
    assert_eq!(stopped.state, "stopped");
    assert!(r.core.jobs.hello_jobs().is_empty());
}
