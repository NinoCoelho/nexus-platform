// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Tool `terminal`: executa um comando no shell do usuário, com cwd restrito às
//! pastas liberadas, timeout, streaming (`tool_progress`) e cancelamento que
//! mata a árvore de processos.
//!
//! O comando em si NÃO é sandboxed (um `cd /` dentro do comando é possível):
//! o controle é a confirmação local + o cwd inicial restrito. Ver docs/satellite.md.

use super::{executed_on, kill_tree, login_shell, str_arg, Ctx, ToolError, ToolResult};
use crate::protocol::SPILL_THRESHOLD;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::process::Stdio;
use std::time::{Duration, Instant};
use tokio::io::AsyncReadExt;
use tokio::process::Command;
use tokio::sync::mpsc;

const HEAD_CAP: usize = SPILL_THRESHOLD;
const TAIL_CAP: usize = 64 * 1024;
const EXCERPT: usize = 32 * 1024;

/// Guarda o começo (até 1 MiB) e o final (64 KiB) de um stream, contando o total.
#[derive(Default)]
pub struct Capture {
    head: Vec<u8>,
    tail: Vec<u8>,
    pub total: usize,
}

impl Capture {
    pub fn push(&mut self, data: &[u8]) {
        self.total += data.len();
        let room = HEAD_CAP.saturating_sub(self.head.len());
        let (h, rest) = data.split_at(room.min(data.len()));
        self.head.extend_from_slice(h);
        if !rest.is_empty() {
            self.tail.extend_from_slice(rest);
            if self.tail.len() > TAIL_CAP {
                let cut = self.tail.len() - TAIL_CAP;
                self.tail.drain(..cut);
            }
        }
    }

    /// (texto, truncado?)
    pub fn text(&self) -> (String, bool) {
        if self.total <= HEAD_CAP {
            return (String::from_utf8_lossy(&self.head).into_owned(), false);
        }
        let h = &self.head[..EXCERPT.min(self.head.len())];
        let t = &self.tail[self.tail.len().saturating_sub(EXCERPT)..];
        let omitted = self.total - h.len() - t.len();
        (
            format!(
                "{}\n… [{omitted} bytes omitidos — saída completa via output_ref] …\n{}",
                String::from_utf8_lossy(h),
                String::from_utf8_lossy(t)
            ),
            true,
        )
    }
}

pub fn resolve_cwd(ctx: &Ctx) -> Result<PathBuf, ToolError> {
    let paths = ctx.core.paths();
    let cwd = match str_arg(&ctx.call.args, "cwd") {
        Some(c) => paths.resolve(c, None).map_err(|e| ToolError::new("execution_failed", e.to_string()))?,
        None => paths
            .roots()
            .first()
            .cloned()
            .ok_or_else(|| ToolError::failed(crate::policy::PathError::NoRoots.to_string()))?,
    };
    if !cwd.is_dir() {
        return Err(ToolError::failed(format!("cwd não é um diretório: {}", cwd.display())));
    }
    Ok(cwd)
}

pub fn env_overrides(args: &Value) -> Vec<(String, String)> {
    args.get("env")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .filter(|(k, _)| !k.is_empty() && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'))
                .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
                .collect()
        })
        .unwrap_or_default()
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    let command = str_arg(&ctx.call.args, "command").ok_or_else(|| ToolError::bad_args("'command' é obrigatório"))?;
    let cwd = resolve_cwd(ctx)?;
    let started = Instant::now();

    let mut cmd = Command::new(login_shell());
    cmd.arg("-l").arg("-c").arg(command).current_dir(&cwd);
    cmd.envs(env_overrides(&ctx.call.args));
    cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true);
    #[cfg(unix)]
    cmd.process_group(0);
    let mut child = cmd.spawn().map_err(|e| ToolError::failed(format!("não foi possível iniciar o shell: {e}")))?;
    let pgid = child.id().map(|p| p as i32).unwrap_or(0);

    let (tx, mut rx) = mpsc::unbounded_channel::<(bool, Vec<u8>)>();
    let mut readers = Vec::new();
    for (is_err, stream) in [
        (false, child.stdout.take().map(|s| Box::new(s) as Box<dyn tokio::io::AsyncRead + Send + Unpin>)),
        (true, child.stderr.take().map(|s| Box::new(s) as Box<dyn tokio::io::AsyncRead + Send + Unpin>)),
    ] {
        if let Some(mut s) = stream {
            let tx = tx.clone();
            readers.push(tokio::spawn(async move {
                let mut buf = vec![0u8; 16 * 1024];
                while let Ok(n) = s.read(&mut buf).await {
                    if n == 0 || tx.send((is_err, buf[..n].to_vec())).is_err() {
                        break;
                    }
                }
            }));
        }
    }
    drop(tx);

    let (mut out, mut err) = (Capture::default(), Capture::default());
    let mut cancel = ctx.cancel.clone();
    let deadline = tokio::time::sleep(Duration::from_millis(ctx.call.timeout_ms));
    tokio::pin!(deadline);
    let mut hb = tokio::time::interval(Duration::from_secs(20));
    hb.tick().await;
    let mut batch: Vec<u8> = Vec::new();
    let mut flush = tokio::time::interval(Duration::from_millis(150));
    let mut exit: Option<std::process::ExitStatus> = None;
    let mut ended = "ok";

    loop {
        tokio::select! {
            status = child.wait(), if exit.is_none() => {
                exit = status.ok();
                break;
            }
            Some((is_err, data)) = rx.recv() => {
                batch.extend_from_slice(&data);
                if is_err { err.push(&data) } else { out.push(&data) }
            }
            _ = flush.tick() => {
                if !batch.is_empty() { ctx.progress.emit(&std::mem::take(&mut batch)); }
            }
            _ = hb.tick() => ctx.progress.heartbeat(),
            _ = cancel.cancelled() => { ended = "cancelled"; kill_tree(pgid).await; break; }
            _ = &mut deadline => { ended = "timeout"; kill_tree(pgid).await; break; }
        }
    }
    if exit.is_none() {
        exit = child.wait().await.ok();
    }
    // Drena o que sobrou nos pipes (com limite: filhos em background podem segurá-los abertos).
    let drain_until = tokio::time::Instant::now() + Duration::from_millis(500);
    while let Ok(Some((is_err, data))) = tokio::time::timeout_at(drain_until, rx.recv()).await {
        batch.extend_from_slice(&data);
        if is_err { err.push(&data) } else { out.push(&data) }
    }
    for r in readers {
        r.abort();
    }
    if !batch.is_empty() {
        ctx.progress.emit(&batch);
    }
    let output_ref = ctx.progress.finish();

    match ended {
        "cancelled" => return Err(ToolError::new("cancelled", "cancelado pelo usuário")),
        "timeout" => {
            return Err(ToolError::new("timeout", format!("tempo limite de {} ms excedido", ctx.call.timeout_ms)))
        }
        _ => {}
    }
    let (so, so_trunc) = out.text();
    let (se, se_trunc) = err.text();
    let code = exit.and_then(|s| s.code());
    #[cfg(unix)]
    let signal = {
        use std::os::unix::process::ExitStatusExt;
        exit.and_then(|s| s.signal())
    };
    #[cfg(not(unix))]
    let signal: Option<i32> = None;
    let mut res = json!({
        "exit_code": code,
        "stdout": so,
        "stderr": se,
        "truncated": so_trunc || se_trunc,
        "duration_ms": started.elapsed().as_millis() as u64,
        "executed_on": executed_on(&cwd.to_string_lossy()),
    });
    if let Some(sig) = signal {
        res["signal"] = json!(sig);
    }
    if let Some(r) = output_ref {
        res["output_ref"] = json!(r);
        res["stdout_ref"] = json!(r);
        res["total_bytes"] = json!(ctx.progress.total_bytes());
    }
    Ok(res)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn capture_small_is_complete() {
        let mut c = Capture::default();
        c.push(b"ola ");
        c.push(b"mundo");
        assert_eq!(c.text(), ("ola mundo".to_string(), false));
    }

    #[test]
    fn capture_large_keeps_head_and_tail_and_counts_total() {
        let mut c = Capture::default();
        let chunk = vec![b'a'; 100_000];
        for _ in 0..30 {
            c.push(&chunk);
        }
        c.push(b"FIM");
        assert_eq!(c.total, 3_000_003);
        let (t, trunc) = c.text();
        assert!(trunc && t.ends_with("FIM") && t.contains("omitidos"));
        assert!(t.len() < 100_000);
    }

    #[test]
    fn env_overrides_filters_bad_keys() {
        let e = env_overrides(&json!({"env": {"OK_1": "x", "bad key": "y", "N": 3}}));
        assert_eq!(e, vec![("OK_1".to_string(), "x".to_string())]);
    }
}
