// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Bridge client: OUTBOUND-only WebSocket to `<server>/relay/ws`.
//!
//! Reconnection with exponential backoff + jitter (1 s → 30 s), heartbeat
//! (`ping` every 20 s, `pong` within 10 s, 3 failures = dead connection), `hello` with
//! live jobs (§14), `min_app_version`/`supported_protocol_versions` and
//! remote revocation (invalid token ⇒ back to "not paired").

use crate::auth::{self, AuthError};
use crate::core::{ConnState, Core};
use crate::dispatch::{self, Origin};
use crate::i18n::{tr, trv};
use crate::pairing;
use crate::protocol::{self, Incoming, PendingOp, ToolCall, APP_VERSION, SUPPORTED_PROTOCOLS};
use futures_util::{SinkExt, StreamExt};
use rand::Rng;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::Message;

pub const BACKOFF_MIN: Duration = Duration::from_secs(1);
pub const BACKOFF_MAX: Duration = Duration::from_secs(30);
const PING_EVERY: Duration = Duration::from_secs(20);
const PONG_WITHIN: Duration = Duration::from_secs(10);
const MAX_PING_FAILS: u32 = 3;
const AUTH_RECHECK_DEFAULT_SECS: u64 = 60;

/// Interval of the token re-check (remote revocation). Env only for tests.
fn auth_recheck() -> Duration {
    let secs = std::env::var("NEXUS_SATELLITE_AUTH_RECHECK_SECS")
        .ok()
        .and_then(|v| v.parse().ok())
        .filter(|s| *s >= 1)
        .unwrap_or(AUTH_RECHECK_DEFAULT_SECS);
    Duration::from_secs(secs)
}

/// Next delay: doubles up to the cap, with ±25 % jitter.
pub fn next_backoff(current: Duration) -> Duration {
    current.saturating_mul(2).min(BACKOFF_MAX)
}

pub fn with_jitter(d: Duration) -> Duration {
    let f: f64 = rand::rng().random_range(0.75..=1.25);
    d.mul_f64(f)
}

enum End {
    /// Normal end/network error: reconnect with backoff.
    Retry(String),
    Revoked,
    UpdateRequired(String),
    /// Pause/unpair/server changed: re-evaluate the state.
    Stop,
    /// Another instance took over the device: wait longer before trying.
    Replaced,
}

fn should_stop(core: &Core) -> bool {
    let s = core.settings();
    s.paused || s.server.is_none()
}

async fn idle(core: &Core, d: Duration) {
    tokio::select! {
        _ = core.wake.notified() => {}
        _ = tokio::time::sleep(d) => {}
    }
}

/// Supervisor loop: runs forever (cancelled when the process exits).
pub async fn run(core: Arc<Core>) {
    core.jobs.load(&core);
    let mut backoff = BACKOFF_MIN;
    loop {
        let st = core.settings();
        let Some(server) = st.server.clone() else {
            core.set_state(ConnState::Unpaired, None);
            idle(&core, Duration::from_secs(5)).await;
            continue;
        };
        if st.paused {
            core.set_state(ConnState::Paused, None);
            idle(&core, Duration::from_secs(5)).await;
            continue;
        }
        let token = match auth::access_token(&core, &server, false).await {
            Ok(t) => t,
            Err(AuthError::Missing) => {
                crate::warn!("device token missing from secure storage: going back to 'not paired'");
                pairing::unpair(&core, Some("token ausente do Keychain".into()));
                continue;
            }
            Err(AuthError::Dead) => {
                crate::warn!("refresh refused by the server: device revoked or credential expired");
                pairing::unpair(&core, Some("a credencial deste dispositivo foi revogada ou expirou: pareie de novo".into()));
                continue;
            }
            Err(AuthError::Transient(why)) => {
                // unreachable server does not unpair: wait and retry
                crate::warn!("token renewal deferred: {why}");
                core.set_state(ConnState::Disconnected, Some(why));
                let wait = with_jitter(backoff);
                backoff = next_backoff(backoff);
                idle(&core, wait).await;
                continue;
            }
        };
        core.set_state(ConnState::Connecting, None);
        pairing::ensure_server_key(&core, &server, &token).await; // Tier C: before accepting commands
        let started = Instant::now();
        match session(&core, &server, &token).await {
            End::Revoked => {
                crate::warn!("device revoked by the server");
                pairing::unpair(&core, Some("este dispositivo foi revogado no servidor".into()));
                backoff = BACKOFF_MIN;
            }
            End::UpdateRequired(msg) => {
                core.set_state(ConnState::UpdateRequired, Some(msg));
                idle(&core, Duration::from_secs(120)).await;
            }
            End::Stop => {
                backoff = BACKOFF_MIN;
            }
            End::Replaced => {
                core.set_state(ConnState::Disconnected, Some(tr(core.lang(), "conn.replaced")));
                idle(&core, Duration::from_secs(30)).await;
            }
            End::Retry(why) => {
                crate::warn!("connection closed: {why}");
                core.set_state(ConnState::Disconnected, Some(why));
                if started.elapsed() > Duration::from_secs(10) {
                    backoff = BACKOFF_MIN;
                }
                let wait = with_jitter(backoff);
                backoff = next_backoff(backoff);
                idle(&core, wait).await;
            }
        }
        core.set_out(None);
    }
}

/// What this computer tells the server about itself: in `hello`, and in `device_info` when it changes.
pub fn describe(core: &Core) -> Value {
    let settings = core.settings();
    json!({
        "device_id": settings.device_id.clone().unwrap_or_default(),
        "app_version": APP_VERSION,
        "os": crate::tools::os_label(),
        "hostname": crate::tools::hostname(),
        "mode": {"read_only": settings.read_only, "unattended": settings.unattended, "profile": settings.profile()},
        "allowed_roots": core
            .paths()
            .roots()
            .iter()
            .map(|p| p.to_string_lossy().into_owned())
            .collect::<Vec<_>>(),
        "capabilities": if settings.edge { &[][..] } else { crate::tools::SUPPORTED_TOOLS },
        "supported_protocol_versions": SUPPORTED_PROTOCOLS,
        "jobs": core.jobs.hello_jobs(),
        "sensors": crate::sensors::hello_list(&core.data_dir),
    })
}

async fn session(core: &Arc<Core>, server: &str, token: &str) -> End {
    let url = crate::config::ws_url(server);
    let mut req = match url.as_str().into_client_request() {
        Ok(r) => r,
        Err(e) => return End::Retry(trv(core.lang(), "conn.urlInvalid", &[("e", &e.to_string())])),
    };
    match format!("Bearer {token}").parse() {
        Ok(v) => {
            req.headers_mut().insert("Authorization", v);
        }
        Err(_) => return End::Retry(tr(core.lang(), "conn.tokenChars")),
    }
    let ws = match tokio::time::timeout(Duration::from_secs(15), tokio_tungstenite::connect_async(req)).await {
        Ok(Ok((ws, _))) => ws,
        Ok(Err(e)) => {
            // 401/403 on the handshake = invalid/revoked token (the gateway closes before the accept).
            if pairing::verify(core, server).await == pairing::TokenStatus::Invalid {
                return End::Revoked;
            }
            return End::Retry(trv(core.lang(), "conn.cannotConnect", &[("e", &e.to_string())]));
        }
        Err(_) => return End::Retry(tr(core.lang(), "conn.timeout")),
    };
    // Already connected: check whether the account language changed (best-effort, does not block the bridge).
    tokio::spawn(pairing::refresh_account_lang(core.clone(), server.to_string(), token.to_string()));
    let (mut sink, mut stream) = ws.split();
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    core.set_out(Some(tx.clone()));
    let writer = tokio::spawn(async move {
        while let Some(f) = rx.recv().await {
            if sink.send(Message::Text(f.into())).await.is_err() {
                break;
            }
        }
        let _ = sink.close().await;
    });

    let _ = tx.send(protocol::frame("hello", describe(core)));

    let mut tick = tokio::time::interval(Duration::from_secs(1));
    let mut last_ping = Instant::now() - PING_EVERY;
    let mut awaiting: Option<Instant> = None;
    let mut fails = 0u32;
    let mut last_auth = Instant::now();
    let recheck = auth_recheck();
    let mut held_ops: Vec<PendingOp> = Vec::new();
    let mut catalog_seen = false;
    let mut hello_at = Instant::now();
    let mut acked = false;
    crate::hooks::reset_inflight();

    let end = loop {
        tokio::select! {
            msg = stream.next() => {
                let text = match msg {
                    Some(Ok(Message::Text(t))) => t.to_string(),
                    Some(Ok(Message::Close(c))) => {
                        let code = c.map(|c| u16::from(c.code)).unwrap_or(1005);
                        if code == 4401 { break End::Revoked; }
                        break End::Retry(trv(core.lang(), "conn.serverClosed", &[("code", &code.to_string())]));
                    }
                    Some(Ok(_)) => continue,
                    Some(Err(e)) => break End::Retry(trv(core.lang(), "conn.socketError", &[("e", &e.to_string())])),
                    None => break End::Retry(tr(core.lang(), "conn.closed")),
                };
                if text.len() > protocol::MAX_FRAME_BYTES {
                    let _ = tx.send(protocol::error_frame("output_too_large", "frame above 8 MiB", ""));
                    continue;
                }
                let inc = match protocol::parse_incoming(&text) {
                    Ok(i) => i,
                    Err(protocol::ProtoError::Mismatch(v)) => {
                        let _ = tx.send(protocol::error_frame("protocol_mismatch", &format!("protocol_version {v} not supported"), ""));
                        crate::warn!("frame with protocol_version {v} discarded");
                        continue;
                    }
                    Err(e) => { crate::warn!("invalid frame discarded: {e}"); continue; }
                };
                if let Some(end) = on_frame(core, &tx, inc, &mut ProtoState {
                    awaiting: &mut awaiting, fails: &mut fails, held_ops: &mut held_ops,
                    catalog_seen: &mut catalog_seen, acked: &mut acked, hello_at: &mut hello_at,
                }) { break end; }
            }
            _ = tick.tick() => {
                if should_stop(core) { break End::Stop; }
                if let Some(t) = awaiting {
                    if t.elapsed() > PONG_WITHIN {
                        fails += 1;
                        awaiting = None;
                        if fails >= MAX_PING_FAILS { break End::Retry(tr(core.lang(), "conn.heartbeat")); }
                    }
                } else if last_ping.elapsed() >= PING_EVERY {
                    last_ping = Instant::now();
                    awaiting = Some(Instant::now());
                    let _ = tx.send(protocol::frame("ping", json!({})));
                }
                if acked {
                    crate::hooks::pump(core, &tx);
                }
                if !held_ops.is_empty() && hello_at.elapsed() > Duration::from_secs(5) {
                    // catalog did not arrive: ops fail closed (unknown_tool) instead of getting stuck
                    spawn_ops(core, std::mem::take(&mut held_ops));
                }
                if last_auth.elapsed() >= recheck {
                    last_auth = Instant::now();
                    if pairing::verify(core, server).await == pairing::TokenStatus::Invalid { break End::Revoked; }
                }
            }
            _ = core.wake.notified() => {
                if should_stop(core) { break End::Stop; }
            }
        }
    };
    core.set_out(None);
    drop(tx);
    writer.abort();
    end
}

struct ProtoState<'a> {
    awaiting: &'a mut Option<Instant>,
    fails: &'a mut u32,
    held_ops: &'a mut Vec<PendingOp>,
    catalog_seen: &'a mut bool,
    acked: &'a mut bool,
    hello_at: &'a mut Instant,
}

fn spawn_ops(core: &Arc<Core>, ops: Vec<PendingOp>) {
    for op in ops {
        let core = core.clone();
        tokio::spawn(async move {
            let origin = Origin::Pending {
                op_id: op.op_id.clone(),
                parked_at: op.parked_at.clone(),
                server_requires: op.requires_confirmation,
            };
            dispatch::handle(core, op.call, origin).await;
        });
    }
}

fn unread_of(body: &Value) -> u64 {
    body.get("unread").and_then(Value::as_u64).unwrap_or(0)
}

fn on_frame(core: &Arc<Core>, tx: &mpsc::UnboundedSender<String>, inc: Incoming, st: &mut ProtoState) -> Option<End> {
    let b = &inc.body;
    match inc.kind.as_str() {
        "hello_ack" => {
            *st.acked = true;
            *st.hello_at = Instant::now();
            core.sync_away(true);
            let supported: Vec<u64> = b
                .get("supported_protocol_versions")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(Value::as_u64).collect())
                .unwrap_or_else(|| vec![1]);
            if !supported.iter().any(|v| SUPPORTED_PROTOCOLS.contains(&(*v as u32))) {
                return Some(End::UpdateRequired(trv(
                    core.lang(),
                    "conn.protocol",
                    &[("need", &format!("{supported:?}")), ("have", &format!("{SUPPORTED_PROTOCOLS:?}"))],
                )));
            }
            let min = b.get("min_app_version").and_then(Value::as_str).map(str::to_string);
            core.set_server_info(min.clone(), None);
            if let Some(m) = min.filter(|m| protocol::version_lt(APP_VERSION, m)) {
                return Some(End::UpdateRequired(trv(core.lang(), "conn.minVersion", &[("v", APP_VERSION), ("min", &m)])));
            }
            core.set_state(ConnState::Connected, None);
            // The unread list follows (`notice_sync`) when there is one.
            core.with_notices(|board, _| board.reset());
            // Results that did not arrive before the drop: redeliver (never re-execute, §6.2).
            let pending = core.calls.lock().map(|c| c.undelivered()).unwrap_or_default();
            for (id, frame) in pending {
                if tx.send(frame).is_ok() {
                    if let Ok(mut c) = core.calls.lock() {
                        c.mark_delivered(&id);
                    }
                }
            }
        }
        "catalog" => {
            let names: Vec<String> = b
                .get("tools")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(|t| t.get("name").and_then(Value::as_str).map(str::to_string)).collect())
                .unwrap_or_default();
            core.set_server_info(None, Some(names));
            *st.catalog_seen = true;
            if !st.held_ops.is_empty() {
                spawn_ops(core, std::mem::take(st.held_ops));
            }
        }
        "pending_dequeue" => {
            let ops = protocol::parse_pending_ops(b);
            if *st.catalog_seen {
                spawn_ops(core, ops);
            } else {
                st.held_ops.extend(ops);
            }
        }
        "tool_call" => match ToolCall::from_value(b) {
            Some(call) => {
                let core = core.clone();
                tokio::spawn(dispatch::handle(core, call, Origin::Live));
            }
            None => {
                let _ = tx.send(protocol::error_frame("protocol_mismatch", "malformed tool_call", &inc.msg_id));
            }
        },
        "credential_ticket" => {
            if let (Some(id), Some(t), Some(d)) = (
                b.get("tool_call_id").and_then(Value::as_str),
                b.get("ticket").and_then(Value::as_str),
                b.get("domain").and_then(Value::as_str),
            ) {
                crate::tools::credential::store_ticket(id, t, d);
            }
        }
        "cancel" => {
            if let Some(id) = b.get("call_id").and_then(Value::as_str) {
                crate::info!("cancel received for {id}");
                core.cancel(id);
            }
        }
        "ping" => {
            let _ = tx.send(protocol::frame("pong", json!({"in_reply_to": inc.msg_id})));
        }
        "pong" => {
            if let Some(t) = st.awaiting.take() {
                core.set_latency(t.elapsed().as_millis() as u64);
            }
            *st.fails = 0;
        }
        "error" => {
            let code = b.get("code").and_then(Value::as_str).unwrap_or("");
            let msg = b.get("message").and_then(Value::as_str).unwrap_or("");
            crate::warn!("gateway error: {code} — {msg}");
            match code {
                "upgrade_required" | "protocol_mismatch" => return Some(End::UpdateRequired(msg.to_string())),
                "device_replaced" => return Some(End::Replaced),
                _ => {}
            }
        }
        "confirm_decision" => {
            let id = b.get("id").and_then(Value::as_str).unwrap_or("");
            let approve = b.get("decision").and_then(Value::as_str) == Some("approve");
            let by = b.get("decided_by").and_then(Value::as_str).unwrap_or("?");
            crate::info!("remote decision for {id}: {} (by {by})", if approve { "approve" } else { "deny" });
            core.resolve_remote(id, approve);
        }
        "desktop_halt" => {
            crate::warn!("remote stop of computer control");
            crate::tools::desktop::halt();
            core.sync_away(false);
        }
        "hook_ack" => crate::hooks::on_ack(core, b),
        "notice" => {
            if let Some(item) = b.get("item").and_then(|v| serde_json::from_value(v.clone()).ok()) {
                core.with_notices(|board, prefs| board.add(item, unread_of(b), prefs, Instant::now()));
            }
        }
        "notice_sync" => {
            let items = b
                .get("items")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(|v| serde_json::from_value(v.clone()).ok()).collect())
                .unwrap_or_default();
            core.with_notices(|board, prefs| board.sync(items, unread_of(b), prefs, Instant::now()));
        }
        "notice_read" | "notice_resolved" => {
            let ids: Vec<i64> = b
                .get("ids")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(Value::as_i64).collect())
                .unwrap_or_default();
            core.with_notices(|board, _| board.remove(&ids, unread_of(b)));
        }
        other => crate::warn!("unknown frame ignored: type={other:?} protocol_version={:?}", b.get("protocol_version")),
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_doubles_and_caps_at_30s() {
        let mut d = BACKOFF_MIN;
        let mut seen = vec![];
        for _ in 0..7 {
            seen.push(d.as_secs());
            d = next_backoff(d);
        }
        assert_eq!(seen, vec![1, 2, 4, 8, 16, 30, 30]);
    }

    #[test]
    fn jitter_stays_within_25_percent() {
        for _ in 0..200 {
            let j = with_jitter(Duration::from_secs(8)).as_secs_f64();
            assert!((6.0..=10.0).contains(&j), "{j}");
        }
    }

    #[test]
    fn notice_frames_from_the_gateway_update_the_board() {
        let dir = std::env::temp_dir().join(format!("nexus-notices-{}", uuid::Uuid::new_v4().simple()));
        let core = Core::new(dir.clone(), Default::default(), Box::new(crate::config::MemoryStore::default()), true);
        core.update_settings(|s| s.notices.failures = true);
        let (tx, _rx) = mpsc::unbounded_channel::<String>();
        let (mut awaiting, mut fails, mut held) = (None, 0, vec![]);
        let (mut catalog, mut acked, mut hello_at) = (false, false, Instant::now());
        let mut feed = |frame: Value| {
            let inc = protocol::parse_incoming(&frame.to_string()).expect("frame");
            on_frame(&core, &tx, inc, &mut ProtoState {
                awaiting: &mut awaiting, fails: &mut fails, held_ops: &mut held,
                catalog_seen: &mut catalog, acked: &mut acked, hello_at: &mut hello_at,
            });
        };
        // exactly what `notices.py` sends
        let item = json!({"id": 4, "kind": "bot_failure", "title": "t", "body": "b",
                          "ref": {"session_id": "s1"}, "created_at": "2026-12-27T10:00:00+00:00"});
        let frame = |kind: &str, extra: Value| {
            let mut f = json!({"type": kind, "protocol_version": 1, "msg_id": "m"});
            f.as_object_mut().unwrap().extend(extra.as_object().unwrap().clone());
            f
        };
        feed(frame("notice", json!({"item": item, "unread": 1})));
        assert_eq!(core.status_view().notices_unread, 1);
        assert_eq!(core.notices.lock().unwrap().get(4).unwrap().link("https://x.test"), "https://x.test/#/chat/s1");
        feed(frame("notice_read", json!({"ids": [4], "unread": 0})));
        assert!(core.notices.lock().unwrap().list().is_empty());
        feed(frame("notice_sync", json!({"items": [item], "unread": 9})));
        assert_eq!((core.status_view().notices_unread, core.notices.lock().unwrap().list().len()), (9, 1));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn folder_change_is_announced_while_connected() {
        let dir = std::env::temp_dir().join(format!("nexus-announce-{}", uuid::Uuid::new_v4().simple()));
        let allowed = dir.join("work");
        std::fs::create_dir_all(&allowed).unwrap();
        let settings = crate::config::Settings::default();
        let core = Core::new(dir.join("data"), settings, Box::new(crate::config::MemoryStore::default()), true);
        let (tx, mut rx) = mpsc::unbounded_channel::<String>();
        core.set_out(Some(tx));
        core.update_settings(|s| s.device_name = "Mac".into());
        assert!(rx.try_recv().is_err(), "nothing the agent sees changed");
        core.update_settings(|s| s.allowed_dirs.push(allowed.to_string_lossy().into_owned()));
        let f: Value = serde_json::from_str(&rx.try_recv().expect("announced")).unwrap();
        assert_eq!(f["type"], "device_info");
        assert_eq!(f["allowed_roots"][0], allowed.canonicalize().unwrap().to_string_lossy().as_ref());
        core.update_settings(|s| s.unattended = true);
        let f: Value = serde_json::from_str(&rx.try_recv().expect("announced")).unwrap();
        assert_eq!(f["mode"]["unattended"], true);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
