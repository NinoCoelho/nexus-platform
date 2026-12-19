// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Jobs destacados e reanexáveis (bridge §14): `terminal_job` e execuções
//! assíncronas de `agent_delegate`.
//!
//! O processo roda em grupo próprio com saída em arquivo (`<data>/jobs/<id>.log`),
//! então sobrevive à queda do WebSocket, ao `cancel` e ao Stop da UI. Os
//! metadados ficam em `jobs/index.json` (sem segredos) para reanexar após
//! reiniciar o app.

use super::{kill_tree, login_shell, str_arg, Ctx, ToolError, ToolResult};
use crate::core::Core;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{Read, Seek, SeekFrom};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::process::Command;

pub const MAX_JOBS_RUNNING: usize = 8;
const MAX_LOG_READ: usize = 64 * 1024;
const DEFAULT_LOG_READ: usize = 16 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JobRecord {
    pub job_id: String,
    pub kind: String, // "terminal" | "delegate"
    pub command: String,
    pub cwd: String,
    pub pid: i32,
    pub call_id: String,
    pub started_at: String,
    #[serde(skip)]
    pub started: Option<std::time::Instant>,
    /// running | finished | stopped | timed_out
    pub state: String,
    pub exit_code: Option<i32>,
}

#[derive(Default)]
pub struct JobManager {
    jobs: Mutex<HashMap<String, JobRecord>>,
}

pub struct JobSpec {
    pub kind: String,
    pub launch: Launch,
    pub display: String,
    pub cwd: PathBuf,
    pub call_id: String,
    pub watchdog: Duration,
}

pub enum Launch {
    Shell(String),
    Argv(Vec<String>),
}

fn jobs_dir(core: &Core) -> PathBuf {
    core.data_dir.join("jobs")
}

#[cfg(unix)]
fn pid_alive(pid: i32) -> bool {
    pid > 1 && unsafe { libc::kill(pid, 0) } == 0
}

#[cfg(windows)]
fn pid_alive(pid: i32) -> bool {
    use windows_sys::Win32::{Foundation::CloseHandle, System::Threading::OpenProcess};
    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    if pid <= 0 {
        return false;
    }
    // SAFETY: OpenProcess/CloseHandle só recebem valores; o handle devolvido é fechado aqui mesmo.
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid as u32);
        if h.is_null() {
            return false;
        }
        CloseHandle(h);
    }
    true
}

impl JobManager {
    fn persist(&self, core: &Core) {
        let list: Vec<JobRecord> = self.jobs.lock().map(|j| j.values().cloned().collect()).unwrap_or_default();
        let dir = jobs_dir(core);
        let _ = std::fs::create_dir_all(&dir);
        let _ = std::fs::write(dir.join("index.json"), serde_json::to_vec_pretty(&list).unwrap_or_default());
    }

    /// Reanexa jobs de uma execução anterior do app (processo ainda vivo = running).
    pub fn load(&self, core: &Core) {
        let Ok(raw) = std::fs::read(jobs_dir(core).join("index.json")) else { return };
        let Ok(list) = serde_json::from_slice::<Vec<JobRecord>>(&raw) else { return };
        if let Ok(mut g) = self.jobs.lock() {
            for mut j in list {
                if j.state == "running" && !pid_alive(j.pid) {
                    j.state = "finished".into();
                }
                g.insert(j.job_id.clone(), j);
            }
        }
    }

    pub fn running_count(&self) -> usize {
        self.jobs.lock().map(|j| j.values().filter(|r| r.state == "running").count()).unwrap_or(0)
    }

    /// Jobs vivos para o `hello` (§14): `[{job_id, state, started_at}]`.
    pub fn hello_jobs(&self) -> Vec<Value> {
        self.jobs
            .lock()
            .map(|j| {
                j.values()
                    .filter(|r| r.state == "running")
                    .map(|r| json!({"job_id": r.job_id, "state": r.state, "started_at": r.started_at}))
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn get(&self, id: &str) -> Option<JobRecord> {
        self.jobs.lock().ok()?.get(id).cloned()
    }

    pub fn list(&self, kind: &str) -> Vec<JobRecord> {
        let mut v: Vec<JobRecord> =
            self.jobs.lock().map(|j| j.values().filter(|r| r.kind == kind).cloned().collect()).unwrap_or_default();
        v.sort_by(|a, b| b.started_at.cmp(&a.started_at));
        v
    }

    fn by_call(&self, call_id: &str, kind: &str) -> Option<JobRecord> {
        self.jobs.lock().ok()?.values().find(|r| r.call_id == call_id && r.kind == kind).cloned()
    }

    fn set_state(&self, core: &Core, id: &str, state: &str, code: Option<i32>) {
        if let Ok(mut g) = self.jobs.lock() {
            if let Some(r) = g.get_mut(id) {
                // `stopped` (pedido do usuário) não é sobrescrito pelo exit do kill.
                if r.state == "running" {
                    r.state = state.into();
                    r.exit_code = code;
                }
            }
        }
        self.persist(core);
    }

    /// Inicia um job. Idempotente por `call_id` (reentrega da fila de pendências).
    pub fn start(&self, core: &Arc<Core>, spec: JobSpec) -> Result<JobRecord, ToolError> {
        let JobSpec { kind, launch, display, cwd, call_id, watchdog } = spec;
        let (kind, call_id) = (kind.as_str(), call_id.as_str());
        if let Some(existing) = self.by_call(call_id, kind) {
            return Ok(existing);
        }
        if self.running_count() >= MAX_JOBS_RUNNING {
            return Err(ToolError::new("busy", format!("limite de {MAX_JOBS_RUNNING} jobs simultâneos atingido")));
        }
        let job_id = format!("job-{}", &uuid::Uuid::new_v4().simple().to_string()[..10]);
        let dir = jobs_dir(core);
        std::fs::create_dir_all(&dir).map_err(|e| ToolError::failed(e.to_string()))?;
        let log_path = dir.join(format!("{job_id}.log"));
        let log = std::fs::File::create(&log_path).map_err(|e| ToolError::failed(e.to_string()))?;
        let log2 = log.try_clone().map_err(|e| ToolError::failed(e.to_string()))?;

        let mut cmd = match &launch {
            // O comando vai como ARGUMENTO do shell (nunca interpolado em outro script).
            Launch::Shell(c) => {
                let mut x = Command::new(login_shell());
                x.arg("-l").arg("-c").arg(c);
                x
            }
            Launch::Argv(argv) => {
                let mut x = Command::new(login_shell());
                x.arg("-l").arg("-c").arg("exec \"$@\"").arg("nexus-job").args(argv);
                x
            }
        };
        cmd.current_dir(&cwd).stdin(Stdio::null()).stdout(Stdio::from(log)).stderr(Stdio::from(log2));
        #[cfg(unix)]
        cmd.process_group(0);
        let mut child = cmd.spawn().map_err(|e| ToolError::failed(format!("falha ao iniciar o job: {e}")))?;
        let pid = child.id().unwrap_or(0) as i32;
        let rec = JobRecord {
            job_id: job_id.clone(),
            kind: kind.into(),
            command: display,
            cwd: cwd.to_string_lossy().into_owned(),
            pid,
            call_id: call_id.into(),
            started_at: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
            started: Some(std::time::Instant::now()),
            state: "running".into(),
            exit_code: None,
        };
        if let Ok(mut g) = self.jobs.lock() {
            g.insert(job_id.clone(), rec.clone());
        }
        self.persist(core);

        let core2 = core.clone();
        tokio::spawn(async move {
            let id = job_id;
            tokio::select! {
                st = child.wait() => {
                    let code = st.ok().and_then(|s| s.code());
                    core2.jobs.set_state(&core2, &id, "finished", code);
                }
                _ = tokio::time::sleep(watchdog) => {
                    kill_tree(pid).await;
                    let _ = child.wait().await;
                    core2.jobs.set_state(&core2, &id, "timed_out", None);
                }
            }
        });
        Ok(rec)
    }

    pub async fn stop(&self, core: &Core, id: &str) -> Result<JobRecord, ToolError> {
        let rec = self.get(id).ok_or_else(|| ToolError::new("job_not_found", "job não encontrado"))?;
        if rec.state == "running" {
            if let Ok(mut g) = self.jobs.lock() {
                if let Some(r) = g.get_mut(id) {
                    r.state = "stopped".into();
                }
            }
            kill_tree(rec.pid).await;
            self.persist(core);
        }
        self.get(id).ok_or_else(|| ToolError::new("job_not_found", "job não encontrado"))
    }
}

pub fn log_path(core: &Core, id: &str) -> PathBuf {
    jobs_dir(core).join(format!("{id}.log"))
}

/// Lê o log a partir de `since` (cursor em bytes), no máximo `max_bytes`,
/// sem cortar um caractere UTF-8 ao meio. Idempotente.
pub fn read_log(path: &std::path::Path, since: u64, max_bytes: usize) -> std::io::Result<(String, u64)> {
    let mut f = std::fs::File::open(path)?;
    let len = f.metadata()?.len();
    if since >= len {
        return Ok((String::new(), len));
    }
    f.seek(SeekFrom::Start(since))?;
    let want = max_bytes.clamp(4, MAX_LOG_READ).min((len - since) as usize);
    let mut buf = vec![0u8; want];
    f.read_exact(&mut buf)?;
    if (since + want as u64) < len {
        // recua até o último limite de caractere válido
        let mut cut = buf.len();
        for back in 1..=3.min(buf.len()) {
            let b = buf[buf.len() - back];
            if b & 0b1100_0000 != 0b1000_0000 {
                // início de sequência: completa?
                let need = if b >= 0xF0 { 4 } else if b >= 0xE0 { 3 } else if b >= 0xC0 { 2 } else { 1 };
                if need > back {
                    cut = buf.len() - back;
                }
                break;
            }
        }
        buf.truncate(cut);
    }
    let next = since + buf.len() as u64;
    Ok((String::from_utf8_lossy(&buf).into_owned(), next))
}

fn view(r: &JobRecord) -> Value {
    let running_s = r.started.map(|s| s.elapsed().as_secs()).unwrap_or(0);
    json!({"job_id": r.job_id, "state": r.state, "exit_code": r.exit_code,
           "command": r.command, "cwd": r.cwd, "running_s": running_s, "started_at": r.started_at})
}

pub async fn run_tool(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let core = &ctx.core;
    match str_arg(a, "action").unwrap_or("") {
        "start" => {
            let command = str_arg(a, "command").ok_or_else(|| ToolError::bad_args("'command' é obrigatório"))?;
            let cwd = super::terminal::resolve_cwd(ctx)?;
            let rec = core.jobs.start(
                core,
                JobSpec {
                    kind: "terminal".into(),
                    launch: Launch::Shell(command.to_string()),
                    display: command.to_string(),
                    cwd,
                    call_id: ctx.call.call_id.clone(),
                    watchdog: Duration::from_secs(24 * 3600),
                },
            )?;
            let mut v = view(&rec);
            v["state"] = json!(rec.state);
            Ok(v)
        }
        "list" => Ok(json!({"jobs": core.jobs.list("terminal").iter().map(view).collect::<Vec<_>>()})),
        "logs" => {
            let id = str_arg(a, "job_id").ok_or_else(|| ToolError::bad_args("'job_id' é obrigatório"))?;
            let rec = core.jobs.get(id).filter(|r| r.kind == "terminal").ok_or_else(|| {
                ToolError::new("job_not_found", "job não encontrado")
            })?;
            let since = a.get("since").and_then(Value::as_u64).unwrap_or(0);
            let max = a.get("max_bytes").and_then(Value::as_u64).map(|m| m as usize).unwrap_or(DEFAULT_LOG_READ);
            let (output, next) = read_log(&log_path(core, id), since, max).map_err(|e| ToolError::failed(e.to_string()))?;
            Ok(json!({"output": output, "next_since": next, "state": rec.state, "exit_code": rec.exit_code}))
        }
        "stop" => {
            let id = str_arg(a, "job_id").ok_or_else(|| ToolError::bad_args("'job_id' é obrigatório"))?;
            if core.jobs.get(id).is_none_or(|r| r.kind != "terminal") {
                return Err(ToolError::new("job_not_found", "job não encontrado"));
            }
            let rec = core.jobs.stop(core, id).await?;
            Ok(view(&rec))
        }
        other => Err(ToolError::bad_args(format!("action '{other}' desconhecida (start|list|logs|stop)"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn log_cursor_is_idempotent_and_utf8_safe() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("j.log");
        std::fs::write(&p, "aé€b".as_bytes()).unwrap(); // 1+2+3+1 bytes
        // max_bytes mínimo efetivo = 4: "aé" + 1º byte de "€" => recua para não cortar o caractere
        let (t1, n1) = read_log(&p, 0, 2).unwrap();
        assert_eq!((t1.as_str(), n1), ("aé", 3));
        let (t1b, n1b) = read_log(&p, 0, 2).unwrap();
        assert_eq!((t1b, n1b), (t1, n1)); // repetir devolve o mesmo trecho
        let (t2, n2) = read_log(&p, n1, 64).unwrap();
        assert_eq!((t2.as_str(), n2), ("€b", 7));
        let (t3, n3) = read_log(&p, n2, 64).unwrap();
        assert_eq!((t3.as_str(), n3), ("", 7));
    }
}
