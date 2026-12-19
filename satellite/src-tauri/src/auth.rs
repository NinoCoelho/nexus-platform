// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Credencial do dispositivo: access token curto + refresh rotativo (Tier B).
//!
//! O `TokenStore` guarda UMA string por servidor. Formato novo = JSON
//! `{"a":access,"r":refresh,"e":unix_exp}`; o formato antigo (o token cru, permanente) continua
//! lendo e funcionando — o servidor só emite o par novo a quem pede (`refresh:true`).
//!
//! Regras:
//! - renova quando faltam < `SKEW_S` para vencer (ou à força, se o servidor negou um access que
//!   localmente parecia válido: relógio torto);
//! - UMA renovação por vez (`Mutex`): duas rotações concorrentes fariam a segunda apresentar um
//!   refresh já rotacionado, e o servidor trata reuso fora da graça como roubo e revoga;
//! - só `401/403` do refresh = credencial morta (reparear). Rede/5xx/429 = tentar depois: um
//!   servidor offline por dias não pode desparear o dispositivo.

use crate::core::Core;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::time::Duration;

/// Antecedência da renovação: não deixa o access vencer no meio de uma conexão/chamada.
const SKEW_S: i64 = 60;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Creds {
    pub access: String,
    pub refresh: Option<String>,
    /// Unix (s) em que o access vence; `None` = token permanente (formato antigo).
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
    /// Nada guardado para este servidor.
    Missing,
    /// O servidor recusou o refresh (revogado, expirado ou reusado): só repareando.
    Dead,
    /// Sem rede / erro temporário: tentar de novo depois, sem desparear.
    Transient(String),
}

static LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

/// Access token utilizável agora (renovando se preciso). `force` = renovar mesmo que pareça válido.
pub async fn access_token(core: &Core, server: &str, force: bool) -> Result<String, AuthError> {
    let _g = LOCK.lock().await;
    let creds = Creds::decode(&core.tokens.get(server).ok_or(AuthError::Missing)?);
    if !(force && creds.refresh.is_some()) && !creds.needs_refresh(SKEW_S) {
        return Ok(creds.access);
    }
    let refresh = creds.refresh.clone().ok_or(AuthError::Missing)?;
    let device_id = core.settings().device_id.unwrap_or_default();
    let fresh = exchange(server, &device_id, &refresh).await?;
    // Persistir ANTES de usar: o refresh antigo só tem a graça curta do servidor.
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
                _ => Err(AuthError::Transient("resposta de refresh incompleta".into())),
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
        assert_eq!(c.encode(), "abc-DEF_123"); // o formato antigo não muda de forma
        assert!(!c.needs_refresh(SKEW_S)); // permanente: nunca renova
    }

    #[test]
    fn rotating_roundtrips_and_decides_refresh_by_expiry() {
        let c = Creds::rotating("acc", "ref", 900);
        let back = Creds::decode(&c.encode());
        assert_eq!(back, c);
        assert!(!back.needs_refresh(SKEW_S));
        let almost = Creds { exp: Some(now() + 30), ..back.clone() };
        assert!(almost.needs_refresh(SKEW_S)); // dentro da antecedência
        assert!(Creds { exp: Some(now() - 5), ..back }.needs_refresh(SKEW_S));
    }

    #[test]
    fn corrupt_json_falls_back_to_legacy_instead_of_panicking() {
        let c = Creds::decode("{not json");
        assert_eq!(c.refresh, None);
    }
}
