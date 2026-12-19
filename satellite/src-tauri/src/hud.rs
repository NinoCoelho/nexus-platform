// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Desktop-control HUD: an always-visible bar while there is an active session, with a
//! Stop button. It is EXCLUDED from screen captures (the model does not see its own bar) and the global
//! shortcut `Ctrl+Alt+Shift+Esc` does the same as the button.
//!
//! Why not "double Esc": registering Esc globally would steal the key from every app and
//! clash with the agent's own `key escape`.

use crate::core::{Core, UiEvent};
use crate::tools::desktop;
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const LABEL: &str = "hud";
const W: f64 = 540.0;
const H: f64 = 42.0;

/// Stops everything now: locks the actions, ends the session and updates tray/HUD.
pub fn stop(app: &AppHandle, core: &Arc<Core>) {
    crate::info!("desktop: stop requested by the user");
    desktop::halt();
    core.emit(UiEvent::Status);
    sync(app);
}

pub fn resume(app: &AppHandle, core: &Arc<Core>) {
    desktop::resume();
    core.emit(UiEvent::Status);
    sync(app);
}

/// Creates/closes the bar according to the session state.
pub fn sync(app: &AppHandle) {
    let want = desktop::session_active() && !desktop::is_halted();
    match (want, app.get_webview_window(LABEL)) {
        (true, None) => create(app),
        (false, Some(w)) => {
            // destroy, not close: does not depend on any CloseRequested handler.
            let _ = w.destroy();
        }
        _ => {}
    }
}

/// Watches the session clock (it expires on its own) and keeps the bar up to date.
pub fn watch(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_millis(500)).await;
            sync(&app);
            // Away mode expires on its own: tells the gateway when the state changes.
            if let Some(core) = app.try_state::<std::sync::Arc<crate::core::Core>>() {
                core.sync_away(false);
            }
        }
    });
}

fn create(app: &AppHandle) {
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| ((m.size().width as f64 / m.scale_factor()) - W) / 2.0)
        .unwrap_or(100.0)
        .max(0.0);
    let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("hud.html".into()))
        .title("Nexus")
        .inner_size(W, H)
        .position(x, 6.0)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        // The bar never takes focus: without this the 1st click (which would only activate the app) is swallowed and the
        // Stop button looks dead.
        .accept_first_mouse(true)
        .shadow(true)
        .visible_on_all_workspaces(true)
        .build();
    match built {
        Ok(win) => {
            // Outside any capture: without this the model would see (and could click) the bar itself.
            let w2 = win.clone();
            let _ = app.run_on_main_thread(move || exclude_from_capture(&w2));
        }
        Err(e) => crate::warn!("desktop HUD could not be created: {e}"),
    }
}

#[cfg(target_os = "macos")]
pub(crate) fn exclude_from_capture(win: &WebviewWindow) {
    use objc2_app_kit::{NSWindow, NSWindowSharingType};
    if let Ok(p) = win.ns_window() {
        // SAFETY: valid NSWindow pointer, and we are on the main thread (run_on_main_thread).
        unsafe { (*(p as *const NSWindow)).setSharingType(NSWindowSharingType::None) };
    }
}

#[cfg(target_os = "windows")]
pub(crate) fn exclude_from_capture(win: &WebviewWindow) {
    const WDA_EXCLUDEFROMCAPTURE: u32 = 0x11;
    if let Ok(h) = win.hwnd() {
        // SAFETY: valid HWND belonging to this window.
        unsafe {
            windows_sys::Win32::UI::WindowsAndMessaging::SetWindowDisplayAffinity(h.0 as _, WDA_EXCLUDEFROMCAPTURE);
        }
    }
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn exclude_from_capture(_win: &WebviewWindow) {}
