// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Window, tray (macOS menu bar), notifications and deep link.

use crate::config::{default_data_dir, logs_dir, KeychainStore, Settings};
use crate::core::{ConfirmView, ConnState, Core, Decision, StatusView, UiEvent};
use crate::i18n::{tool_label, tr, trv, Lang};
use crate::pairing::{self, PairLink};
use std::sync::{Arc, Mutex};
use tauri::image::Image;
use tauri::menu::{MenuBuilder, MenuItemBuilder, PredefinedMenuItem};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt as _};
use tauri_plugin_deep_link::DeepLinkExt;
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_notification::NotificationExt;

type Cx<'a> = State<'a, Arc<Core>>;

/// `nexus://pair` link received and NOT YET confirmed by the user.
#[derive(Default)]
struct PendingLink(Mutex<Option<PairLink>>);


// --- tray icons ---------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum TrayKind {
    Connected,
    Disconnected,
    Pending,
    Paused,
}

pub fn tray_kind(s: &StatusView) -> TrayKind {
    if s.awaiting_confirmation > 0 {
        TrayKind::Pending
    } else if s.state == ConnState::Paused {
        TrayKind::Paused
    } else if s.state == ConnState::Connected {
        TrayKind::Connected
    } else {
        TrayKind::Disconnected
    }
}

fn tray_image(k: TrayKind) -> Image<'static> {
    let bytes: &[u8] = match k {
        TrayKind::Connected => include_bytes!("../icons/tray/connected.png"),
        TrayKind::Disconnected => include_bytes!("../icons/tray/disconnected.png"),
        TrayKind::Pending => include_bytes!("../icons/tray/pending.png"),
        TrayKind::Paused => include_bytes!("../icons/tray/paused.png"),
    };
    Image::from_bytes(bytes).expect("embedded tray icon")
}

pub fn status_label(s: &StatusView, lang: Lang) -> String {
    tr(
        lang,
        match s.state {
            ConnState::Unpaired => "tray.unpaired",
            ConnState::Connecting => "tray.connecting",
            ConnState::Connected => "tray.connected",
            ConnState::Disconnected => "tray.disconnected",
            ConnState::Paused => "tray.paused",
            ConnState::UpdateRequired => "tray.update_required",
        },
    )
}

/// "Stop/Release desktop control" item: only appears with an active or locked session.
fn desktop_items(app: &AppHandle, lang: Lang) -> tauri::Result<Vec<tauri::menu::MenuItem<tauri::Wry>>> {
    use crate::tools::desktop;
    let key = if desktop::is_halted() {
        "tray.desktopResume"
    } else if desktop::session_active() {
        "tray.desktopStop"
    } else {
        return Ok(vec![]);
    };
    Ok(vec![MenuItemBuilder::with_id("desktop_toggle", tr(lang, key)).build(app)?])
}

/// Point & Chat hotkey: Cmd+Shift+Space (macOS) / Ctrl+Shift+Space.
fn pointchat_shortcut() -> tauri_plugin_global_shortcut::Shortcut {
    use tauri_plugin_global_shortcut::{Code, Modifiers, Shortcut};
    let m = if cfg!(target_os = "macos") { Modifiers::SUPER } else { Modifiers::CONTROL };
    Shortcut::new(Some(m | Modifiers::SHIFT), Code::Space)
}

/// Ctrl+Alt+M (Control+Option+M on a Mac): opens the chat and starts a meeting. Never stops one.
fn meeting_shortcut() -> tauri_plugin_global_shortcut::Shortcut {
    use tauri_plugin_global_shortcut::{Code, Modifiers, Shortcut};
    Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyM)
}

fn build_menu(app: &AppHandle, s: &StatusView, lang: Lang) -> tauri::Result<tauri::menu::Menu<tauri::Wry>> {
    let paused = s.state == ConnState::Paused;
    let paired = s.state != ConnState::Unpaired;
    let n = s.awaiting_confirmation;
    MenuBuilder::new(app)
        .item(&MenuItemBuilder::with_id("status", status_label(s, lang)).enabled(false).build(app)?)
        .item(&PredefinedMenuItem::separator(app)?)
        .item(&MenuItemBuilder::with_id("open", tr(lang, "tray.open")).build(app)?)
        .item(
            &MenuItemBuilder::with_id("toggle_pause", tr(lang, if paused { "tray.resume" } else { "tray.pause" }))
                .enabled(paired)
                .build(app)?,
        )
        .item(
            &MenuItemBuilder::with_id("pending", trv(lang, "tray.pending", &[("n", &n.to_string())]))
                .enabled(n > 0)
                .build(app)?,
        )
        .item(&PredefinedMenuItem::separator(app)?)
        .item(
            &MenuItemBuilder::with_id("pointchat", tr(lang, "tray.pointchat"))
                .enabled(paired && crate::pointchat::supported())
                .build(app)?,
        )
        .items(&desktop_items(app, lang)?.iter().map(|i| i as &dyn tauri::menu::IsMenuItem<tauri::Wry>).collect::<Vec<_>>())
        .item(&MenuItemBuilder::with_id("logs", tr(lang, "tray.logs")).build(app)?)
        .item(&PredefinedMenuItem::separator(app)?)
        .item(&MenuItemBuilder::with_id("quit", tr(lang, "tray.quit")).build(app)?)
        .build()
}

const NATIVE_TRAY_MENU: bool = cfg!(target_os = "linux");

fn refresh_tray(app: &AppHandle, tray: &TrayIcon, s: &StatusView, lang: Lang) {
    let kind = tray_kind(s);
    let _ = tray.set_icon_templated(Some(tray_image(kind)));
    // The menu is rebuilt on every status event — including when the account language changes.
    if NATIVE_TRAY_MENU {
        if let Ok(menu) = build_menu(app, s, lang) {
            let _ = tray.set_menu(Some(menu));
        }
    }
    let tip = match s.awaiting_confirmation {
        0 => trv(lang, "tray.tooltip", &[("status", &status_label(s, lang))]),
        n => trv(lang, "tray.tooltipPending", &[("n", &n.to_string())]),
    };
    let _ = tray.set_tooltip(Some(tip));
    // macOS shows the unread count next to the icon.
    #[cfg(target_os = "macos")]
    {
        let n = s.notices_unread;
        let show = n > 0 && app.state::<Arc<Core>>().settings().notices.enabled;
        let _ = tray.set_title(Some(if show { n.to_string() } else { String::new() }));
    }
}

// --- window ---------------------------------------------------------------------

/// The popover is the only window: everything that used to raise the main window raises it.
fn show_window(app: &AppHandle) {
    crate::panel::show(app);
}

/// Pending confirmation = the popover in front of everything, on the Pending tab, and it does not hide when
/// the person clicks elsewhere (they are in another app and need to approve without looking for the satellite).
/// When the queue empties it goes back to what it was (hidden if it had to be opened).
static RAISED_FROM_HIDDEN: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn raise_for_confirm(app: &AppHandle, pending: bool) {
    use std::sync::atomic::Ordering::SeqCst;
    if pending {
        if !crate::panel::is_visible(app) {
            RAISED_FROM_HIDDEN.store(true, SeqCst);
        }
        crate::panel::set_pinned(true);
        crate::panel::show_view(app, "confirm");
    } else {
        crate::panel::set_pinned(false);
        if RAISED_FROM_HIDDEN.swap(false, SeqCst) {
            crate::panel::hide(app);
        }
    }
}

fn handle_link(app: &AppHandle, raw: &str) {
    match pairing::parse_deep_link(raw) {
        Ok(link) => {
            crate::info!("pairing link received for {}", link.server);
            // NEVER pairs on its own: a web page link cannot choose the server.
            if let Ok(mut g) = app.state::<PendingLink>().0.lock() {
                *g = Some(PairLink { server: link.server.clone(), code: link.code.clone(), device_id: link.device_id.clone() });
            }
            let _ = app.emit("pair_link", serde_json::json!({"server": link.server}));
            show_window(app);
        }
        Err(e) => crate::warn!("deep link ignored: {e}"),
    }
}

// --- comandos (frontend) ----------------------------------------------------------

#[tauri::command]
fn get_status(core: Cx) -> StatusView {
    core.status_view()
}

#[tauri::command]
fn get_confirms(core: Cx) -> Vec<ConfirmView> {
    core.list_confirms()
}

#[tauri::command]
fn get_activity(core: Cx) -> Vec<crate::core::Activity> {
    core.recent_activity()
}

#[tauri::command]
fn get_settings(core: Cx) -> Settings {
    core.settings()
}

#[derive(serde::Serialize)]
struct AppInfo {
    version: &'static str,
    data_dir: String,
    logs_dir: String,
    platform: &'static str,
    standalone: bool,
}

#[tauri::command]
fn app_info(core: Cx) -> AppInfo {
    AppInfo {
        version: crate::protocol::APP_VERSION,
        data_dir: core.data_dir.to_string_lossy().into_owned(),
        logs_dir: logs_dir(&core.data_dir).to_string_lossy().into_owned(),
        platform: std::env::consts::OS,
        standalone: crate::flavor::STANDALONE,
    }
}

#[tauri::command]
fn resolve_confirm(core: Cx, id: String, decision: String) -> bool {
    let d = match decision.as_str() {
        "approve" => Decision::Approve,
        "always" => Decision::Always,
        _ => Decision::Deny,
    };
    core.resolve_confirm(&id, d)
}

#[tauri::command]
async fn pair_with_code(core: Cx<'_>, server: String, code: String) -> Result<(), String> {
    pairing::pair(&core, &server, &code).await
}

/// macOS permissions that desktop control depends on (on Windows there is nothing to grant).
#[derive(serde::Serialize)]
struct DesktopPerms {
    platform: &'static str,
    screen: bool,
    input: bool,
}

#[tauri::command]
fn desktop_permissions() -> DesktopPerms {
    use crate::tools::desktop;
    DesktopPerms {
        platform: if cfg!(target_os = "macos") {
            "macos"
        } else if cfg!(target_os = "windows") {
            "windows"
        } else {
            "other"
        },
        screen: desktop::screen_access_allowed(),
        input: desktop::input_access_allowed(),
    }
}

#[derive(serde::Serialize)]
struct AwayStatus {
    active: bool,
    until: Option<String>,
    apps: Vec<String>,
}

/// Away mode: remote approvals + only the apps on the list. Always on HERE, never via the gateway.
#[tauri::command]
fn away_status() -> AwayStatus {
    match crate::tools::desktop::away_info() {
        Some(a) => AwayStatus { active: true, until: Some(a.until_iso), apps: a.apps },
        None => AwayStatus { active: false, until: None, apps: vec![] },
    }
}

#[tauri::command]
fn away_start(core: Cx, hours: f64, apps: Vec<String>) -> Result<AwayStatus, String> {
    if core.settings().unattended {
        return Err(crate::i18n::tr(core.lang(), "err.awayNeedsAttended"));
    }
    crate::tools::desktop::away_start(hours, &apps)?;
    core.sync_away(false);
    Ok(away_status())
}

#[tauri::command]
fn away_stop(core: Cx) -> AwayStatus {
    crate::tools::desktop::away_stop();
    core.sync_away(false);
    away_status()
}

/// Requests the permission (`screen`: shows the system dialog once) and opens the right pane in
/// System Settings. `kind` is "screen" or "input".
#[tauri::command]
fn desktop_permission_action(kind: String) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let pane = match kind.as_str() {
            "screen" => {
                crate::tools::desktop::request_screen_access();
                "Privacy_ScreenCapture"
            }
            "input" => "Privacy_Accessibility",
            _ => return Err("unknown permission".into()),
        };
        std::process::Command::new("open")
            .arg(format!("x-apple.systempreferences:com.apple.preference.security?{pane}"))
            .spawn()
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = kind;
        Ok(())
    }
}

/// Snapshot of the ghost cursors (the newly created window has not seen the events yet).
#[tauri::command]
fn cursor_snapshot() -> Vec<crate::tools::desktop::CursorEvt> {
    crate::tools::desktop::ghost_snapshot()
}

#[tauri::command]
fn desktop_bots() -> Vec<crate::tools::desktop::Bot> {
    crate::tools::desktop::active_bots()
}

/// HUD Stop button.
#[tauri::command]
fn desktop_toggle(app: AppHandle, core: Cx) {
    if crate::tools::desktop::is_halted() {
        crate::hud::resume(&app, &core);
    } else {
        crate::hud::stop(&app, &core);
    }
}

#[tauri::command]
fn quit_app(app: AppHandle, core: Cx) {
    core.cancel_all();
    app.exit(0);
}

#[tauri::command]
fn desktop_stop(app: AppHandle, core: Cx) {
    crate::hud::stop(&app, core.inner());
}

#[tauri::command]
fn pending_link(app: AppHandle) -> Option<String> {
    app.state::<PendingLink>().0.lock().ok().and_then(|g| g.as_ref().map(|l| l.server.clone()))
}

#[tauri::command]
fn dismiss_link(app: AppHandle) {
    if let Ok(mut g) = app.state::<PendingLink>().0.lock() {
        *g = None;
    }
}

#[tauri::command]
async fn confirm_link(app: AppHandle, core: Cx<'_>) -> Result<(), String> {
    let link = app.state::<PendingLink>().0.lock().ok().and_then(|mut g| g.take()).ok_or_else(|| tr(core.lang(), "err.noPendingLink"))?;
    pairing::pair(&core, &link.server, &link.code).await
}

#[tauri::command]
fn unpair(core: Cx) {
    pairing::unpair(&core, None);
}

#[tauri::command]
fn set_paused(core: Cx, paused: bool) {
    core.update_settings(|s| s.paused = paused);
    if paused {
        core.cancel_all();
        core.deny_all_confirms();
        core.set_state(ConnState::Paused, None);
    } else {
        core.set_state(ConnState::Disconnected, None);
    }
    core.wake.notify_waiters();
}

#[tauri::command]
async fn add_allowed_dir(app: AppHandle, core: Cx<'_>) -> Result<Option<String>, String> {
    let Some(_open) = crate::panel::hold_for_dialog() else { return Ok(None) };
    let mut dialog = app.dialog().file().set_title(tr(core.lang(), "dialog.pickFolder"));
    // Without a parent the dialog attaches to whichever window comes first, possibly a hidden one.
    if let Some(w) = app.get_webview_window(crate::panel::LABEL) {
        dialog = dialog.set_parent(&w);
    }
    let picked = dialog.blocking_pick_folder();
    let Some(p) = picked else { return Ok(None) };
    let path = p.into_path().map_err(|e| e.to_string())?;
    let canon = std::fs::canonicalize(&path).map_err(|e| e.to_string())?;
    let s = canon.to_string_lossy().into_owned();
    if canon.parent().is_none() {
        return Err(tr(core.lang(), "err.rootDir"));
    }
    core.update_settings(|st| {
        if !st.allowed_dirs.contains(&s) {
            st.allowed_dirs.push(s.clone());
        }
    });
    Ok(Some(s))
}

/// Default folder = the first of the list (it is where commands run when the agent does not give `cwd`).
#[tauri::command]
fn make_default_dir(core: Cx, path: String) {
    core.update_settings(|s| {
        if let Some(i) = s.allowed_dirs.iter().position(|p| *p == path) {
            let d = s.allowed_dirs.remove(i);
            s.allowed_dirs.insert(0, d);
        }
    });
}

#[tauri::command]
fn set_onboarded(core: Cx, done: bool) {
    core.update_settings(|s| s.onboarded = done);
}

#[tauri::command]
fn remove_allowed_dir(core: Cx, path: String) {
    core.update_settings(|s| {
        s.allowed_dirs.retain(|p| *p != path);
        s.trusted_dirs.retain(|p| !std::path::Path::new(p).starts_with(&path));
        if s.allowed_dirs.is_empty() {
            s.unattended = false; // without allowed folders unattended mode cannot stay on
        }
    });
}

#[tauri::command]
fn remove_trusted_dir(core: Cx, path: String) {
    core.update_settings(|s| s.trusted_dirs.retain(|p| *p != path));
}

#[tauri::command]
fn set_confirm_live(core: Cx, enabled: bool) {
    core.update_settings(|s| s.confirm_live_mutable = enabled);
}

#[tauri::command]
fn set_unattended(core: Cx, enabled: bool) -> Result<(), String> {
    if enabled && core.settings().allowed_dirs.is_empty() {
        return Err(crate::i18n::tr(core.lang(), "err.unattendedNeedsDir"));
    }
    core.update_settings(|s| s.unattended = enabled);
    Ok(())
}

#[tauri::command]
fn set_read_only(core: Cx, enabled: bool) {
    core.update_settings(|s| s.read_only = enabled);
}

#[tauri::command]
fn set_device_name(core: Cx, name: String) {
    core.update_settings(|s| s.device_name = name.trim().chars().take(60).collect());
}

#[tauri::command]
fn set_autostart(app: AppHandle, core: Cx, enabled: bool) -> Result<(), String> {
    let al = app.autolaunch();
    if enabled { al.enable() } else { al.disable() }.map_err(|e| e.to_string())?;
    core.update_settings(|s| s.autostart = enabled);
    Ok(())
}

fn open_logs(core: &Core) {
    let dir = logs_dir(&core.data_dir);
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::process::Command::new(if cfg!(target_os = "macos") { "open" } else { "xdg-open" })
        .arg(dir)
        .spawn();
}

#[tauri::command]
fn open_logs_dir(core: Cx) {
    open_logs(&core);
}

/// Opens the data folder (where `policy.json` and `audit.log` live).
#[tauri::command]
fn open_data_dir(core: Cx) {
    let _ = std::fs::create_dir_all(&core.data_dir);
    let _ = std::process::Command::new(if cfg!(target_os = "macos") { "open" } else { "xdg-open" })
        .arg(&core.data_dir)
        .spawn();
}

// --- scripts pinned by hash (only the owner, here on the machine, approves) ---------------------

#[tauri::command]
fn list_scripts(core: Cx) -> crate::scripts::Data {
    core.scripts.list()
}

#[tauri::command]
fn script_preview(core: Cx, path: String, sha256: String) -> Result<String, String> {
    core.scripts.preview(&path, &sha256)
}

/// Requires the hash the owner saw (`sha256`): if the file changed after the request, it does not approve.
#[tauri::command]
fn approve_script(core: Cx, path: String, sha256: String, args: Option<String>) -> Result<(), String> {
    core.scripts.approve(&path, Some(&sha256), args.as_deref(), "ui").map(|_| ())?;
    core.emit(crate::core::UiEvent::Status);
    Ok(())
}

#[tauri::command]
fn revoke_script(core: Cx, path: String) -> Result<(), String> {
    core.scripts.revoke(&path, "ui")?;
    core.emit(crate::core::UiEvent::Status);
    Ok(())
}

#[tauri::command]
fn dismiss_script(core: Cx, path: String) -> Result<(), String> {
    core.scripts.dismiss_pending(&path)?;
    core.emit(crate::core::UiEvent::Status);
    Ok(())
}

#[derive(serde::Serialize)]
struct PolicyStatus {
    /// "absent" | "loaded" | "broken"
    state: &'static str,
    rules: usize,
    detail: String,
}

#[tauri::command]
fn get_policy_status(core: Cx) -> PolicyStatus {
    use crate::cmdpolicy::State;
    match core.command_policy() {
        State::Absent => PolicyStatus { state: "absent", rules: 0, detail: String::new() },
        State::Loaded(p) => PolicyStatus { state: "loaded", rules: p.rule_count(), detail: p.warnings(&core.settings().allowed_dirs).join("\n") },
        State::Broken(e) => PolicyStatus { state: "broken", rules: 0, detail: e },
    }
}

/// Device identity and credential, for the Settings screen (nothing secret).
#[derive(serde::Serialize)]
struct Identity {
    alias: Option<String>,
    profile: crate::config::Profile,
    /// `rotating` (access curto + refresh) | `permanent` (formato antigo) | `none`.
    credential: &'static str,
    /// Signed commands: `enforced` (key pinned or required) | `off`.
    signed: &'static str,
}

#[tauri::command]
fn get_identity(core: Cx) -> Identity {
    let st = core.settings();
    let credential = match st.server.as_deref().and_then(|s| core.tokens.get(s)) {
        None => "none",
        Some(raw) if crate::auth::Creds::decode(&raw).refresh.is_some() => "rotating",
        Some(_) => "permanent",
    };
    use crate::signing::SignedMode;
    let signed = match st.signed {
        SignedMode::Off => "off",
        SignedMode::Required => "enforced",
        SignedMode::Auto if st.server_key.is_some() => "enforced",
        SignedMode::Auto => "off",
    };
    Identity { alias: st.device_alias.clone(), profile: st.profile(), credential, signed }
}

// --- bootstrap ------------------------------------------------------------------------

fn notify_confirm(app: &AppHandle, v: &ConfirmView, lang: Lang) {
    let mut cmd: String = crate::redact::redact(&v.command).chars().take(100).collect();
    if v.command.chars().count() > 100 {
        cmd.push('…');
    }
    let _ = app
        .notification()
        .builder()
        .title(tr(lang, "notify.title"))
        .body(trv(lang, "notify.body", &[("tool", &tool_label(lang, &v.tool)), ("cmd", &cmd)]))
        .show();
}

pub fn run() {
    crate::crypto::install_crypto_provider();
    let data_dir = default_data_dir();
    let _ = std::fs::create_dir_all(&data_dir);
    crate::logx::init(&logs_dir(&data_dir));
    let core = Core::new(data_dir.clone(), Settings::load(&data_dir), Box::new(KeychainStore), false);
    let start_hidden = std::env::args().any(|a| a == "--hidden");

    let mut builder = tauri::Builder::default();
    // Dev only: `NEXUS_SATELLITE_ALLOW_MULTI=1` lets a dev build run next to the installed app
    // (use together with `NEXUS_SATELLITE_DATA_DIR` so they do not share state).
    if std::env::var_os("NEXUS_SATELLITE_ALLOW_MULTI").is_none() {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            if let Some(l) = args.iter().find(|a| a.starts_with("nexus://") || a.starts_with("nexusplatform://")) {
                handle_link(app, l);
            } else {
                show_window(app);
            }
        }));
    }
    let app = builder
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, sc, ev| {
                    if ev.state() == tauri_plugin_global_shortcut::ShortcutState::Pressed {
                        if *sc == pointchat_shortcut() {
                            crate::pointchat::toggle(app);
                        } else if *sc == meeting_shortcut() {
                            use tauri::Emitter;
                            crate::panel::show_view(app, "chat");
                            let _ = app.emit_to(crate::panel::LABEL, "dock-action", "meeting");
                        } else {
                            let core = app.state::<Arc<Core>>().inner().clone();
                            crate::hud::stop(app, &core);
                        }
                    }
                })
                .build(),
        )
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec!["--hidden"])))
        .manage(core.clone())
        .manage(PendingLink::default())
        .invoke_handler(tauri::generate_handler![
            get_status,
            desktop_stop,
            crate::pointchat::pick_hover,
            crate::pointchat::pick_select,
            crate::pointchat::pick_cancel,
            crate::pointchat::pick_log,
            crate::pointchat::pointchat_pending,
            crate::pointchat::pointchat_clear_ctx,
            crate::pointchat::pointchat_ctx_to_meeting,
            crate::pointchat::pointchat_send,
            crate::pointchat::pointchat_forward,
            crate::pointchat::pointchat_files,
            crate::pointchat::pointchat_new_quick,
            crate::pointchat::pointchat_stop,
            crate::pointchat::pointchat_repick,
            crate::panel::panel_hide,
            crate::panel::panel_expand,
            crate::panel::panel_is_expanded,
            crate::dock::dock_state,
            crate::dock::dock_get,
            crate::dock::dock_action,
            crate::pointchat::pointchat_bots,
            crate::voice::voice_start,
            crate::voice::voice_push,
            crate::voice::voice_control,
            crate::voice::voice_text,
            crate::meeting::meeting_start,
            crate::meeting::meeting_language,
            crate::meeting::meeting_push,
            crate::meeting::meeting_note,
            crate::meeting::meeting_ctl,
            crate::artifact::artifact_open,
            crate::artifact::meeting_profiles,
            crate::artifact::artifact_content,
            crate::artifact::artifact_save,
            crate::artifact::artifact_delete,
            crate::artifact::meeting_targets,
            crate::artifact::meeting_send_actions,
            crate::meeting::meeting_stop,
            crate::localstt::stt_status,
            crate::localstt::stt_enable,
            crate::localstt::stt_download,
            crate::localstt::stt_remove,
            crate::voice::voice_stop,
            desktop_toggle,
            quit_app,
            cursor_snapshot,
            desktop_permissions,
            desktop_permission_action,
            away_status,
            away_start,
            away_stop,
            desktop_bots,
            get_confirms,
            get_activity,
            get_settings,
            app_info,
            resolve_confirm,
            pair_with_code,
            pending_link,
            dismiss_link,
            confirm_link,
            unpair,
            set_paused,
            add_allowed_dir,
            make_default_dir,
            set_onboarded,
            remove_allowed_dir,
            remove_trusted_dir,
            set_confirm_live,
            set_unattended,
            set_read_only,
            set_device_name,
            set_autostart,
            open_logs_dir,
            open_data_dir,
            get_policy_status,
            get_identity,
            list_scripts,
            script_preview,
            approve_script,
            revoke_script,
            dismiss_script,
            crate::notice_window::notice_screen,
            crate::notice_window::notice_list,
            crate::notice_window::notice_open,
            crate::notice_window::notice_dismiss,
            crate::notice_window::notice_answer,
            crate::notice_window::notice_read_all,
            crate::notice_window::notice_resize,
            crate::notice_window::set_notice,
            #[cfg(feature = "standalone")]
            crate::local_gateway::local_server_state,
            #[cfg(feature = "standalone")]
            crate::nexus_window::open_nexus_window,
        ])
        .on_window_event(|window, event| {
            if window.label() == crate::panel::LABEL {
                match event {
                    WindowEvent::Focused(false) => crate::panel::on_blur(window.app_handle()),
                    WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        crate::panel::on_close(window.app_handle());
                    }
                    _ => {}
                }
                return;
            }
            #[cfg(feature = "standalone")]
            if window.label() == crate::nexus_window::LABEL && matches!(event, WindowEvent::Destroyed) {
                crate::nexus_window::on_destroyed(window.app_handle());
            }
            // Closing the window does NOT quit the app: it stays in the tray.
            let _ = event; // other windows (HUD, cursor ghosts, overlays) really close
        })
        .setup(move |app| {
            let handle = app.handle().clone();
            let core = app.state::<Arc<Core>>().inner().clone();

            // Bandeja
            let status = core.status_view();
            let mut tray_builder = TrayIconBuilder::with_id("nexus")
                .icon_templated(tray_image(tray_kind(&status)))
                .tooltip(crate::flavor::APP_NAME)
                .on_tray_icon_event(|tray, ev| {
                    use tauri::tray::{MouseButton, MouseButtonState, TrayIconEvent};
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, rect, .. } = ev {
                        let app = tray.app_handle();
                        let sf = app.primary_monitor().ok().flatten().map(|m| m.scale_factor()).unwrap_or(1.0);
                        crate::panel::set_anchor(&rect, sf);
                        crate::panel::toggle(app);
                    }
                })
                .on_menu_event(|app, ev| {
                    let core = app.state::<Arc<Core>>().inner().clone();
                    match ev.id().as_ref() {
                        "open" | "pending" => show_window(app),
                        "toggle_pause" => {
                            let paused = core.settings().paused;
                            set_paused(app.state::<Arc<Core>>(), !paused);
                        }
                        "desktop_toggle" => {
                            if crate::tools::desktop::is_halted() {
                                crate::hud::resume(app, &core);
                            } else {
                                crate::hud::stop(app, &core);
                            }
                        }
                        "pointchat" => crate::pointchat::toggle(app),
                        "logs" => open_logs(&core),
                        "quit" => {
                            core.cancel_all();
                            app.exit(0);
                        }
                        _ => {}
                    }
                });
            // The tray popover replaces the native menu; Linux trays emit no click events, so it keeps the menu.
            if NATIVE_TRAY_MENU {
                tray_builder = tray_builder.menu(&build_menu(&handle, &status, core.lang())?);
            }
            let tray = tray_builder.build(app)?;

            // Deep link nexus://pair?...
            let h2 = handle.clone();
            app.deep_link().on_open_url(move |event| {
                for u in event.urls() {
                    handle_link(&h2, u.as_str());
                }
            });
            if let Ok(Some(urls)) = app.deep_link().get_current() {
                for u in urls {
                    handle_link(&handle, u.as_str());
                }
            }

            // Core events -> UI, tray and notifications
            let mut rx = core.events.subscribe();
            let h3 = handle.clone();
            let c3 = core.clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    match rx.recv().await {
                        Ok(UiEvent::Status) => {
                            let s = c3.status_view();
                            refresh_tray(&h3, &tray, &s, c3.lang());
                            let _ = h3.emit("status", &s);
                        }
                        Ok(UiEvent::Confirms) => {
                            let list = c3.list_confirms();
                            if list.is_empty() {
                                raise_for_confirm(&h3, false);
                            }
                            let _ = h3.emit("confirms", list);
                        }
                        Ok(UiEvent::ConfirmRequested(v)) => {
                            if c3.settings().notices.shows_confirms() {
                                notify_confirm(&h3, &v, c3.lang());
                                raise_for_confirm(&h3, true);
                            }
                        }
                        Ok(UiEvent::Activity(a)) => {
                            let _ = h3.emit("activity", &a);
                        }
                        Ok(UiEvent::Notices) => {
                            let _ = h3.emit("notices", ());
                            crate::notice_window::sync(&h3, &c3);
                        }
                        Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => continue,
                        Err(_) => break,
                    }
                }
            });

            // Emergency desktop stop: Ctrl+Alt+Shift+Esc (deliberately obscure combination).
            {
                use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut};
                let sc = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::Escape);
                if let Err(e) = handle.global_shortcut().register(sc) {
                    crate::warn!("desktop stop shortcut unavailable: {e}");
                }
            }
            {
                use tauri_plugin_global_shortcut::GlobalShortcutExt;
                if let Err(e) = handle.global_shortcut().register(meeting_shortcut()) {
                    crate::warn!("meeting shortcut unavailable: {e}");
                }
            }
            if crate::pointchat::supported() {
                use tauri_plugin_global_shortcut::GlobalShortcutExt;
                if let Err(e) = handle.global_shortcut().register(pointchat_shortcut()) {
                    crate::warn!("point&chat shortcut unavailable: {e}");
                }
            }
            crate::hud::watch(handle.clone());
            crate::notice_window::watch(handle.clone(), core.clone());
            crate::cursor::install(&handle);
            {
                // desktop keyboard needs the main thread (see tools/desktop.rs)
                let h = handle.clone();
                crate::tools::desktop::set_main_runner(move |f| {
                    let _ = h.run_on_main_thread(f);
                });
            }

            #[cfg(feature = "standalone")]
            {
                app.manage(Arc::new(crate::local_gateway::Gateway::default()));
                tauri::async_runtime::spawn(crate::local_gateway::run(handle.clone(), core.clone()));
            }
            tauri::async_runtime::spawn(crate::bridge::run(core.clone()));
            tauri::async_runtime::spawn(crate::receiver::serve(core.clone()));
            tauri::async_runtime::spawn(crate::sensors::run(core.clone()));

            // Menu-bar app: no Dock icon, no main window — the popover is the whole UI.
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            if !(start_hidden && core.settings().server.is_some()) {
                show_window(&handle);
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error starting Nexus Satélite");

    app.run(|app, event| match event {
        // Without visible windows the app keeps running in the tray.
        RunEvent::ExitRequested { api, code, .. } if code.is_none() => api.prevent_exit(),
        // Every way out goes through here: the server must not outlive the app.
        #[cfg(feature = "standalone")]
        RunEvent::Exit => {
            let gw = app.state::<Arc<crate::local_gateway::Gateway>>().inner().clone();
            tauri::async_runtime::block_on(gw.stop());
        }
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_window(app),
        _ => {
            let _ = app;
        }
    });
}
