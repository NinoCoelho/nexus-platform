// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Shared state of the satellite (independent of Tauri: `--headless` mode
//! uses exactly the same `Core`).

use crate::calls::CallTable;
use crate::config::{Settings, TokenStore};
use crate::policy::{ConfirmReason, PathPolicy};
use crate::protocol::APP_VERSION;
use serde::Serialize;
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use tokio::sync::{broadcast, mpsc, oneshot, watch, Notify};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ConnState {
    Unpaired,
    Connecting,
    Connected,
    Disconnected,
    Paused,
    UpdateRequired,
}

#[derive(Debug, Clone, Serialize)]
pub struct StatusView {
    pub state: ConnState,
    pub server: Option<String>,
    pub device_id: Option<String>,
    pub device_name: String,
    pub latency_ms: Option<u64>,
    pub app_version: &'static str,
    pub protocol_version: u32,
    pub min_app_version: Option<String>,
    pub last_error: Option<String>,
    pub awaiting_confirmation: usize,
    pub running_calls: usize,
    pub catalog: Vec<String>,
    pub notices_unread: u64,
}

#[derive(Debug, Clone, Serialize)]
pub struct ConfirmView {
    pub id: String,
    pub call_id: String,
    pub tool: String,
    /// EXACT command/action, no summary or truncation.
    pub command: String,
    pub destination: String,
    pub cwd: Option<String>,
    pub reason: ConfirmReason,
    pub can_trust: bool,
    pub created_at: String,
    pub queued_offline: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Activity {
    pub ts: String,
    pub call_id: String,
    pub tool: String,
    pub summary: String,
    /// ok | erro | negado | cancelado | tempo_esgotado
    pub outcome: String,
    pub duration_ms: u64,
}

#[derive(Debug, Clone)]
pub enum UiEvent {
    Status,
    Confirms,
    ConfirmRequested(ConfirmView),
    Activity(Activity),
    Notices,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Approve,
    Deny,
    /// Approves and marks the folder as trusted (only applies to the strict local layer).
    Always,
}

struct PendingConfirm {
    view: ConfirmView,
    tx: oneshot::Sender<Decision>,
}

/// Per-call cancellation receiver.
#[derive(Clone)]
pub struct CancelRx(watch::Receiver<bool>);

impl CancelRx {
    pub fn is_cancelled(&self) -> bool {
        *self.0.borrow()
    }
    pub async fn cancelled(&mut self) {
        loop {
            if *self.0.borrow() {
                return;
            }
            if self.0.changed().await.is_err() {
                std::future::pending::<()>().await;
            }
        }
    }
}

/// How long the gateway waits for a remote decision before denying.
pub const REMOTE_CONFIRM_SECS: u64 = 120;

pub struct Core {
    pub data_dir: PathBuf,
    pub settings: RwLock<Settings>,
    pub tokens: Box<dyn TokenStore>,
    pub headless: bool,
    /// Tests/headless only: approves confirmations automatically.
    pub auto_approve: AtomicBool,
    /// Local record of everything decided/executed (`<data-dir>/audit.log`).
    pub audit: crate::audit::Audit,
    /// Scripts pinned by hash (owner approvals, pending requests, immutable copies).
    pub scripts: crate::scripts::Scripts,
    /// Nonces of signed commands already seen (anti-replay, persisted).
    pub nonces: crate::signing::Nonces,
    pub events: broadcast::Sender<UiEvent>,
    pub wake: Notify,
    pub calls: Mutex<CallTable>,
    status: Mutex<StatusInner>,
    confirms: Mutex<Vec<PendingConfirm>>,
    /// Confirmations sent to the gateway (Away mode) and still unanswered.
    remote_pending: Mutex<HashSet<String>>,
    /// Last Away-mode state reported to the gateway (to only resend when it changes).
    away_sent: Mutex<Option<Option<crate::tools::desktop::AwayInfo>>>,
    activity: Mutex<VecDeque<Activity>>,
    out: Mutex<Option<mpsc::UnboundedSender<String>>>,
    cancels: Mutex<HashMap<String, watch::Sender<bool>>>,
    seq: AtomicU64,
    pub jobs: crate::tools::jobs::JobManager,
    pub notices: Mutex<crate::notices::Board>,
}

struct StatusInner {
    state: ConnState,
    latency_ms: Option<u64>,
    min_app_version: Option<String>,
    last_error: Option<String>,
    catalog: Vec<String>,
}

impl Core {
    pub fn new(data_dir: PathBuf, settings: Settings, tokens: Box<dyn TokenStore>, headless: bool) -> Arc<Core> {
        let (events, _) = broadcast::channel(256);
        let state = if settings.server.is_none() {
            ConnState::Unpaired
        } else if settings.paused {
            ConnState::Paused
        } else {
            ConnState::Disconnected
        };
        Arc::new(Core {
            audit: crate::audit::Audit::new(&data_dir),
            scripts: crate::scripts::Scripts::new(&data_dir),
            nonces: crate::signing::Nonces::new(&data_dir),
            data_dir,
            settings: RwLock::new(settings),
            tokens,
            headless,
            auto_approve: AtomicBool::new(false),
            events,
            wake: Notify::new(),
            calls: Mutex::new(CallTable::default()),
            status: Mutex::new(StatusInner {
                state,
                latency_ms: None,
                min_app_version: None,
                last_error: None,
                catalog: vec![],
            }),
            confirms: Mutex::new(vec![]),
            remote_pending: Mutex::new(HashSet::new()),
            away_sent: Mutex::new(None),
            activity: Mutex::new(VecDeque::new()),
            out: Mutex::new(None),
            cancels: Mutex::new(HashMap::new()),
            seq: AtomicU64::new(0),
            jobs: crate::tools::jobs::JobManager::default(),
            notices: Mutex::default(),
        })
    }

    pub fn emit(&self, ev: UiEvent) {
        let _ = self.events.send(ev);
    }

    pub fn settings(&self) -> Settings {
        self.settings.read().map(|s| s.clone()).unwrap_or_default()
    }

    /// Effective language of native texts: account › OS › English.
    pub fn lang(&self) -> crate::i18n::Lang {
        crate::i18n::resolve_for_account(self.settings().account_lang.as_deref())
    }

    pub fn update_settings<F: FnOnce(&mut Settings)>(&self, f: F) -> Settings {
        let (before, snapshot) = {
            let mut g = self.settings.write().expect("settings lock");
            let before = g.clone();
            f(&mut g);
            (before, g.clone())
        };
        if let Err(e) = snapshot.save(&self.data_dir) {
            crate::error!("could not save settings.json: {e}");
        }
        // The agent sees these through the server: tell it now, not at the next connection.
        if before.announced() != snapshot.announced() {
            self.send(crate::protocol::frame("device_info", crate::bridge::describe(self)));
        }
        self.emit(UiEvent::Status);
        snapshot
    }

    pub fn paths(&self) -> PathPolicy {
        PathPolicy::new(&self.settings().allowed_dirs).with_deny(&crate::config::protected_paths(&self.data_dir))
    }

    /// Changes the notice board and tells the interface (cards, list, tray count).
    pub fn with_notices(&self, f: impl FnOnce(&mut crate::notices::Board, &crate::config::Notices)) {
        let prefs = self.settings().notices;
        if let Ok(mut b) = self.notices.lock() {
            f(&mut b, &prefs);
        }
        self.emit(UiEvent::Notices);
        self.emit(UiEvent::Status);
    }

    pub fn next_seq(&self) -> u64 {
        self.seq.fetch_add(1, Ordering::Relaxed)
    }

    // --- status ----------------------------------------------------------
    pub fn conn_state(&self) -> ConnState {
        self.status.lock().map(|s| s.state).unwrap_or(ConnState::Disconnected)
    }

    pub fn set_state(&self, state: ConnState, err: Option<String>) {
        if let Ok(mut s) = self.status.lock() {
            s.state = state;
            if state == ConnState::Connected {
                s.last_error = None;
            }
            if err.is_some() {
                s.last_error = err;
            }
            if state != ConnState::Connected {
                s.latency_ms = None;
            }
        }
        self.emit(UiEvent::Status);
    }

    pub fn set_latency(&self, ms: u64) {
        if let Ok(mut s) = self.status.lock() {
            s.latency_ms = Some(ms);
        }
        self.emit(UiEvent::Status);
    }

    pub fn set_server_info(&self, min_app_version: Option<String>, catalog: Option<Vec<String>>) {
        if let Ok(mut s) = self.status.lock() {
            if min_app_version.is_some() {
                s.min_app_version = min_app_version;
            }
            if let Some(c) = catalog {
                s.catalog = c;
            }
        }
        self.emit(UiEvent::Status);
    }

    pub fn catalog(&self) -> Vec<String> {
        self.status.lock().map(|s| s.catalog.clone()).unwrap_or_default()
    }

    pub fn status_view(&self) -> StatusView {
        let st = self.settings();
        let (state, latency_ms, min_app_version, last_error, catalog) = {
            let s = self.status.lock().unwrap_or_else(|e| e.into_inner());
            (s.state, s.latency_ms, s.min_app_version.clone(), s.last_error.clone(), s.catalog.clone())
        };
        StatusView {
            state,
            server: st.server,
            device_id: st.device_id,
            device_name: st.device_name,
            latency_ms,
            app_version: APP_VERSION,
            protocol_version: crate::protocol::PROTOCOL_VERSION,
            min_app_version,
            last_error,
            awaiting_confirmation: self.confirms.lock().map(|c| c.len()).unwrap_or(0),
            running_calls: self.calls.lock().map(|c| c.running_count()).unwrap_or(0),
            catalog,
            notices_unread: self.notices.lock().map(|b| b.unread()).unwrap_or(0),
        }
    }

    // --- output (current socket) ----------------------------------------------
    pub fn set_out(&self, tx: Option<mpsc::UnboundedSender<String>>) {
        if let Ok(mut o) = self.out.lock() {
            *o = tx;
        }
    }

    /// Queues a frame on the current connection. `false` = no connection (the caller
    /// caches the result to resend on reconnect).
    pub fn send(&self, frame: String) -> bool {
        match self.out.lock() {
            Ok(o) => o.as_ref().is_some_and(|tx| tx.send(frame).is_ok()),
            Err(_) => false,
        }
    }

    // --- cancelamento ---------------------------------------------------------
    pub fn register_cancel(&self, call_id: &str) -> CancelRx {
        let (tx, rx) = watch::channel(false);
        if let Ok(mut c) = self.cancels.lock() {
            c.insert(call_id.to_string(), tx);
        }
        CancelRx(rx)
    }

    pub fn cancel(&self, call_id: &str) -> bool {
        self.cancels
            .lock()
            .ok()
            .and_then(|c| c.get(call_id).map(|tx| tx.send(true).is_ok()))
            .unwrap_or(false)
    }

    pub fn cancel_all(&self) {
        if let Ok(c) = self.cancels.lock() {
            for tx in c.values() {
                let _ = tx.send(true);
            }
        }
    }

    pub fn clear_cancel(&self, call_id: &str) {
        if let Ok(mut c) = self.cancels.lock() {
            c.remove(call_id);
        }
    }

    /// Current state of the command policy (re-read from disk on every call).
    pub fn command_policy(&self) -> crate::cmdpolicy::State {
        let s = self.settings();
        let required = !s.policy_path.is_empty();
        let path = if required { PathBuf::from(&s.policy_path) } else { crate::cmdpolicy::default_path(&self.data_dir) };
        crate::cmdpolicy::load(&path, required)
    }

    // --- confirmations -----------------------------------------------------------
    pub fn list_confirms(&self) -> Vec<ConfirmView> {
        self.confirms.lock().map(|c| c.iter().map(|p| p.view.clone()).collect()).unwrap_or_default()
    }

    /// Asks for local confirmation and waits for the decision (or the call's cancellation).
    pub async fn confirm(&self, view: ConfirmView, cancel: CancelRx) -> Decision {
        self.confirm_with_remote(view, cancel, None).await
    }

    /// Like `confirm`, but with `remote` (body of `confirm_remote`) the request also goes to the gateway
    /// for remote approval: the FIRST answer counts (Mac or phone) and, with no answer within
    /// `REMOTE_CONFIRM_SECS`, it denies (someone away does not see the local popup).
    pub async fn confirm_with_remote(
        &self,
        view: ConfirmView,
        mut cancel: CancelRx,
        remote: Option<serde_json::Value>,
    ) -> Decision {
        if self.auto_approve.load(Ordering::Relaxed) {
            crate::warn!("auto-approve active: approving '{}' without asking", view.tool);
            return Decision::Approve;
        }
        let (tx, rx) = oneshot::channel();
        let id = view.id.clone();
        if let Ok(mut c) = self.confirms.lock() {
            c.push(PendingConfirm { view: view.clone(), tx });
        }
        let timeout = if let Some(mut body) = remote {
            body["id"] = serde_json::json!(id);
            body["call_id"] = serde_json::json!(view.call_id);
            body["tool"] = serde_json::json!(view.tool);
            let exp = chrono::Utc::now() + chrono::Duration::seconds(REMOTE_CONFIRM_SECS as i64);
            body["expires_at"] = serde_json::json!(exp.to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
            if let Ok(mut r) = self.remote_pending.lock() {
                r.insert(id.clone());
            }
            self.send(crate::protocol::frame("confirm_remote", body));
            std::time::Duration::from_secs(REMOTE_CONFIRM_SECS)
        } else {
            // No answer for 24 h = refusal (never executes by default).
            std::time::Duration::from_secs(24 * 3600)
        };
        self.emit(UiEvent::ConfirmRequested(view));
        self.emit(UiEvent::Confirms);
        self.emit(UiEvent::Status);
        let mut timed_out = false;
        let decision = tokio::select! {
            d = rx => d.unwrap_or(Decision::Deny),
            _ = cancel.cancelled() => Decision::Deny,
            _ = tokio::time::sleep(timeout) => { timed_out = true; Decision::Deny }
        };
        if let Ok(mut c) = self.confirms.lock() {
            c.retain(|p| p.view.id != id);
        }
        // Still marked as remote = nobody answered via the gateway: close the request there.
        let still_remote = self.remote_pending.lock().map(|mut r| r.remove(&id)).unwrap_or(false);
        if still_remote {
            let outcome = if timed_out {
                "expired"
            } else if cancel.is_cancelled() {
                "cancelled"
            } else if decision == Decision::Deny {
                "local_denied"
            } else {
                "local_approved"
            };
            self.send(crate::protocol::frame("confirm_remote_done", serde_json::json!({"id": id, "outcome": outcome})));
        }
        self.emit(UiEvent::Confirms);
        self.emit(UiEvent::Status);
        decision
    }

    /// Decision coming from the gateway (phone). Only applies to requests that WE sent; approves or denies
    /// only that call (never "always") and closes the request there.
    pub fn resolve_remote(&self, id: &str, approve: bool) -> bool {
        let was_remote = self.remote_pending.lock().map(|mut r| r.remove(id)).unwrap_or(false);
        if !was_remote {
            return false;
        }
        let ok = self.resolve_confirm(id, if approve { Decision::Approve } else { Decision::Deny });
        let outcome = if approve { "remote_approved" } else { "remote_denied" };
        self.send(crate::protocol::frame("confirm_remote_done", serde_json::json!({"id": id, "outcome": outcome})));
        ok
    }

    /// Tells the gateway the Away-mode state when it changes (or `force` after reconnecting).
    pub fn sync_away(&self, force: bool) {
        let now = crate::tools::desktop::away_info();
        let mut last = match self.away_sent.lock() {
            Ok(l) => l,
            Err(_) => return,
        };
        if !force && last.as_ref() == Some(&now) {
            return;
        }
        let body = match &now {
            Some(a) => serde_json::json!({"active": true, "until": a.until_iso, "apps": a.apps}),
            None => serde_json::json!({"active": false, "until": null, "apps": []}),
        };
        if self.send(crate::protocol::frame("away_state", body)) || !force {
            *last = Some(now);
        }
    }

    pub fn resolve_confirm(&self, id: &str, decision: Decision) -> bool {
        let pending = self.confirms.lock().ok().and_then(|mut c| {
            c.iter().position(|p| p.view.id == id).map(|i| c.remove(i))
        });
        match pending {
            Some(p) => {
                if decision == Decision::Always {
                    if let Some(cwd) = p.view.cwd.clone().filter(|_| p.view.can_trust) {
                        self.update_settings(|s| {
                            if !s.trusted_dirs.contains(&cwd) {
                                s.trusted_dirs.push(cwd);
                            }
                        });
                    }
                }
                let _ = p.tx.send(decision);
                self.emit(UiEvent::Confirms);
                self.emit(UiEvent::Status);
                true
            }
            None => false,
        }
    }

    pub fn deny_all_confirms(&self) {
        let ids: Vec<String> = self.list_confirms().into_iter().map(|v| v.id).collect();
        for id in ids {
            self.resolve_confirm(&id, Decision::Deny);
        }
    }

    // --- atividade -----------------------------------------------------------
    pub fn record(&self, a: Activity) {
        if let Ok(mut q) = self.activity.lock() {
            q.push_front(a.clone());
            q.truncate(100);
        }
        self.emit(UiEvent::Activity(a));
    }

    pub fn recent_activity(&self) -> Vec<Activity> {
        self.activity.lock().map(|q| q.iter().cloned().collect()).unwrap_or_default()
    }
}
