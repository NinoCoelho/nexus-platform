// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Local satellite tools. Each tool returns `Result<Value, ToolError>`;
//! dispatch (`dispatch.rs`) handles confirmation, idempotency and frames.

pub mod browser;
pub mod credential;
pub mod delegate;
pub mod desktop;
#[cfg(target_os = "macos")]
pub mod bg;
#[cfg(target_os = "macos")]
pub mod bg_act;
pub mod fs;
pub mod jobs;
pub mod net;
pub mod sys;
pub mod terminal;

use crate::core::{CancelRx, Core};
use crate::protocol::{self, ToolCall};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

#[derive(Debug, Clone)]
pub struct ToolError {
    pub code: String,
    pub message: String,
}

impl ToolError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        ToolError { code: code.into(), message: message.into() }
    }
    pub fn failed(message: impl Into<String>) -> Self {
        Self::new("execution_failed", message)
    }
    pub fn bad_args(message: impl Into<String>) -> Self {
        Self::new("execution_failed", format!("invalid arguments: {}", message.into()))
    }
}

pub type ToolResult = Result<Value, ToolError>;

/// Tools this satellite implements (the intersection with the gateway catalog decides what runs).
pub const SUPPORTED_TOOLS: &[&str] = &[
    "terminal",
    "terminal_job",
    "filesystem",
    "agent_delegate",
    "delegate_status",
    "site_credentials",
    "site_credential_fill",
    "browser",
    "net_check",
    "sys_check",
    "desktop_observe",
    "desktop_act",
];

/// Output streaming (`tool_progress`, §6.4) with spill > 1 MiB.
pub struct Progress {
    core: Arc<Core>,
    call_id: String,
    seq: AtomicUsize,
    total: AtomicUsize,
    streamed: AtomicUsize,
    ticks: AtomicUsize,
}

/// Cap on what is streamed via `tool_progress` (above it, heartbeats only).
const STREAM_CAP: usize = 16 * 1024 * 1024;

impl Progress {
    pub fn new(core: Arc<Core>, call_id: &str) -> Progress {
        Progress {
            core,
            call_id: call_id.to_string(),
            seq: AtomicUsize::new(0),
            total: AtomicUsize::new(0),
            streamed: AtomicUsize::new(0),
            ticks: AtomicUsize::new(0),
        }
    }

    pub fn emit(&self, data: &[u8]) {
        self.total.fetch_add(data.len(), Ordering::Relaxed);
        if self.streamed.load(Ordering::Relaxed) >= STREAM_CAP {
            return;
        }
        for chunk in protocol::chunk_b64(data) {
            let seq = self.seq.fetch_add(1, Ordering::Relaxed);
            self.core.send(protocol::frame(
                "tool_progress",
                json!({"call_id": self.call_id, "seq": seq, "chunk_b64": chunk}),
            ));
        }
        self.streamed.fetch_add(data.len(), Ordering::Relaxed);
    }

    /// Liveness da OPERAÇÃO (§2): ao menos a cada 30 s em tarefas longas.
    pub fn heartbeat(&self) {
        let seq = self.seq.fetch_add(1, Ordering::Relaxed);
        self.core.send(protocol::frame(
            "tool_progress",
            json!({"call_id": self.call_id, "seq": seq, "heartbeat": true}),
        ));
    }

    /// Used in wait loops with no output: the real heartbeat goes out every ~20 s.
    pub fn heartbeat_if_due(&self) {
        let n = self.ticks.fetch_add(1, Ordering::Relaxed) + 1;
        if n % 80 == 0 {
            self.heartbeat();
        }
    }

    pub fn total_bytes(&self) -> usize {
        self.total.load(Ordering::Relaxed)
    }

    /// Fecha o streaming: acima de 1 MiB envia o `output_ref` (spill) e o devolve.
    pub fn finish(&self) -> Option<String> {
        let total = self.total_bytes();
        if total <= protocol::SPILL_THRESHOLD {
            return None;
        }
        let r = format!("satellite://{}/{}", self.core.settings().device_id.unwrap_or_default(), self.call_id);
        let seq = self.seq.fetch_add(1, Ordering::Relaxed);
        self.core.send(protocol::frame(
            "tool_progress",
            json!({"call_id": self.call_id, "seq": seq, "output_ref": r,
                   "total_bytes": total, "streamed_bytes": self.streamed.load(Ordering::Relaxed)}),
        ));
        Some(r)
    }
}

pub struct Ctx {
    pub core: Arc<Core>,
    pub call: ToolCall,
    pub cancel: CancelRx,
    pub progress: Progress,
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    match ctx.call.tool.as_str() {
        "terminal" => terminal::run(ctx).await,
        "terminal_job" => jobs::run_tool(ctx).await,
        "filesystem" => fs::run(ctx).await,
        "agent_delegate" => delegate::run(ctx).await,
        "delegate_status" => delegate::status(ctx).await,
        "site_credentials" | "site_credential_fill" => credential::run(ctx).await,
        "browser" => browser::run(ctx).await,
        "net_check" => net::run(ctx).await,
        "sys_check" => sys::run(ctx).await,
        "desktop_observe" => desktop::run(ctx).await,
        "desktop_act" => desktop::act(ctx).await,
        other => Err(ToolError::new("unknown_tool", format!("tool '{other}' does not exist on this satellite"))),
    }
}

/// EXACT text shown in the confirmation + effective cwd (for "Always in this folder").
pub struct Describe {
    pub command: String,
    pub cwd: Option<String>,
}

pub fn describe(core: &Core, call: &ToolCall) -> Describe {
    let a = &call.args;
    let s = |k: &str| a.get(k).and_then(Value::as_str).unwrap_or("").to_string();
    let cwd_of = |raw: &str| -> Option<String> {
        let paths = core.paths();
        let r = if raw.is_empty() { paths.roots().first().cloned() } else { paths.resolve(raw, None).ok() };
        r.map(|p| p.to_string_lossy().into_owned())
    };
    match call.tool.as_str() {
        "terminal" => Describe { command: s("command"), cwd: cwd_of(&s("cwd")) },
        "terminal_job" => Describe { command: s("command"), cwd: cwd_of(&s("cwd")) },
        "filesystem" => {
            let path = s("path");
            let n = a.get("content").and_then(Value::as_str).map(str::len).unwrap_or(0);
            let parent = std::path::Path::new(&path).parent().map(|p| p.to_string_lossy().into_owned());
            Describe {
                command: format!("{} {} ({} bytes)", s("action"), path, n),
                cwd: parent.and_then(|p| cwd_of(&p)),
            }
        }
        "agent_delegate" => Describe {
            command: format!("{} :: {}", s("agent"), s("task")),
            cwd: cwd_of(&s("cwd")),
        },
        "desktop_act" => Describe {
            command: format!("[{}] desktop {}", crate::tools::desktop::bot_from_args(a).name, crate::tools::desktop::describe_act(a)),
            cwd: None,
        },
        "desktop_observe" => Describe {
            command: format!("[{}] desktop observe (captura de tela)", crate::tools::desktop::bot_from_args(a).name),
            cwd: None,
        },
        "browser" => Describe {
            command: format!("browser {} {}", s("action"), if a.get("url").is_some() { s("url") } else { s("selector") }),
            cwd: None,
        },
        _ => Describe { command: format!("{} {}", call.tool, a), cwd: None },
    }
}

/// Short, redacted version for the activity list/logs.
pub fn summarize(call: &ToolCall, d: &Describe) -> String {
    let mut s = if call.tool == "desktop_act" && call.args.get("action").and_then(Value::as_str) == Some("type") {
        "desktop type (texto oculto)".to_string()
    } else if call.tool == "browser" && call.args.get("action").and_then(Value::as_str) == Some("type") {
        "browser type (texto oculto)".to_string()
    } else {
        d.command.clone()
    };
    if s.chars().count() > 160 {
        s = s.chars().take(160).collect::<String>() + "…";
    }
    crate::redact::redact(&s)
}

pub fn os_label() -> &'static str {
    std::env::consts::OS
}

/// Machine name (gethostname). Informational only: the alias the agent uses belongs to the user.
#[cfg(windows)]
pub fn hostname() -> String {
    std::env::var("COMPUTERNAME").unwrap_or_default().trim().to_string()
}

#[cfg(not(windows))]
pub fn hostname() -> String {
    let mut buf = [0u8; 256];
    // SAFETY: buf is 256 bytes and gethostname writes at most `len` (with a NUL on truncation).
    let rc = unsafe { libc::gethostname(buf.as_mut_ptr().cast(), buf.len()) };
    if rc != 0 {
        return String::new();
    }
    let end = buf.iter().position(|&b| b == 0).unwrap_or(buf.len());
    String::from_utf8_lossy(&buf[..end]).trim().to_string()
}

pub fn executed_on(cwd: &str) -> Value {
    json!({"kind": "satellite", "sandbox": false, "os": os_label(), "cwd": cwd})
}

pub fn str_arg<'a>(args: &'a Value, key: &str) -> Option<&'a str> {
    args.get(key).and_then(Value::as_str).filter(|s| !s.is_empty())
}

/// Mata o grupo de processos `pgid` (SIGTERM, grace, SIGKILL).
#[cfg(unix)]
pub async fn kill_tree(pgid: i32) {
    if pgid <= 1 {
        return;
    }
    unsafe {
        libc::killpg(pgid, libc::SIGTERM);
    }
    for _ in 0..20 {
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
        if unsafe { libc::killpg(pgid, 0) } != 0 {
            return;
        }
    }
    unsafe {
        libc::killpg(pgid, libc::SIGKILL);
    }
}

#[cfg(not(unix))]
pub async fn kill_tree(_pgid: i32) {}

/// User's shell (to inherit the login PATH — GUI apps do not inherit it).
pub fn login_shell() -> String {
    resolve_shell(std::env::var("SHELL").ok(), |p| std::path::Path::new(p).exists())
}

/// Ignores an empty `$SHELL` or one from a no-login account (`nologin`/`false`: systemd service user)
/// and falls back to a real shell.
fn resolve_shell(env: Option<String>, exists: impl Fn(&str) -> bool) -> String {
    if let Some(s) = env.filter(|s| !s.is_empty()) {
        let base = s.rsplit('/').next().unwrap_or("");
        if base != "nologin" && base != "false" {
            return s;
        }
    }
    let fallbacks: &[&str] =
        if cfg!(target_os = "macos") { &["/bin/zsh"] } else { &["/bin/bash", "/usr/bin/bash", "/bin/sh"] };
    fallbacks.iter().find(|p| exists(p)).copied().unwrap_or("/bin/sh").to_string()
}

#[cfg(test)]
mod shell_tests {
    use super::resolve_shell;

    #[test]
    fn nologin_cai_para_shell_real() {
        let ex = |p: &str| p == "/bin/bash" || p == "/bin/zsh";
        let r = resolve_shell(Some("/usr/sbin/nologin".into()), ex);
        assert!(r == "/bin/bash" || r == "/bin/zsh");
        assert_eq!(resolve_shell(Some("/bin/fish".into()), ex), "/bin/fish");
        assert_ne!(resolve_shell(Some("/bin/false".into()), ex), "/bin/false");
        assert_ne!(resolve_shell(None, ex), "");
    }
}
