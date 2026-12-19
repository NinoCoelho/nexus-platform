// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Hooks: local systems push events to the owner's workflows.
//!
//! `nexus-satellite hook send <name> [--file F | --data JSON | stdin]` **opens no port or socket**:
//! it writes the event to a spool on disk (`<data>/hooks/outbox/<id>.json`, dir 0700, file 0600) and
//! exits. The running satellite sweeps the spool every second and sends each item over the relay that already
//! exists (`hook_event`); the gateway acknowledges (`hook_ack`) only after the user's worker has written
//! the event to the durable outbox. This gives, for free:
//! - store-and-forward: with no network or with the app closed, the item waits on disk;
//! - at-least-once delivery with idempotency: the `hook_id` (file id) is the deduplication key;
//! - minimal surface: whoever can push a hook is whoever can already write to the owner's data folder.
//!
//! The satellite never interprets the payload (opaque bytes, base64 in the frame) and never runs an LLM.

use crate::core::Core;
use base64::Engine;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime};
use tokio::sync::mpsc::UnboundedSender;

/// Same cap as the gateway/worker (256 KiB): anything larger is refused at the source.
pub const MAX_PAYLOAD_BYTES: usize = 256 * 1024;
pub const MAX_SPOOL_ITEMS: usize = 500;
const RESEND_AFTER: Duration = Duration::from_secs(20);
const PER_TICK: usize = 20;
const REJECTED_KEEP: Duration = Duration::from_secs(7 * 24 * 3600);
const PRUNE_EVERY_TICKS: u64 = 3600;

pub fn outbox_dir(data_dir: &Path) -> PathBuf {
    data_dir.join("hooks").join("outbox")
}

pub fn rejected_dir(data_dir: &Path) -> PathBuf {
    data_dir.join("hooks").join("rejected")
}

/// Hook name: the same slug as workflow ids.
pub fn valid_hook_name(s: &str) -> bool {
    let mut cs = s.chars();
    let Some(first) = cs.next() else { return false };
    s.len() <= 64
        && first.is_ascii_lowercase()
        && cs.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-')
}

/// Spool ids are 32 lowercase hex. Anything else never becomes a file path:
/// the `hook_id` of a `hook_ack` comes from the network.
fn safe_id(s: &str) -> bool {
    s.len() == 32 && s.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
}

#[derive(Debug, Clone, PartialEq)]
pub struct Item {
    pub id: String,
    pub hook: String,
    pub payload_b64: String,
    pub created_at: String,
}

fn mkdir_private(p: &Path) -> std::io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        std::fs::DirBuilder::new().recursive(true).mode(0o700).create(p)
    }
    #[cfg(not(unix))]
    {
        std::fs::create_dir_all(p)
    }
}

fn write_private(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let mut opts = std::fs::OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let mut f = opts.open(path)?;
    f.write_all(bytes)?;
    f.sync_all()
}

fn count_items(dir: &Path) -> usize {
    std::fs::read_dir(dir)
        .map(|d| d.filter_map(Result::ok).filter(|e| e.path().extension().is_some_and(|x| x == "json")).count())
        .unwrap_or(0)
}

/// Enqueues an event in the spool (atomic write: temp + rename). Returns the id.
pub fn enqueue(data_dir: &Path, hook: &str, payload: &[u8]) -> Result<String, String> {
    if !valid_hook_name(hook) {
        return Err(format!("invalid hook name '{hook}' (use [a-z][a-z0-9_-]{{0,63}})"));
    }
    if payload.len() > MAX_PAYLOAD_BYTES {
        return Err(format!("payload of {} bytes exceeds the limit of {MAX_PAYLOAD_BYTES}", payload.len()));
    }
    let dir = outbox_dir(data_dir);
    mkdir_private(&dir).map_err(|e| format!("could not create the spool: {e}"))?;
    if count_items(&dir) >= MAX_SPOOL_ITEMS {
        return Err(format!("spool full ({MAX_SPOOL_ITEMS} pending events); is the satellite offline?"));
    }
    let id = uuid::Uuid::new_v4().simple().to_string();
    let item = json!({
        "id": id,
        "hook": hook,
        "payload_b64": base64::engine::general_purpose::STANDARD.encode(payload),
        "created_at": chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true),
    });
    let tmp = dir.join(format!(".{id}.tmp"));
    let dst = dir.join(format!("{id}.json"));
    write_private(&tmp, item.to_string().as_bytes()).map_err(|e| format!("failed to write the spool: {e}"))?;
    std::fs::rename(&tmp, &dst).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        format!("failed to publish the item to the spool: {e}")
    })?;
    Ok(id)
}

/// Pending items, oldest first. Unreadable files are ignored (they never bring down the bridge).
pub fn pending(data_dir: &Path) -> Vec<Item> {
    let Ok(rd) = std::fs::read_dir(outbox_dir(data_dir)) else { return Vec::new() };
    let mut items: Vec<Item> = rd
        .filter_map(Result::ok)
        .filter(|e| e.path().extension().is_some_and(|x| x == "json"))
        .filter_map(|e| {
            let v: Value = serde_json::from_slice(&std::fs::read(e.path()).ok()?).ok()?;
            let id = v.get("id")?.as_str()?.to_string();
            let hook = v.get("hook")?.as_str()?.to_string();
            if !safe_id(&id) || !valid_hook_name(&hook) {
                return None;
            }
            Some(Item {
                id,
                hook,
                payload_b64: v.get("payload_b64")?.as_str()?.to_string(),
                created_at: v.get("created_at").and_then(Value::as_str).unwrap_or("").to_string(),
            })
        })
        .collect();
    items.sort_by(|a, b| a.created_at.cmp(&b.created_at).then_with(|| a.id.cmp(&b.id)));
    items
}

fn inflight() -> &'static Mutex<HashMap<String, Instant>> {
    static M: OnceLock<Mutex<HashMap<String, Instant>>> = OnceLock::new();
    M.get_or_init(|| Mutex::new(HashMap::new()))
}

/// New connection ⇒ nothing is "in flight": everything left in the spool is resent.
pub fn reset_inflight() {
    if let Ok(mut m) = inflight().lock() {
        m.clear();
    }
}

/// Sends (or resends, if the ack was slow) the spool items. Called every second with the bridge connected.
pub fn pump(core: &Core, tx: &UnboundedSender<String>) -> usize {
    static TICKS: AtomicU64 = AtomicU64::new(0);
    if TICKS.fetch_add(1, Ordering::Relaxed) % PRUNE_EVERY_TICKS == PRUNE_EVERY_TICKS - 1 {
        prune_rejected(&core.data_dir, REJECTED_KEEP);
    }
    let Ok(mut flying) = inflight().lock() else { return 0 };
    let mut sent = 0;
    for it in pending(&core.data_dir) {
        if sent >= PER_TICK {
            break;
        }
        if flying.get(&it.id).is_some_and(|t| t.elapsed() < RESEND_AFTER) {
            continue;
        }
        let f = crate::protocol::frame(
            "hook_event",
            json!({"hook": it.hook, "hook_id": it.id, "payload_b64": it.payload_b64, "created_at": it.created_at}),
        );
        if tx.send(f).is_err() {
            break;
        }
        flying.insert(it.id, Instant::now());
        sent += 1;
    }
    sent
}

/// `hook_ack` from the gateway: `accepted` deletes the item; `rejected` moves it to `rejected/` with the reason;
/// `retry` keeps the item (it will be resent after the resend interval).
pub fn on_ack(core: &Core, body: &Value) {
    let id = body.get("hook_id").and_then(Value::as_str).unwrap_or("");
    if !safe_id(id) {
        crate::warn!("hook_ack with invalid hook_id ignored");
        return;
    }
    let status = body.get("status").and_then(Value::as_str).unwrap_or("");
    let src = outbox_dir(&core.data_dir).join(format!("{id}.json"));
    let hook = std::fs::read(&src)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .and_then(|v| v.get("hook").and_then(Value::as_str).map(str::to_string))
        .unwrap_or_default();
    let ts = chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true);
    match status {
        "accepted" => {
            let _ = std::fs::remove_file(&src);
            if let Ok(mut m) = inflight().lock() {
                m.remove(id);
            }
            let _ = core.audit.append(&json!({"v":1,"ts":ts,"phase":"hook","event":"hook_delivered","hook":hook,"id":id}));
        }
        "rejected" => {
            let code = body.get("code").and_then(Value::as_str).unwrap_or("rejected");
            let dir = rejected_dir(&core.data_dir);
            if mkdir_private(&dir).is_ok() {
                let dst = dir.join(format!("{id}.json"));
                let reason = json!({"code": code, "at": ts}).to_string();
                if std::fs::rename(&src, &dst).is_ok() {
                    let _ = std::fs::write(dir.join(format!("{id}.reason")), reason);
                }
            }
            if let Ok(mut m) = inflight().lock() {
                m.remove(id);
            }
            let _ = core.audit.append(&json!({"v":1,"ts":ts,"phase":"hook","event":"hook_rejected","hook":hook,"id":id,"code":code}));
        }
        _ => {} // "retry": the item stays; the `inflight` timer controls the resend
    }
}

fn prune_rejected(data_dir: &Path, keep: Duration) {
    let Ok(rd) = std::fs::read_dir(rejected_dir(data_dir)) else { return };
    for e in rd.filter_map(Result::ok) {
        let old = e
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| SystemTime::now().duration_since(t).ok())
            .is_some_and(|age| age > keep);
        if old {
            let _ = std::fs::remove_file(e.path());
        }
    }
}

// --- CLI: `nexus-satellite hook send|list` -------------------------------------------------------

fn arg_value(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn read_payload(args: &[String]) -> Result<Vec<u8>, String> {
    if let Some(d) = arg_value(args, "--data") {
        return Ok(d.into_bytes());
    }
    let mut buf = Vec::new();
    match arg_value(args, "--file") {
        Some(p) if p != "-" => {
            let mut f = std::fs::File::open(&p).map_err(|e| format!("could not open {p}: {e}"))?;
            f.by_ref().take(MAX_PAYLOAD_BYTES as u64 + 1).read_to_end(&mut buf).map_err(|e| e.to_string())?;
        }
        _ => {
            std::io::stdin()
                .lock()
                .take(MAX_PAYLOAD_BYTES as u64 + 1)
                .read_to_end(&mut buf)
                .map_err(|e| format!("failed to read stdin: {e}"))?;
        }
    }
    Ok(buf)
}

/// Outcome of an item after `enqueue`: `Delivered`, `Rejected(code)` or still `Pending`.
fn outcome(data_dir: &Path, id: &str) -> &'static str {
    if outbox_dir(data_dir).join(format!("{id}.json")).exists() {
        "pending"
    } else if rejected_dir(data_dir).join(format!("{id}.json")).exists() {
        "rejected"
    } else {
        "delivered"
    }
}

/// `Some(exit_code)` if the arguments were `hook …` (the app/daemon must not start).
/// Exit: 0 ok · 2 usage/validation · 3 queued but not yet confirmed · 4 rejected by the server
pub fn cli(args: &[String]) -> Option<i32> {
    if args.first().map(String::as_str) != Some("hook") {
        return None;
    }
    let data_dir = arg_value(args, "--data-dir").map(PathBuf::from).unwrap_or_else(crate::config::default_data_dir);
    match args.get(1).map(String::as_str) {
        Some("send") => {
            let Some(name) = args.get(2).filter(|a| !a.starts_with("--")) else {
                eprintln!("usage: nexus-satellite hook send <name> [--file F | --data JSON | stdin] [--wait SECONDS]");
                return Some(2);
            };
            let payload = match read_payload(args) {
                Ok(p) => p,
                Err(e) => {
                    eprintln!("{e}");
                    return Some(2);
                }
            };
            let id = match enqueue(&data_dir, name, &payload) {
                Ok(id) => id,
                Err(e) => {
                    eprintln!("{e}");
                    return Some(2);
                }
            };
            let Some(wait) = arg_value(args, "--wait").and_then(|s| s.parse::<u64>().ok()) else {
                println!("QUEUED {id}");
                return Some(0);
            };
            let deadline = Instant::now() + Duration::from_secs(wait);
            loop {
                match outcome(&data_dir, &id) {
                    "delivered" => {
                        println!("DELIVERED {id}");
                        return Some(0);
                    }
                    "rejected" => {
                        let why = std::fs::read_to_string(rejected_dir(&data_dir).join(format!("{id}.reason"))).unwrap_or_default();
                        println!("REJECTED {id} {why}");
                        return Some(4);
                    }
                    _ if Instant::now() >= deadline => {
                        println!("PENDING {id}");
                        return Some(3);
                    }
                    _ => std::thread::sleep(Duration::from_millis(200)),
                }
            }
        }
        Some("secret") => {
            let Some(name) = args.get(2).filter(|a| !a.starts_with("--")) else {
                eprintln!("usage: nexus-satellite hook secret <name>   (generates/rotates the HTTP receiver's HMAC secret)");
                return Some(2);
            };
            match crate::receiver::new_secret(&data_dir, name) {
                Ok(s) => {
                    println!("{s}");
                    eprintln!(
                        "secret of '{name}' (shown only now). Sign: HMAC-SHA256 with this string as the key over \"<timestamp>.<nonce>.<body>\".\nConfig: {} (default bind {}; outside loopback requires tls_cert/tls_key). Restart the satellite.",
                        crate::receiver::config_path(&data_dir).display(),
                        crate::receiver::DEFAULT_BIND
                    );
                    Some(0)
                }
                Err(e) => {
                    eprintln!("{e}");
                    Some(2)
                }
            }
        }
        Some("list") => {
            for it in pending(&data_dir) {
                println!("PENDING\t{}\t{}\t{}", it.id, it.hook, it.created_at);
            }
            if let Ok(rd) = std::fs::read_dir(rejected_dir(&data_dir)) {
                for e in rd.filter_map(Result::ok).filter(|e| e.path().extension().is_some_and(|x| x == "reason")) {
                    let id = e.path().file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
                    println!("REJECTED\t{id}\t{}", std::fs::read_to_string(e.path()).unwrap_or_default());
                }
            }
            Some(0)
        }
        _ => {
            eprintln!("usage: nexus-satellite hook send <name> … | hook list");
            Some(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hook_names_follow_the_workflow_slug() {
        for ok in ["a", "deploy-done", "x_1", "a23456789012345678901234567890123456789012345678901234567890123"] {
            assert!(valid_hook_name(ok), "{ok}");
        }
        for bad in ["", "A", "1a", "a b", "a/b", "../x", "a.b", &"a".repeat(65)] {
            assert!(!valid_hook_name(bad), "{bad}");
        }
    }

    #[test]
    fn only_32_hex_ids_become_paths() {
        assert!(safe_id(&"a".repeat(32)));
        for bad in ["", "../../etc/passwd", &"A".repeat(32), &"g".repeat(32), &"a".repeat(31)] {
            assert!(!safe_id(bad), "{bad}");
        }
    }

    #[test]
    fn enqueue_then_pending_roundtrips_payload_bytes() {
        let d = tempfile::tempdir().unwrap();
        let id = enqueue(d.path(), "build-done", b"{\"ok\":true}\n\xff").unwrap();
        let items = pending(d.path());
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].id, id);
        assert_eq!(items[0].hook, "build-done");
        let raw = base64::engine::general_purpose::STANDARD.decode(&items[0].payload_b64).unwrap();
        assert_eq!(raw, b"{\"ok\":true}\n\xff");
        assert!(!outbox_dir(d.path()).read_dir().unwrap().any(|e| e.unwrap().file_name().to_string_lossy().ends_with(".tmp")));
    }

    #[test]
    fn enqueue_rejects_bad_name_big_payload_and_full_spool() {
        let d = tempfile::tempdir().unwrap();
        assert!(enqueue(d.path(), "Bad Name", b"x").is_err());
        assert!(enqueue(d.path(), "ok", &vec![0u8; MAX_PAYLOAD_BYTES + 1]).is_err());
        assert!(enqueue(d.path(), "ok", &vec![0u8; MAX_PAYLOAD_BYTES]).is_ok());
        let d2 = tempfile::tempdir().unwrap();
        for _ in 0..MAX_SPOOL_ITEMS {
            enqueue(d2.path(), "ok", b"1").unwrap();
        }
        assert!(enqueue(d2.path(), "ok", b"1").unwrap_err().contains("spool full"));
    }

    #[cfg(unix)]
    #[test]
    fn spool_is_private() {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let id = enqueue(d.path(), "ok", b"1").unwrap();
        let dir_mode = std::fs::metadata(outbox_dir(d.path())).unwrap().permissions().mode() & 0o777;
        let file_mode = std::fs::metadata(outbox_dir(d.path()).join(format!("{id}.json"))).unwrap().permissions().mode() & 0o777;
        assert_eq!((dir_mode, file_mode), (0o700, 0o600));
    }

    #[test]
    fn pending_is_oldest_first_and_skips_garbage() {
        let d = tempfile::tempdir().unwrap();
        let a = enqueue(d.path(), "ok", b"1").unwrap();
        std::thread::sleep(Duration::from_millis(5));
        let b = enqueue(d.path(), "ok", b"2").unwrap();
        std::fs::write(outbox_dir(d.path()).join("junk.json"), b"not json").unwrap();
        std::fs::write(outbox_dir(d.path()).join(format!("{}.json", "z".repeat(32))), b"{}").unwrap();
        let ids: Vec<_> = pending(d.path()).into_iter().map(|i| i.id).collect();
        assert_eq!(ids, vec![a, b]);
    }

    #[test]
    fn outcome_tracks_delivery_and_rejection() {
        let d = tempfile::tempdir().unwrap();
        let id = enqueue(d.path(), "ok", b"1").unwrap();
        assert_eq!(outcome(d.path(), &id), "pending");
        std::fs::remove_file(outbox_dir(d.path()).join(format!("{id}.json"))).unwrap();
        assert_eq!(outcome(d.path(), &id), "delivered");
        mkdir_private(&rejected_dir(d.path())).unwrap();
        std::fs::write(rejected_dir(d.path()).join(format!("{id}.json")), b"{}").unwrap();
        assert_eq!(outcome(d.path(), &id), "rejected");
    }

    #[test]
    fn cli_ignores_other_commands_and_validates_usage() {
        assert_eq!(cli(&["--headless".into()]), None);
        assert_eq!(cli(&["hook".into(), "send".into()]), Some(2));
        assert_eq!(cli(&["hook".into(), "frobnicate".into()]), Some(2));
        let d = tempfile::tempdir().unwrap();
        let dd = d.path().to_string_lossy().to_string();
        let args = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(cli(&args(&["hook", "send", "BAD", "--data", "x", "--data-dir", &dd])), Some(2));
        assert_eq!(cli(&args(&["hook", "send", "ok", "--data", "{}", "--data-dir", &dd])), Some(0));
        assert_eq!(pending(d.path()).len(), 1);
        // no satellite running to confirm, --wait expires as "pending"
        assert_eq!(cli(&args(&["hook", "send", "ok", "--data", "{}", "--wait", "0", "--data-dir", &dd])), Some(3));
    }

    #[test]
    fn prune_removes_only_old_rejected_files() {
        let d = tempfile::tempdir().unwrap();
        mkdir_private(&rejected_dir(d.path())).unwrap();
        std::fs::write(rejected_dir(d.path()).join("a.reason"), b"x").unwrap();
        prune_rejected(d.path(), Duration::from_secs(3600));
        assert!(rejected_dir(d.path()).join("a.reason").exists());
        prune_rejected(d.path(), Duration::from_secs(0));
        std::thread::sleep(Duration::from_millis(10));
        prune_rejected(d.path(), Duration::from_millis(1));
        assert!(!rejected_dir(d.path()).join("a.reason").exists());
    }
}
