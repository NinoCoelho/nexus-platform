//! Pareamento: link `nexus://pair?...`, código manual (servidor + código) e
//! validação do device token SEM consumir a janela de pareamento.

use crate::config::normalize_server;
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

/// `nexus://pair?gateway=…&token=…&device=…` (também aceita `nexusplatform://`,
/// emitido pelo card de onboarding, e os apelidos `server`/`code`).
pub fn parse_deep_link(raw: &str) -> Result<PairLink, String> {
    let u = url::Url::parse(raw.trim()).map_err(|e| format!("link inválido: {e}"))?;
    if !matches!(u.scheme(), "nexus" | "nexusplatform") || u.host_str() != Some("pair") {
        return Err("não é um link de pareamento do Nexus".into());
    }
    let q: std::collections::HashMap<_, _> = u.query_pairs().into_owned().collect();
    let get = |keys: &[&str]| keys.iter().find_map(|k| q.get(*k).cloned()).filter(|v| !v.is_empty());
    let server = get(&["gateway", "server", "servidor"]).ok_or("link sem o endereço do servidor")?;
    let code = get(&["token", "code", "codigo"]).ok_or("link sem o código de pareamento")?;
    Ok(PairLink { server, code, device_id: get(&["device", "device_id"]) })
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum TokenStatus {
    Valid,
    /// 401/403: token inexistente, expirado ou revogado.
    Invalid,
    /// Sem rede / 5xx: não dá para afirmar nada.
    Unknown,
}

pub struct Whoami {
    pub device_id: String,
    pub name: String,
    /// Idioma da conta, se o servidor informa: `None` = campo ausente (não mexe),
    /// `Some(None)` = conta sem idioma (seguir o SO), `Some(Some(x))` = idioma da conta.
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
                language: v.get("language").map(|l| l.as_str().map(str::to_string)),
            })
        }
        401 | 403 => Err(TokenStatus::Invalid),
        _ => Err(TokenStatus::Unknown),
    }
}

/// Grava o idioma da conta (normalizado para pt/en/es) só se mudou; o `update_settings` já
/// emite `UiEvent::Status`, o que reconstrói o menu da bandeja e avisa a janela.
pub fn apply_account_lang(core: &Core, language: Option<Option<String>>) {
    let Some(l) = language else { return };
    let norm = l.as_deref().and_then(crate::i18n::match_lang).map(|x| x.code().to_string());
    if core.settings().account_lang != norm {
        core.update_settings(|s| s.account_lang = norm);
    }
}

/// Depois de conectar: pergunta de novo o idioma da conta (mudou no site → muda aqui).
pub async fn refresh_account_lang(core: Arc<Core>, server: String, token: String) {
    if let Ok(w) = whoami(&server, &token).await {
        apply_account_lang(&core, w.language);
    }
}

pub async fn token_status(server: &str, token: &str) -> TokenStatus {
    match whoami(server, token).await {
        Ok(_) => TokenStatus::Valid,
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

/// Troca o código de pareamento (uso único, 10 min) pelo token do dispositivo. O token
/// permanente nunca passa por URL: só volta nesta resposta.
async fn exchange_code(server: &str, code: &str, name: &str) -> Result<String, TokenStatus> {
    let r = reqwest::Client::new()
        .post(format!("{server}/satellite/pair"))
        .json(&serde_json::json!({ "code": code, "name": name }))
        .timeout(Duration::from_secs(15))
        .send()
        .await
        .map_err(|_| TokenStatus::Unknown)?;
    match r.status().as_u16() {
        200 => {
            let v: Value = r.json().await.map_err(|_| TokenStatus::Unknown)?;
            v.get("device_token")
                .and_then(Value::as_str)
                .map(str::to_string)
                .ok_or(TokenStatus::Unknown)
        }
        400 | 401 | 403 | 404 | 429 => Err(TokenStatus::Invalid),
        _ => Err(TokenStatus::Unknown),
    }
}

/// Troca o código no servidor, valida o token, guarda-o (Keychain) e liga o bridge.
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
    let token = exchange_code(&server, code, &name).await.map_err(fail)?;
    let code = token.as_str(); // daqui em diante o segredo é o token do dispositivo
    let who = whoami(&server, code).await.map_err(fail)?;
    // Troca de servidor/dispositivo: limpa o token antigo.
    if let Some(old) = core.settings().server.filter(|s| *s != server) {
        core.tokens.delete(&old);
    }
    core.tokens.set(&server, code)?;
    core.update_settings(|s| {
        s.server = Some(server.clone());
        s.device_id = Some(who.device_id.clone());
        if s.device_name.is_empty() {
            s.device_name = computer_name(lang);
        }
        s.paused = false;
    });
    apply_account_lang(core, who.language.clone());
    crate::info!("pareado com {server} como {}", who.device_id);
    core.set_state(ConnState::Disconnected, None);
    core.wake.notify_waiters();
    Ok(())
}

/// Esquece o pareamento: apaga o token, derruba conexão e confirmações.
pub fn unpair(core: &Arc<Core>, reason: Option<String>) {
    if let Some(server) = core.settings().server {
        core.tokens.delete(&server);
    }
    core.update_settings(|s| {
        s.server = None;
        s.device_id = None;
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
