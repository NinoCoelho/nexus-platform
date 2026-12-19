// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Hooks, modo B: receptor HTTP no próprio satélite (máquina de borda, exposta à internet).
//!
//! `POST /hook/<nome>` com HMAC-SHA256 por hook. O evento cai no MESMO spool do modo A
//! (`hooks::enqueue`) e segue pelo relay já aberto: o receptor não fala com o gateway nem roda LLM.
//!
//! Defesas (cada uma com teste): segredo por hook (compare em tempo constante, hook desconhecido
//! responde igual a assinatura ruim), timestamp ±300s + nonce de uso único (replay), corpo ≤ 256 KiB
//! com Content-Length obrigatório, timeouts de leitura, limite de taxa e de falhas por IP, allowlist
//! de IP/CIDR, teto de conexões simultâneas, e TLS OBRIGATÓRIO para qualquer bind fora do loopback.
//!
//! Configuração: `<data>/hooks/receiver.json` (0600). Segredos: `nexus-satellite hook secret <nome>`.
//!
//! Assinatura: `X-Nexus-Signature: sha256=<hex>` = HMAC(secret, "<ts>.<nonce>.<corpo>"), com
//! `X-Nexus-Timestamp` (segundos Unix) e `X-Nexus-Nonce` ([A-Za-z0-9_-]{16,64}).

use std::collections::{BTreeMap, HashMap, VecDeque};
use std::net::IpAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::json;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};

use crate::hooks::{enqueue, valid_hook_name, MAX_PAYLOAD_BYTES};

const MAX_HEADER_BYTES: usize = 8 * 1024;
const READ_TIMEOUT: Duration = Duration::from_secs(10);
const CLOCK_SKEW_SECS: i64 = 300;
const NONCE_TTL: Duration = Duration::from_secs(600);
const NONCE_MAX: usize = 10_000;
const RATE_PER_MIN: usize = 60;
const FAILS_PER_MIN: usize = 10;
const MAX_CONNS: usize = 64;
pub const DEFAULT_BIND: &str = "127.0.0.1:18970";

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
#[serde(default)]
pub struct HookSecret {
    pub secret: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct ReceiverConfig {
    pub bind: String,
    pub tls_cert: String,
    pub tls_key: String,
    /// IPs ou CIDRs aceitos; vazio = qualquer origem (a assinatura continua exigida).
    pub allow_ips: Vec<String>,
    pub hooks: BTreeMap<String, HookSecret>,
}

impl Default for ReceiverConfig {
    fn default() -> Self {
        ReceiverConfig {
            bind: DEFAULT_BIND.into(),
            tls_cert: String::new(),
            tls_key: String::new(),
            allow_ips: vec![],
            hooks: BTreeMap::new(),
        }
    }
}

pub fn config_path(data_dir: &Path) -> PathBuf {
    data_dir.join("hooks").join("receiver.json")
}

pub fn load_config(data_dir: &Path) -> Option<ReceiverConfig> {
    let raw = std::fs::read_to_string(config_path(data_dir)).ok()?;
    serde_json::from_str(&raw).ok()
}

pub fn save_config(data_dir: &Path, cfg: &ReceiverConfig) -> std::io::Result<()> {
    let dir = data_dir.join("hooks");
    std::fs::create_dir_all(&dir)?;
    let tmp = dir.join(".receiver.json.tmp");
    std::fs::write(&tmp, serde_json::to_vec_pretty(cfg).unwrap_or_default())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600))?;
    }
    std::fs::rename(tmp, config_path(data_dir))
}

/// Gera (ou rotaciona) o segredo de um hook e devolve-o em hex. Só aparece aqui, uma vez.
pub fn new_secret(data_dir: &Path, hook: &str) -> Result<String, String> {
    if !valid_hook_name(hook) {
        return Err(format!("nome de hook inválido '{hook}'"));
    }
    if hook.starts_with(crate::sensors::HOOK_PREFIX) {
        return Err(format!("o prefixo '{}' é reservado aos sensores locais", crate::sensors::HOOK_PREFIX));
    }
    let mut cfg = load_config(data_dir).unwrap_or_default();
    let bytes: [u8; 32] = rand::random();
    let secret = to_hex(&bytes);
    cfg.hooks.insert(hook.to_string(), HookSecret { secret: secret.clone() });
    save_config(data_dir, &cfg).map_err(|e| format!("não foi possível gravar a configuração: {e}"))?;
    Ok(secret)
}

fn to_hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn from_hex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 || !s.is_ascii() {
        return None;
    }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok()).collect()
}

/// `true` se `ip` casa com `rule` (IP exato ou CIDR).
pub fn ip_matches(rule: &str, ip: IpAddr) -> bool {
    let (net, bits) = match rule.split_once('/') {
        Some((n, b)) => (n, b.parse::<u32>().ok()),
        None => (rule, None),
    };
    let Ok(net) = net.trim().parse::<IpAddr>() else { return false };
    // IPv4 mapeado em IPv6 (::ffff:a.b.c.d) vale como o IPv4.
    let norm = |a: IpAddr| match a {
        IpAddr::V6(v6) => v6.to_ipv4_mapped().map(IpAddr::V4).unwrap_or(IpAddr::V6(v6)),
        v4 => v4,
    };
    let (net, ip) = (norm(net), norm(ip));
    match (net, ip) {
        (IpAddr::V4(n), IpAddr::V4(i)) => {
            let bits = bits.unwrap_or(32);
            if bits > 32 {
                return false;
            }
            let mask = if bits == 0 { 0 } else { u32::MAX << (32 - bits) };
            u32::from(n) & mask == u32::from(i) & mask
        }
        (IpAddr::V6(n), IpAddr::V6(i)) => {
            let bits = bits.unwrap_or(128);
            if bits > 128 {
                return false;
            }
            let mask = if bits == 0 { 0 } else { u128::MAX << (128 - bits) };
            u128::from(n) & mask == u128::from(i) & mask
        }
        _ => false,
    }
}

pub fn ip_allowed(allow: &[String], ip: IpAddr) -> bool {
    allow.is_empty() || allow.iter().any(|r| ip_matches(r, ip))
}

fn signing_input(ts: &str, nonce: &str, body: &[u8]) -> Vec<u8> {
    let mut m = Vec::with_capacity(ts.len() + nonce.len() + body.len() + 2);
    m.extend_from_slice(ts.as_bytes());
    m.push(b'.');
    m.extend_from_slice(nonce.as_bytes());
    m.push(b'.');
    m.extend_from_slice(body);
    m
}

/// Assinatura esperada (para o remetente e para os testes).
pub fn sign(secret_hex: &str, ts: i64, nonce: &str, body: &[u8]) -> String {
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, secret_hex.as_bytes());
    let tag = ring::hmac::sign(&key, &signing_input(&ts.to_string(), nonce, body));
    format!("sha256={}", to_hex(tag.as_ref()))
}

fn valid_nonce(n: &str) -> bool {
    (16..=64).contains(&n.len()) && n.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// Estado compartilhado: nonces vistos, taxa e falhas por IP, conexões em curso.
#[derive(Default)]
pub struct Guard {
    nonces: Mutex<HashMap<String, Instant>>,
    hits: Mutex<HashMap<IpAddr, VecDeque<Instant>>>,
    fails: Mutex<HashMap<IpAddr, VecDeque<Instant>>>,
}

fn window_count(map: &Mutex<HashMap<IpAddr, VecDeque<Instant>>>, ip: IpAddr, now: Instant, add: bool) -> usize {
    let mut m = map.lock().unwrap_or_else(|e| e.into_inner());
    if m.len() > 10_000 {
        m.retain(|_, q| q.back().is_some_and(|t| now.duration_since(*t) < Duration::from_secs(60)));
    }
    let q = m.entry(ip).or_default();
    while q.front().is_some_and(|t| now.duration_since(*t) > Duration::from_secs(60)) {
        q.pop_front();
    }
    if add {
        q.push_back(now);
    }
    q.len()
}

impl Guard {
    /// Registra o pedido; `false` = IP acima do limite de taxa ou de falhas.
    pub fn admit(&self, ip: IpAddr, now: Instant) -> bool {
        if window_count(&self.fails, ip, now, false) >= FAILS_PER_MIN {
            return false;
        }
        window_count(&self.hits, ip, now, true) <= RATE_PER_MIN
    }

    pub fn note_failure(&self, ip: IpAddr, now: Instant) {
        window_count(&self.fails, ip, now, true);
    }

    /// Consome o nonce; `false` se já foi usado (replay) ou o cache está saturado.
    pub fn use_nonce(&self, nonce: &str, now: Instant) -> bool {
        let mut m = self.nonces.lock().unwrap_or_else(|e| e.into_inner());
        m.retain(|_, t| now.duration_since(*t) < NONCE_TTL);
        if m.len() >= NONCE_MAX || m.contains_key(nonce) {
            return false;
        }
        m.insert(nonce.to_string(), now);
        true
    }
}

struct Request {
    path: String,
    headers: HashMap<String, String>,
    body: Vec<u8>,
}

enum ReadErr {
    Status(u16, &'static str),
    Closed,
}

async fn read_request<S: AsyncRead + Unpin>(s: &mut S) -> Result<Request, ReadErr> {
    let mut buf = Vec::with_capacity(1024);
    let mut chunk = [0u8; 1024];
    let end = loop {
        if let Some(p) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break p;
        }
        if buf.len() > MAX_HEADER_BYTES {
            return Err(ReadErr::Status(431, "cabeçalhos grandes demais"));
        }
        let n = match tokio::time::timeout(READ_TIMEOUT, s.read(&mut chunk)).await {
            Err(_) => return Err(ReadErr::Status(408, "tempo esgotado")),
            Ok(Err(_)) | Ok(Ok(0)) => return Err(ReadErr::Closed),
            Ok(Ok(n)) => n,
        };
        buf.extend_from_slice(&chunk[..n]);
    };
    let head = std::str::from_utf8(&buf[..end]).map_err(|_| ReadErr::Status(400, "cabeçalhos inválidos"))?;
    let mut lines = head.split("\r\n");
    let mut rl = lines.next().unwrap_or("").split(' ');
    let (method, path, ver) = (rl.next().unwrap_or(""), rl.next().unwrap_or(""), rl.next().unwrap_or(""));
    if !ver.starts_with("HTTP/1.") {
        return Err(ReadErr::Status(400, "requisição inválida"));
    }
    if method != "POST" {
        return Err(ReadErr::Status(405, "use POST"));
    }
    let mut headers = HashMap::new();
    for l in lines {
        let Some((k, v)) = l.split_once(':') else { return Err(ReadErr::Status(400, "cabeçalho inválido")) };
        headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
    }
    if headers.contains_key("transfer-encoding") {
        return Err(ReadErr::Status(400, "Transfer-Encoding não suportado; envie Content-Length"));
    }
    let Some(len) = headers.get("content-length").and_then(|v| v.parse::<usize>().ok()) else {
        return Err(ReadErr::Status(411, "Content-Length obrigatório"));
    };
    if len > MAX_PAYLOAD_BYTES {
        return Err(ReadErr::Status(413, "corpo grande demais"));
    }
    let mut body = buf[end + 4..].to_vec();
    if body.len() > len {
        return Err(ReadErr::Status(400, "corpo maior que Content-Length"));
    }
    while body.len() < len {
        let n = match tokio::time::timeout(READ_TIMEOUT, s.read(&mut chunk)).await {
            Err(_) => return Err(ReadErr::Status(408, "tempo esgotado")),
            Ok(Err(_)) | Ok(Ok(0)) => return Err(ReadErr::Closed),
            Ok(Ok(n)) => n,
        };
        body.extend_from_slice(&chunk[..n]);
        if body.len() > len {
            return Err(ReadErr::Status(400, "corpo maior que Content-Length"));
        }
    }
    Ok(Request { path: path.to_string(), headers, body })
}

async fn respond<S: AsyncWrite + Unpin>(s: &mut S, code: u16, msg: &str) {
    let reason = match code {
        202 => "Accepted",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        405 => "Method Not Allowed",
        408 => "Request Timeout",
        411 => "Length Required",
        413 => "Payload Too Large",
        429 => "Too Many Requests",
        431 => "Request Header Fields Too Large",
        _ => "Service Unavailable",
    };
    let body = json!({"ok": code == 202, "message": msg}).to_string();
    let out = format!(
        "HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = s.write_all(out.as_bytes()).await;
    let _ = s.shutdown().await;
}

/// Atende UMA requisição. Devolve o código HTTP (para os testes e o audit).
pub async fn handle<S: AsyncRead + AsyncWrite + Unpin>(
    s: &mut S,
    peer: IpAddr,
    cfg: &ReceiverConfig,
    data_dir: &Path,
    guard: &Guard,
    audit: &(dyn Fn(serde_json::Value) + Sync),
) -> u16 {
    let now = Instant::now();
    if !ip_allowed(&cfg.allow_ips, peer) {
        audit(json!({"event": "hook_http_refused", "reason": "ip_not_allowed", "ip": peer.to_string()}));
        respond(s, 403, "origem não permitida").await;
        return 403;
    }
    if !guard.admit(peer, now) {
        respond(s, 429, "muitas requisições").await;
        return 429;
    }
    let req = match read_request(s).await {
        Ok(r) => r,
        Err(ReadErr::Closed) => return 0,
        Err(ReadErr::Status(c, m)) => {
            guard.note_failure(peer, now);
            respond(s, c, m).await;
            return c;
        }
    };
    let hook = req.path.strip_prefix("/hook/").unwrap_or("");
    let hdr = |k: &str| req.headers.get(k).map(String::as_str).unwrap_or("");
    let (ts_s, nonce, sig) = (hdr("x-nexus-timestamp"), hdr("x-nexus-nonce"), hdr("x-nexus-signature"));
    // Hook desconhecido e assinatura ruim respondem IGUAL (não revela quais hooks existem).
    let known = (valid_hook_name(hook) && !hook.starts_with(crate::sensors::HOOK_PREFIX)).then(|| cfg.hooks.get(hook)).flatten();
    let secret = known.map(|h| h.secret.as_str()).unwrap_or("0000000000000000");
    let ts = ts_s.parse::<i64>().ok();
    let tag = sig.strip_prefix("sha256=").and_then(from_hex);
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, secret.as_bytes());
    let mac_ok = tag
        .as_deref()
        .is_some_and(|t| ring::hmac::verify(&key, &signing_input(ts_s, nonce, &req.body), t).is_ok());
    let fresh = ts.is_some_and(|t| (chrono::Utc::now().timestamp() - t).abs() <= CLOCK_SKEW_SECS);
    if !(known.is_some() && mac_ok && fresh && valid_nonce(nonce)) {
        guard.note_failure(peer, now);
        audit(json!({"event": "hook_http_refused", "reason": "bad_auth", "hook": hook.chars().take(64).collect::<String>(), "ip": peer.to_string()}));
        respond(s, 401, "assinatura inválida").await;
        return 401;
    }
    if !guard.use_nonce(nonce, now) {
        guard.note_failure(peer, now);
        audit(json!({"event": "hook_http_refused", "reason": "replay", "hook": hook, "ip": peer.to_string()}));
        respond(s, 401, "assinatura inválida").await;
        return 401;
    }
    match enqueue(data_dir, hook, &req.body) {
        Ok(id) => {
            audit(json!({"event": "hook_http_accepted", "hook": hook, "id": id, "ip": peer.to_string(), "bytes": req.body.len()}));
            respond(s, 202, &id).await;
            202
        }
        Err(e) => {
            respond(s, 503, &e).await;
            503
        }
    }
}

/// Valida a configuração; devolve o motivo se o receptor NÃO deve subir.
pub fn check_config(cfg: &ReceiverConfig) -> Result<std::net::SocketAddr, String> {
    if cfg.hooks.is_empty() {
        return Err("nenhum hook com segredo (use: nexus-satellite hook secret <nome>)".into());
    }
    let addr: std::net::SocketAddr = cfg.bind.parse().map_err(|_| format!("bind inválido '{}'", cfg.bind))?;
    let tls = !cfg.tls_cert.is_empty() && !cfg.tls_key.is_empty();
    if !addr.ip().is_loopback() && !tls {
        return Err(format!("bind {addr} fora do loopback exige tls_cert e tls_key (TLS é obrigatório)"));
    }
    if let Some(n) = cfg.hooks.keys().find(|n| n.starts_with(crate::sensors::HOOK_PREFIX)) {
        return Err(format!("hook '{n}': o prefixo '{}' é reservado aos sensores locais", crate::sensors::HOOK_PREFIX));
    }
    if cfg.hooks.values().any(|h| h.secret.len() < 32) {
        return Err("segredo curto demais (rode hook secret de novo)".into());
    }
    Ok(addr)
}

#[allow(deprecated)]
fn tls_acceptor(cert: &str, key: &str) -> Result<tokio_rustls::TlsAcceptor, String> {
    use rustls_pemfile::{certs, private_key};
    let mut cr = std::io::BufReader::new(std::fs::File::open(cert).map_err(|e| format!("tls_cert: {e}"))?);
    let chain = certs(&mut cr).collect::<Result<Vec<_>, _>>().map_err(|e| format!("tls_cert: {e}"))?;
    let mut kr = std::io::BufReader::new(std::fs::File::open(key).map_err(|e| format!("tls_key: {e}"))?);
    let key = private_key(&mut kr).map_err(|e| format!("tls_key: {e}"))?.ok_or("tls_key: nenhuma chave privada")?;
    let cfg = rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|e| e.to_string())?
        .with_no_client_auth()
        .with_single_cert(chain, key)
        .map_err(|e| format!("tls: {e}"))?;
    Ok(tokio_rustls::TlsAcceptor::from(Arc::new(cfg)))
}

/// Sobe o receptor se houver configuração válida. Não faz nada (e não falha) se não houver.
pub async fn serve(core: Arc<crate::core::Core>) {
    let data_dir = core.data_dir.clone();
    let Some(cfg) = load_config(&data_dir) else { return };
    let addr = match check_config(&cfg) {
        Ok(a) => a,
        Err(e) => {
            crate::warn!("receptor de hooks desligado: {e}");
            return;
        }
    };
    let acceptor = if cfg.tls_cert.is_empty() {
        None
    } else {
        match tls_acceptor(&cfg.tls_cert, &cfg.tls_key) {
            Ok(a) => Some(a),
            Err(e) => {
                crate::warn!("receptor de hooks desligado: {e}");
                return;
            }
        }
    };
    let listener = match tokio::net::TcpListener::bind(addr).await {
        Ok(l) => l,
        Err(e) => {
            crate::warn!("receptor de hooks: não foi possível ouvir em {addr}: {e}");
            return;
        }
    };
    crate::info!("receptor de hooks em {addr} (tls: {})", acceptor.is_some());
    let (cfg, guard, slots) = (Arc::new(cfg), Arc::new(Guard::default()), Arc::new(tokio::sync::Semaphore::new(MAX_CONNS)));
    loop {
        let Ok((tcp, peer)) = listener.accept().await else { continue };
        let Ok(permit) = slots.clone().try_acquire_owned() else { continue }; // saturado: derruba
        let (cfg, guard, acceptor, core, data_dir) = (cfg.clone(), guard.clone(), acceptor.clone(), core.clone(), data_dir.clone());
        tokio::spawn(async move {
            let _permit = permit;
            let audit = |v: serde_json::Value| {
                let _ = core.audit.append(&v);
            };
            let ip = peer.ip();
            let work = async {
                match acceptor {
                    Some(a) => match a.accept(tcp).await {
                        Ok(mut tls) => {
                            handle(&mut tls, ip, &cfg, &data_dir, &guard, &audit).await;
                        }
                        Err(_) => guard.note_failure(ip, Instant::now()),
                    },
                    None => {
                        let mut tcp = tcp;
                        handle(&mut tcp, ip, &cfg, &data_dir, &guard, &audit).await;
                    }
                }
            };
            let _ = tokio::time::timeout(Duration::from_secs(30), work).await;
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SECRET: &str = "s3cret-s3cret-s3cret-s3cret-s3cret-0000";

    fn cfg() -> ReceiverConfig {
        let mut c = ReceiverConfig::default();
        c.hooks.insert("deploy".into(), HookSecret { secret: SECRET.into() });
        c
    }

    fn req(path: &str, ts: i64, nonce: &str, sig: &str, body: &str) -> String {
        format!(
            "POST {path} HTTP/1.1\r\nHost: x\r\nX-Nexus-Timestamp: {ts}\r\nX-Nexus-Nonce: {nonce}\r\nX-Nexus-Signature: {sig}\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        )
    }

    async fn run(raw: String, c: &ReceiverConfig, dir: &Path, g: &Guard, ip: &str) -> (u16, String) {
        let (mut client, mut server) = tokio::io::duplex(64 * 1024);
        client.write_all(raw.as_bytes()).await.unwrap();
        let code = handle(&mut server, ip.parse().unwrap(), c, dir, g, &|_| {}).await;
        let mut out = String::new();
        let _ = client.read_to_string(&mut out).await;
        (code, out)
    }

    fn signed(hook: &str, nonce: &str, body: &str) -> String {
        let ts = chrono::Utc::now().timestamp();
        req(&format!("/hook/{hook}"), ts, nonce, &sign(SECRET, ts, nonce, body.as_bytes()), body)
    }

    #[tokio::test]
    async fn valid_signature_lands_in_the_spool() {
        let d = tempfile::tempdir().unwrap();
        let g = Guard::default();
        let (code, _) = run(signed("deploy", "n0nce-n0nce-n0nce-1", r#"{"v":1}"#), &cfg(), d.path(), &g, "1.2.3.4").await;
        assert_eq!(code, 202);
        let items = crate::hooks::pending(d.path());
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].hook, "deploy");
    }

    #[tokio::test]
    async fn replay_and_bad_signatures_are_refused_identically() {
        let d = tempfile::tempdir().unwrap();
        let g = Guard::default();
        let raw = signed("deploy", "n0nce-n0nce-n0nce-2", "{}");
        assert_eq!(run(raw.clone(), &cfg(), d.path(), &g, "1.2.3.4").await.0, 202);
        let replay = run(raw, &cfg(), d.path(), &g, "1.2.3.4").await;
        let ts = chrono::Utc::now().timestamp();
        let wrong = run(req("/hook/deploy", ts, "n0nce-n0nce-n0nce-3", "sha256=00", "{}"), &cfg(), d.path(), &g, "1.2.3.4").await;
        let unknown = run(signed("ghost", "n0nce-n0nce-n0nce-4", "{}"), &cfg(), d.path(), &g, "1.2.3.4").await;
        assert_eq!((replay.0, wrong.0, unknown.0), (401, 401, 401));
        assert_eq!(replay.1, wrong.1);
        assert_eq!(wrong.1, unknown.1); // hook desconhecido não vaza
        assert_eq!(crate::hooks::pending(d.path()).len(), 1);
    }

    #[tokio::test]
    async fn sensor_namespace_cannot_be_spoofed_over_http() {
        let d = tempfile::tempdir().unwrap();
        let mut c = cfg();
        // mesmo que alguém coloque o segredo na config na mão, o prefixo é recusado
        c.hooks.insert("sensor-disk".into(), HookSecret { secret: SECRET.into() });
        assert!(check_config(&c).is_err());
        let (code, _) = run(signed("sensor-disk", "n0nce-n0nce-n0nce-sp", "{}"), &c, d.path(), &Guard::default(), "1.2.3.4").await;
        assert_eq!(code, 401);
        assert!(crate::hooks::pending(d.path()).is_empty());
    }

    #[tokio::test]
    async fn stale_timestamp_and_tampered_body_are_refused() {
        let d = tempfile::tempdir().unwrap();
        let g = Guard::default();
        let old = chrono::Utc::now().timestamp() - 3600;
        let n = "n0nce-n0nce-n0nce-5";
        let raw = req("/hook/deploy", old, n, &sign(SECRET, old, n, b"{}"), "{}");
        assert_eq!(run(raw, &cfg(), d.path(), &g, "1.2.3.4").await.0, 401);
        let ts = chrono::Utc::now().timestamp();
        let n2 = "n0nce-n0nce-n0nce-6";
        let raw = req("/hook/deploy", ts, n2, &sign(SECRET, ts, n2, b"{}"), r#"{"x":1}"#);
        assert_eq!(run(raw, &cfg(), d.path(), &g, "1.2.3.4").await.0, 401);
        assert!(crate::hooks::pending(d.path()).is_empty());
    }

    #[tokio::test]
    async fn framing_limits() {
        let d = tempfile::tempdir().unwrap();
        let g = Guard::default();
        let big = format!("POST /hook/deploy HTTP/1.1\r\nContent-Length: {}\r\n\r\n", MAX_PAYLOAD_BYTES + 1);
        assert_eq!(run(big, &cfg(), d.path(), &g, "1.2.3.4").await.0, 413);
        assert_eq!(run("POST /hook/deploy HTTP/1.1\r\n\r\n".into(), &cfg(), d.path(), &g, "1.2.3.4").await.0, 411);
        let te = "POST /hook/deploy HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n".to_string();
        assert_eq!(run(te, &cfg(), d.path(), &g, "1.2.3.4").await.0, 400);
        assert_eq!(run("GET /hook/deploy HTTP/1.1\r\n\r\n".into(), &cfg(), d.path(), &g, "1.2.3.4").await.0, 405);
    }

    #[tokio::test]
    async fn ip_allowlist_and_failure_lockout() {
        let d = tempfile::tempdir().unwrap();
        let g = Guard::default();
        let mut c = cfg();
        c.allow_ips = vec!["10.0.0.0/8".into()];
        assert_eq!(run(signed("deploy", "n0nce-n0nce-n0nce-7", "{}"), &c, d.path(), &g, "8.8.8.8").await.0, 403);
        assert_eq!(run(signed("deploy", "n0nce-n0nce-n0nce-8", "{}"), &c, d.path(), &g, "10.1.2.3").await.0, 202);
        let ts = chrono::Utc::now().timestamp();
        for i in 0..FAILS_PER_MIN {
            let n = format!("bad-nonce-bad-nonce-{i}");
            run(req("/hook/deploy", ts, &n, "sha256=00", "{}"), &c, d.path(), &g, "10.9.9.9").await;
        }
        // depois de FAILS_PER_MIN falhas o IP é barrado, até com assinatura boa
        assert_eq!(run(signed("deploy", "n0nce-n0nce-n0nce-9", "{}"), &c, d.path(), &g, "10.9.9.9").await.0, 429);
    }

    /// Handshake TLS real contra o acceptor de produção, com certificado autoassinado do openssl.
    #[tokio::test]
    async fn tls_handshake_and_signed_request_end_to_end() {
        let d = tempfile::tempdir().unwrap();
        let (crt, key) = (d.path().join("c.pem"), d.path().join("k.pem"));
        let ok = std::process::Command::new("openssl")
            .args(["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                   "-addext", "subjectAltName=DNS:localhost",
                   // OpenSSL 3.x marca CA:TRUE por padrão em `req -x509`; rustls recusa cert de CA
                   // como end-entity (CaUsedAsEndEntity). LibreSSL antigo não exigia isto — por isso
                   // o teste passava no macOS e falhava no CI.
                   "-addext", "basicConstraints=critical,CA:false", "-keyout"])
            .arg(&key).arg("-out").arg(&crt)
            .output();
        let Ok(out) = ok else { return }; // sem openssl no ambiente: pula
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let acceptor = tls_acceptor(crt.to_str().unwrap(), key.to_str().unwrap()).unwrap();

        let mut roots = rustls::RootCertStore::empty();
        let der = rustls_pemfile::certs(&mut std::io::BufReader::new(std::fs::File::open(&crt).unwrap()))
            .next().unwrap().unwrap();
        roots.add(der).unwrap();
        #[allow(deprecated)]
        let provider = Arc::new(rustls::crypto::ring::default_provider());
        let ccfg = rustls::ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions().unwrap()
            .with_root_certificates(roots).with_no_client_auth();
        let connector = tokio_rustls::TlsConnector::from(Arc::new(ccfg));

        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let data = d.path().to_path_buf();
        let srv = tokio::spawn(async move {
            let (tcp, peer) = listener.accept().await.unwrap();
            let mut tls = acceptor.accept(tcp).await.unwrap();
            handle(&mut tls, peer.ip(), &cfg(), &data, &Guard::default(), &|_| {}).await
        });
        let tcp = tokio::net::TcpStream::connect(addr).await.unwrap();
        let mut c = connector.connect("localhost".try_into().unwrap(), tcp).await.unwrap();
        c.write_all(signed("deploy", "n0nce-n0nce-n0nce-tls", r#"{"tls":true}"#).as_bytes()).await.unwrap();
        let mut resp = String::new();
        let _ = c.read_to_string(&mut resp).await;
        assert!(resp.starts_with("HTTP/1.1 202"), "{resp}");
        assert_eq!(srv.await.unwrap(), 202);
        assert_eq!(crate::hooks::pending(d.path()).len(), 1);
    }

    #[test]
    fn cidr_matching() {
        let ip = |s: &str| s.parse::<IpAddr>().unwrap();
        assert!(ip_matches("192.168.1.0/24", ip("192.168.1.77")));
        assert!(!ip_matches("192.168.1.0/24", ip("192.168.2.1")));
        assert!(ip_matches("1.2.3.4", ip("1.2.3.4")));
        assert!(ip_matches("1.2.3.4", ip("::ffff:1.2.3.4")));
        assert!(ip_matches("fd00::/8", ip("fd12::1")));
        assert!(!ip_matches("garbage", ip("1.2.3.4")));
        assert!(!ip_matches("1.2.3.0/33", ip("1.2.3.4")));
        assert!(ip_allowed(&[], ip("9.9.9.9")));
    }

    #[test]
    fn tls_is_mandatory_off_loopback() {
        let mut c = cfg();
        assert!(check_config(&c).is_ok());
        c.bind = "0.0.0.0:443".into();
        assert!(check_config(&c).unwrap_err().contains("TLS"));
        c.tls_cert = "/c".into();
        c.tls_key = "/k".into();
        assert!(check_config(&c).is_ok());
        c.hooks.get_mut("deploy").unwrap().secret = "short".into();
        assert!(check_config(&c).is_err());
        assert!(check_config(&ReceiverConfig::default()).is_err());
    }

    #[test]
    fn secrets_are_generated_private_and_rotatable() {
        let d = tempfile::tempdir().unwrap();
        let a = new_secret(d.path(), "deploy").unwrap();
        assert_eq!(a.len(), 64);
        let b = new_secret(d.path(), "deploy").unwrap();
        assert_ne!(a, b);
        assert_eq!(load_config(d.path()).unwrap().hooks["deploy"].secret, b);
        assert!(new_secret(d.path(), "Bad Name").is_err());
        assert!(new_secret(d.path(), "sensor-x").is_err()); // namespace dos sensores
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(config_path(d.path())).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600);
        }
    }
}
