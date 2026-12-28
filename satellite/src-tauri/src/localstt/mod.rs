// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Local transcription of the meeting mode: the satellite segments the audio and runs Whisper on this machine and
//! sends the server only text (`utterance` frames), so the audio never leaves the computer. Without a model (or when
//! it fails to load) the meeting falls back to sending audio, as before.

pub mod engine;
pub mod lang;
pub mod models;
pub mod pipeline;
pub mod prompt;
pub mod vad;

use crate::core::Core;
use crate::voice::json_event;
use serde::Serialize;
use std::sync::Arc;
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::State;

#[derive(Serialize)]
pub struct ModelView {
    id: &'static str,
    size: u64,
    installed: bool,
}

#[derive(Serialize)]
pub struct SttStatus {
    /// "Transcribe on this computer" is switched on.
    enabled: bool,
    /// The model for this machine.
    model: ModelView,
}

fn view(core: &Core) -> SttStatus {
    let m = models::find(models::default_id()).expect("default model");
    SttStatus {
        enabled: core.settings().local_stt,
        model: ModelView { id: m.id, size: m.size, installed: models::installed(&core.data_dir, m) },
    }
}

#[tauri::command]
pub fn stt_status(core: State<'_, Arc<Core>>) -> SttStatus {
    view(&core)
}

/// Turns local transcription on or off (it only takes effect with the model installed).
#[tauri::command]
pub fn stt_enable(core: State<'_, Arc<Core>>, enabled: bool) -> SttStatus {
    core.update_settings(|s| s.local_stt = enabled);
    view(&core)
}

/// Downloads the model of this machine. `events` gets `{type:"progress",done,total}` then `{type:"done"}` or `{type:"error",text}`.
#[tauri::command]
pub async fn stt_download(core: State<'_, Arc<Core>>, events: Channel<InvokeResponseBody>) -> Result<(), String> {
    let m = models::find(models::default_id()).ok_or("no_model")?;
    let dir = core.data_dir.clone();
    let ev = events.clone();
    let r = models::download(&dir, m, move |done, total| {
        let _ = ev.send(json_event("progress", serde_json::json!({ "done": done, "total": total })));
    })
    .await;
    match &r {
        Ok(()) => {
            let _ = events.send(json_event("done", serde_json::json!({})));
        }
        Err(e) => {
            let _ = events.send(json_event("error", serde_json::json!({ "text": e })));
        }
    }
    r
}

/// First meeting of the standalone app without the model: fetch it for the next one (this one transcribes on the
/// server). `download` itself refuses a second one at a time; a failure only means trying again next meeting.
pub fn download_in_background(dir: std::path::PathBuf) {
    let Some(m) = models::find(models::default_id()) else { return };
    tauri::async_runtime::spawn(async move {
        if let Err(e) = models::download(&dir, m, |_, _| {}).await {
            crate::warn!("meeting: background model download failed: {e}");
        }
    });
}

#[tauri::command]
pub fn stt_remove(core: State<'_, Arc<Core>>) -> SttStatus {
    if let Some(m) = models::find(models::default_id()) {
        models::remove(&core.data_dir, m);
    }
    view(&core)
}

/// The local transcriber for a meeting, or why there is none (the meeting then sends audio to the server).
pub fn load(core: &Core, lang: Arc<lang::LangCtl>, on_lang: Arc<dyn Fn(String) + Send + Sync>, vocab: prompt::Vocab) -> Result<pipeline::Transcribe, String> {
    if !core.settings().local_stt {
        return Err("off".into());
    }
    let m = models::find(models::default_id()).ok_or("no_model")?;
    if !models::installed(&core.data_dir, m) {
        return Err("model_missing".into());
    }
    engine::Engine::load(&models::path(&core.data_dir, m))?.transcriber(lang, on_lang, vocab)
}
