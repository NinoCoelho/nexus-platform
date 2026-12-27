// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Tray popover: clicking the tray icon opens a small frameless window under the icon with the
//! app UI (`index.html`: Chat first, then Status / Pending / Activity / Settings). It is the only
//! window of the satellite and hides when it loses focus, like a menu (unless a confirmation is pending).

use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

pub const LABEL: &str = crate::pointchat::PANEL;
/// The popover is the whole UI (chat + tabs): one size.
const SIZE: (f64, f64) = (660.0, 660.0);

#[derive(Clone, Copy)]
struct Anchor {
    /// Tray icon rectangle, physical pixels.
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

static ANCHOR: Mutex<Option<Anchor>> = Mutex::new(None);
/// When the panel was last hidden by losing focus: a tray click right after must not reopen it.
static BLURRED_AT: Mutex<Option<Instant>> = Mutex::new(None);

/// Confirmations pending: the popover must not hide when it loses focus.
/// Focus loss before this instant is ignored: the overlays closing right before the popover opens
/// (selection) steal and return focus, which used to hide the popover the moment it appeared.
static GRACE_UNTIL: Mutex<Option<Instant>> = Mutex::new(None);

static PINNED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The same window, turned into a normal resizable one (the "maximized" chat). One WebView means one
/// conversation and one voice call: nothing to keep in sync between a popover and a second window.
static EXPANDED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
const EXPANDED_DEFAULT: (f64, f64) = (980.0, 720.0);
const EXPANDED_MIN: (f64, f64) = (460.0, 420.0);

pub fn expanded() -> bool {
    EXPANDED.load(std::sync::atomic::Ordering::SeqCst)
}

fn size_file() -> std::path::PathBuf {
    crate::config::default_data_dir().join("chat_window_size")
}

/// `WxH` in logical pixels; anything outside a sane range falls back to the default.
fn parse_size(t: &str) -> Option<(f64, f64)> {
    let (w, h) = t.trim().split_once('x')?;
    let (w, h) = (w.parse::<f64>().ok()?, h.parse::<f64>().ok()?);
    ((EXPANDED_MIN.0..=8000.0).contains(&w) && (EXPANDED_MIN.1..=8000.0).contains(&h)).then_some((w, h))
}

pub fn set_pinned(on: bool) {
    PINNED.store(on, std::sync::atomic::Ordering::SeqCst);
}

/// Pure placement: top-left (physical px) of a `w`×`h` window next to `a`, inside the monitor
/// `(mx, my, mw, mh)`. Under the icon when the icon is in the upper half (macOS menu bar), above
/// it otherwise (Windows taskbar).
fn place(a: Anchor, win: (f64, f64), mon: (f64, f64, f64, f64), gap: f64) -> (f64, f64) {
    let (mx, my, mw, mh) = mon;
    let cx = a.x + a.w / 2.0;
    let x = (cx - win.0 / 2.0).clamp(mx + gap, (mx + mw - win.0 - gap).max(mx + gap));
    let below = a.y + a.h / 2.0 < my + mh / 2.0;
    let y = if below { a.y + a.h + gap } else { a.y - win.1 - gap };
    (x, y.clamp(my, (my + mh - win.1).max(my)))
}

fn position(app: &AppHandle, w: &WebviewWindow) {
    // No tray click yet (opened from the hotkey): top-right corner of the primary monitor, where the tray lives.
    let anchor = *ANCHOR.lock().unwrap_or_else(|e| e.into_inner());
    let a = anchor.or_else(|| {
        let m = app.primary_monitor().ok().flatten()?;
        let (p, s) = (m.position(), m.size());
        Some(Anchor { x: p.x as f64 + s.width as f64 - 60.0 * m.scale_factor(), y: p.y as f64, w: 24.0, h: 24.0 * m.scale_factor() })
    });
    let Some(a) = a else { return };
    let mon = app
        .available_monitors()
        .ok()
        .and_then(|ms| {
            ms.into_iter().find(|m| {
                let (p, s) = (m.position(), m.size());
                let (cx, cy) = (a.x + a.w / 2.0, a.y + a.h / 2.0);
                cx >= p.x as f64 && cy >= p.y as f64 && cx < (p.x + s.width as i32) as f64 && cy < (p.y + s.height as i32) as f64
            })
        })
        .or_else(|| app.primary_monitor().ok().flatten());
    let Some(m) = mon else { return };
    let sf = m.scale_factor().max(0.1);
    let (p, s) = (m.position(), m.size());
    let (ww, hh) = SIZE;
    let (x, y) = place(a, (ww * sf, hh * sf), (p.x as f64, p.y as f64, s.width as f64, s.height as f64), 6.0 * sf);
    let _ = w.set_position(PhysicalPosition::new(x.round(), y.round()));
}

pub fn set_anchor(rect: &tauri::Rect, sf: f64) {
    let (pos, size) = (rect.position.to_physical::<f64>(sf), rect.size.to_physical::<f64>(sf));
    *ANCHOR.lock().unwrap_or_else(|e| e.into_inner()) = Some(Anchor { x: pos.x, y: pos.y, w: size.width, h: size.height });
}

fn create(app: &AppHandle, view: Option<&str>) -> Option<WebviewWindow> {
    let (w, h) = SIZE;
    let url = match view {
        Some(v) => format!("index.html?view={v}"),
        None => "index.html".to_string(),
    };
    match WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App(url.into()))
        .title("Nexus")
        .inner_size(w, h)
        .decorations(false)
        .resizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .shadow(true)
        .visible(false)
        .accept_first_mouse(true)
        .visible_on_all_workspaces(true)
        .build()
    {
        Ok(win) => {
            let w2 = win.clone();
            let _ = app.run_on_main_thread(move || crate::hud::exclude_from_capture(&w2));
            Some(win)
        }
        Err(e) => {
            crate::warn!("tray panel could not be created: {e}");
            None
        }
    }
}

/// Tray click: opens the panel under the icon, or hides it if it is open.
pub fn toggle(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(LABEL) {
        if w.is_visible().unwrap_or(false) && !dialog_open() {
            let _ = w.hide();
            return;
        }
        if BLURRED_AT.lock().unwrap_or_else(|e| e.into_inner()).is_some_and(|t| t.elapsed() < Duration::from_millis(300)) {
            return; // this very click just made it lose focus
        }
    }
    show(app);
}

pub fn is_visible(app: &AppHandle) -> bool {
    app.get_webview_window(LABEL).is_some_and(|w| w.is_visible().unwrap_or(false))
}

pub fn show(app: &AppHandle) {
    reveal(app, None);
}

/// Shows the popover after a selection: ignores focus loss for a moment and takes focus again once the
/// overlays are gone.
pub fn show_after_pick(app: &AppHandle) {
    *GRACE_UNTIL.lock().unwrap_or_else(|e| e.into_inner()) = Some(Instant::now() + Duration::from_millis(1500));
    show(app);
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(Duration::from_millis(400)).await;
        if let Some(w) = app.get_webview_window(LABEL) {
            let _ = w.show();
            let _ = w.set_focus();
        }
    });
}

/// Shows the popover on a given tab (`"chat"`, `"confirm"`, …).
pub fn show_view(app: &AppHandle, view: &str) {
    reveal(app, Some(view));
}

fn reveal(app: &AppHandle, view: Option<&str>) {
    let Some(w) = app.get_webview_window(LABEL).or_else(|| create(app, view)) else { return };
    crate::dock::hide(app);
    if !expanded() {
        position(app, &w);
    }
    let _ = w.show();
    let _ = w.set_focus();
    if let Some(v) = view {
        // an already-loaded page switches tab; a page being created reads `?view=`
        let _ = app.emit_to(LABEL, "panel-view", v);
    }
}

/// Esc in the UI.
#[tauri::command]
pub fn panel_hide(app: AppHandle) {
    hide(&app);
}

pub fn hide(app: &AppHandle) {
    if dialog_open() {
        return;
    }
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.hide();
    }
}

/// A system dialog attached to the panel is open. The dialog takes the focus, and hiding the panel
/// would take the dialog away with it.
static DIALOG: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

pub struct DialogGuard(());

/// Keeps the panel on screen until dropped. `None` = a dialog is already open.
pub fn hold_for_dialog() -> Option<DialogGuard> {
    // `then`, not `then_some`: a guard built and dropped on refusal would release the open dialog
    (!DIALOG.swap(true, std::sync::atomic::Ordering::SeqCst)).then(|| DialogGuard(()))
}

fn dialog_open() -> bool {
    DIALOG.load(std::sync::atomic::Ordering::SeqCst)
}

impl Drop for DialogGuard {
    fn drop(&mut self) {
        // the focus is still travelling back from the dialog to the panel
        *GRACE_UNTIL.lock().unwrap_or_else(|e| e.into_inner()) = Some(Instant::now() + Duration::from_millis(500));
        DIALOG.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

/// Called for `Focused(false)` on the panel window: acts like a menu and goes away.
pub fn on_blur(app: &AppHandle) {
    // A maximized chat is a normal window: it keeps its place when another app takes focus.
    if PINNED.load(std::sync::atomic::Ordering::SeqCst) || expanded() || dialog_open() {
        return;
    }
    if GRACE_UNTIL.lock().unwrap_or_else(|e| e.into_inner()).is_some_and(|t| Instant::now() < t) {
        crate::info!("panel: focus loss ignored (just opened by a selection)");
        return;
    }
    if let Some(w) = app.get_webview_window(LABEL) {
        if w.is_visible().unwrap_or(false) {
            *BLURRED_AT.lock().unwrap_or_else(|e| e.into_inner()) = Some(Instant::now());
            let _ = w.hide();
            // Not gone: the chat stays around as a small pill (when the chat view was the one showing).
            crate::dock::show(app);
        }
    }
}

/// macOS: an Accessory (menu-bar) app has no Dock icon, so the expanded window would get lost behind the others.
/// While it is expanded the app is a regular one (Dock icon + Cmd-Tab); back in the popover it is a menu-bar app again.
pub(crate) fn dock_icon(app: &AppHandle, on: bool) {
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(if on { tauri::ActivationPolicy::Regular } else { tauri::ActivationPolicy::Accessory });
    #[cfg(not(target_os = "macos"))]
    let _ = (app, on);
}

/// Maximize / restore. Returns whether the chat is now maximized.
#[tauri::command]
pub fn panel_expand(app: AppHandle, on: bool) -> bool {
    let Some(w) = app.get_webview_window(LABEL) else { return false };
    if on == expanded() {
        return on;
    }
    if on {
        let (ww, hh) = std::fs::read_to_string(size_file()).ok().and_then(|t| parse_size(&t)).unwrap_or(EXPANDED_DEFAULT);
        EXPANDED.store(true, std::sync::atomic::Ordering::SeqCst);
        let _ = w.set_always_on_top(false);
        let _ = w.set_skip_taskbar(false);
        dock_icon(&app, true);
        let _ = w.set_decorations(true);
        let _ = w.set_resizable(true);
        let _ = w.set_min_size(Some(LogicalSize::new(EXPANDED_MIN.0, EXPANDED_MIN.1)));
        let _ = w.set_size(LogicalSize::new(ww, hh));
        let _ = w.center();
        crate::dock::hide(&app);
        let _ = w.show();
        let _ = w.set_focus();
    } else {
        remember_size(&w);
        EXPANDED.store(false, std::sync::atomic::Ordering::SeqCst);
        let _ = w.set_min_size(None::<LogicalSize<f64>>);
        let _ = w.set_resizable(false);
        let _ = w.set_decorations(false);
        let _ = w.set_skip_taskbar(true);
        dock_icon(&app, false);
        let _ = w.set_always_on_top(true);
        let _ = w.set_size(LogicalSize::new(SIZE.0, SIZE.1));
        position(&app, &w);
    }
    let _ = app.emit_to(LABEL, "panel-mode", if on { "window" } else { "popover" });
    on
}

#[tauri::command]
pub fn panel_is_expanded() -> bool {
    expanded()
}

fn remember_size(w: &WebviewWindow) {
    let sf = w.scale_factor().unwrap_or(1.0).max(0.1);
    if let Ok(s) = w.inner_size() {
        let (lw, lh) = (s.width as f64 / sf, s.height as f64 / sf);
        let _ = std::fs::write(size_file(), format!("{}x{}", lw.round(), lh.round()));
    }
}

/// The window's close button: a maximized chat goes back to being the popover, and hides.
pub fn on_close(app: &AppHandle) {
    if expanded() {
        panel_expand(app.clone(), false);
    }
    hide(app);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saved_window_size_is_validated() {
        assert_eq!(parse_size("980x720"), Some((980.0, 720.0)));
        assert_eq!(parse_size(" 1200x800\n"), Some((1200.0, 800.0)));
        assert_eq!(parse_size("10x10"), None);
        assert_eq!(parse_size("99999x800"), None);
        assert_eq!(parse_size("abc"), None);
    }

    #[test]
    fn one_dialog_at_a_time() {
        let first = hold_for_dialog();
        assert!(first.is_some() && dialog_open());
        assert!(hold_for_dialog().is_none());
        assert!(dialog_open(), "a refused request must not release the first");
        drop(first);
        assert!(!dialog_open());
    }

    const A: fn(f64, f64) -> Anchor = |x, y| Anchor { x, y, w: 30.0, h: 24.0 };
    const MON: (f64, f64, f64, f64) = (0.0, 0.0, 2000.0, 1200.0);

    #[test]
    fn menu_bar_icon_opens_below_and_centered() {
        let (x, y) = place(A(1500.0, 0.0), (400.0, 500.0), MON, 6.0);
        assert_eq!(x, 1515.0 - 200.0);
        assert_eq!(y, 30.0);
    }

    #[test]
    fn taskbar_icon_opens_above() {
        let (_, y) = place(A(1500.0, 1176.0), (400.0, 500.0), MON, 6.0);
        assert_eq!(y, 1176.0 - 500.0 - 6.0);
    }

    #[test]
    fn stays_inside_the_monitor_horizontally() {
        let (x, _) = place(A(1990.0, 0.0), (400.0, 500.0), MON, 6.0);
        assert_eq!(x, 2000.0 - 400.0 - 6.0);
        let (x, _) = place(A(0.0, 0.0), (400.0, 500.0), MON, 6.0);
        assert_eq!(x, 6.0);
    }
}
