// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Local settings (no secrets) and device token storage.
//!
//! The device token NEVER goes to `settings.json`: it lives in the macOS Keychain
//! (`keyring` crate). In `--headless` mode the default is to keep it in memory only.

use crate::i18n::{trv, Lang};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub const KEYCHAIN_SERVICE: &str = crate::flavor::BUNDLE_ID;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Settings {
    pub server: Option<String>,
    pub device_id: Option<String>,
    pub device_name: String,
    pub allowed_dirs: Vec<String>,
    /// Standalone app: the whole-Mac default was already given (once: removing it later is respected).
    pub local_access_applied: bool,
    /// Folders marked "Always in this folder" (they only dismiss the strict local confirmation).
    pub trusted_dirs: Vec<String>,
    pub confirm_live_mutable: bool,
    /// Unattended mode (screenless servers): LIVE calls that change something run without
    /// confirming (always inside `allowed_dirs`); offline-queue operations are refused
    /// automatically (never executed). Can only be turned on with at least one allowed folder.
    pub unattended: bool,
    /// Read-only mode: refuses ANY call that is not provably a read
    /// (local classification, not the server's): no `terminal`, no writes, no browser.
    /// File reads, `net_check` and job queries still work. Combines with `unattended`.
    pub read_only: bool,
    /// Edge profile: machine exposed to the internet that ONLY receives hooks. Refuses EVERY remote tool and
    /// advertises zero capabilities (it is not a remote shell). Takes precedence over the other profiles.
    pub edge: bool,
    /// Autonomous-profile command policy file. Empty = `<data-dir>/policy.json` (absent
    /// = no policy). Set (`--policy FILE`) = REQUIRED: if missing or invalid, refuses everything.
    pub policy_path: String,
    /// Name the agent uses in `target` (editable ONLY on the web; the app shows it, read from the server).
    pub device_alias: Option<String>,
    /// Gateway public key pinned at pairing (Tier C). Public: may live in settings.json.
    pub server_key: Option<crate::signing::ServerKey>,
    /// Signed-command requirement (the owner's local decision).
    pub signed: crate::signing::SignedMode,
    pub autostart: bool,
    pub paused: bool,
    /// Legacy (unused): the effective language comes from `account_lang` › OS › en.
    pub lang: String,
    /// Account language (`pt`|`en`|`es`) read from `/relay/whoami` after connecting; None = follow the OS.
    pub account_lang: Option<String>,
    /// Chrome executable (empty = autodetect).
    pub chrome_path: String,
    /// Code CLIs for `agent_delegate`: name -> command with `{task}` and `{model}`.
    pub delegate_agents: BTreeMap<String, String>,
    pub max_concurrent_calls: usize,
    /// Initial walkthrough completed (or dismissed). False = shows the wizard after pairing.
    pub onboarded: bool,
    /// Meeting mode: transcribe on this computer (whisper.cpp) instead of on the server. Needs the model downloaded.
    pub local_stt: bool,
    /// Which on-screen notices this computer shows.
    pub notices: Notices,
    /// Meeting language: `auto` (detect from the first utterances, then keep it) or a Whisper code (`pt`, `en`…).
    pub meeting_language: String,
}

/// One switch per kind of dialog. A Mac shows everything; on other systems only the confirmation of
/// commands that was already there. Turning one off only hides it: nothing is read or approved.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Notices {
    pub enabled: bool,
    pub messages: bool,
    pub hitl: bool,
    pub failures: bool,
    pub alarms: bool,
    pub team: bool,
    pub confirms: bool,
}

impl Default for Notices {
    fn default() -> Self {
        let on = cfg!(target_os = "macos");
        Notices { enabled: true, messages: on, hitl: on, failures: on, alarms: on, team: on, confirms: true }
    }
}

impl Notices {
    pub fn set(&mut self, kind: &str, on: bool) -> bool {
        let slot = match kind {
            "enabled" => &mut self.enabled,
            "messages" => &mut self.messages,
            "hitl" => &mut self.hitl,
            "failures" => &mut self.failures,
            "alarms" => &mut self.alarms,
            "team" => &mut self.team,
            "confirms" => &mut self.confirms,
            _ => return false,
        };
        *slot = on;
        true
    }

    pub fn shows_confirms(&self) -> bool {
        self.enabled && self.confirms
    }
}

impl Default for Settings {
    fn default() -> Self {
        let mut agents = BTreeMap::new();
        agents.insert("claude".into(), "claude -p {task}".into());
        agents.insert("codex".into(), "codex exec {task}".into());
        agents.insert("opencode".into(), "opencode run {task}".into());
        Settings {
            server: None,
            device_id: None,
            device_name: String::new(),
            allowed_dirs: vec![],
            local_access_applied: false,
            trusted_dirs: vec![],
            confirm_live_mutable: true,
            unattended: false,
            read_only: false,
            edge: false,
            policy_path: String::new(),
            device_alias: None,
            server_key: None,
            signed: crate::signing::SignedMode::Auto,
            autostart: false,
            paused: false,
            lang: "pt-BR".into(),
            account_lang: None,
            chrome_path: String::new(),
            delegate_agents: agents,
            max_concurrent_calls: 8,
            onboarded: false,
            // the standalone app has its server on this computer: transcribing here is the better default
            local_stt: crate::flavor::STANDALONE,
            notices: Notices::default(),
            meeting_language: "auto".into(),
        }
    }
}

/// Device profile, defined locally by the owner (never by the server).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Profile {
    /// A person's machine: the owner confirms whatever changes something.
    Interactive,
    /// Server with nobody in front: runs without confirming, within the folders and the command policy.
    Autonomous,
    /// Queries only.
    Observer,
    /// Only receives hooks: no remote tool.
    Edge,
}

impl Settings {
    pub fn profile(&self) -> Profile {
        if self.edge {
            Profile::Edge
        } else if self.read_only {
            Profile::Observer
        } else if self.unattended {
            Profile::Autonomous
        } else {
            Profile::Interactive
        }
    }

    /// Standalone app: the agent works on its owner's own Mac, so everything is reachable by default.
    /// The first folder is where commands start: `home`, unless the owner already chose one.
    pub fn apply_local_access(&mut self, home: &str) {
        if self.local_access_applied {
            return;
        }
        self.local_access_applied = true;
        if self.allowed_dirs.is_empty() {
            self.allowed_dirs.push(home.to_string());
        }
        if !self.allowed_dirs.iter().any(|d| d == "/") {
            self.allowed_dirs.push("/".into());
        }
    }

    /// The part of the settings that the server shows to the agent (`bridge::describe`).
    pub fn announced(&self) -> (&[String], Profile, bool, bool) {
        (&self.allowed_dirs, self.profile(), self.read_only, self.unattended)
    }

    pub fn load(dir: &Path) -> Settings {
        std::fs::read_to_string(dir.join("settings.json"))
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, dir: &Path) -> std::io::Result<()> {
        std::fs::create_dir_all(dir)?;
        let tmp = dir.join("settings.json.tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(self).unwrap_or_default())?;
        std::fs::rename(tmp, dir.join("settings.json"))
    }
}

/// Data folder of the server that ships inside the standalone app.
pub fn standalone_home() -> PathBuf {
    std::env::var_os("NEXUS_STANDALONE_HOME").map(PathBuf::from).unwrap_or_else(|| {
        std::env::var_os("HOME").map(PathBuf::from).unwrap_or_default().join(".nexus-standalone")
    })
}

/// Paths no file tool may touch, even inside an allowed folder: this app's own data (approvals,
/// audit, policy) and, in the standalone app, the secrets of its server.
pub fn protected_paths(data_dir: &Path) -> Vec<PathBuf> {
    let mut out = vec![data_dir.to_path_buf()];
    if crate::flavor::STANDALONE {
        out.extend(server_secrets(&standalone_home()));
    }
    out
}

fn server_secrets(home: &Path) -> Vec<PathBuf> {
    ["jwt_secret", "relay-signing.key", "platform.db", "platform.db-wal", "platform.db-shm"]
        .iter()
        .map(|f| home.join(f))
        .collect()
}

pub fn default_data_dir() -> PathBuf {
    if let Some(p) = std::env::var_os("NEXUS_SATELLITE_DATA_DIR") {
        return PathBuf::from(p);
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."));
    if cfg!(target_os = "macos") {
        home.join("Library/Application Support").join(crate::flavor::BUNDLE_ID)
    } else {
        std::env::var_os("XDG_DATA_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".local/share"))
            .join("nexus-satellite")
    }
}

pub fn logs_dir(data_dir: &Path) -> PathBuf {
    data_dir.join("logs")
}

/// Normalizes the server URL: no trailing slash, http(s)/ws(s) scheme required.
pub fn normalize_server(input: &str, lang: Lang) -> Result<String, String> {
    let t = input.trim().trim_end_matches('/');
    let with_scheme = if t.contains("://") { t.to_string() } else { format!("https://{t}") };
    let u = url::Url::parse(&with_scheme).map_err(|e| trv(lang, "err.serverUrl", &[("e", &e.to_string())]))?;
    let scheme = match u.scheme() {
        "https" | "wss" => "https",
        "http" | "ws" => "http",
        other => return Err(trv(lang, "err.scheme", &[("scheme", other)])),
    };
    let host = u.host_str().ok_or_else(|| trv(lang, "err.noHost", &[]))?;
    let loopback = matches!(host, "localhost" | "127.0.0.1" | "::1" | "[::1]");
    if scheme == "http" && !loopback && !is_tailnet_host(host) {
        return Err(trv(lang, "err.tlsRequired", &[]));
    }
    let port = u.port().map(|p| format!(":{p}")).unwrap_or_default();
    let host_fmt = if host.contains(':') { format!("[{host}]") } else { host.to_string() };
    Ok(format!("{scheme}://{host_fmt}{port}{}", u.path().trim_end_matches('/')))
}

/// Tailnet machines (`*.ts.net` or IP 100.64.0.0/10): the network is already end-to-end encrypted
/// by WireGuard, so plain HTTP is acceptable (same rule as the iOS app).
pub fn is_tailnet_host(host: &str) -> bool {
    let h = host.trim_end_matches('.').to_ascii_lowercase();
    if h == "ts.net" || h.ends_with(".ts.net") {
        return true;
    }
    match h.parse::<std::net::Ipv4Addr>() {
        Ok(ip) => {
            let o = ip.octets();
            o[0] == 100 && (64..=127).contains(&o[1])
        }
        Err(_) => false,
    }
}

/// `https://x/y` -> `wss://x/y/relay/ws`
pub fn ws_url(server: &str) -> String {
    let base = server.trim_end_matches('/');
    let ws = if let Some(r) = base.strip_prefix("https://") {
        format!("wss://{r}")
    } else if let Some(r) = base.strip_prefix("http://") {
        format!("ws://{r}")
    } else {
        base.to_string()
    };
    format!("{ws}/relay/ws")
}

// --- device token storage --------------------------------------

pub trait TokenStore: Send + Sync {
    fn get(&self, server: &str) -> Option<String>;
    fn set(&self, server: &str, token: &str) -> Result<(), String>;
    fn delete(&self, server: &str);
}

pub struct KeychainStore;

impl KeychainStore {
    fn entry(server: &str) -> Result<keyring::Entry, String> {
        // Dev only: a dev build paired to the same server as the installed app would otherwise share
        // (and overwrite) its keychain item. Use together with NEXUS_SATELLITE_DATA_DIR.
        let svc = std::env::var("NEXUS_SATELLITE_KEYCHAIN_SERVICE").unwrap_or_else(|_| KEYCHAIN_SERVICE.to_string());
        keyring::Entry::new(&svc, server).map_err(|e| e.to_string())
    }
}

impl TokenStore for KeychainStore {
    fn get(&self, server: &str) -> Option<String> {
        Self::entry(server).ok()?.get_password().ok()
    }
    fn set(&self, server: &str, token: &str) -> Result<(), String> {
        Self::entry(server)?.set_password(token).map_err(|e| format!("Keychain: {e}"))
    }
    fn delete(&self, server: &str) {
        if let Ok(e) = Self::entry(server) {
            let _ = e.delete_credential();
        }
    }
}

/// Memory only (headless mode / tests): the process is the sole owner of the token.
#[derive(Default)]
pub struct MemoryStore(Mutex<BTreeMap<String, String>>);

impl TokenStore for MemoryStore {
    fn get(&self, server: &str) -> Option<String> {
        self.0.lock().ok()?.get(server).cloned()
    }
    fn set(&self, server: &str, token: &str) -> Result<(), String> {
        self.0.lock().map_err(|e| e.to_string())?.insert(server.into(), token.into());
        Ok(())
    }
    fn delete(&self, server: &str) {
        if let Ok(mut g) = self.0.lock() {
            g.remove(server);
        }
    }
}

/// Token in a file (`device-token.json`, 0600 on Unix) for servers without Keychain that
/// need to reconnect on their own after a restart (`--persist-token`).
pub struct FileStore {
    path: PathBuf,
    lock: Mutex<()>,
}

impl FileStore {
    pub fn new(data_dir: &Path) -> Self {
        FileStore { path: data_dir.join("device-token.json"), lock: Mutex::new(()) }
    }

    fn read(&self) -> BTreeMap<String, String> {
        std::fs::read_to_string(&self.path).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
    }

    fn write(&self, map: &BTreeMap<String, String>) -> Result<(), String> {
        use std::io::Write;
        if let Some(dir) = self.path.parent() {
            std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
        let tmp = self.path.with_extension("json.tmp");
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600); // the token is never readable by other users
        }
        let mut f = opts.open(&tmp).map_err(|e| e.to_string())?;
        f.write_all(&serde_json::to_vec(map).unwrap_or_default()).map_err(|e| e.to_string())?;
        drop(f);
        std::fs::rename(&tmp, &self.path).map_err(|e| e.to_string())
    }
}

impl TokenStore for FileStore {
    fn get(&self, server: &str) -> Option<String> {
        let _g = self.lock.lock().ok()?;
        self.read().get(server).cloned()
    }
    fn set(&self, server: &str, token: &str) -> Result<(), String> {
        let _g = self.lock.lock().map_err(|e| e.to_string())?;
        let mut m = self.read();
        m.insert(server.into(), token.into());
        self.write(&m)
    }
    fn delete(&self, server: &str) {
        if let Ok(_g) = self.lock.lock() {
            let mut m = self.read();
            if m.remove(server).is_some() {
                let _ = self.write(&m);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_access_is_given_once() {
        let mut s = Settings::default();
        assert!(s.allowed_dirs.is_empty(), "the paired satellite starts with no folder");
        s.apply_local_access("/Users/ana");
        assert_eq!(s.allowed_dirs, ["/Users/ana", "/"], "commands start in the home folder");
        s.allowed_dirs.retain(|d| d != "/");
        s.apply_local_access("/Users/ana");
        assert_eq!(s.allowed_dirs, ["/Users/ana"], "the owner narrowed it");
        let mut s = Settings { allowed_dirs: vec!["/work".into()], ..Settings::default() };
        s.apply_local_access("/Users/ana");
        assert_eq!(s.allowed_dirs, ["/work", "/"], "the chosen default folder stays first");
        assert!(s.confirm_live_mutable && !s.unattended, "changes still ask");
    }

    #[test]
    fn whole_disk_access_excludes_the_server_secrets() {
        let home = std::env::temp_dir().join(format!("nexus-secrets-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&home).unwrap();
        for f in ["jwt_secret", "platform.db", "notes.md"] {
            std::fs::write(home.join(f), "x").unwrap();
        }
        // "/" is the whole disk only on unix; on Windows it is just the current drive's root, and
        // the temp home may live on another drive. The property under test is the same either way:
        // broad access lets ordinary files through but the deny list still carves the secrets out.
        let root = if cfg!(windows) { std::env::temp_dir() } else { PathBuf::from("/") };
        let pol = crate::policy::PathPolicy::new(&[root.to_str().unwrap()])
            .with_deny(&server_secrets(&home));
        let ok = |f: &str| pol.resolve(home.join(f).to_str().unwrap(), None).is_ok();
        assert!(ok("notes.md") && !ok("jwt_secret") && !ok("platform.db"));
        #[cfg(unix)]
        assert!(pol.resolve("/usr/bin", None).is_ok());
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn edge_profile_wins_over_the_others() {
        let s = Settings { edge: true, read_only: true, unattended: true, ..Settings::default() };
        assert_eq!(s.profile(), Profile::Edge);
        assert_eq!(serde_json::to_string(&s.profile()).unwrap(), "\"edge\"");
        assert_eq!(Settings::default().profile(), Profile::Interactive);
    }

    #[test]
    fn file_store_roundtrip_and_private_mode() {
        let dir = tempfile::tempdir().unwrap();
        let st = FileStore::new(dir.path());
        assert_eq!(st.get("https://a"), None);
        st.set("https://a", "tok-a").unwrap();
        st.set("https://b", "tok-b").unwrap();
        // another instance (process restart) sees the token
        assert_eq!(FileStore::new(dir.path()).get("https://a").as_deref(), Some("tok-a"));
        st.delete("https://a");
        assert_eq!(st.get("https://a"), None);
        assert_eq!(st.get("https://b").as_deref(), Some("tok-b"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(dir.path().join("device-token.json")).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }
    }

    #[test]
    fn server_normalization_enforces_tls_off_loopback() {
        assert_eq!(normalize_server("nexus.exemplo.com", Lang::Pt).unwrap(), "https://nexus.exemplo.com");
        assert_eq!(normalize_server("https://a.b/", Lang::Pt).unwrap(), "https://a.b");
        assert_eq!(normalize_server("http://127.0.0.1:18900", Lang::Pt).unwrap(), "http://127.0.0.1:18900");
        assert!(normalize_server("http://nexus.exemplo.com", Lang::Pt).is_err());
        assert!(normalize_server("http://nexus.exemplo.com", Lang::Es).unwrap_err().contains("TLS es obligatorio"));
        assert!(normalize_server("ftp://x", Lang::En).is_err());
        // tailnet: plain HTTP allowed (WireGuard already encrypts); outside it, not
        assert_eq!(
            normalize_server("http://nino-max.bonito-halosaur.ts.net:18900", Lang::Pt).unwrap(),
            "http://nino-max.bonito-halosaur.ts.net:18900"
        );
        assert!(normalize_server("http://100.86.50.14:18900", Lang::Pt).is_ok());
        assert!(normalize_server("http://100.128.0.1", Lang::Pt).is_err());
        assert!(normalize_server("http://evilts.net", Lang::Pt).is_err());
    }

    #[test]
    fn ws_url_mapping() {
        assert_eq!(ws_url("https://a.b"), "wss://a.b/relay/ws");
        assert_eq!(ws_url("http://127.0.0.1:1/"), "ws://127.0.0.1:1/relay/ws");
    }

    #[test]
    fn settings_roundtrip_has_no_token_field() {
        let d = tempfile::tempdir().unwrap();
        let s = Settings { server: Some("https://x".into()), ..Settings::default() };
        s.save(d.path()).unwrap();
        let raw = std::fs::read_to_string(d.path().join("settings.json")).unwrap();
        assert!(!raw.to_lowercase().contains("token"));
        assert_eq!(Settings::load(d.path()), s);
    }

    #[test]
    fn memory_store_roundtrip() {
        let m = MemoryStore::default();
        assert!(m.get("s").is_none());
        m.set("s", "t").unwrap();
        assert_eq!(m.get("s").as_deref(), Some("t"));
        m.delete("s");
        assert!(m.get("s").is_none());
    }

    #[test]
    fn a_mac_shows_every_notice_and_older_settings_get_the_default() {
        let mac = cfg!(target_os = "macos");
        let old: Settings = serde_json::from_str(r#"{"server": "https://x.test"}"#).unwrap();
        let n = old.notices;
        assert_eq!([n.messages, n.hitl, n.failures, n.alarms, n.team], [mac; 5]);
        assert!(n.enabled && n.shows_confirms());
        let partial: Settings = serde_json::from_str(r#"{"notices": {"hitl": false}}"#).unwrap();
        assert_eq!((partial.notices.hitl, partial.notices.messages), (false, mac));
        let mut n = partial.notices;
        assert!(n.set("confirms", false) && !n.shows_confirms());
        assert!(!n.set("unknown", true));
    }
}
