// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Minimized chat: when the popover loses focus while the chat is open, it does not just vanish. A small
//! always-on-top pill stays on screen with the essentials (mute, stop, point) and reopens the chat on click.
//!
//! The chat page (one WebView, it owns the voice call and the conversation) pushes its state here with
//! `dock_state`; the pill page polls `dock_get` and sends back `dock_action`, which is forwarded to the chat page.

use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};

pub const LABEL: &str = "dock";
const SIZE: (f64, f64) = (330.0, 46.0);

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct DockState {
    /// The chat view is the one showing: only then does losing focus leave the pill behind.
    pub enabled: bool,
    /// idle | connecting | listening | thinking | speaking
    pub phase: String,
    pub muted: bool,
    /// A turn is running (stop = abort it).
    pub busy: bool,
    pub voice: bool,
    pub meeting: bool,
    /// Meeting start, epoch ms (the pill shows the elapsed time).
    pub since: Option<u64>,
}

static STATE: Mutex<Option<DockState>> = Mutex::new(None);

fn state() -> DockState {
    STATE.lock().unwrap_or_else(|e| e.into_inner()).clone().unwrap_or_default()
}

/// What the pill is for right now: nothing to show means no pill (an idle, empty chat just closes).
fn worth_showing(s: &DockState) -> bool {
    s.enabled
}

#[tauri::command]
pub fn dock_state(app: AppHandle, state: DockState) {
    let keep = worth_showing(&state);
    *STATE.lock().unwrap_or_else(|e| e.into_inner()) = Some(state);
    if !keep {
        hide(&app);
    }
}

#[tauri::command]
pub fn dock_get() -> DockState {
    state()
}

/// A pill button: `open` reopens the chat, `point` starts a pick, the rest (`mute`, `stop`, `meeting`) is the
/// chat page's business.
#[tauri::command]
pub fn dock_action(app: AppHandle, name: String) {
    match name.as_str() {
        "open" => crate::panel::show_view(&app, "chat"),
        "point" => {
            if let Err(e) = crate::pointchat::start(&app) {
                crate::warn!("dock: point: {e}");
            }
        }
        "close" => hide(&app),
        other => {
            let _ = app.emit_to(crate::panel::LABEL, "dock-action", other);
        }
    }
}

pub fn visible(app: &AppHandle) -> bool {
    app.get_webview_window(LABEL).is_some_and(|w| w.is_visible().unwrap_or(false))
}

pub fn hide(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.hide();
    }
}

/// Shows the pill (called when the popover loses focus).
pub fn show(app: &AppHandle) {
    if !worth_showing(&state()) {
        return;
    }
    let w = match app.get_webview_window(LABEL) {
        Some(w) => w,
        None => {
            let (w, h) = SIZE;
            let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("dock.html".into()))
                .title("Nexus")
                .inner_size(w, h)
                .resizable(false)
                .decorations(false)
                // The page paints the rounded pill itself; without a transparent window it sits on a square opaque
                // rectangle. A window shadow would be square too on Windows/Linux, so only macOS (which shades the
                // opaque pixels) keeps it.
                .transparent(true)
                .always_on_top(true)
                .skip_taskbar(true)
                .shadow(cfg!(target_os = "macos"))
                .focused(false)
                .visible(false)
                .accept_first_mouse(true)
                .visible_on_all_workspaces(true)
                .build();
            match built {
                Ok(win) => {
                    let w2 = win.clone();
                    let _ = app.run_on_main_thread(move || crate::hud::exclude_from_capture(&w2));
                    place_default(app, &win);
                    win
                }
                Err(e) => {
                    crate::warn!("dock could not be created: {e}");
                    return;
                }
            }
        }
    };
    let _ = w.show();
}

/// Top-right corner of the primary monitor, under the menu bar (where the tray icon lives). Once the user drags
/// the pill it keeps that place for the rest of the session: the window is hidden, never destroyed.
fn place_default(app: &AppHandle, w: &tauri::WebviewWindow) {
    let Some(m) = app.primary_monitor().ok().flatten() else { return };
    let sf = m.scale_factor().max(0.1);
    let (p, s) = (m.position(), m.size());
    let x = p.x as f64 + s.width as f64 - (SIZE.0 + 16.0) * sf;
    let y = p.y as f64 + 40.0 * sf;
    let _ = w.set_position(tauri::PhysicalPosition::new(x.round(), y.round()));
}
