// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Ghost cursor: one transparent, click-through window per monitor, drawing each bot's pointer
//! (own color and name) that moves along with the real pointer.
//!
//! - Never captures nor receives the mouse: `set_ignore_cursor_events(true)` and capture exclusion
//!   (the model does not see the ghosts and does not click them).
//! - Exists only while there is an active, non-stopped session; goes away via `destroy()` (same lesson as the HUD).
//! - Rust only signals "moved/clicked/typed"; the animation is done by the page.

use crate::tools::desktop::{self, CursorEvt};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};

const PREFIX: &str = "cursor-";

fn labels(app: &AppHandle) -> Vec<String> {
    app.webview_windows().keys().filter(|l| l.starts_with(PREFIX)).cloned().collect()
}

/// Creates/closes the windows according to the session state. Called by the 500 ms watcher.
pub fn sync(app: &AppHandle) {
    let want = desktop::session_active() && !desktop::is_halted();
    let have = labels(app);
    if !want {
        for l in have {
            if let Some(w) = app.get_webview_window(&l) {
                let _ = w.destroy();
            }
        }
        return;
    }
    if have.is_empty() {
        create_all(app);
    }
}

fn create_all(app: &AppHandle) {
    let Ok(mons) = app.available_monitors() else { return };
    for (i, m) in mons.iter().enumerate() {
        let sf = m.scale_factor().max(0.1);
        let (pos, size) = (m.position(), m.size());
        // `enigo` coordinate space: points (logical) on macOS, physical pixels on Windows.
        let k = if cfg!(target_os = "macos") { sf } else { 1.0 };
        let (ox, oy) = (pos.x as f64 / k, pos.y as f64 / k);
        // CSS pixels per enigo unit: 1 on macOS; 1/scale on Windows.
        let css_per_unit = if cfg!(target_os = "macos") { 1.0 } else { 1.0 / sf };
        let url = format!("cursor.html?ox={ox}&oy={oy}&k={css_per_unit}");
        let built = WebviewWindowBuilder::new(app, format!("{PREFIX}{i}"), WebviewUrl::App(url.into()))
            .title("Nexus cursor")
            .position(pos.x as f64 / sf, pos.y as f64 / sf)
            .inner_size(size.width as f64 / sf, size.height as f64 / sf)
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .resizable(false)
            .always_on_top(true)
            .skip_taskbar(true)
            .focused(false)
            .visible_on_all_workspaces(true)
            .build();
        match built {
            Ok(w) => {
                let _ = w.set_ignore_cursor_events(true);
                let w2 = w.clone();
                let _ = app.run_on_main_thread(move || crate::hud::exclude_from_capture(&w2));
            }
            Err(e) => crate::warn!("desktop cursor window could not be created: {e}"),
        }
    }
}

/// Forwards a desktop event to the cursor windows.
pub fn dispatch(app: &AppHandle, ev: &CursorEvt) {
    let _ = app.emit("desktop-cursor", ev);
}

/// Wires up the desktop → windows channel and the watcher.
pub fn install(app: &AppHandle) {
    let a = app.clone();
    desktop::set_cursor_sink(move |ev| dispatch(&a, ev));
    let a = app.clone();
    tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_millis(500)).await;
            sync(&a);
        }
    });
}
