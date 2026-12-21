// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Voice call: the Rust side owns the socket and the credential, the web page only captures the
//! microphone and plays audio (same split as Point & Chat: the token never reaches the page).
//!
//! ```text
//! page (getUserMedia, AudioWorklet) --voice_push(PCM16)--> Rust --ws--> gateway /api/voice/ws --> worker
//! page (WebAudio playback)         <--Channel(Raw|Json)--- Rust <--ws--
//! ```
//!
//! Protocol (see `core/src/platform_core/server/routes/voice.py`): first a `start` text frame with the
//! sample rate (used both ways), binary frames are mono PCM16, text frames are JSON events/controls.

use crate::core::Core;
use futures_util::{SinkExt, StreamExt};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::ipc::{Channel, InvokeBody, InvokeResponseBody, Request};
use tauri::State;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Error as WsError, Message};

/// Sample rates the worker accepts (kept in sync with `_ALLOWED_RATES` there).
const RATES: [u32; 5] = [16000, 22050, 24000, 44100, 48000];
/// Bounded queue page → socket: a real-time stream drops frames rather than building latency.
const QUEUE: usize = 64;
const MAX_FRAME: usize = 64 * 1024;
const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);

enum Out {
    Audio(Vec<u8>),
    Text(String),
}

struct Call {
    tx: mpsc::Sender<Out>,
    abort: tokio::task::AbortHandle,
}

static CALL: Mutex<Option<Call>> = Mutex::new(None);

fn call() -> std::sync::MutexGuard<'static, Option<Call>> {
    CALL.lock().unwrap_or_else(|e| e.into_inner())
}

/// `https://x/y` -> `wss://x/y/api/voice/ws`
pub fn voice_url(server: &str) -> String {
    ws_url(server, "/api/voice/ws")
}

/// `https://x/y` + `/p` -> `wss://x/y/p` (also used by meeting mode).
pub(crate) fn ws_url(server: &str, path: &str) -> String {
    let base = server.trim_end_matches('/');
    let ws = if let Some(r) = base.strip_prefix("https://") {
        format!("wss://{r}")
    } else if let Some(r) = base.strip_prefix("http://") {
        format!("ws://{r}")
    } else {
        base.to_string()
    };
    format!("{ws}{path}")
}

/// Handshake failure → the text the page classifies (`HTTP 401` = unpaired/revoked).
pub(crate) fn handshake_detail(e: &WsError) -> String {
    match e {
        WsError::Http(r) => format!("HTTP {}", r.status().as_u16()),
        other => other.to_string(),
    }
}

/// A worker/gateway close code → the page's reason (`voice_disabled` = group without `can_voice`).
fn close_reason(code: u16) -> &'static str {
    match code {
        4401 => "unpaired",
        4403 => "voice_disabled",
        4429 => "too_many_calls",
        1013 => "worker_unavailable",
        _ => "",
    }
}

pub(crate) fn json_event(kind: &str, extra: serde_json::Value) -> InvokeResponseBody {
    let mut v = serde_json::json!({ "type": kind });
    if let (Some(o), Some(e)) = (v.as_object_mut(), extra.as_object()) {
        for (k, val) in e {
            o.insert(k.clone(), val.clone());
        }
    }
    InvokeResponseBody::Json(v.to_string())
}

/// Starts a call. Everything from the server arrives on `events`: `Raw` = agent audio (PCM16),
/// `Json` = `{type: ready|transcript|interrupt|error|end, ...}`. Fails fast (before any audio) when
/// not paired, the group lacks voice, or the gateway/worker is unreachable.
#[tauri::command]
pub async fn voice_start(core: State<'_, Arc<Core>>, rate: u32, events: Channel<InvokeResponseBody>) -> Result<(), String> {
    if !RATES.contains(&rate) {
        return Err("bad_rate".into());
    }
    if call().is_some() {
        return Err("busy".into());
    }
    let core = core.inner().clone();
    let server = core.settings().server.ok_or("not_paired")?.trim_end_matches('/').to_string();
    let token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;

    let mut req = voice_url(&server).as_str().into_client_request().map_err(|e| e.to_string())?;
    req.headers_mut().insert("Authorization", format!("Bearer {token}").parse().map_err(|_| "token_chars".to_string())?);
    let (ws, _) = match tokio::time::timeout(CONNECT_TIMEOUT, tokio_tungstenite::connect_async(req)).await {
        Ok(Ok(ok)) => ok,
        Ok(Err(e)) => return Err(handshake_detail(&e)),
        Err(_) => return Err("timeout".into()),
    };
    let (mut sink, mut stream) = ws.split();
    let (tx, mut rx) = mpsc::channel::<Out>(QUEUE);
    // `start` is the first frame; the page's audio only flows after `ready` (it waits for the event).
    sink.send(Message::Text(serde_json::json!({ "type": "start", "sample_rate": rate }).to_string().into()))
        .await
        .map_err(|e| e.to_string())?;

    let handle = tauri::async_runtime::spawn(async move {
        loop {
            tokio::select! {
                out = rx.recv() => match out {
                    Some(Out::Audio(b)) => { if sink.send(Message::Binary(b.into())).await.is_err() { break; } }
                    Some(Out::Text(t)) => { if sink.send(Message::Text(t.into())).await.is_err() { break; } }
                    None => break, // voice_stop dropped the sender
                },
                msg = stream.next() => match msg {
                    Some(Ok(Message::Binary(b))) => {
                        if events.send(InvokeResponseBody::Raw(b.to_vec())).is_err() { break; }
                    }
                    Some(Ok(Message::Text(t))) => {
                        // Forward only well-formed, bounded JSON: the page must never get raw junk.
                        if t.len() <= MAX_FRAME && serde_json::from_str::<serde_json::Value>(&t).is_ok()
                            && events.send(InvokeResponseBody::Json(t.to_string())).is_err() { break; }
                    }
                    Some(Ok(Message::Close(c))) => {
                        let code = c.map(|c| u16::from(c.code)).unwrap_or(1005);
                        let _ = events.send(json_event("closed", serde_json::json!({ "code": code, "reason": close_reason(code) })));
                        break;
                    }
                    Some(Ok(_)) => {}
                    Some(Err(e)) => {
                        let _ = events.send(json_event("error", serde_json::json!({ "text": e.to_string() })));
                        break;
                    }
                    None => break,
                },
            }
        }
        let _ = sink.close().await;
        let _ = events.send(json_event("end", serde_json::json!({})));
        *call() = None;
    });
    *call() = Some(Call { tx, abort: handle.inner().abort_handle() });
    Ok(())
}

/// One microphone frame (raw PCM16 mono, little-endian) as the request body.
#[tauri::command]
pub fn voice_push(request: Request<'_>) -> Result<(), String> {
    let InvokeBody::Raw(bytes) = request.body() else { return Err("expected_raw_body".into()) };
    if bytes.is_empty() || bytes.len() > MAX_FRAME {
        return Err("bad_frame".into());
    }
    if let Some(c) = call().as_ref() {
        // Full queue = the socket is behind: drop this frame (latency over completeness).
        let _ = c.tx.try_send(Out::Audio(bytes.clone()));
    }
    Ok(())
}

/// `interrupt` (stop the agent talking) or `stop` (end the call).
#[tauri::command]
pub fn voice_control(kind: String) -> Result<(), String> {
    if kind != "interrupt" && kind != "stop" {
        return Err("bad_control".into());
    }
    if let Some(c) = call().as_ref() {
        let _ = c.tx.try_send(Out::Text(serde_json::json!({ "type": kind }).to_string()));
    }
    Ok(())
}

/// Text typed in the chat during the call: the agent treats it like something just said.
#[tauri::command]
pub fn voice_text(text: String) -> Result<(), String> {
    let text: String = text.trim().chars().take(2000).collect();
    if text.is_empty() {
        return Ok(());
    }
    if let Some(c) = call().as_ref() {
        let _ = c.tx.try_send(Out::Text(serde_json::json!({ "type": "text", "text": text }).to_string()));
    }
    Ok(())
}

/// Ends the call now (also what the page calls on unload): asks the server to stop, then aborts.
#[tauri::command]
pub fn voice_stop() {
    let taken = call().take();
    if let Some(c) = taken {
        let _ = c.tx.try_send(Out::Text(serde_json::json!({ "type": "stop" }).to_string()));
        let abort = c.abort;
        // Grace period for the stop frame to leave; a hung socket must not outlive the call.
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_millis(500)).await;
            abort.abort();
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_mapping() {
        assert_eq!(voice_url("https://a.b"), "wss://a.b/api/voice/ws");
        assert_eq!(voice_url("http://127.0.0.1:18900/"), "ws://127.0.0.1:18900/api/voice/ws");
    }

    #[test]
    fn close_codes_map_to_reasons() {
        assert_eq!(close_reason(4403), "voice_disabled");
        assert_eq!(close_reason(4401), "unpaired");
        assert_eq!(close_reason(1000), "");
    }

    #[test]
    fn rates_match_the_worker() {
        for r in [16000, 24000, 48000] {
            assert!(RATES.contains(&r));
        }
        assert!(!RATES.contains(&12345));
    }

    #[test]
    fn json_event_merges_fields() {
        let InvokeResponseBody::Json(s) = json_event("closed", serde_json::json!({ "code": 4403 })) else { panic!() };
        let v: serde_json::Value = serde_json::from_str(&s).unwrap();
        assert_eq!(v["type"], "closed");
        assert_eq!(v["code"], 4403);
    }
}
