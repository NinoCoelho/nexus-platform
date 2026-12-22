// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Point & Chat: the USER points at a window/element and chats about it.
//!
//! Step 1 (this file): selection overlay, one transparent window per monitor that receives the mouse.
//! The page reports pointer moves; Rust hit-tests against a window snapshot taken at start and
//! answers with the rectangle to highlight. Overlay windows are excluded from captures and are
//! destroyed with `destroy()` (same lesson as the HUD).

#[cfg(target_os = "macos")]
mod ax;
#[cfg(target_os = "macos")]
mod cg;
pub mod capture;
pub mod chat;
pub mod hit;

use hit::Target;
use serde::Serialize;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State, WebviewUrl, WebviewWindowBuilder};

const PREFIX: &str = "pick-";
/// A forgotten overlay must never trap the screen: it closes itself.
const PICK_TIMEOUT: Duration = Duration::from_secs(60);
static GEN: AtomicU64 = AtomicU64::new(0);

/// Snapshot of the targets while a pick is active (`None` = idle).
static PICKING: Mutex<Option<Vec<Target>>> = Mutex::new(None);

#[derive(Serialize)]
pub struct Hover {
    pub rect: hit::Rect,
    pub label: String,
    pub kind: &'static str,
    /// Chosen level (0 = most specific) and the widest one available.
    pub depth: usize,
    pub max_depth: usize,
}

pub fn supported() -> bool {
    cfg!(any(target_os = "macos", target_os = "windows"))
}

pub fn active() -> bool {
    PICKING.lock().unwrap_or_else(|e| e.into_inner()).is_some()
}

pub fn toggle(app: &AppHandle) {
    if active() {
        cancel(app);
    } else if let Err(e) = start(app) {
        crate::warn!("point&chat: {e}");
    }
}

pub fn start(app: &AppHandle) -> Result<(), String> {
    if !supported() {
        return Err("unsupported_platform".into());
    }
    // Not paired = nothing to chat with: show the tray panel (it opens on the pairing screen) instead.
    let paired = app.try_state::<Arc<crate::core::Core>>().is_some_and(|c| c.settings().server.is_some());
    if !paired {
        crate::panel::show(app);
        return Err("not_paired".into());
    }
    if !crate::tools::desktop::screen_access_allowed() {
        // Prompts once on macOS; the user retries after granting.
        crate::tools::desktop::request_screen_access();
        return Err("screen_recording_permission_missing".into());
    }
    {
        let mut g = PICKING.lock().unwrap_or_else(|e| e.into_inner());
        if g.is_some() {
            return Ok(());
        }
        let ts = hit::list_windows();
        #[cfg(target_os = "macos")]
        let ax = ax::trusted();
        #[cfg(not(target_os = "macos"))]
        let ax = false;
        crate::info!("point&chat: start, {} windows in snapshot, accessibility={ax}", ts.len());
        *g = Some(ts);
    }
    create_overlays(app);
    let gen = GEN.fetch_add(1, Ordering::SeqCst) + 1;
    let a = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(PICK_TIMEOUT).await;
        if GEN.load(Ordering::SeqCst) == gen && active() {
            crate::info!("point&chat: timed out");
            cancel(&a);
        }
    });
    Ok(())
}

pub fn cancel(app: &AppHandle) {
    *PICKING.lock().unwrap_or_else(|e| e.into_inner()) = None;
    for (label, w) in app.webview_windows() {
        if label.starts_with(PREFIX) {
            let _ = w.destroy();
        }
    }
}

fn create_overlays(app: &AppHandle) {
    let Ok(mons) = app.available_monitors() else { return };
    // The spotlight input lives on the monitor the pointer is on (and takes the keyboard focus).
    let spot_idx = app
        .cursor_position()
        .ok()
        .and_then(|c| {
            mons.iter().position(|m| {
                let (p, s) = (m.position(), m.size());
                c.x >= p.x as f64 && c.y >= p.y as f64 && c.x < (p.x + s.width as i32) as f64 && c.y < (p.y + s.height as i32) as f64
            })
        })
        .unwrap_or(0);
    for (i, m) in mons.iter().enumerate() {
        let sf = m.scale_factor().max(0.1);
        let (pos, size) = (m.position(), m.size());
        // Same coordinate conventions as cursor.rs.
        let k = if cfg!(target_os = "macos") { sf } else { 1.0 };
        let (ox, oy) = (pos.x as f64 / k, pos.y as f64 / k);
        let css_per_unit = if cfg!(target_os = "macos") { 1.0 } else { 1.0 / sf };
        let url = format!("pick.html?ox={ox}&oy={oy}&k={css_per_unit}&spot={}", (i == spot_idx) as u8);
        let built = WebviewWindowBuilder::new(app, format!("{PREFIX}{i}"), WebviewUrl::App(url.into()))
            .title("Nexus pick")
            .position(pos.x as f64 / sf, pos.y as f64 / sf)
            .inner_size(size.width as f64 / sf, size.height as f64 / sf)
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .resizable(false)
            .always_on_top(true)
            .skip_taskbar(true)
            .focused(i == spot_idx)
            .accept_first_mouse(true)
            .visible_on_all_workspaces(true)
            .build();
        match built {
            Ok(w) => {
                crate::info!(
                    "point&chat: overlay {PREFIX}{i} created fullscreen={:?} maximized={:?} visible={:?} size={:?}",
                    w.is_fullscreen().ok(), w.is_maximized().ok(), w.is_visible().ok(), w.inner_size().ok()
                );
                let w2 = w.clone();
                let _ = app.run_on_main_thread(move || crate::hud::exclude_from_capture(&w2));
            }
            Err(e) => crate::warn!("point&chat overlay could not be created: {e}"),
        }
    }
}

// ---- commands (called by pick.html) ------------------------------------------------------------

/// Level `depth` (0 = most specific, clamped) under the pointer.
fn resolve(x: i32, y: i32, depth: usize) -> Option<(Target, usize, usize)> {
    let win = {
        let g = PICKING.lock().unwrap_or_else(|e| e.into_inner());
        hit::pick(g.as_ref()?, x, y)?.clone()
    };
    let chain = hit::chain_at(&win, x, y);
    let max = chain.len().saturating_sub(1);
    let d = depth.min(max);
    chain.into_iter().nth(d).map(|t| (t, d, max))
}

// async: AX calls can block for a few ms and sync commands would run on the main thread.
#[tauri::command]
pub async fn pick_hover(x: i32, y: i32, depth: usize) -> Option<Hover> {
    let t0 = std::time::Instant::now();
    let r = resolve(x, y, depth);
    static N: AtomicU64 = AtomicU64::new(0);
    if N.fetch_add(1, Ordering::Relaxed) % 40 == 0 {
        crate::info!("point&chat: hover ({x},{y}) d{depth} -> {:?} in {:?}", r.as_ref().map(|(t, d, m)| (t.kind, *d, *m)), t0.elapsed());
    }
    let (t, depth, max_depth) = r?;
    Some(Hover { rect: t.rect, label: t.label(), kind: t.kind, depth, max_depth })
}

/// Everything about the selection at (x, y): the chosen level, its window, the broader levels above it.
fn resolve_ctx(x: i32, y: i32, depth: usize) -> Option<hit::PointCtx> {
    let win = {
        let g = PICKING.lock().unwrap_or_else(|e| e.into_inner());
        hit::pick(g.as_ref()?, x, y)?.clone()
    };
    let chain = hit::chain_at(&win, x, y);
    let d = depth.min(chain.len().saturating_sub(1));
    let target = chain.get(d)?.clone();
    let path = chain.iter().skip(d + 1).map(|t| t.label()).collect();
    // The accessibility subtree can be slow (bounded): only done for the final selection.
    let text = hit::subtree_text(&win, x, y, &target);
    Some(hit::PointCtx { target, window: win, path, pointer: (x, y), text })
}

/// Click (or Enter in the spotlight): ends the pick, captures the selection and shows it in the panel
/// as a pending attachment. `draft` is what the user already typed in the spotlight; with `submit`
/// it is sent right away.
#[tauri::command]
pub async fn pick_select(app: AppHandle, x: i32, y: i32, depth: usize, draft: Option<String>, submit: Option<bool>) {
    let ctx = tokio::task::spawn_blocking(move || resolve_ctx(x, y, depth)).await.ok().flatten();
    crate::info!("point&chat: click at ({x},{y}) depth {depth}, hit={}", ctx.is_some());
    cancel(&app);
    let Some(ctx) = ctx else { return };
    crate::info!("point&chat: selected {} {:?} ({} chars of text)", ctx.target.kind, ctx.target.label(), ctx.text.chars().count());
    // Let the overlay actually leave the screen before capturing (it is also capture-excluded).
    tokio::time::sleep(Duration::from_millis(120)).await;
    let target = ctx.target.clone();
    let shot = tokio::task::spawn_blocking(move || capture::capture(&target)).await.map_err(|e| e.to_string()).and_then(|r| r);
    match shot {
        Ok((jpeg, size)) => {
            let jpeg_kb = jpeg.len() / 1024;
            conv().pending = Some(Pending { ctx, jpeg, size, uploaded: None, draft: draft.unwrap_or_default(), submit: submit.unwrap_or(false) });
            crate::info!("point&chat: capture ok ({}x{}, {} KB); opening the chat", size.0, size.1, jpeg_kb);
            crate::panel::show_after_pick(&app);
            let _ = app.emit("pointchat-context", ());
        }
        Err(e) => crate::warn!("point&chat: capture failed: {e}"),
    }
}

#[tauri::command]
pub fn pick_cancel(app: AppHandle) {
    crate::info!("point&chat: cancelled");
    cancel(&app);
}

/// Diagnostics from the overlay page (load, JS errors).
#[tauri::command]
pub fn pick_log(msg: String) {
    crate::info!("point&chat page: {}", msg.chars().take(300).collect::<String>());
}

// ---- conversation (one, in the panel) -------------------------------------------------------------

pub const PANEL: &str = "panel";

/// What the user pointed at, waiting to travel with the next message.
#[derive(Clone)]
struct Pending {
    ctx: hit::PointCtx,
    jpeg: Vec<u8>,
    size: (u32, u32),
    /// Vault path of the screenshot once uploaded (a failed send can be retried without re-uploading).
    uploaded: Option<String>,
    /// Text typed in the spotlight before the panel was showing; `submit` = send it right away.
    draft: String,
    submit: bool,
}

struct Conv {
    pending: Option<Pending>,
    /// The last capture that went out, so a suggestion chip can forward it to a bot.
    last: Option<Pending>,
    /// The quick chat's own thread (created by the server on the first quick message).
    quick_sid: Option<String>,
    turn: Option<tokio::task::AbortHandle>,
    /// Messages sent while a turn is running: they go out one by one, in order, when it ends.
    queue: std::collections::VecDeque<(String, Option<String>)>,
}

static CONV: Mutex<Conv> = Mutex::new(Conv { pending: None, last: None, quick_sid: None, turn: None, queue: std::collections::VecDeque::new() });

fn quick_file() -> std::path::PathBuf {
    crate::config::default_data_dir().join("quick_session")
}

/// `<server>\t<session id>` — a session of another server is ignored.
fn load_quick_sid(server: &str) -> Option<String> {
    let t = std::fs::read_to_string(quick_file()).ok()?;
    let (s, id) = t.trim().split_once('\t')?;
    (s == server && !id.is_empty()).then(|| id.to_string())
}

fn save_quick_sid(server: &str, sid: &str) {
    let _ = std::fs::write(quick_file(), format!("{server}\t{sid}"));
}

fn conv() -> std::sync::MutexGuard<'static, Conv> {
    CONV.lock().unwrap_or_else(|e| e.into_inner())
}

#[derive(Serialize)]
pub struct CtxView {
    kind: &'static str,
    app: String,
    label: String,
    chars: usize,
    thumb: String,
    width: u32,
    height: u32,
    draft: String,
    submit: bool,
}

/// The pending attachment, if any. `draft`/`submit` are handed out once (the page may ask on load AND on
/// the `pointchat-context` event: the draft must not be sent twice).
#[tauri::command]
pub fn pointchat_pending() -> Option<CtxView> {
    use base64::Engine;
    let mut g = conv();
    let p = g.pending.as_mut()?;
    Some(CtxView {
        kind: p.ctx.target.kind,
        app: p.ctx.window.app.clone(),
        label: p.ctx.target.label(),
        chars: p.ctx.text.chars().count(),
        thumb: format!("data:image/jpeg;base64,{}", base64::engine::general_purpose::STANDARD.encode(&p.jpeg)),
        width: p.size.0,
        height: p.size.1,
        draft: std::mem::take(&mut p.draft),
        submit: std::mem::take(&mut p.submit),
    })
}

/// While a meeting is live, the pointed-at text is also written into the meeting transcript (it is what matters later).
/// `consume`: nothing else was asked, so the capture is used up; otherwise it stays pending and travels with the message.
/// Returns what was added (for the chat to say so), `None` when nothing was pending.
#[tauri::command]
pub fn pointchat_ctx_to_meeting(consume: bool) -> Option<String> {
    let p = if consume { conv().pending.take()? } else { conv().pending.clone()? };
    let label = p.ctx.target.label();
    let label = if label.is_empty() { p.ctx.window.app.clone() } else { format!("{} · {label}", p.ctx.window.app) };
    crate::meeting::note("capture", &p.ctx.text, &label);
    Some(label)
}

#[tauri::command]
pub fn pointchat_clear_ctx() {
    conv().pending = None;
}

fn emit_ev(app: &AppHandle, ev: &str, data: serde_json::Value) {
    let _ = app.emit("pointchat-event", serde_json::json!({ "ev": ev, "data": data }));
}

/// "New conversation" of the quick chat: the next quick message opens a fresh thread.
#[tauri::command]
pub fn pointchat_new_quick() {
    conv().quick_sid = None;
    let _ = std::fs::remove_file(quick_file());
}

/// A suggestion chip: sends `message` to `@handle` together with the capture of the last quick turn.
#[tauri::command]
pub fn pointchat_forward(app: AppHandle, core: State<'_, Arc<crate::core::Core>>, handle: String, message: String) {
    {
        let mut g = conv();
        if g.pending.is_none() {
            g.pending = g.last.clone();
        }
    }
    let handle = handle.trim().trim_start_matches('@');
    spawn_turn(&app, core.inner().clone(), format!("@{handle} {}", message.trim()), None);
}

#[tauri::command]
pub fn pointchat_send(app: AppHandle, core: State<'_, Arc<crate::core::Core>>, text: String, context: Option<String>) {
    spawn_turn(&app, core.inner().clone(), text, context);
}

/// `extra`: background the page wants the agent to have with this message (e.g. the live meeting transcript). It is sent
/// in front of the message but never shown as the user's text and never used for `@bot` routing.
fn spawn_turn(app: &AppHandle, core: Arc<crate::core::Core>, text: String, extra: Option<String>) {
    let text = text.trim().to_string();
    if text.is_empty() {
        return;
    }
    let app = app.clone();
    let mut g = conv();
    if g.turn.as_ref().is_some_and(|h| !h.is_finished()) {
        // A turn is running: the message waits its turn (the page shows it right away).
        g.queue.push_back((text, extra));
        return;
    }
    let handle = tauri::async_runtime::spawn(async move {
        let mut next = Some((text, extra));
        while let Some((t, x)) = next.take() {
            if let Err(e) = run_turn(&app, &core, t, x).await {
                crate::warn!("point&chat: turn failed: {e}");
                emit_ev(&app, "error", serde_json::json!({ "detail": e }));
            }
            emit_ev(&app, "end", serde_json::json!({}));
            next = conv().queue.pop_front();
            if next.is_some() {
                emit_ev(&app, "next", serde_json::json!({}));
            }
        }
    });
    g.turn = Some(handle.inner().abort_handle());
}

/// Sends an authenticated request; one 401 triggers a credential refresh and a single retry.
pub(crate) async fn send_authed(
    core: &Arc<crate::core::Core>,
    server: &str,
    token: &mut String,
    build: impl Fn(&str) -> reqwest::RequestBuilder,
) -> Result<reqwest::Response, String> {
    let r = build(token).send().await.map_err(|e| e.to_string())?;
    if r.status().as_u16() != 401 {
        return Ok(r);
    }
    *token = crate::auth::access_token(core, server, true).await.map_err(|e| format!("auth: {e:?}"))?;
    build(token).send().await.map_err(|e| e.to_string())
}

pub(crate) fn http() -> Result<reqwest::Client, String> {
    reqwest::Client::builder().connect_timeout(Duration::from_secs(15)).build().map_err(|e| e.to_string())
}

pub(crate) fn server_of(core: &crate::core::Core) -> Result<String, String> {
    Ok(core.settings().server.ok_or("not_paired")?.trim_end_matches('/').to_string())
}

async fn fetch_bots(core: &Arc<crate::core::Core>, client: &reqwest::Client, server: &str, token: &mut String) -> Vec<chat::Bot> {
    let r = send_authed(core, server, token, |t| client.get(format!("{server}/api/bots")).bearer_auth(t).timeout(Duration::from_secs(10))).await;
    match r {
        Ok(r) if r.status().is_success() => r.json::<serde_json::Value>().await.map(|v| chat::parse_bots(&v)).unwrap_or_default(),
        _ => Vec::new(),
    }
}

/// Bots the user can address with `@handle` (the master first).
#[tauri::command]
pub async fn pointchat_bots(core: State<'_, Arc<crate::core::Core>>) -> Result<Vec<chat::Bot>, String> {
    let core = core.inner().clone();
    let server = server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    Ok(fetch_bots(&core, &http()?, &server, &mut token).await)
}

/// `#` autocomplete: vault files matching `query` (same endpoint as the web composer).
#[tauri::command]
pub async fn pointchat_files(core: State<'_, Arc<crate::core::Core>>, query: String) -> Result<Vec<String>, String> {
    let core = core.inner().clone();
    let server = server_of(&core)?;
    let mut token = crate::auth::access_token(&core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;
    let client = http()?;
    let q = query.chars().take(120).collect::<String>();
    let url = reqwest::Url::parse_with_params(&format!("{server}/api/vault/mention"), [("q", q.as_str()), ("limit", "24")]).map_err(|e| e.to_string())?;
    let r = send_authed(&core, &server, &mut token, |t| client.get(url.clone()).bearer_auth(t).timeout(Duration::from_secs(8)))
    .await?;
    if !r.status().is_success() {
        return Ok(Vec::new());
    }
    let v: serde_json::Value = r.json().await.map_err(|e| e.to_string())?;
    Ok(chat::file_hits(&v))
}

async fn run_turn(app: &AppHandle, core: &Arc<crate::core::Core>, text: String, extra: Option<String>) -> Result<(), String> {
    let server = server_of(core)?;
    let client = http()?;
    // The pending attachment travels with this message; it is dropped only once the request got through.
    let pending = conv().pending.as_ref().map(|p| (p.ctx.clone(), p.jpeg.clone(), p.uploaded.clone()));
    let mut token = crate::auth::access_token(core, &server, false).await.map_err(|e| format!("auth: {e:?}"))?;

    // Who gets it: `@handle` in the text → that bot; nobody named → the quick chat (cheap, read-only).
    let bots = fetch_bots(core, &client, &server, &mut token).await;
    let bot = chat::route(&bots, &text);
    match bot {
        Some(b) => emit_ev(app, "routed", serde_json::json!({ "handle": b.handle, "name": b.name, "kind": b.kind, "explicit": true })),
        None => emit_ev(app, "routed", serde_json::json!({ "handle": "", "name": "", "kind": "quick", "explicit": false })),
    }
    let quick_sid = if bot.is_none() { conv().quick_sid.clone().or_else(|| load_quick_sid(&server)) } else { None };

    let mut vault_path = None;
    if let Some((_, jpeg, uploaded)) = &pending {
        vault_path = uploaded.clone();
        if vault_path.is_none() {
            let name = format!("pointchat-{}.jpg", chrono::Utc::now().format("%Y%m%d-%H%M%S"));
            let boundary = format!("----nexus{}", uuid::Uuid::new_v4().simple());
            let body = chat::multipart(&boundary, "uploads/satellite", &name, "image/jpeg", jpeg);
            let ct = format!("multipart/form-data; boundary={boundary}");
            let r = send_authed(core, &server, &mut token, |t| {
                client.post(format!("{server}/api/vault/upload")).bearer_auth(t).header("Content-Type", &ct).body(body.clone())
            })
            .await?;
            if !r.status().is_success() {
                return Err(format!("upload HTTP {}", r.status().as_u16()));
            }
            let v: serde_json::Value = r.json().await.map_err(|e| e.to_string())?;
            let p = chat::uploaded_path(&v).ok_or("upload: no path returned")?;
            if let Some(p0) = conv().pending.as_mut() {
                p0.uploaded = Some(p.clone());
            }
            vault_path = Some(p);
        }
    }

    let message = match &pending {
        Some((c, _, _)) => chat::compose(c, &text),
        None => text,
    };
    let message = match extra.as_deref().map(str::trim).filter(|x| !x.is_empty()) {
        Some(x) => format!("{x}\n\n{message}"),
        None => message,
    };
    let body = chat::chat_body(&message, bot, vault_path.as_deref(), quick_sid.as_deref());
    let mut resp = send_authed(core, &server, &mut token, |t| {
        client.post(format!("{server}/api/chat/stream")).bearer_auth(t).header("Accept", "text/event-stream").json(&body)
    })
    .await?;
    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let t = resp.text().await.unwrap_or_default();
        let detail = serde_json::from_str::<serde_json::Value>(&t)
            .ok()
            .and_then(|v| v.get("detail").map(|d| d.as_str().map(str::to_string).unwrap_or_else(|| d.to_string())))
            .unwrap_or(t);
        return Err(format!("HTTP {code}: {}", detail.chars().take(300).collect::<String>()));
    }
    if pending.is_some() {
        let mut g = conv();
        g.last = g.pending.take(); // delivered; kept so a suggestion can forward the same capture
        drop(g);
        let _ = app.emit("pointchat-context", ());
    }

    let quick = bot.is_none();
    let mut hold = chat::Holdback::default();
    let mut sse = chat::Sse::default();
    while let Some(chunk) = resp.chunk().await.map_err(|e| e.to_string())? {
        for (ev, data) in sse.push(&chunk) {
            let mut v: serde_json::Value = serde_json::from_str(&data).unwrap_or(serde_json::Value::Null);
            if quick {
                if let Some(sid) = v.get("session_id").and_then(|s| s.as_str()).filter(|s| !s.is_empty()) {
                    if conv().quick_sid.as_deref() != Some(sid) {
                        conv().quick_sid = Some(sid.to_string());
                        save_quick_sid(&server, sid);
                    }
                }
                match ev.as_str() {
                    "delta" => {
                        let shown = hold.push(v.get("text").and_then(|t| t.as_str()).unwrap_or_default());
                        if shown.is_empty() {
                            continue;
                        }
                        v["text"] = serde_json::Value::String(shown);
                    }
                    "done" => {
                        let tail = hold.flush();
                        if !tail.is_empty() {
                            emit_ev(app, "delta", serde_json::json!({ "text": tail }));
                        }
                        let full = match (hold.full(), v.get("reply").and_then(|r| r.as_str())) {
                            ("", Some(r)) => r.to_string(),
                            (f, _) => f.to_string(),
                        };
                        let (visible, sg) = chat::split_suggestions(&full, &bots);
                        if v.get("reply").is_some() {
                            v["reply"] = serde_json::Value::String(visible);
                        }
                        if !sg.is_empty() {
                            emit_ev(app, "suggestions", serde_json::json!({ "items": sg }));
                        }
                    }
                    _ => {}
                }
            }
            if matches!(ev.as_str(), "delta" | "done" | "error" | "tool" | "limit_reached") {
                emit_ev(app, &ev, v);
            }
        }
    }
    Ok(())
}

#[tauri::command]
pub fn pointchat_stop() {
    let mut g = conv();
    g.queue.clear();
    if let Some(h) = g.turn.take() {
        h.abort();
    }
}

/// "Point": hides the panel and starts a pick.
#[tauri::command]
pub fn pointchat_repick(app: AppHandle) {
    crate::panel::hide(&app);
    if let Err(e) = start(&app) {
        crate::warn!("point&chat: {e}");
    }
}
