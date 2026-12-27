// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! The cards in the top-right corner, and the commands behind their buttons.
//!
//! The window never takes focus and is left out of screen captures; while an agent controls this
//! computer the cards lose their answer buttons (and the command refuses), so it cannot approve
//! its own request.

use crate::core::{Core, UiEvent};
use crate::notices::{Item, Screen, SUMMARY_ID};
use crate::tools::desktop;
use serde_json::json;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, LogicalSize, Manager, State, WebviewUrl, WebviewWindowBuilder};

const LABEL: &str = "notices";
const W: f64 = 360.0;

type Cx<'a> = State<'a, Arc<Core>>;

fn can_answer() -> bool {
    !desktop::session_active() || desktop::is_halted()
}

fn screen(core: &Core) -> Option<Screen> {
    let prefs = core.settings().notices;
    let board = core.notices.lock().ok()?;
    Some(board.screen(&prefs, core.lang(), can_answer()))
}

/// Creates or closes the card window according to what there is to show.
pub fn sync(app: &AppHandle, core: &Arc<Core>) {
    let want = screen(core).is_some_and(|s| !s.cards.is_empty());
    match (want, app.get_webview_window(LABEL)) {
        (true, None) => create(app),
        (false, Some(w)) => {
            let _ = w.destroy();
        }
        _ => {}
    }
}

/// Takes cards off the screen when their time is up.
pub fn watch(app: AppHandle, core: Arc<Core>) {
    tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(1)).await;
            let epoch = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);
            let changed = core.notices.lock().is_ok_and(|mut b| b.expire(Instant::now(), epoch));
            if changed {
                core.emit(UiEvent::Notices);
                core.emit(UiEvent::Status);
            }
            sync(&app, &core);
        }
    });
}

fn create(app: &AppHandle) {
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| (m.size().width as f64 / m.scale_factor()) - W - 12.0)
        .unwrap_or(100.0)
        .max(0.0);
    let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("notices.html".into()))
        .title("Nexus")
        .inner_size(W, 120.0)
        .position(x, 38.0)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        .accept_first_mouse(true)
        .shadow(true)
        .visible_on_all_workspaces(true)
        .build();
    match built {
        Ok(win) => {
            let w2 = win.clone();
            let _ = app.run_on_main_thread(move || crate::hud::exclude_from_capture(&w2));
        }
        Err(e) => crate::warn!("notice window could not be created: {e}"),
    }
}

fn open_url(url: &str) {
    let mut cmd = if cfg!(target_os = "macos") {
        std::process::Command::new("open")
    } else if cfg!(target_os = "windows") {
        let mut c = std::process::Command::new("rundll32");
        c.arg("url.dll,FileProtocolHandler");
        c
    } else {
        std::process::Command::new("xdg-open")
    };
    if let Err(e) = cmd.arg(url).spawn() {
        crate::warn!("could not open the chat: {e}");
    }
}

/// Standalone app: the chat opens in the Nexus window; elsewhere, in the browser.
async fn open_link(app: &AppHandle, link: String) {
    #[cfg(feature = "standalone")]
    {
        let gw = app.state::<Arc<crate::local_gateway::Gateway>>().inner().clone();
        let fragment = link.split_once('#').map(|(_, f)| f.to_string());
        match crate::nexus_window::open_at(app, &gw, fragment.as_deref()).await {
            Ok(()) => return,
            Err(e) => crate::warn!("could not open the Nexus window: {e}"),
        }
    }
    let _ = app;
    open_url(&link);
}

async fn post(core: &Arc<Core>, path: &str, body: serde_json::Value) -> Result<(), String> {
    let server = crate::pointchat::server_of(core)?;
    let mut token = crate::auth::access_token(core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = crate::pointchat::http()?;
    let url = format!("{server}{path}");
    let r = crate::pointchat::send_authed(core, &server, &mut token, |t| {
        client.post(&url).bearer_auth(t).json(&body).timeout(Duration::from_secs(30))
    })
    .await?;
    if r.status().is_success() {
        Ok(())
    } else {
        Err(format!("HTTP {}", r.status().as_u16()))
    }
}

#[tauri::command]
pub fn notice_screen(core: Cx) -> Option<Screen> {
    screen(&core)
}

#[tauri::command]
pub fn notice_list(core: Cx) -> Vec<Item> {
    core.notices.lock().map(|b| b.list()).unwrap_or_default()
}

#[tauri::command]
pub async fn notice_open(app: AppHandle, core: Cx<'_>, id: i64) -> Result<(), String> {
    let core = core.inner().clone();
    if id == SUMMARY_ID {
        core.with_notices(|b, _| b.dismiss(id));
        crate::panel::show_view(&app, "notices");
        return Ok(());
    }
    let item = core.notices.lock().ok().and_then(|b| b.get(id)).ok_or("gone")?;
    let server = crate::pointchat::server_of(&core)?;
    core.with_notices(|b, _| b.dismiss(id));
    open_link(&app, item.link(&server)).await;
    // A chat marks its own notices read; anything else is read by opening it here.
    if !item.has_chat() {
        post(&core, "/api/inbox/read", json!({"ids": [id]})).await?;
    }
    Ok(())
}

#[tauri::command]
pub fn notice_dismiss(core: Cx, id: i64) {
    core.with_notices(|b, _| b.dismiss(id));
}

#[tauri::command]
pub async fn notice_answer(core: Cx<'_>, id: i64, answer: String) -> Result<(), String> {
    if !can_answer() {
        return Err("desktop_control_active".into());
    }
    let core = core.inner().clone();
    let item = core.notices.lock().ok().and_then(|b| b.get(id)).ok_or("gone")?;
    let (path, body) = item.answer_request(&answer).ok_or("not_offered")?;
    post(&core, &path, body).await?;
    core.with_notices(|b, _| b.dismiss(id));
    Ok(())
}

#[tauri::command]
pub async fn notice_read_all(core: Cx<'_>) -> Result<(), String> {
    post(&core.inner().clone(), "/api/inbox/read", json!({})).await
}

#[tauri::command]
pub fn notice_resize(app: AppHandle, height: f64) {
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.set_size(LogicalSize::new(W, height.clamp(40.0, 700.0)));
    }
}

#[tauri::command]
pub fn set_notice(core: Cx, kind: String, enabled: bool) -> bool {
    let mut known = false;
    core.update_settings(|s| known = s.notices.set(&kind, enabled));
    core.emit(UiEvent::Notices);
    known
}
