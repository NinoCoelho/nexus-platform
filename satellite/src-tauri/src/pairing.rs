// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Pairing: `nexus://pair?...` link, manual code (server + code) and
//! validation of the device token WITHOUT consuming the pairing window.

use crate::auth::Creds;
use crate::config::normalize_server;
use crate::signing::ServerKey;
use crate::core::{ConnState, Core};
use crate::i18n::{tr, trv, Lang};
use serde_json::Value;
use std::sync::Arc;
use std::time::Duration;

#[derive(Debug, PartialEq)]
pub struct PairLink {
    pub server: String,
    pub code: String,
    pub device_id: Option<String>,
}

/// `nexus://pair?gateway=…&token=…&device=…` (also accepts `nexusplatform://`,
/// emitted by the onboarding card, and the `server`/`code` aliases).
pub fn parse_deep_link(raw: &str) -> Result<PairLink, String> {
    let u = url::Url::parse(raw.trim()).map_err(|e| format!("invalid link: {e}"))?;
    if !matches!(u.scheme(), "nexus" | "nexusplatform") || u.host_str() != Some("pair") {
        return Err("not a Nexus pairing link".into());
    }
    let q: std::collections::HashMap<_, _> = u.query_pairs().into_owned().collect();
    let get = |keys: &[&str]| keys.iter().find_map(|k| q.get(*k).cloned()).filter(|v| !v.is_empty());
    let server = get(&["gateway", "server", "servidor"]).ok_or("link without the server address")?;
    let code = get(&["token", "code", "codigo"]).ok_or("link without the pairing code")?;
    Ok(PairLink { server, code, device_id: get(&["device", "device_id"]) })
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum TokenStatus {
    Valid,
    /// 401/403: token nonexistent, expired or revoked.
    Invalid,
    /// No network / 5xx: nothing can be asserted.
    Unknown,
}

pub struct Whoami {
    pub device_id: String,
    pub name: String,
    /// Device alias (the agent's `target`); empty = old server, without the field.
    pub alias: String,
    /// Account language, if the server reports it: `None` = field absent (leave untouched),
    /// `Some(None)` = account without a language (follow the OS), `Some(Some(x))` = the account's language.
    pub language: Option<Option<String>>,
}

async fn whoami(server: &str, token: &str) -> Result<Whoami, TokenStatus> {
    let r = reqwest::Client::new()
        .get(format!("{server}/relay/whoami"))
        .bearer_auth(token)
        .timeout(Duration::from_secs(10))
        .send()
        .await
        .map_err(|_| TokenStatus::Unknown)?;
    match r.status().as_u16() {
        200 => {
            let v: Value = r.json().await.map_err(|_| TokenStatus::Unknown)?;
            Ok(Whoami {
                device_id: v.get("device_id").and_then(Value::as_str).unwrap_or("").to_string(),
                name: v.get("name").and_then(Value::as_str).unwrap_or("").to_string(),
                alias: v.get("alias").and_then(Value::as_str).unwrap_or("").to_string(),
                language: v.get("language").map(|l| l.as_str().map(str::to_string)),
            })
        }
        401 | 403 => Err(TokenStatus::Invalid),
        _ => Err(TokenStatus::Unknown),
    }
}

/// Saves the account language (normalized to pt/en/es) only if it changed; `update_settings` already
/// emits `UiEvent::Status`, which rebuilds the tray menu and notifies the window.
pub fn apply_account_lang(core: &Core, language: Option<Option<String>>) {
    let Some(l) = language else { return };
    let norm = l.as_deref().and_then(crate::i18n::match_lang).map(|x| x.code().to_string());
    if core.settings().account_lang != norm {
        core.update_settings(|s| s.account_lang = norm);
    }
}

/// After connecting: asks again for the account language (changed on the site → changes here).
pub async fn refresh_account_lang(core: Arc<Core>, server: String, token: String) {
    if let Ok(w) = whoami(&server, &token).await {
        // the alias changes on the web: reflect it here without re-pairing
        let alias = Some(w.alias).filter(|a| !a.is_empty());
        if alias.is_some() && core.settings().device_alias != alias {
            core.update_settings(|s| s.device_alias = alias);
        }
        apply_account_lang(&core, w.language);
    }
}

fn parse_server_key(v: Option<&Value>) -> Option<ServerKey> {
    let v = v?;
    let (kid, key) = (v.get("kid")?.as_str()?, v.get("public_key")?.as_str()?);
    (v.get("alg").and_then(Value::as_str).unwrap_or("ed25519") == "ed25519" && !kid.is_empty() && !key.is_empty())
        .then(|| ServerKey { kid: kid.into(), key: key.into() })
}

/// Satellite paired before Tier C (or a server that started signing later): fetches the key ONCE
/// and pins it. Only runs without a pin; replacing an existing pin requires pairing again (otherwise a
/// compromised server would simply swap the key and defeat the verification).
pub async fn ensure_server_key(core: &Core, server: &str, access: &str) {
    if core.settings().server_key.is_some() {
        return;
    }
    let Ok(r) = reqwest::Client::new()
        .get(format!("{server}/satellite/server-key"))
        .bearer_auth(access)
        .timeout(Duration::from_secs(10))
        .send()
        .await
    else {
        return;
    };
    if !r.status().is_success() {
        return; // old server (404): continues without a signature in `Auto`
    }
    if let Some(k) = parse_server_key(r.json::<Value>().await.ok().as_ref()) {
        crate::info!("gateway key pinned ({})", k.kid);
        core.update_settings(|s| {
            if s.server_key.is_none() {
                s.server_key = Some(k);
            }
        });
    }
}

/// Checks the stored credential, renewing the access if needed. `Invalid` only when the server
/// actually refuses it (dead refresh, or access denied even after a forced renewal); network = `Unknown`.
pub async fn verify(core: &Core, server: &str) -> TokenStatus {
    use crate::auth::{access_token, AuthError};
    let tok = match access_token(core, server, false).await {
        Ok(t) => t,
        Err(AuthError::Transient(_)) => return TokenStatus::Unknown,
        Err(_) => return TokenStatus::Invalid,
    };
    match whoami(server, &tok).await {
        Ok(_) => TokenStatus::Valid,
        Err(TokenStatus::Invalid) => {
            // access denied despite looking valid (skewed clock): a forced renewal decides
            match access_token(core, server, true).await {
                Ok(t2) if t2 != tok => whoami(server, &t2).await.map_or_else(|s| s, |_| TokenStatus::Valid),
                Ok(_) => TokenStatus::Invalid,
                Err(AuthError::Transient(_)) => TokenStatus::Unknown,
                Err(_) => TokenStatus::Invalid,
            }
        }
        Err(s) => s,
    }
}

fn computer_name(lang: Lang) -> String {
    std::process::Command::new("scutil")
        .args(["--get", "ComputerName"])
        .output()
        .ok()
        .and_then(|o| String::from_utf8(o.stdout).ok())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| std::env::var("HOSTNAME").ok())
        .unwrap_or_else(|| tr(lang, "confirm.thisComputer"))
}

/// Exchanges the pairing code (single use, 10 min) for the device token. The permanent
/// token never goes through a URL: it only comes back in this response.
async fn exchange_code(server: &str, code: &str, name: &str) -> Result<(Creds, Option<ServerKey>), TokenStatus> {
    let r = reqwest::Client::new()
        .post(format!("{server}/satellite/pair"))
        .json(&serde_json::json!({ "code": code, "name": name, "refresh": true }))
        .timeout(Duration::from_secs(15))
        .send()
        .await
        .map_err(|_| TokenStatus::Unknown)?;
    match r.status().as_u16() {
        200 => {
            let v: Value = r.json().await.map_err(|_| TokenStatus::Unknown)?;
            let access = v.get("device_token").and_then(Value::as_str).ok_or(TokenStatus::Unknown)?;
            // old server does not know `refresh`: returns only the permanent token
            let creds = match v.get("refresh_token").and_then(Value::as_str) {
                Some(r) => Creds::rotating(access, r, v.get("expires_in").and_then(Value::as_i64).unwrap_or(900)),
                None => Creds::legacy(access),
            };
            Ok((creds, parse_server_key(v.get("server_key"))))
        }
        400 | 401 | 403 | 404 | 429 => Err(TokenStatus::Invalid),
        _ => Err(TokenStatus::Unknown),
    }
}

/// Exchanges the code on the server, validates the token, stores it (Keychain) and turns the bridge on.
pub async fn pair(core: &Arc<Core>, server: &str, code: &str) -> Result<(), String> {
    let lang = core.lang();
    let server = normalize_server(server, lang)?;
    let code = code.trim();
    if code.is_empty() {
        return Err(tr(lang, "err.codeRequired"));
    }
    let name = core.settings().device_name;
    let name = if name.is_empty() { computer_name(lang) } else { name };
    let fail = |s: TokenStatus| match s {
        TokenStatus::Invalid => tr(lang, "err.codeInvalid"),
        _ => trv(lang, "err.cannotReach", &[("server", &server)]),
    };
    let (creds, server_key) = exchange_code(&server, code, &name).await.map_err(fail)?;
    let who = whoami(&server, &creds.access).await.map_err(fail)?;
    // Server/device switch: clears the old token.
    if let Some(old) = core.settings().server.filter(|s| *s != server) {
        core.tokens.delete(&old);
    }
    core.tokens.set(&server, &creds.encode())?;
    core.update_settings(|s| {
        s.server = Some(server.clone());
        s.device_id = Some(who.device_id.clone());
        s.device_alias = Some(who.alias.clone()).filter(|a| !a.is_empty());
        s.server_key = server_key.clone(); // pin of the key that signs commands (Tier C)
        if s.device_name.is_empty() {
            s.device_name = computer_name(lang);
        }
        s.paused = false;
    });
    apply_account_lang(core, who.language.clone());
    crate::info!("paired with {server} as {}", who.device_id);
    core.set_state(ConnState::Disconnected, None);
    core.wake.notify_waiters();
    Ok(())
}

/// Forgets the pairing: deletes the token, drops the connection and confirmations.
pub fn unpair(core: &Arc<Core>, reason: Option<String>) {
    if let Some(server) = core.settings().server {
        core.tokens.delete(&server);
    }
    core.update_settings(|s| {
        s.server = None;
        s.device_id = None;
        s.device_alias = None;
        s.server_key = None;
    });
    core.cancel_all();
    core.deny_all_confirms();
    core.set_out(None);
    core.set_state(ConnState::Unpaired, reason);
    core.wake.notify_waiters();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_both_schemes_and_aliases() {
        let a = parse_deep_link("nexus://pair?gateway=https%3A%2F%2Fnx.example&token=abc123&device=dev-1").unwrap();
        assert_eq!(a, PairLink { server: "https://nx.example".into(), code: "abc123".into(), device_id: Some("dev-1".into()) });
        let b = parse_deep_link("nexusplatform://pair?server=http://127.0.0.1:1&code=zzz").unwrap();
        assert_eq!(b.code, "zzz");
        assert_eq!(b.device_id, None);
    }

    #[test]
    fn rejects_foreign_links() {
        assert!(parse_deep_link("https://x/pair?token=1").is_err());
        assert!(parse_deep_link("nexus://other?token=1&gateway=x").is_err());
        assert!(parse_deep_link("nexus://pair?gateway=x").is_err());
        assert!(parse_deep_link("lixo").is_err());
    }
}
