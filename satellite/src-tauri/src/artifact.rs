// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Meeting notes (the support material the assistant writes into `meetings/<id>/artifacts/`) open in a window of
//! their own, one per note, so the user can leave several open next to the meeting like sticky notes.
//! Rust fetches the file (it holds the credentials) and hands it to the page by window label.

use std::collections::hash_map::DefaultHasher;
use std::collections::HashMap;
use std::hash::{Hash, Hasher};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

use tauri::{AppHandle, Emitter, Manager, State, WebviewUrl, WebviewWindowBuilder};

static NOTES: OnceLock<Mutex<HashMap<String, (String, String)>>> = OnceLock::new();

fn notes() -> std::sync::MutexGuard<'static, HashMap<String, (String, String)>> {
    NOTES.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner())
}

/// Only what the meeting wrote: a markdown file under `meetings/`, no `..`, no absolute path.
pub fn valid_path(p: &str) -> bool {
    p.starts_with("meetings/")
        && p.ends_with(".md")
        && p.len() <= 200
        && !p.contains("..")
        && !p.contains('\\')
        && !p.chars().any(|c| c.is_control())
}

/// What the user may delete from the note window: the support drafts and the final report of a meeting
/// (`meetings/<id>/artifacts/<name>.md`, `meetings/<id>/note.md`). Never the transcript or the template.
pub fn deletable(p: &str) -> bool {
    if !valid_path(p) {
        return false;
    }
    let parts: Vec<&str> = p.split('/').collect();
    match parts.as_slice() {
        ["meetings", id, "note.md"] => !id.is_empty(),
        ["meetings", id, "artifacts", name] => !id.is_empty() && !name.is_empty(),
        _ => false,
    }
}

pub fn label_for(path: &str) -> String {
    let mut h = DefaultHasher::new();
    path.hash(&mut h);
    format!("note-{:016x}", h.finish())
}

#[tauri::command]
pub async fn artifact_open(app: AppHandle, core: State<'_, Arc<crate::core::Core>>, path: String) -> Result<(), String> {
    if !valid_path(&path) {
        return Err("bad_path".into());
    }
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = reqwest::Url::parse_with_params(&format!("{server}/api/vault/raw"), [("path", path.as_str())]).map_err(|e| e.to_string())?;
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.get(url.clone()).bearer_auth(t).timeout(Duration::from_secs(15))).await?;
    if !r.status().is_success() {
        return Err(format!("http {}", r.status().as_u16()));
    }
    let content = r.text().await.map_err(|e| e.to_string())?;
    let label = label_for(&path);
    notes().insert(label.clone(), (path, content));
    if let Some(w) = app.get_webview_window(&label) {
        // already open: show the fresh content and bring it forward
        let _ = w.eval("location.reload()");
        let _ = w.unminimize();
        let _ = w.set_focus();
        return Ok(());
    }
    let n = app.webview_windows().keys().filter(|k| k.starts_with("note-")).count() as f64;
    let (x, y) = (80.0 + 28.0 * (n % 8.0), 90.0 + 28.0 * (n % 8.0)); // each new note lands a little lower/right: they stack
    WebviewWindowBuilder::new(&app, &label, WebviewUrl::App("artifact.html".into()))
        .title("Nexus")
        .inner_size(560.0, 680.0)
        .min_inner_size(320.0, 240.0)
        .position(x, y)
        .resizable(true)
        .build()
        .map_err(|e| e.to_string())?;
    Ok(())
}

/// The report template is the one note the user may rewrite from its window (it is their meta prompt).
pub const TEMPLATE: &str = "meetings/report-template.md";

#[tauri::command]
pub async fn artifact_save(app: AppHandle, core: State<'_, Arc<crate::core::Core>>, path: String, content: String) -> Result<(), String> {
    if path != TEMPLATE || content.len() > 60_000 {
        return Err("not_editable".into());
    }
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = format!("{server}/api/vault/file");
    let body = serde_json::json!({ "path": path, "content": content });
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.put(url.clone()).bearer_auth(t).json(&body).timeout(Duration::from_secs(15))).await?;
    if !r.status().is_success() {
        return Err(format!("http {}", r.status().as_u16()));
    }
    let label = label_for(&path);
    notes().insert(label, (path, content));
    let _ = app; // (kept for symmetry with artifact_open)
    Ok(())
}

/// Boards (with lanes) and calendars an action item can go to: `{boards:[{path,title,lanes}], calendars:[{path,title}]}`.
#[tauri::command]
pub async fn meeting_targets(core: State<'_, Arc<crate::core::Core>>) -> Result<serde_json::Value, String> {
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = format!("{server}/api/meetings/targets");
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.get(url.clone()).bearer_auth(t).timeout(Duration::from_secs(15))).await?;
    if !r.status().is_success() {
        return Err(format!("http {}", r.status().as_u16()));
    }
    r.json().await.map_err(|e| e.to_string())
}

/// The meeting profiles in the user's vault (`meetings/_profiles/*.md`): `{profiles: [{id, name, refs, template}]}`.
#[tauri::command]
pub async fn meeting_profiles(core: State<'_, Arc<crate::core::Core>>) -> Result<serde_json::Value, String> {
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = format!("{server}/api/meetings/profiles");
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.get(url.clone()).bearer_auth(t).timeout(Duration::from_secs(10))).await?;
    if !r.status().is_success() {
        return Err(format!("http {}", r.status().as_u16()));
    }
    r.json().await.map_err(|e| e.to_string())
}

/// Creates the chosen items as cards / all-day events. Nothing is sent without a destination.
#[tauri::command]
pub async fn meeting_send_actions(
    core: State<'_, Arc<crate::core::Core>>,
    meeting_id: String,
    items: serde_json::Value,
    board: Option<String>,
    lane: Option<String>,
    calendar: Option<String>,
) -> Result<serde_json::Value, String> {
    if board.is_none() && calendar.is_none() {
        return Err("no_destination".into());
    }
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = format!("{server}/api/meetings/actions");
    let body = serde_json::json!({ "meeting_id": meeting_id, "items": items, "board": board, "lane": lane, "calendar": calendar });
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.post(url.clone()).bearer_auth(t).json(&body).timeout(Duration::from_secs(30))).await?;
    if !r.status().is_success() {
        return Err(format!("http {}", r.status().as_u16()));
    }
    r.json().await.map_err(|e| e.to_string())
}

/// The ✗ in a note window: removes the document from the vault, closes its window and tells the chat.
#[tauri::command]
pub async fn artifact_delete(app: AppHandle, core: State<'_, Arc<crate::core::Core>>, path: String) -> Result<(), String> {
    if !deletable(&path) {
        return Err("not_deletable".into());
    }
    let core = core.inner().clone();
    let server = crate::pointchat::server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = reqwest::Url::parse_with_params(&format!("{server}/api/vault/file"), [("path", path.as_str())]).map_err(|e| e.to_string())?;
    let r = crate::pointchat::send_authed(&core, &server, &mut token, |t| client.delete(url.clone()).bearer_auth(t).timeout(Duration::from_secs(15))).await?;
    if !r.status().is_success() && r.status().as_u16() != 404 {
        return Err(format!("http {}", r.status().as_u16()));
    }
    let label = label_for(&path);
    notes().remove(&label);
    let _ = app.emit("note-deleted", serde_json::json!({ "path": path }));
    if let Some(w) = app.get_webview_window(&label) {
        let _ = w.close();
    }
    Ok(())
}

#[tauri::command]
pub fn artifact_content(label: String) -> Result<serde_json::Value, String> {
    notes().get(&label).map(|(p, c)| serde_json::json!({ "path": p, "content": c })).ok_or_else(|| "gone".into())
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_drafts_and_the_report_are_deletable() {
        use super::deletable;
        assert!(deletable("meetings/2026-12-21-1000/artifacts/glossario-120.md"));
        assert!(deletable("meetings/2026-12-21-1000/note.md"));
        assert!(!deletable("meetings/2026-12-21-1000/transcript.md"));
        assert!(!deletable("meetings/report-template.md"));
        assert!(!deletable("meetings/x/artifacts/../transcript.md"));
        assert!(!deletable("notes/a.md"));
    }

    use super::*;

    #[test]
    fn only_meeting_markdown_is_openable() {
        assert!(valid_path("meetings/2026-12-21-0919/artifacts/glossary-38.md"));
        for bad in ["credentials/x.md", "meetings/../secret.md", "/meetings/a.md", "meetings/a.txt", "meetings\\a.md", "meetings/a\n.md"] {
            assert!(!valid_path(bad), "{bad}");
        }
    }

    #[test]
    fn same_note_same_window() {
        assert_eq!(label_for("meetings/a/b.md"), label_for("meetings/a/b.md"));
        assert_ne!(label_for("meetings/a/b.md"), label_for("meetings/a/c.md"));
        assert!(label_for("x").starts_with("note-"));
    }
}
