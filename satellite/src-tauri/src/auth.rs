// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Device credential: short-lived access token + rotating refresh (Tier B).
//!
//! The `TokenStore` keeps ONE string per server. New format = JSON
//! `{"a":access,"r":refresh,"e":unix_exp}`; the old format (the raw, permanent token) keeps
//! reading and working — the server only issues the new pair to whoever asks (`refresh:true`).
//!
//! Regras:
//! - renews when fewer than `SKEW_S` remain until expiry (or forcibly, if the server denied an access that
//!   looked valid locally: skewed clock);
//! - ONE renewal at a time (`Mutex`): two concurrent rotations would make the second present an
//!   already-rotated refresh, and the server treats reuse outside the grace as theft and revokes;
//! - only `401/403` from the refresh = dead credential (re-pair). Network/5xx/429 = try later: a
//!   server offline for days must not unpair the device.

use crate::core::Core;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::time::Duration;

/// Renewal lead time: does not let the access expire in the middle of a connection/call.
const SKEW_S: i64 = 60;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Creds {
    pub access: String,
    pub refresh: Option<String>,
    /// Unix time (s) at which the access expires; `None` = permanent token (old format).
    pub exp: Option<i64>,
}

#[derive(Serialize, Deserialize)]
struct Stored {
    a: String,
    r: String,
    e: i64,
}

impl Creds {
    pub fn legacy(token: &str) -> Creds {
        Creds { access: token.to_string(), refresh: None, exp: None }
    }

    pub fn rotating(access: &str, refresh: &str, expires_in: i64) -> Creds {
        Creds { access: access.into(), refresh: Some(refresh.into()), exp: Some(now() + expires_in.max(0)) }
    }

    pub fn encode(&self) -> String {
        match (&self.refresh, self.exp) {
            (Some(r), Some(e)) => serde_json::to_string(&Stored { a: self.access.clone(), r: r.clone(), e }).unwrap_or_default(),
            _ => self.access.clone(),
        }
    }

    pub fn decode(raw: &str) -> Creds {
        if raw.starts_with('{') {
            if let Ok(s) = serde_json::from_str::<Stored>(raw) {
                return Creds { access: s.a, refresh: Some(s.r), exp: Some(s.e) };
            }
        }
        Creds::legacy(raw)
    }

    fn needs_refresh(&self, skew: i64) -> bool {
        self.refresh.is_some() && self.exp.is_none_or(|e| e - now() <= skew)
    }
}

fn now() -> i64 {
    chrono::Utc::now().timestamp()
}

#[derive(Debug, PartialEq, Eq)]
pub enum AuthError {
    /// Nothing stored for this server.
    Missing,
    /// The server refused the refresh (revoked, expired or reused): only re-pairing helps.
    Dead,
    /// No network / temporary error: try again later, without unpairing.
    Transient(String),
}

static LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

/// Access token usable now (renewing if needed). `force` = renew even if it looks valid.
pub async fn access_token(core: &Core, server: &str, force: bool) -> Result<String, AuthError> {
    let _g = LOCK.lock().await;
    let creds = Creds::decode(&core.tokens.get(server).ok_or(AuthError::Missing)?);
    if !(force && creds.refresh.is_some()) && !creds.needs_refresh(SKEW_S) {
        return Ok(creds.access);
    }
    let refresh = creds.refresh.clone().ok_or(AuthError::Missing)?;
    let device_id = core.settings().device_id.unwrap_or_default();
    let fresh = exchange(server, &device_id, &refresh).await?;
    // Persist BEFORE using: the old refresh only has the server's short grace.
    core.tokens.set(server, &fresh.encode()).map_err(AuthError::Transient)?;
    Ok(fresh.access)
}

async fn exchange(server: &str, device_id: &str, refresh: &str) -> Result<Creds, AuthError> {
    let r = reqwest::Client::new()
        .post(format!("{server}/satellite/refresh"))
        .json(&serde_json::json!({ "device_id": device_id, "refresh_token": refresh }))
        .timeout(Duration::from_secs(15))
        .send()
        .await
        .map_err(|e| AuthError::Transient(e.to_string()))?;
    match r.status().as_u16() {
        200 => {
            let v: Value = r.json().await.map_err(|e| AuthError::Transient(e.to_string()))?;
            let s = |k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
            match (s("device_token"), s("refresh_token")) {
                (Some(a), Some(r)) => Ok(Creds::rotating(&a, &r, v.get("expires_in").and_then(Value::as_i64).unwrap_or(900))),
                _ => Err(AuthError::Transient("incomplete refresh response".into())),
            }
        }
        400 | 401 | 403 => Err(AuthError::Dead),
        c => Err(AuthError::Transient(format!("HTTP {c}"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn legacy_token_roundtrips_as_plain_string() {
        let c = Creds::decode("abc-DEF_123");
        assert_eq!(c, Creds::legacy("abc-DEF_123"));
        assert_eq!(c.encode(), "abc-DEF_123"); // the old format does not change shape
        assert!(!c.needs_refresh(SKEW_S)); // permanent: never renews
    }

    #[test]
    fn rotating_roundtrips_and_decides_refresh_by_expiry() {
        let c = Creds::rotating("acc", "ref", 900);
        let back = Creds::decode(&c.encode());
        assert_eq!(back, c);
        assert!(!back.needs_refresh(SKEW_S));
        let almost = Creds { exp: Some(now() + 30), ..back.clone() };
        assert!(almost.needs_refresh(SKEW_S)); // within the lead time
        assert!(Creds { exp: Some(now() - 5), ..back }.needs_refresh(SKEW_S));
    }

    #[test]
    fn corrupt_json_falls_back_to_legacy_instead_of_panicking() {
        let c = Creds::decode("{not json");
        assert_eq!(c.refresh, None);
    }
}
