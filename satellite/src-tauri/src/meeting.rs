// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Meeting mode: listens to a meeting and has it transcribed live into the vault. Same split as the voice call: Rust
//! owns the socket and the credential, the page only captures the microphone. The system audio (the other
//! participants) is captured here, in Rust, and joins the same socket on its own channel.
//!
//! ```text
//! page mic --meeting_push--> [0|PCM] \
//! ScreenCaptureKit (sysaudio) [1|PCM] --> Rust --ws--> gateway /api/meeting/ws --> worker /meeting/ws
//! page  <------Channel(Json)------------- Rust <--ws--   (transcript | note | error | end)
//! ```
//!
//! Protocol: see `core/src/platform_core/server/routes/meeting.py`. Listen-only: nothing comes back as audio.

use crate::core::Core;
use crate::localstt::pipeline::{Emit, Pipeline};
use crate::sysaudio::{self, SysAudio};
use crate::voice::{handshake_detail, json_event, ws_url};
use futures_util::{SinkExt, StreamExt};
use serde::Serialize;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::ipc::{Channel, InvokeBody, InvokeResponseBody, Request};
use tauri::State;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Message};

const QUEUE: usize = 128;
const MAX_FRAME: usize = 64 * 1024;
const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);
/// The system audio arrives in tiny pieces; ~80 ms per frame keeps the socket calm.
const SYS_FRAME_BYTES: usize = (sysaudio::RATE as usize / 1000) * 2 * 80;
/// Frames handed to the socket per channel (logged when the meeting ends: a hidden web view that stops delivering mic
/// frames shows up here as a mic count far below the system one).
static MIC_FRAMES: AtomicU64 = AtomicU64::new(0);
static SYS_FRAMES: AtomicU64 = AtomicU64::new(0);
pub const CH_MIC: u8 = 0;
pub const CH_SYSTEM: u8 = 1;

enum Out {
    Audio(Vec<u8>),
    Text(String),
}

struct Meeting {
    tx: mpsc::Sender<Out>,
    abort: tokio::task::AbortHandle,
    sys: Option<SysAudio>,
    /// Local transcription: the audio stays on this machine and only `utterance` text goes to the server.
    local: Option<Arc<Pipeline>>,
    /// The language of the local transcription (pinned or being detected); `None` when the server transcribes.
    lang: Option<Arc<crate::localstt::lang::LangCtl>>,
}

// SAFETY: the ScreenCaptureKit stream is only ever started and stopped (never shared across threads concurrently):
// every access goes through this mutex.
unsafe impl Send for Meeting {}

static MEETING: Mutex<Option<Meeting>> = Mutex::new(None);

fn meeting() -> std::sync::MutexGuard<'static, Option<Meeting>> {
    MEETING.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn active() -> bool {
    meeting().is_some()
}

/// One frame for the socket: channel byte + PCM16.
pub fn framed(channel: u8, pcm: &[u8]) -> Vec<u8> {
    let mut v = Vec::with_capacity(pcm.len() + 1);
    v.push(channel);
    v.extend_from_slice(pcm);
    v
}

fn close_reason(code: u16) -> &'static str {
    match code {
        4401 => "unpaired",
        4403 => "voice_disabled",
        4429 => "meeting_running",
        1013 => "worker_unavailable",
        _ => "",
    }
}

#[derive(Serialize)]
pub struct Started {
    /// System audio (the other participants) is being captured.
    system: bool,
    /// Why it is not (permission, old macOS, unsupported system); empty when `system` is true.
    system_error: String,
    /// The meeting is transcribed on this computer (no audio leaves it).
    local: bool,
    /// Why it is not, when the user asked for it (`model_missing`, `model: …`, `server_old`); empty otherwise.
    local_error: String,
    /// The language the user set (`pt`, `en`…), or `auto` while it is still to be detected.
    language: String,
}

/// Starts a meeting. `events` gets `{type: ready|transcript|note|error|closed|end, ...}` as JSON. The system audio is
/// best effort: without it (no Screen Recording permission, old macOS) the meeting goes on with the microphone alone and
/// `Started.system_error` says why.
#[tauri::command]
pub async fn meeting_start(
    core: State<'_, Arc<Core>>,
    title: String,
    system_audio: bool,
    profile: Option<String>,
    context: Option<String>,
    context_paths: Option<Vec<String>>,
    events: Channel<InvokeResponseBody>,
) -> Result<Started, String> {
    if meeting().is_some() {
        return Err("busy".into());
    }
    MIC_FRAMES.store(0, Ordering::Relaxed);
    SYS_FRAMES.store(0, Ordering::Relaxed);
    let core = core.inner().clone();
    let server = core.settings().server.ok_or("not_paired")?.trim_end_matches('/').to_string();
    let token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let mut req = ws_url(&server, "/api/meeting/ws").as_str().into_client_request().map_err(|e| e.to_string())?;
    req.headers_mut().insert("Authorization", format!("Bearer {token}").parse().map_err(|_| "token_chars".to_string())?);
    let (ws, _) = match tokio::time::timeout(CONNECT_TIMEOUT, tokio_tungstenite::connect_async(req)).await {
        Ok(Ok(ok)) => ok,
        Ok(Err(e)) => return Err(handshake_detail(&e)),
        Err(_) => return Err("timeout".into()),
    };
    let (mut sink, mut stream) = ws.split();
    let (tx, mut rx) = mpsc::channel::<Out>(QUEUE);
    let title: String = title.trim().chars().take(120).collect();
    // Local transcription when the user turned it on and the model is here; anything else goes to the server as before.
    let preset = core.settings().meeting_language;
    let lang = crate::localstt::lang::LangCtl::new(&preset);
    // Whisper detected the language and the vote locked it: tell the page (the box shows it) and the server (cards and report follow it).
    let on_lang: Arc<dyn Fn(String) + Send + Sync> = {
        let (ev, tx) = (events.clone(), tx.clone());
        Arc::new(move |code: String| {
            let _ = ev.send(json_event("language", serde_json::json!({ "lang": code, "detected": true })));
            let _ = tx.blocking_send(Out::Text(serde_json::json!({ "type": "language", "lang": code }).to_string()));
        })
    };
    let vocab = crate::localstt::prompt::new_vocab();
    let (mut transcriber, mut local_error) = if core.settings().local_stt {
        let c = core.clone();
        let (l, cb, vc) = (lang.clone(), on_lang.clone(), vocab.clone());
        match tauri::async_runtime::spawn_blocking(move || crate::localstt::load(&c, l, cb, vc)).await.map_err(|e| e.to_string())? {
            Ok(t) => (Some(t), String::new()),
            Err(e) => {
                crate::warn!("meeting: local transcription unavailable: {e}");
                if crate::flavor::STANDALONE && e == "model_missing" {
                    crate::localstt::download_in_background(core.data_dir.clone());
                }
                (None, e)
            }
        }
    } else {
        (None, String::new())
    };
    let mut start = serde_json::json!({ "type": "start", "sample_rate": sysaudio::RATE, "title": title, "language": if matches!(preset.as_str(), "pt" | "en" | "es") { preset.as_str() } else { "auto" } });
    if transcriber.is_some() {
        start["stt"] = "client".into();
    }
    // Who I am in this meeting and what the assistant should know (the server ignores what it does not know).
    if let Some(p) = profile.map(|p| p.trim().to_string()).filter(|p| !p.is_empty()) {
        start["profile"] = p.into();
    }
    if let Some(c) = context.map(|c| c.trim().chars().take(60_000).collect::<String>()).filter(|c| !c.is_empty()) {
        start["context"] = c.into();
    }
    let paths: Vec<String> = context_paths.unwrap_or_default().into_iter().map(|p| p.trim().to_string()).filter(|p| !p.is_empty()).take(6).collect();
    if !paths.is_empty() {
        start["context_paths"] = paths.into();
    }
    sink.send(Message::Text(start.to_string().into())).await.map_err(|e| e.to_string())?;
    // The server's `ready` says which mode it accepted (an old server ignores `stt` and wants audio).
    let ready = match tokio::time::timeout(CONNECT_TIMEOUT, stream.next()).await {
        Ok(Some(Ok(Message::Text(t)))) => t.to_string(),
        Ok(Some(Ok(Message::Close(c)))) => {
            let code = c.map(|c| u16::from(c.code)).unwrap_or(1005);
            return Err(format!("closed:{}", close_reason(code)));
        }
        _ => return Err("no_ready".into()),
    };
    if transcriber.is_some() && serde_json::from_str::<serde_json::Value>(&ready).ok().and_then(|v| v["stt"].as_str().map(str::to_string)).as_deref() != Some("client") {
        transcriber = None;
        local_error = "server_old".into();
    }
    // The server read the profile/context: the names and acronyms in it go to the transcriber's prompt.
    if let Some(v) = serde_json::from_str::<serde_json::Value>(&ready).ok().and_then(|v| v["vocab"].as_str().map(str::to_string)) {
        crate::localstt::prompt::set_vocab(&vocab, &v);
    }
    let _ = events.send(InvokeResponseBody::Json(ready));
    let local = transcriber.map(|t| {
        let tx = tx.clone();
        let emit: Emit = Arc::new(move |ch, at, text| {
            let channel = if ch == CH_SYSTEM { "others" } else { "me" };
            let frame = serde_json::json!({ "type": "utterance", "channel": channel, "at": (at * 10.0).round() / 10.0, "text": text });
            let _ = tx.blocking_send(Out::Text(frame.to_string()));
        });
        Pipeline::start(t, emit)
    });

    let handle = tauri::async_runtime::spawn(async move {
        loop {
            tokio::select! {
                out = rx.recv() => match out {
                    Some(Out::Audio(b)) => { if sink.send(Message::Binary(b.into())).await.is_err() { break; } }
                    Some(Out::Text(t)) => { if sink.send(Message::Text(t.into())).await.is_err() { break; } }
                    None => break,
                },
                msg = stream.next() => match msg {
                    Some(Ok(Message::Text(t))) => {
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
        // Give the server a moment to file the transcript, then report the end.
        let _ = sink.close().await;
        let _ = events.send(json_event("end", serde_json::json!({})));
        crate::info!("meeting: ended, mic frames={}, system frames={}", MIC_FRAMES.load(Ordering::Relaxed), SYS_FRAMES.load(Ordering::Relaxed));
        let taken = meeting().take();
        if let Some(m) = taken {
            if let Some(s) = m.sys {
                s.stop();
            }
            if let Some(p) = m.local {
                crate::info!("meeting: local stt dropped {} utterance(s)", p.dropped());
                let _ = tauri::async_runtime::spawn_blocking(move || p.finish(Duration::ZERO)).await;
            }
        }
    });

    let mut sys = None;
    let mut system_error = String::new();
    if system_audio {
        if !crate::tools::desktop::screen_access_allowed() {
            crate::tools::desktop::request_screen_access();
            system_error = "screen_recording_permission_missing".into();
        } else {
            let tx2 = tx.clone();
            let pipe = local.clone();
            let acc = Mutex::new(Vec::<u8>::new());
            let started = tauri::async_runtime::spawn_blocking(move || {
                sysaudio::start(Box::new(move |pcm| {
                    let mut a = acc.lock().unwrap_or_else(|e| e.into_inner());
                    a.extend_from_slice(&pcm);
                    while a.len() >= SYS_FRAME_BYTES {
                        let frame: Vec<u8> = a.drain(..SYS_FRAME_BYTES).collect();
                        if let Some(p) = &pipe {
                            p.feed(CH_SYSTEM, &frame);
                            SYS_FRAMES.fetch_add(1, Ordering::Relaxed);
                        // a full queue = the socket is behind: drop (live beats complete)
                        } else if tx2.try_send(Out::Audio(framed(CH_SYSTEM, &frame))).is_ok() {
                            SYS_FRAMES.fetch_add(1, Ordering::Relaxed);
                        }
                    }
                }))
            })
            .await
            .map_err(|e| e.to_string())?;
            match started {
                Ok(s) => sys = Some(s),
                Err(e) => {
                    crate::warn!("meeting: system audio not available: {e}");
                    system_error = e;
                }
            }
        }
    }
    let system = sys.is_some();
    let is_local = local.is_some();
    *meeting() = Some(Meeting { tx, abort: handle.inner().abort_handle(), sys, local, lang: is_local.then_some(lang.clone()) });
    Ok(Started { system, system_error, local: is_local, local_error, language: lang.current().unwrap_or_else(|| "auto".into()) })
}

/// One microphone frame (raw PCM16 mono 16 kHz) as the request body.
#[tauri::command]
pub fn meeting_push(request: Request<'_>) -> Result<(), String> {
    let InvokeBody::Raw(bytes) = request.body() else { return Err("expected_raw_body".into()) };
    if bytes.is_empty() || bytes.len() > MAX_FRAME {
        return Err("bad_frame".into());
    }
    if let Some(m) = meeting().as_ref() {
        if let Some(p) = &m.local {
            p.feed(CH_MIC, bytes);
            MIC_FRAMES.fetch_add(1, Ordering::Relaxed);
        } else if m.tx.try_send(Out::Audio(framed(CH_MIC, bytes))).is_ok() {
            MIC_FRAMES.fetch_add(1, Ordering::Relaxed);
        }
    }
    Ok(())
}

/// Something the user wrote or pointed at, added to the transcript: `text`, `capture` or `mark`.
#[tauri::command]
pub fn meeting_note(kind: String, text: String, label: String) -> Result<(), String> {
    if !matches!(kind.as_str(), "text" | "capture" | "mark") {
        return Err("bad_kind".into());
    }
    let text: String = text.chars().take(4000).collect();
    let label: String = label.chars().take(120).collect();
    if let Some(m) = meeting().as_ref() {
        let _ = m.tx.try_send(Out::Text(serde_json::json!({ "type": "note", "kind": kind, "text": text, "label": label }).to_string()));
    }
    Ok(())
}

/// Insights on/off, drafts, questions about cards and rewrites; all only travel as a small JSON frame.
#[tauri::command]
pub fn meeting_ctl(kind: String, enabled: bool, id: String, label: String, prompt: String) -> Result<(), String> {
    let frame = match kind.as_str() {
        "insights" => serde_json::json!({ "type": "insights", "enabled": enabled }),
        // what the user removed (a card title or a button label) is fed back to the model as "do not offer"
        "dismiss" => serde_json::json!({ "type": "dismiss", "text": label.chars().take(80).collect::<String>() }),
        "refresh" => serde_json::json!({ "type": "refresh" }),
        // stop a draft that is still being written
        "cancel" => serde_json::json!({ "type": "cancel", "id": id.chars().take(40).collect::<String>() }),
        "action" => serde_json::json!({
            "type": "action",
            "id": id.chars().take(40).collect::<String>(),
            "label": label.chars().take(60).collect::<String>(),
            "prompt": prompt.chars().take(800).collect::<String>(),
        }),
        "memory" => serde_json::json!({ "type": "memory", "enabled": enabled }),
        // `label` is the card's title, `prompt` the question
        "ask" => serde_json::json!({
            "type": "ask",
            "id": id.chars().take(40).collect::<String>(),
            "title": label.chars().take(80).collect::<String>(),
            "prompt": prompt.chars().take(500).collect::<String>(),
        }),
        "refine" => serde_json::json!({ "type": "refine", "id": id.chars().take(40).collect::<String>(), "prompt": prompt.chars().take(800).collect::<String>() }),
        "undo" => serde_json::json!({ "type": "undo", "id": id.chars().take(40).collect::<String>() }),
        _ => return Err("bad_kind".into()),
    };
    if let Some(m) = meeting().as_ref() {
        let _ = m.tx.try_send(Out::Text(frame.to_string()));
    }
    Ok(())
}

pub fn note(kind: &str, text: &str, label: &str) {
    let _ = meeting_note(kind.to_string(), text.to_string(), label.to_string());
}

/// Ends the meeting: system audio off at once, the stop frame leaves, and the socket gets time to return `end`
/// (the server files the transcript first).
#[tauri::command]
pub fn meeting_stop() {
    let mut g = meeting();
    if let Some(m) = g.as_mut() {
        if let Some(s) = m.sys.take() {
            s.stop();
        }
        let stop = Out::Text(serde_json::json!({ "type": "stop" }).to_string());
        if let Some(p) = m.local.clone() {
            // what is still being transcribed is sent first; only then does the server get `stop`
            let tx = m.tx.clone();
            tauri::async_runtime::spawn(async move {
                let _ = tauri::async_runtime::spawn_blocking(move || p.finish(Duration::from_secs(30))).await;
                let _ = tx.send(stop).await;
            });
        } else {
            let _ = m.tx.try_send(stop);
        }
        let abort = m.abort.clone();
        // The server drains and files the transcript, then writes the final report (minutes for a long meeting on a small local model; the server gives up at 930 s); a hung socket must not outlive that.
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_secs(960)).await;
            abort.abort();
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frames_carry_their_channel() {
        assert_eq!(framed(CH_MIC, &[1, 2]), vec![0, 1, 2]);
        assert_eq!(framed(CH_SYSTEM, &[9]), vec![1, 9]);
    }

    #[test]
    fn system_frame_is_about_80ms_of_16k_mono() {
        assert_eq!(SYS_FRAME_BYTES, 2560);
    }
}

/// The user picked the meeting language (`auto` = detect). Saved for the next meetings; applied to the one running, if any:
/// the local transcriber and the server (transcription hint, cards and report) both follow.
#[tauri::command]
pub fn meeting_language(core: State<'_, Arc<Core>>, lang: String) -> Result<String, String> {
    let code = if lang.trim().eq_ignore_ascii_case("auto") { "auto".to_string() } else { crate::localstt::lang::normalize(&lang).ok_or("bad_language")? };
    core.update_settings(|s| s.meeting_language = code.clone());
    if let Some(m) = meeting().as_ref() {
        if let Some(l) = &m.lang {
            l.set(&code);
        }
        let _ = m.tx.try_send(Out::Text(serde_json::json!({ "type": "language", "lang": code }).to_string()));
    }
    Ok(code)
}
