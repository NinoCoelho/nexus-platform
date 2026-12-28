// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Textos nativos (bandeja, notificações, diálogos, erros mostrados ao usuário) em pt / en / es.
//!
//! Espelha `satellite/src/i18n.ts` (mesmas regras e mesmo glossário): idioma da CONTA (guardado em
//! `settings.account_lang`, vindo de `/relay/whoami`) › idioma do SO › inglês. Sem dependências:
//! o idioma do SO vem de `defaults read -g AppleLanguages` (macOS) e das variáveis `LC_*`/`LANG`.
//! Não se traduz: nome do produto, nomes de dispositivo, caminhos, comandos, saída de ferramentas, logs.

use std::sync::OnceLock;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Lang {
    Pt,
    En,
    Es,
}

impl Lang {
    pub fn code(self) -> &'static str {
        match self {
            Lang::Pt => "pt",
            Lang::En => "en",
            Lang::Es => "es",
        }
    }
    fn idx(self) -> usize {
        match self {
            Lang::Pt => 0,
            Lang::En => 1,
            Lang::Es => 2,
        }
    }
}

/// "pt-BR" / "pt_BR.UTF-8" → Pt; "es-MX" → Es; desconhecido → None.
pub fn match_lang(tag: &str) -> Option<Lang> {
    let primary = tag.trim().to_lowercase();
    let primary = primary.split(|c| c == '-' || c == '_' || c == '.').next().unwrap_or("");
    match primary {
        "pt" => Some(Lang::Pt),
        "en" => Some(Lang::En),
        "es" => Some(Lang::Es),
        _ => None,
    }
}

/// conta › dispositivo (primeiro suportado) › inglês.
pub fn resolve(account: Option<&str>, device: &[String]) -> Lang {
    account
        .and_then(match_lang)
        .or_else(|| device.iter().find_map(|t| match_lang(t)))
        .unwrap_or(Lang::En)
}

/// Saída de `defaults read -g AppleLanguages`: `(\n    "pt-BR",\n    "en-US"\n)`.
pub fn parse_apple_languages(out: &str) -> Vec<String> {
    out.lines()
        .map(|l| l.trim().trim_end_matches(',').trim_matches('"').to_string())
        .filter(|l| !l.is_empty() && l != "(" && l != ")")
        .collect()
}

fn env_languages() -> Vec<String> {
    let mut v = vec![];
    if let Ok(l) = std::env::var("LANGUAGE") {
        v.extend(l.split(':').map(str::to_string));
    }
    for k in ["LC_ALL", "LC_MESSAGES", "LANG"] {
        if let Ok(l) = std::env::var(k) {
            v.push(l);
        }
    }
    v
}

fn detect_os_languages() -> Vec<String> {
    let mut v = vec![];
    if cfg!(target_os = "macos") {
        if let Some(out) = std::process::Command::new("defaults")
            .args(["read", "-g", "AppleLanguages"])
            .output()
            .ok()
            .and_then(|o| String::from_utf8(o.stdout).ok())
        {
            v.extend(parse_apple_languages(&out));
        }
    }
    v.extend(env_languages());
    v
}

/// Idiomas do SO (lido uma vez por processo: mudar o idioma do sistema pede reabrir o app).
pub fn os_languages() -> &'static [String] {
    static OS: OnceLock<Vec<String>> = OnceLock::new();
    OS.get_or_init(detect_os_languages)
}

pub fn resolve_for_account(account: Option<&str>) -> Lang {
    resolve(account, os_languages())
}

// --- dicionário --------------------------------------------------------------------------------

/// (chave, [pt, en, es]). Marcadores `{nome}` iguais nos três idiomas (há teste).
pub const TABLE: &[(&str, [&str; 3])] = &[
    // bandeja
    ("tray.unpaired", ["Não pareado", "Not paired", "No vinculado"]),
    ("tray.connecting", ["Conectando…", "Connecting…", "Conectando…"]),
    ("tray.connected", ["Conectado", "Connected", "Conectado"]),
    ("tray.disconnected", ["Desconectado — tentando reconectar", "Disconnected — trying to reconnect", "Desconectado — reintentando la conexión"]),
    ("tray.paused", ["Pausado", "Paused", "En pausa"]),
    ("tray.update_required", ["Atualização necessária", "Update required", "Actualización necesaria"]),
    ("tray.open", ["Abrir janela", "Open window", "Abrir ventana"]),
    ("tray.pause", ["Pausar", "Pause", "Pausar"]),
    ("tray.resume", ["Retomar", "Resume", "Reanudar"]),
    ("tray.pointchat", ["Apontar e conversar", "Point and chat", "Señalar y conversar"]),
    ("tray.desktopStop", ["Parar controle do desktop", "Stop desktop control", "Detener control del escritorio"]),
    ("tray.desktopResume", ["Liberar controle do desktop", "Allow desktop control again", "Permitir de nuevo el control del escritorio"]),
    ("tray.pending", ["Pendências ({n})", "Pending ({n})", "Pendientes ({n})"]),
    ("tray.logs", ["Abrir pasta de logs", "Open logs folder", "Abrir carpeta de logs"]),
    ("tray.quit", ["Sair do Nexus Satélite", "Quit Nexus Satellite", "Salir de Nexus Satellite"]),
    ("tray.tooltip", ["Nexus Satélite — {status}", "Nexus Satellite — {status}", "Nexus Satellite — {status}"]),
    ("tray.tooltipPending", [
        "Nexus Satélite — {n} aguardando confirmação",
        "Nexus Satellite — {n} waiting for confirmation",
        "Nexus Satellite — {n} esperando confirmación",
    ]),
    // notificação de confirmação
    ("notify.title", ["Nexus: confirmação necessária", "Nexus: confirmation needed", "Nexus: se necesita confirmación"]),
    ("notices.open", ["Abrir chat", "Open chat", "Abrir chat"]),
    ("notices.dismiss", ["Dispensar", "Dismiss", "Descartar"]),
    ("notices.yes", ["Sim", "Yes", "Sí"]),
    ("notices.no", ["Não", "No", "No"]),
    ("notices.approve", ["Aprovar", "Approve", "Aprobar"]),
    ("notices.reject", ["Recusar", "Reject", "Rechazar"]),
    ("notices.summary", ["Avisos não lidos: {n}", "Unread notices: {n}", "Avisos sin leer: {n}"]),
    ("notices.failed", [
        "Não foi possível responder. Abra o chat.",
        "Could not send the answer. Open the chat.",
        "No se pudo responder. Abre el chat.",
    ]),
    ("notify.body", [
        "{tool} — abra o Nexus Satélite para aprovar ou negar.\n{cmd}",
        "{tool} — open Nexus Satellite to approve or deny.\n{cmd}",
        "{tool} — abre Nexus Satellite para aprobar o denegar.\n{cmd}",
    ]),
    // nomes das ferramentas (iguais aos da janela)
    ("tool.terminal", ["Terminal", "Terminal", "Terminal"]),
    ("tool.terminal_job", ["Processo em segundo plano", "Background process", "Proceso en segundo plano"]),
    ("tool.filesystem", ["Arquivos", "Files", "Archivos"]),
    ("tool.browser", ["Navegador", "Browser", "Navegador"]),
    ("tool.agent_delegate", ["Agente de código", "Coding agent", "Agente de código"]),
    ("tool.site_credentials", ["Login em site", "Site sign-in", "Inicio de sesión en sitio"]),
    ("tool.site_credential_fill", ["Login em site", "Site sign-in", "Inicio de sesión en sitio"]),
    // diálogo de pasta e erros mostrados na janela
    ("dialog.pickFolder", ["Liberar uma pasta para o Nexus", "Allow a folder for Nexus", "Habilitar una carpeta para Nexus"]),
    ("err.rootDir", ["não é permitido liberar a raiz do disco", "allowing the disk root isn’t permitted", "no se permite habilitar la raíz del disco"]),
    ("err.noPendingLink", ["nenhum link pendente", "no pending link", "no hay un enlace pendiente"]),
    ("err.awayNeedsAttended", ["o Modo ausente não funciona com o modo sem supervisão ligado", "away mode does not work while unattended mode is on", "el modo ausente no funciona con el modo sin supervisión activado"]),
    ("err.unattendedNeedsDir", ["libere ao menos uma pasta antes de ligar o modo sem supervisão", "allow at least one folder before turning on unattended mode", "permite al menos una carpeta antes de activar el modo sin supervisión"]),
    ("err.codeRequired", ["informe o código de pareamento", "enter the pairing code", "ingresa el código de vinculación"]),
    ("err.codeInvalid", [
        "código inválido ou expirado — gere outro no site (Conectar meu computador)",
        "invalid or expired code — generate another on the site (Connect my computer)",
        "código inválido o vencido — genera otro en el sitio (Conectar mi computadora)",
    ]),
    ("err.cannotReach", ["não foi possível falar com {server}", "couldn’t reach {server}", "no se pudo conectar con {server}"]),
    ("err.serverUrl", ["URL do servidor inválida: {e}", "invalid server URL: {e}", "URL del servidor inválida: {e}"]),
    ("err.scheme", ["esquema não suportado: {scheme}", "unsupported scheme: {scheme}", "esquema no compatible: {scheme}"]),
    ("err.noHost", ["URL sem host", "URL without a host", "URL sin host"]),
    ("err.tlsRequired", [
        "TLS obrigatório fora de loopback: use https://",
        "TLS is required outside loopback: use https://",
        "TLS es obligatorio fuera de loopback: usa https://",
    ]),
    // origem da confirmação local
    ("confirm.thisComputer", ["Este computador", "This computer", "Esta computadora"]),
    // motivos da desconexão (aparecem na tela de estado)
    ("conn.urlInvalid", ["URL inválida: {e}", "invalid URL: {e}", "URL inválida: {e}"]),
    ("conn.tokenChars", ["token com caracteres inválidos", "token has invalid characters", "el token tiene caracteres inválidos"]),
    ("conn.cannotConnect", ["não foi possível conectar: {e}", "couldn’t connect: {e}", "no se pudo conectar: {e}"]),
    ("conn.timeout", ["tempo esgotado ao conectar", "timed out while connecting", "tiempo agotado al conectar"]),
    ("conn.serverClosed", ["servidor encerrou a conexão ({code})", "the server closed the connection ({code})", "el servidor cerró la conexión ({code})"]),
    ("conn.socketError", ["erro de socket: {e}", "socket error: {e}", "error de socket: {e}"]),
    ("conn.closed", ["conexão fechada", "connection closed", "conexión cerrada"]),
    ("conn.heartbeat", ["sem resposta ao heartbeat (3 falhas)", "no heartbeat response (3 failures)", "sin respuesta al heartbeat (3 fallos)"]),
    ("conn.replaced", [
        "outra instância assumiu este dispositivo",
        "another instance took over this device",
        "otra instancia tomó el control de este dispositivo",
    ]),
    ("conn.protocol", [
        "o servidor exige o protocolo {need}; este app fala {have} — atualize o app",
        "the server requires protocol {need}; this app speaks {have} — update the app",
        "el servidor exige el protocolo {need}; esta app usa {have} — actualiza la app",
    ]),
    ("conn.minVersion", [
        "versão {v} abaixo do mínimo {min} — atualize o app",
        "version {v} is below the minimum {min} — update the app",
        "la versión {v} es inferior a la mínima {min} — actualiza la app",
    ]),
];

fn entry(key: &str, lang: Lang) -> Option<&'static str> {
    TABLE.iter().find(|(k, _)| *k == key).map(|(_, v)| v[lang.idx()])
}

/// Texto sem variáveis. Chave ausente devolve a própria chave (nunca vazio).
pub fn tr(lang: Lang, key: &str) -> String {
    let s = entry(key, lang).or_else(|| entry(key, Lang::En)).unwrap_or(key);
    if crate::flavor::STANDALONE {
        return s.replace("Nexus Satélite", "Nexus").replace("Nexus Satellite", "Nexus");
    }
    s.to_string()
}

/// Texto com `{nome}` substituídos.
pub fn trv(lang: Lang, key: &str, vars: &[(&str, &str)]) -> String {
    let mut s = tr(lang, key);
    for (k, v) in vars {
        s = s.replace(&format!("{{{k}}}"), v);
    }
    s
}

/// Rótulo de ferramenta; id desconhecido volta como veio.
pub fn tool_label(lang: Lang, tool: &str) -> String {
    let key = format!("tool.{tool}");
    if entry(&key, lang).is_some() { tr(lang, &key) } else { tool.to_string() }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn placeholders(s: &str) -> Vec<String> {
        let mut v: Vec<String> = vec![];
        let mut rest = s;
        while let Some(i) = rest.find('{') {
            if let Some(j) = rest[i..].find('}') {
                v.push(rest[i + 1..i + j].to_string());
                rest = &rest[i + j + 1..];
            } else {
                break;
            }
        }
        v.sort();
        v
    }

    #[test]
    fn all_entries_filled_with_same_placeholders() {
        for (k, [pt, en, es]) in TABLE {
            for s in [pt, en, es] {
                assert!(!s.trim().is_empty(), "{k} vazio");
            }
            assert_eq!(placeholders(pt), placeholders(en), "{k}: pt vs en");
            assert_eq!(placeholders(pt), placeholders(es), "{k}: pt vs es");
        }
    }

    #[test]
    fn keys_are_unique() {
        let mut seen = std::collections::HashSet::new();
        for (k, _) in TABLE {
            assert!(seen.insert(*k), "chave duplicada {k}");
        }
    }

    #[test]
    fn resolver_account_then_device_then_english() {
        let dev = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(resolve(Some("es"), &dev(&["pt-BR"])), Lang::Es);
        assert_eq!(resolve(None, &dev(&["pt-BR", "en-US"])), Lang::Pt);
        assert_eq!(resolve(None, &dev(&["es-MX"])), Lang::Es);
        assert_eq!(resolve(None, &dev(&["de-DE"])), Lang::En);
        assert_eq!(resolve(None, &dev(&["de-DE", "es"])), Lang::Es);
        assert_eq!(resolve(Some("xx"), &dev(&["pt_BR.UTF-8"])), Lang::Pt);
        assert_eq!(resolve(None, &[]), Lang::En);
        assert_eq!(resolve(Some("fr"), &dev(&["fr"])), Lang::En);
    }

    #[test]
    fn parses_apple_languages_output() {
        let out = "(\n    \"pt-BR\",\n    \"en-US\"\n)\n";
        assert_eq!(parse_apple_languages(out), vec!["pt-BR", "en-US"]);
        assert_eq!(match_lang("C"), None);
    }

    #[test]
    fn substitutes_vars_and_falls_back() {
        assert_eq!(trv(Lang::Es, "tray.pending", &[("n", "3")]), "Pendientes (3)");
        assert_eq!(tr(Lang::Pt, "nao.existe"), "nao.existe");
        assert_eq!(tool_label(Lang::En, "filesystem"), "Files");
        assert_eq!(tool_label(Lang::En, "outra"), "outra");
    }
}
