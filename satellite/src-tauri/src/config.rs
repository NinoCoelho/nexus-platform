// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Configurações locais (sem segredos) e armazenamento do device token.
//!
//! O device token NUNCA vai para `settings.json`: fica no Keychain do macOS
//! (crate `keyring`). No modo `--headless` o padrão é guardar só em memória.

use crate::i18n::{trv, Lang};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub const KEYCHAIN_SERVICE: &str = "br.com.opex.nexus-platform.satellite";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Settings {
    pub server: Option<String>,
    pub device_id: Option<String>,
    pub device_name: String,
    pub allowed_dirs: Vec<String>,
    /// Pastas marcadas "Sempre nesta pasta" (só dispensam a confirmação local estrita).
    pub trusted_dirs: Vec<String>,
    pub confirm_live_mutable: bool,
    /// Modo sem supervisão (servidores sem tela): chamadas AO VIVO que alteram algo rodam sem
    /// confirmar (sempre dentro de `allowed_dirs`); operações da fila offline são recusadas
    /// automaticamente (nunca executadas). Só pode ser ligado com ao menos uma pasta liberada.
    pub unattended: bool,
    /// Modo só leitura: recusa QUALQUER chamada que não seja comprovadamente de leitura
    /// (classificação local, não a do servidor): sem `terminal`, sem escrita, sem navegador.
    /// Leitura de arquivos, `net_check` e consulta de jobs seguem. Combina com `unattended`.
    pub read_only: bool,
    /// Perfil de borda: máquina exposta à internet que SÓ recebe hooks. Recusa TODA tool remota e
    /// anuncia zero capacidades (não é um shell remoto). Tem precedência sobre os demais perfis.
    pub edge: bool,
    /// Arquivo da política de comandos do perfil autônomo. Vazio = `<data-dir>/policy.json` (ausente
    /// = sem política). Preenchido (`--policy FILE`) = EXIGIDO: se faltar ou estiver inválido, recusa tudo.
    pub policy_path: String,
    /// Nome que o agente usa em `target` (editável SÓ na web; o app o mostra, lido do servidor).
    pub device_alias: Option<String>,
    /// Chave pública do gateway fixada no pareamento (Tier C). Pública: pode ficar no settings.json.
    pub server_key: Option<crate::signing::ServerKey>,
    /// Exigência de comandos assinados (decisão local do dono).
    pub signed: crate::signing::SignedMode,
    pub autostart: bool,
    pub paused: bool,
    /// Legado (não usado): o idioma efetivo vem de `account_lang` › SO › en.
    pub lang: String,
    /// Idioma da conta (`pt`|`en`|`es`) lido de `/relay/whoami` após conectar; None = seguir o SO.
    pub account_lang: Option<String>,
    /// Executável do Chrome (vazio = autodetecção).
    pub chrome_path: String,
    /// CLIs de código para `agent_delegate`: nome -> comando com `{task}` e `{model}`.
    pub delegate_agents: BTreeMap<String, String>,
    pub max_concurrent_calls: usize,
    /// Passo a passo inicial concluído (ou dispensado). Falso = mostra o assistente após parear.
    pub onboarded: bool,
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
        }
    }
}

/// Perfil do dispositivo, definido localmente pelo dono (nunca pelo servidor).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Profile {
    /// Máquina de uma pessoa: o dono confirma o que altera algo.
    Interactive,
    /// Servidor sem ninguém na frente: roda sem confirmar, dentro das pastas e da política de comandos.
    Autonomous,
    /// Só consultas.
    Observer,
    /// Só recebe hooks: nenhuma tool remota.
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

pub fn default_data_dir() -> PathBuf {
    if let Some(p) = std::env::var_os("NEXUS_SATELLITE_DATA_DIR") {
        return PathBuf::from(p);
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."));
    if cfg!(target_os = "macos") {
        home.join("Library/Application Support/br.com.opex.nexus-platform.satellite")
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

/// Normaliza a URL do servidor: sem barra final, esquema http(s)/ws(s) obrigatório.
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

/// Máquinas da tailnet (`*.ts.net` ou IP 100.64.0.0/10): a rede já é cifrada ponta a ponta
/// pelo WireGuard, então HTTP puro é aceitável (mesma regra do app iOS).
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

// --- armazenamento do device token --------------------------------------

pub trait TokenStore: Send + Sync {
    fn get(&self, server: &str) -> Option<String>;
    fn set(&self, server: &str, token: &str) -> Result<(), String>;
    fn delete(&self, server: &str);
}

pub struct KeychainStore;

impl KeychainStore {
    fn entry(server: &str) -> Result<keyring::Entry, String> {
        keyring::Entry::new(KEYCHAIN_SERVICE, server).map_err(|e| e.to_string())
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

/// Só memória (modo headless / testes): o processo é o único dono do token.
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

/// Token em arquivo (`device-token.json`, 0600 no Unix) para servidores sem Keychain que
/// precisam reconectar sozinhos após reiniciar (`--persist-token`).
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
            opts.mode(0o600); // o token nunca fica legível por outros usuários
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
        // outra instância (reinício do processo) enxerga o token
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
        // tailnet: HTTP puro permitido (WireGuard já cifra); fora dela, não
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
}
