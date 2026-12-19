// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `desktop_observe`/`desktop_act` with the `app` parameter (macOS): acts on an app's window WITHOUT
//! bringing it to the front and WITHOUT touching the user's real mouse/keyboard (AX + per-PID events, see `bg`).
//! Coordinates: pixels of the WINDOW image returned by `desktop_observe {app}`.
use super::bg::{self, Rect};
use super::desktop::{self, Bot};
use super::{ToolError, ToolResult};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

const MAX_EDGE: u32 = 1280;
const MAX_TYPE_CHARS: usize = 2_000;
static BG_LOCK: Mutex<()> = Mutex::new(());

struct Target {
    pid: i32,
    app: String,
    rect: Rect,
}

fn find_window(app: &str) -> Result<(xcap::Window, Target), ToolError> {
    let want = app.trim().to_lowercase();
    if want.is_empty() {
        return Err(ToolError::bad_args("app vazio"));
    }
    let wins = xcap::Window::all().map_err(|e| ToolError::new("permission_denied", e.to_string()))?;
    if std::env::var_os("NEXUS_BG_DEBUG").is_some() {
        for w in &wins {
            eprintln!("[bg] win app={:?} title={:?} {}x{} min={:?}", w.app_name(), w.title(), w.width().unwrap_or(0), w.height().unwrap_or(0), w.is_minimized());
        }
    }
    let mine: Vec<xcap::Window> = wins
        .into_iter()
        .filter(|w| !w.is_minimized().unwrap_or(false))
        .filter(|w| w.app_name().unwrap_or_default().to_lowercase() == want)
        .collect();
    let any = !mine.is_empty();
    let best = mine
        .into_iter()
        .filter(|w| w.width().unwrap_or(0) >= 200 && w.height().unwrap_or(0) >= 100)
        .max_by_key(|w| w.width().unwrap_or(0) as u64 * w.height().unwrap_or(0) as u64)
        .ok_or_else(|| {
            if any {
                // Stage Manager: apps off the stage only show up as thumbnails (~100 px); the real window
                // stays off-screen and cannot be captured faithfully.
                ToolError::new("window_is_thumbnail", format!("the window of \"{app}\" only appears as a thumbnail (Stage Manager or similar). Turn off Stage Manager or leave the app visible on screen"))
            } else {
                ToolError::new("app_not_found", format!("no visible window for app \"{app}\" (open it first; a minimized window does not count)"))
            }
        })?;
    let t = Target {
        pid: best.pid().map_err(|e| ToolError::failed(e.to_string()))? as i32,
        app: best.app_name().unwrap_or_default(),
        rect: Rect {
            x: best.x().unwrap_or(0) as f64,
            y: best.y().unwrap_or(0) as f64,
            w: best.width().unwrap_or(1) as f64,
            h: best.height().unwrap_or(1) as f64,
        },
    };
    Ok((best, t))
}

fn gate(app: &str) -> Result<(), ToolError> {
    if desktop::away_active() && !desktop::app_allowed(app) {
        return Err(ToolError::new("app_not_allowed", format!("\"{app}\" is not in the away-mode allowlist")));
    }
    Ok(())
}

pub fn observe(app: &str) -> ToolResult {
    use base64::Engine;
    use image::{imageops::FilterType, DynamicImage};
    gate(app)?;
    let (w, t) = find_window(app)?;
    gate(&t.app)?;
    let rgba = w.capture_image().map_err(|e| ToolError::new("permission_denied", e.to_string()))?;
    let (iw, ih) = desktop::fit_dims(t.rect.w as u32, t.rect.h as u32, MAX_EDGE);
    let img = DynamicImage::ImageRgba8(rgba).resize_exact(iw, ih, FilterType::Triangle);
    let mut jpeg = Vec::new();
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut jpeg, 70)
        .encode_image(&img.to_rgb8())
        .map_err(|e| ToolError::failed(format!("falha ao codificar JPEG: {e}")))?;
    Ok(json!({
        "background": true,
        "app": t.app,
        "image": {"mime": "image/jpeg", "width": iw, "height": ih, "data_b64": base64::engine::general_purpose::STANDARD.encode(&jpeg)},
        "window": {"width": t.rect.w, "height": t.rect.h},
        "note": "desktop_act {app} coordinates are pixels of THIS image; the app stays in the background",
    }))
}

pub fn act(app: &str, args: &Value, bot: &Bot, cancel: &AtomicBool) -> ToolResult {
    let action = args.get("action").and_then(Value::as_str).unwrap_or("");
    if matches!(action, "drag" | "move") {
        return Err(ToolError::new("unsupported", format!("\"{action}\" does not exist in the background (use click, typing or scrolling)")));
    }
    gate(app)?;
    let (_, t) = find_window(app)?;
    gate(&t.app)?;
    let _g = BG_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    if cancel.load(Ordering::SeqCst) {
        return Err(ToolError::new("cancelled", "cancelado"));
    }
    let num = |k: &str| args.get(k).and_then(Value::as_f64);
    // window image used by `observe`: same deterministic dimensions
    let img = desktop::fit_dims(t.rect.w as u32, t.rect.h as u32, MAX_EDGE);
    let point = || -> Result<(f64, f64), ToolError> {
        let (x, y) = (num("x").ok_or_else(|| ToolError::bad_args("x/y are required"))?, num("y").unwrap_or(-1.0));
        bg::map_window_point(x, y, img, t.rect)
            .ok_or_else(|| ToolError::bad_args(format!("({x},{y}) fora da imagem da janela {}x{}", img.0, img.1)))
    };
    let fail = |e: String| ToolError::new("input_failed", e);
    let mut via = "events";
    match action {
        "click" | "double_click" | "right_click" => {
            let p = point()?;
            desktop::ghost_to(bot, (p.0 as i32, p.1 as i32));
            let ax = match action {
                "click" => "AXPress",
                "right_click" => "AXShowMenu",
                _ => "",
            };
            let done = !ax.is_empty() && bg::ax_action_at(t.pid, p, ax).map_err(fail)?;
            if done {
                via = "ax";
            } else {
                let n = if action == "double_click" { 2 } else { 1 };
                bg::click_events(t.pid, p, action == "right_click", n).map_err(fail)?;
            }
        }
        "scroll" => {
            let p = match args.get("x") {
                Some(_) => point()?,
                None => (t.rect.x + t.rect.w / 2.0, t.rect.y + t.rect.h / 2.0),
            };
            // CG: positive = up; the agent API follows the normal-mode direction (enigo: positive = down)
            let dy = -(num("dy").unwrap_or(0.0).clamp(-50.0, 50.0) as i32);
            let dx = -(num("dx").unwrap_or(0.0).clamp(-50.0, 50.0) as i32);
            bg::scroll(t.pid, p, dy, dx).map_err(fail)?;
        }
        "type" => {
            let text = args.get("text").and_then(Value::as_str).unwrap_or("");
            if text.is_empty() {
                return Err(ToolError::bad_args("text is required"));
            }
            if text.chars().count() > MAX_TYPE_CHARS {
                return Err(ToolError::bad_args(format!("text acima de {MAX_TYPE_CHARS} caracteres")));
            }
            desktop::ghost_typing(bot, ((t.rect.x + t.rect.w / 2.0) as i32, (t.rect.y + t.rect.h / 2.0) as i32));
            bg::type_text(t.pid, text).map_err(fail)?;
        }
        "set_text" => {
            let text = args.get("text").and_then(Value::as_str).unwrap_or("");
            if text.chars().count() > MAX_TYPE_CHARS * 5 {
                return Err(ToolError::bad_args("text grande demais"));
            }
            desktop::ghost_typing(bot, ((t.rect.x + t.rect.w / 2.0) as i32, (t.rect.y + t.rect.h / 2.0) as i32));
            via = bg::replace_focused_text(t.pid, text).map_err(fail)?;
        }
        "key" => {
            let combo = args.get("keys").and_then(Value::as_str).unwrap_or("");
            let (mods, key) = desktop::parse_combo(combo).map_err(ToolError::bad_args)?;
            if mods.contains(&"meta") {
                return Err(ToolError::new(
                    "unsupported",
                    "Cmd shortcuts do not work in a background app; use `set_text`, `type`, click or another key",
                ));
            }
            let vk = match key {
                desktop::KeySpec::Named(n) => bg::vk_for_named(n),
                desktop::KeySpec::Char(c) => bg::vk_for_char(c),
            }
            .ok_or_else(|| ToolError::bad_args("tecla sem mapeamento em segundo plano"))?;
            let mut flags = 0;
            for m in &mods {
                flags |= match *m {
                    "shift" => bg::FLAG_SHIFT,
                    "ctrl" => bg::FLAG_CTRL,
                    "alt" => bg::FLAG_ALT,
                    _ => 0,
                };
            }
            bg::press_key(t.pid, vk, flags).map_err(fail)?;
        }
        "wait" => {
            let ms = args.get("ms").and_then(Value::as_u64).unwrap_or(500).min(10_000);
            std::thread::sleep(Duration::from_millis(ms));
        }
        other => return Err(ToolError::bad_args(format!("action '{other}' desconhecida"))),
    }
    Ok(json!({"ok": true, "action": action, "background": true, "app": t.app, "via": via}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bot() -> Bot {
        desktop::bot_from_args(&json!({}))
    }

    #[test]
    fn refuses_cmd_drag_move_without_touching_anything() {
        let c = AtomicBool::new(false);
        for a in [json!({"action": "drag"}), json!({"action": "move"})] {
            assert_eq!(act("TextEdit", &a, &bot(), &c).unwrap_err().code, "unsupported");
        }
    }

    /// LIVE: TextEdit in the background via the public API (`observe`/`act` with `app`): types, replaces the
    /// text, clicks and scrolls; checks that the user's focus did not change.
    #[test]
    #[ignore]
    fn live_observe_and_act_on_background_textedit() {
        use std::process::Command;
        let front = || String::from_utf8_lossy(&Command::new("osascript").args(["-e", "tell application \"System Events\" to get name of first application process whose frontmost is true"]).output().unwrap().stdout).trim().to_string();
        let dir = tempfile::tempdir().unwrap();
        let f = dir.path().join("bgact.txt");
        std::fs::write(&f, "").unwrap();
        assert!(Command::new("open").args(["-g", "-a", "TextEdit"]).arg(&f).status().unwrap().success());
        std::thread::sleep(Duration::from_millis(3000));
        let before = front();
        eprintln!("AX windows: {}", String::from_utf8_lossy(&Command::new("osascript").args(["-e", "tell application \"TextEdit\" to get {bounds, visible, miniaturized} of every window"]).output().unwrap().stdout));
        let c = AtomicBool::new(false);
        let obs = observe("TextEdit").unwrap();
        let (w, h) = (obs["image"]["width"].as_u64().unwrap(), obs["image"]["height"].as_u64().unwrap());
        eprintln!("observe: {w}x{h} bytes={}", obs["image"]["data_b64"].as_str().unwrap().len());
        let r = act("TextEdit", &json!({"action": "type", "text": "abc"}), &bot(), &c).unwrap();
        eprintln!("type: {r}");
        let r = act("TextEdit", &json!({"action": "click", "x": w / 2, "y": h / 2, "label": "área de texto"}), &bot(), &c).unwrap();
        eprintln!("click: {r}");
        let r = act("TextEdit", &json!({"action": "scroll", "dy": 3}), &bot(), &c).unwrap();
        eprintln!("scroll: {r}");
        let r = act("TextEdit", &json!({"action": "key", "keys": "shift+tab"}), &bot(), &c).unwrap();
        eprintln!("key: {r}");
        let r = act("TextEdit", &json!({"action": "set_text", "text": "final"}), &bot(), &c).unwrap();
        eprintln!("set_text: {r}");
        let after = front();
        let _ = Command::new("osascript").args(["-e", "tell application \"TextEdit\" to close (first document whose name is \"bgact.txt\") saving no"]).status();
        assert_eq!(before, after, "the user's focus did not change");
        assert_eq!(act("TextEdit", &json!({"action": "key", "keys": "cmd+a"}), &bot(), &c).unwrap_err().code, "unsupported");
    }
}
