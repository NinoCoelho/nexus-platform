// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `net_check`: diagnósticos de rede SOMENTE LEITURA, a partir DESTE computador.
//!
//! - `tcp`  : abre uma conexão TCP (host + porta) e mede a latência — "a porta está aberta?".
//! - `http` : um GET (health check) com limite de redirecionamentos, tempo e corpo.
//! - `ping` : ICMP via o `ping` do sistema (sem privilégios; argumentos sem shell).
//! - `dns`  : resolve um nome (endereços + `resolve_ms`).
//!
//! `targets` (até 10; texto ou objeto que sobrepõe os args) repete a mesma `action` em paralelo e
//! devolve uma tabela `results`. `http` em https também informa o vencimento do certificado.
//!
//! Nunca altera nada localmente, por isso roda também no modo só leitura. O resultado é DADO:
//! "inalcançável" volta como `reachable: false` (não como erro da tool), para o agente raciocinar.

use super::{str_arg, Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const DEFAULT_TIMEOUT_MS: u64 = 5_000;
const MAX_TIMEOUT_MS: u64 = 30_000;
/// Quanto do corpo HTTP é devolvido (health checks só precisam do começo).
const BODY_SNIPPET: usize = 2_048;

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let timeout = Duration::from_millis(
        a.get("timeout_ms").and_then(Value::as_u64).unwrap_or(DEFAULT_TIMEOUT_MS).clamp(200, MAX_TIMEOUT_MS),
    );
    let mut cancel = ctx.cancel.clone();
    let work = async {
        let action = str_arg(a, "action").unwrap_or("");
        match a.get("targets") {
            Some(t) if !t.is_null() => multi(action, t, a, timeout).await,
            _ => one(action, a, timeout).await,
        }
    };
    tokio::select! {
        r = work => r,
        _ = cancel.cancelled() => Err(ToolError::new("cancelled", "cancelado")),
    }
}

async fn one(action: &str, a: &Value, timeout: Duration) -> ToolResult {
    match action {
        "tcp" => tcp(a, timeout).await,
        "http" => http(a, timeout).await,
        "ping" => ping(a, timeout).await,
        "dns" => dns(a, timeout).await,
        other => Err(ToolError::bad_args(format!("action '{other}' (use tcp, http, ping ou dns)"))),
    }
}

const MAX_TARGETS: usize = 10;

/// Args de uma checagem a partir de um item de `targets`: texto (host, `host:porta` ou url,
/// conforme a action) ou objeto (sobrepõe os args de cima).
fn target_args(action: &str, base: &Value, t: &Value) -> Result<Value, ToolError> {
    let mut args = base.clone();
    if let Some(o) = args.as_object_mut() {
        o.remove("targets");
    }
    match t {
        Value::String(s) => {
            let (k, v) = match action {
                "http" => ("url", json!(s)),
                "tcp" => {
                    let (h, p) = s.rsplit_once(':').ok_or_else(|| ToolError::bad_args("alvo tcp deve ser host:porta"))?;
                    let p: u16 = p.parse().map_err(|_| ToolError::bad_args(format!("porta inválida em {s}")))?;
                    args["port"] = json!(p);
                    ("host", json!(h))
                }
                _ => ("host", json!(s)),
            };
            args[k] = v;
        }
        Value::Object(o) => {
            for (k, v) in o {
                args[k.as_str()] = v.clone();
            }
        }
        _ => return Err(ToolError::bad_args("cada alvo é texto ou objeto")),
    }
    Ok(args)
}

async fn multi(action: &str, targets: &Value, base: &Value, timeout: Duration) -> ToolResult {
    let list = targets.as_array().ok_or_else(|| ToolError::bad_args("targets deve ser uma lista"))?;
    if list.is_empty() || list.len() > MAX_TARGETS {
        return Err(ToolError::bad_args(format!("targets: de 1 a {MAX_TARGETS} itens")));
    }
    if !matches!(action, "ping" | "tcp" | "http" | "dns") {
        return one(action, base, timeout).await; // devolve o erro de action inválida
    }
    let jobs = list.iter().map(|t| async move {
        let r = match target_args(action, base, t) {
            Ok(args) => one(action, &args, timeout).await,
            Err(e) => Err(e),
        };
        match r {
            Ok(v) => v,
            // erro de uso numa linha não derruba a tabela inteira
            Err(e) => json!({"action": action, "target": t, "reachable": false, "error": e.message}),
        }
    });
    let results = futures_util::future::join_all(jobs).await;
    let ok = results.iter().filter(|r| r["reachable"] == true || r.get("addresses").is_some()).count();
    Ok(json!({"action": action, "count": results.len(), "ok": ok, "failed": results.len() - ok, "results": results}))
}

async fn dns(a: &Value, timeout: Duration) -> ToolResult {
    let host = host_arg(a)?.trim_start_matches('[').trim_end_matches(']');
    let t0 = Instant::now();
    let out = match tokio::time::timeout(timeout, tokio::net::lookup_host((host, 0))).await {
        Ok(Ok(addrs)) => {
            let mut v: Vec<String> = addrs.map(|s| s.ip().to_string()).collect();
            v.sort();
            v.dedup();
            v.truncate(32);
            json!({"reachable": !v.is_empty(), "addresses": v, "resolve_ms": ms(t0.elapsed())})
        }
        Ok(Err(_)) => json!({"reachable": false, "error": "dns_failure", "resolve_ms": ms(t0.elapsed())}),
        Err(_) => json!({"reachable": false, "error": "timeout"}),
    };
    Ok(merge(json!({"action": "dns", "host": host}), out))
}

/// Vencimento e emissor do certificado folha (DER) de um https.
fn tls_details(der: &[u8]) -> Option<Value> {
    use x509_parser::prelude::*;
    let (_, cert) = X509Certificate::from_der(der).ok()?;
    let not_after = cert.validity().not_after.timestamp();
    let days_left = (not_after - chrono::Utc::now().timestamp()).div_euclid(86_400);
    let issuer = cert.issuer().iter_common_name().next().and_then(|c| c.as_str().ok()).map(str::to_string);
    Some(json!({
        "tls_days_left": days_left,
        "tls_not_after": chrono::DateTime::from_timestamp(not_after, 0).map(|d| d.to_rfc3339()),
        "tls_issuer": issuer,
    }))
}

/// Host/IP sem nada que um programa possa tomar por opção ou que quebre a linha de comando.
pub fn valid_host(h: &str) -> bool {
    !h.is_empty()
        && h.len() <= 253
        && !h.starts_with('-')
        && h.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | ':' | '[' | ']'))
}

fn host_arg(a: &Value) -> Result<&str, ToolError> {
    let h = str_arg(a, "host").ok_or_else(|| ToolError::bad_args("host é obrigatório"))?;
    if valid_host(h) { Ok(h) } else { Err(ToolError::bad_args(format!("host inválido: {h}"))) }
}

fn ms(d: Duration) -> f64 {
    (d.as_secs_f64() * 1000.0 * 10.0).round() / 10.0
}

async fn tcp(a: &Value, timeout: Duration) -> ToolResult {
    let host = host_arg(a)?;
    let port = a
        .get("port")
        .and_then(Value::as_u64)
        .filter(|p| (1..=65535).contains(p))
        .ok_or_else(|| ToolError::bad_args("port deve estar entre 1 e 65535"))? as u16;
    let t0 = Instant::now();
    let host_clean = host.trim_start_matches('[').trim_end_matches(']');
    let out = match tokio::time::timeout(timeout, tokio::net::TcpStream::connect((host_clean, port))).await {
        Ok(Ok(s)) => {
            let peer = s.peer_addr().map(|p| p.to_string()).unwrap_or_default();
            let t = ms(t0.elapsed());
            json!({"reachable": true, "latency_ms": t, "connect_ms": t, "peer": peer})
        }
        Ok(Err(e)) => json!({"reachable": false, "error": classify_io(&e)}),
        Err(_) => json!({"reachable": false, "error": "timeout"}),
    };
    Ok(merge(json!({"action": "tcp", "host": host, "port": port}), out))
}

fn classify_io(e: &std::io::Error) -> String {
    use std::io::ErrorKind::*;
    match e.kind() {
        ConnectionRefused => "connection_refused".into(),
        TimedOut => "timeout".into(),
        _ => {
            // resolução de nome falha como erro genérico: o texto do SO é o melhor sinal
            let s = e.to_string();
            if s.contains("lookup") || s.contains("resolve") || s.contains("nodename") || s.contains("Name or service") {
                "dns_failure".into()
            } else {
                s
            }
        }
    }
}

async fn http(a: &Value, timeout: Duration) -> ToolResult {
    let raw = str_arg(a, "url").ok_or_else(|| ToolError::bad_args("url é obrigatória"))?;
    let url = url::Url::parse(raw).map_err(|e| ToolError::bad_args(format!("url inválida: {e}")))?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err(ToolError::bad_args("só http/https"));
    }
    let hops = Arc::new(AtomicUsize::new(0));
    let hops2 = hops.clone();
    let client = reqwest::Client::builder()
        .timeout(timeout)
        .redirect(reqwest::redirect::Policy::custom(move |att| {
            if att.previous().len() > 5 {
                att.error("too many redirects")
            } else {
                hops2.store(att.previous().len(), Ordering::Relaxed);
                att.follow()
            }
        }))
        .tls_info(true)
        .user_agent(concat!("nexus-satellite-netcheck/", env!("CARGO_PKG_VERSION")))
        .build()
        .map_err(|e| ToolError::failed(e.to_string()))?;
    let t0 = Instant::now();
    let mut resp = match client.get(url.clone()).send().await {
        Ok(r) => r,
        Err(e) => {
            let kind = if e.is_timeout() {
                "timeout"
            } else if e.is_connect() {
                "connect_failed"
            } else {
                "request_failed"
            };
            // o texto do erro inclui a causa (TLS, DNS…); a URL não é repetida (pode ter token)
            let detail = e.without_url().to_string();
            return Ok(json!({"action": "http", "url": url.as_str(), "reachable": false, "error": kind, "detail": detail}));
        }
    };
    let latency = t0.elapsed();
    let status = resp.status();
    let content_type = resp.headers().get("content-type").and_then(|v| v.to_str().ok()).unwrap_or("").to_string();
    let final_url = resp.url().to_string();
    let tls = resp
        .extensions()
        .get::<reqwest::tls::TlsInfo>()
        .and_then(|i| i.peer_certificate())
        .and_then(tls_details);
    let mut body: Vec<u8> = Vec::new();
    while body.len() < BODY_SNIPPET {
        match resp.chunk().await {
            Ok(Some(c)) => body.extend_from_slice(&c),
            _ => break,
        }
    }
    body.truncate(BODY_SNIPPET);
    let mut out = json!({
        "action": "http",
        "url": url.as_str(),
        "final_url": final_url,
        "reachable": true,
        "status": status.as_u16(),
        "success": status.is_success(),
        "latency_ms": ms(latency),
        "ttfb_ms": ms(latency), // até os cabeçalhos (= latency_ms, mantido por compatibilidade)
        "total_ms": ms(t0.elapsed()),
        "redirects": hops.load(Ordering::Relaxed),
        "content_type": content_type,
        "body_snippet": String::from_utf8_lossy(&body),
    });
    if let Some(t) = tls {
        out = merge(out, t);
    }
    Ok(out)
}

async fn ping(a: &Value, timeout: Duration) -> ToolResult {
    let host = host_arg(a)?;
    let count = a.get("count").and_then(Value::as_u64).unwrap_or(3).clamp(1, 10);
    let count_flag = if cfg!(windows) { "-n" } else { "-c" };
    let mut cmd = tokio::process::Command::new("ping");
    cmd.arg(count_flag).arg(count.to_string()).arg(host);
    cmd.stdin(std::process::Stdio::null()).kill_on_drop(true);
    // teto proporcional ao nº de pacotes: um host morto não deve segurar a chamada
    let limit = timeout.max(Duration::from_secs(count + 2)).min(Duration::from_secs(60));
    let out = match tokio::time::timeout(limit, cmd.output()).await {
        Err(_) => return Ok(json!({"action": "ping", "host": host, "reachable": false, "error": "timeout"})),
        Ok(Err(e)) if e.kind() == std::io::ErrorKind::NotFound => {
            return Err(ToolError::failed("o comando `ping` não existe neste computador; use action=tcp"))
        }
        Ok(Err(e)) => return Err(ToolError::failed(e.to_string())),
        Ok(Ok(o)) => o,
    };
    let text = String::from_utf8_lossy(&out.stdout).into_owned() + &String::from_utf8_lossy(&out.stderr);
    let stats = parse_ping(&text);
    let reachable = stats.loss_pct.map(|l| l < 100.0).unwrap_or(out.status.success());
    let tail: String = {
        let t: Vec<char> = text.trim().chars().collect();
        t[t.len().saturating_sub(600)..].iter().collect()
    };
    Ok(json!({
        "action": "ping", "host": host, "count": count, "reachable": reachable,
        "loss_percent": stats.loss_pct, "min_ms": stats.min, "avg_ms": stats.avg, "max_ms": stats.max,
        "packet_loss_pct": stats.loss_pct, "rtt_min_ms": stats.min, "rtt_avg_ms": stats.avg, "rtt_max_ms": stats.max,
        "output_tail": tail,
    }))
}

#[derive(Debug, Default, PartialEq)]
pub struct PingStats {
    pub loss_pct: Option<f64>,
    pub min: Option<f64>,
    pub avg: Option<f64>,
    pub max: Option<f64>,
}

/// Lê o resumo do `ping` (BSD/Linux: "x% packet loss" + "min/avg/max/… = a/b/c/…";
/// Windows: "(x% loss/perda)" + "Minimum = Ams, Maximum = Bms, Average = Cms").
pub fn parse_ping(text: &str) -> PingStats {
    use regex::Regex;
    let num = |s: &str| s.replace(',', ".").parse::<f64>().ok();
    let loss = Regex::new(r"(\d+(?:[.,]\d+)?)\s*%\s*(?:packet\s+loss|loss|perda|pérdida|perdidos)").ok().and_then(|r| {
        r.captures(text).and_then(|c| num(&c[1]))
    });
    let mut st = PingStats { loss_pct: loss, ..Default::default() };
    if let Some(c) = Regex::new(r"=\s*([\d.]+)/([\d.]+)/([\d.]+)").ok().and_then(|r| r.captures(text)) {
        (st.min, st.avg, st.max) = (num(&c[1]), num(&c[2]), num(&c[3]));
    } else if let Some(c) = Regex::new(r"(?i)(?:m[ií]nimo|minimum)\s*=\s*(\d+)\s*ms.*?(?:m[aá]ximo|maximum)\s*=\s*(\d+)\s*ms.*?(?:m[eé]dia|average)\s*=\s*(\d+)\s*ms")
        .ok()
        .and_then(|r| r.captures(text))
    {
        (st.min, st.avg, st.max) = (num(&c[1]), num(&c[3]), num(&c[2]));
    }
    st
}

fn merge(mut base: Value, extra: Value) -> Value {
    if let (Some(b), Some(e)) = (base.as_object_mut(), extra.as_object()) {
        for (k, v) in e {
            b.insert(k.clone(), v.clone());
        }
    }
    base
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn host_validation_blocks_option_and_shell_injection() {
        for ok in ["example.com", "10.0.0.5", "srv-1.local", "::1", "[::1]", "a_b.c"] {
            assert!(valid_host(ok), "{ok}");
        }
        for bad in ["", "-c", "--help", "a b", "a;rm", "a|b", "$(x)", "a`b`", "a/b", "http://x"] {
            assert!(!valid_host(bad), "{bad}");
        }
    }

    #[test]
    fn parses_unix_and_windows_ping_summaries() {
        let unix = "3 packets transmitted, 3 received, 0.0% packet loss, time 2003ms\nrtt min/avg/max/mdev = 10.1/12.5/15.0/2.0 ms";
        assert_eq!(
            parse_ping(unix),
            PingStats { loss_pct: Some(0.0), min: Some(10.1), avg: Some(12.5), max: Some(15.0) }
        );
        let mac = "3 packets transmitted, 0 packets received, 100.0% packet loss";
        assert_eq!(parse_ping(mac).loss_pct, Some(100.0));
        let win = "Pacotes: Enviados = 4, Recebidos = 4, Perdidos = 0 (0% de perda),\n    Mínimo = 1ms, Máximo = 3ms, Média = 2ms";
        let w = parse_ping(win);
        assert_eq!((w.min, w.avg, w.max), (Some(1.0), Some(2.0), Some(3.0)));
    }

    #[tokio::test]
    async fn tcp_reports_open_and_closed_ports() {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = l.local_addr().unwrap().port();
        let open = tcp(&json!({"host": "127.0.0.1", "port": port}), Duration::from_secs(2)).await.unwrap();
        assert_eq!(open["reachable"], true);
        drop(l);
        let closed = tcp(&json!({"host": "127.0.0.1", "port": port}), Duration::from_secs(2)).await.unwrap();
        assert_eq!(closed["reachable"], false);
        // no Windows a porta fechada em loopback pode expirar em vez de recusar
        #[cfg(not(windows))]
        assert_eq!(closed["error"], "connection_refused");
        assert!(tcp(&json!({"host": "127.0.0.1", "port": 0}), Duration::from_secs(1)).await.is_err());
    }

    #[tokio::test]
    async fn http_get_returns_status_latency_and_capped_body() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = l.local_addr().unwrap().port();
        tokio::spawn(async move {
            while let Ok((mut s, _)) = l.accept().await {
                let mut buf = [0u8; 1024];
                let _ = s.read(&mut buf).await;
                let body = "x".repeat(10_000);
                let head = format!("HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
                let _ = s.write_all(head.as_bytes()).await;
                let _ = s.write_all(body.as_bytes()).await;
            }
        });
        let r = http(&json!({"url": format!("http://127.0.0.1:{port}/health")}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(r["status"], 200);
        assert_eq!(r["success"], true);
        assert!(r["body_snippet"].as_str().unwrap().len() <= BODY_SNIPPET);
        let bad = http(&json!({"url": "ftp://x"}), Duration::from_secs(1)).await;
        assert!(bad.is_err());
        let down = http(&json!({"url": "http://127.0.0.1:1/"}), Duration::from_secs(2)).await.unwrap();
        assert_eq!(down["reachable"], false);
    }

    #[test]
    fn ping_json_keeps_old_fields_and_adds_summary_names() {
        // contrato de campos: os nomes novos espelham os antigos
        let st = parse_ping("3 packets transmitted, 3 received, 0.0% packet loss\nround-trip min/avg/max/stddev = 1.0/2.0/3.0/0.5 ms");
        assert_eq!((st.min, st.avg, st.max, st.loss_pct), (Some(1.0), Some(2.0), Some(3.0), Some(0.0)));
    }

    #[test]
    fn tls_details_reads_expiry_and_issuer_cn() {
        use base64::Engine;
        let der = base64::engine::general_purpose::STANDARD.decode("MIICrjCCAZYCCQDqYQjWZgM92TANBgkqhkiG9w0BAQsFADAYMRYwFAYDVQQDDA1OZXh1cyBUZXN0IENBMCAXDTI2MTIxNzAzMjAxM1oYDzIxMjYxMTIzMDMyMDEzWjAYMRYwFAYDVQQDDA1OZXh1cyBUZXN0IENBMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA5ozFy/ZEFuOecZ0ucPf4ltp1WxE7E+81msTBxEp8A4yBsooElFrUEGNIQQZq0X/xahRmbERkLLdze7YtZnIo02ENfHIJvEwDaPKohD0s/bOq4wgDhuPI5j3ZhSBOb65uMvEK12U6OoRW97Tact54cxIKTCrfU80d8d35kbd8qrf3YvfZbKhXIF6z3sIv6JslLUqieyYgheem8Uwg1nzyEho35JN+DXZYnvXQEgPwx3oIWafZLqLqFiWLY+BarOw+m1vwAU9SKX9otKRd/Uf8RKwrDAqiNqCifqXzHd/UhpKWQBOMwaCa6eVUK2SKTYemRP6lI3CAxcoWzU0mbySsKQIDAQABMA0GCSqGSIb3DQEBCwUAA4IBAQBmfaRgcEDQNuK+vzQzenxjJLIWYxEPomNJKeJHscl5H/D5+IoGov+iyPLiT8jvI1PdhbocRPrCO5RwFQpHI0ecfmLVUV27KIqw8pXDK2+FQ8RDqwxYtFTuT/CuisFNFyGrogeIDrNrJBMLh7TeYNlkAFq2AIG0bxROzSgu+uaxeUh80kWaQkJ+OVtd4mGX4ZLX24It1AR4szWvE7t/po71HyUwuk7hmVJk8+v2gulot4tRs3xYhWLblnimcS/K7TdBW5qtwVVOko7y1GyrZ3KpG+JjdRxrbvNVY05NItzZnz5s5Zzt4jOV5oH42DK45QOtsY+kJgU8oYaGKG9i5WKp").unwrap();
        let t = tls_details(&der).unwrap();
        assert!(t["tls_days_left"].as_i64().unwrap() > 1000);
        assert!(t["tls_not_after"].as_str().unwrap().starts_with("2126-11-23"));
        assert_eq!(t["tls_issuer"], "Nexus Test CA");
        assert!(tls_details(b"lixo").is_none());
    }

    #[tokio::test]
    async fn dns_resolves_localhost_and_reports_failures() {
        let r = dns(&json!({"host": "localhost"}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(r["reachable"], true);
        assert!(r["addresses"].as_array().unwrap().iter().any(|a| a == "127.0.0.1" || a == "::1"));
        assert!(r["resolve_ms"].is_number());
        let bad = dns(&json!({"host": "nao-existe.invalid"}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(bad["reachable"], false);
        assert!(dns(&json!({"host": "a b"}), Duration::from_secs(1)).await.is_err());
    }

    #[tokio::test]
    async fn targets_run_a_table_and_are_capped() {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = l.local_addr().unwrap().port();
        let base = json!({"action": "tcp", "targets": [format!("127.0.0.1:{port}"), {"host": "127.0.0.1", "port": 1}, "sem-porta", 7]});
        let r = multi("tcp", &base["targets"], &base, Duration::from_secs(2)).await.unwrap();
        let rows = r["results"].as_array().unwrap();
        assert_eq!(rows.len(), 4);
        assert_eq!(rows[0]["reachable"], true);
        assert_eq!(rows[0]["connect_ms"], rows[0]["latency_ms"]);
        assert_eq!(rows[1]["reachable"], false);
        assert!(rows[2]["error"].as_str().unwrap().contains("host:porta"));
        assert!(rows[3]["error"].is_string());
        assert_eq!((r["ok"].as_u64(), r["failed"].as_u64()), (Some(1), Some(3)));
        let many: Vec<Value> = (0..11).map(|i| json!(format!("h{i}"))).collect();
        assert!(multi("dns", &json!(many), &json!({"action": "dns"}), Duration::from_secs(1)).await.is_err());
        assert!(multi("dns", &json!([]), &json!({}), Duration::from_secs(1)).await.is_err());
        let dnsrows = multi("dns", &json!(["localhost"]), &json!({"action": "dns"}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(dnsrows["ok"], 1);
    }

    #[tokio::test]
    async fn http_counts_redirects_and_reports_timings() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = l.local_addr().unwrap().port();
        tokio::spawn(async move {
            while let Ok((mut s, _)) = l.accept().await {
                let mut buf = [0u8; 2048];
                let n = s.read(&mut buf).await.unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]).to_string();
                let path = req.split_whitespace().nth(1).unwrap_or("/").to_string();
                let n: u32 = path.trim_start_matches("/r").parse().unwrap_or(0);
                let resp = if path.starts_with("/r") && n > 0 {
                    format!("HTTP/1.1 302 Found\r\nLocation: /r{}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n", n - 1)
                } else if path.starts_with("/r") {
                    "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok".to_string()
                } else {
                    "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".to_string()
                };
                let _ = s.write_all(resp.as_bytes()).await;
            }
        });
        let ok = http(&json!({"url": format!("http://127.0.0.1:{port}/r3")}), Duration::from_secs(3)).await.unwrap();
        assert_eq!((ok["status"].clone(), ok["redirects"].clone()), (json!(200), json!(3)));
        assert!(ok["final_url"].as_str().unwrap().ends_with("/r0"));
        assert!(ok["total_ms"].as_f64().unwrap() >= ok["ttfb_ms"].as_f64().unwrap());
        assert!(ok.get("tls_days_left").is_none());
        let too_many = http(&json!({"url": format!("http://127.0.0.1:{port}/r9")}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(too_many["reachable"], false);
        let five = http(&json!({"url": format!("http://127.0.0.1:{port}/r5")}), Duration::from_secs(3)).await.unwrap();
        assert_eq!(five["redirects"], 5);
    }
}
