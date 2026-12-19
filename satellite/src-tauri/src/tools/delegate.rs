// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `agent_delegate` / `delegate_status`: coding CLIs (claude, codex, opencode…).
//!
//! Commands come from `settings.delegate_agents` (template with `{task}` and
//! `{model}`). The template is split into argv and each placeholder becomes ONE argument:
//! the model's task is never interpolated into a shell.

use super::jobs::{log_path, read_log, JobSpec, Launch};
use super::{str_arg, Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::time::Duration;

pub fn build_argv(template: &str, task: &str, model: &str) -> Vec<String> {
    let mut argv: Vec<String> = Vec::new();
    for tok in template.split_whitespace() {
        match tok {
            "{task}" => argv.push(task.to_string()),
            "{model}" => {
                if !model.is_empty() {
                    argv.push(model.to_string())
                }
            }
            t => argv.push(t.replace("{task}", task).replace("{model}", model)),
        }
    }
    argv
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let agent = str_arg(a, "agent").ok_or_else(|| ToolError::bad_args("'agent' is required"))?;
    let task = str_arg(a, "task").ok_or_else(|| ToolError::bad_args("'task' is required"))?;
    let model = str_arg(a, "model").unwrap_or("");
    let template = ctx
        .core
        .settings()
        .delegate_agents
        .get(agent)
        .cloned()
        .ok_or_else(|| ToolError::failed(format!("agent '{agent}' not configured on this satellite")))?;
    let argv = build_argv(&template, task, model);
    if argv.is_empty() {
        return Err(ToolError::failed("template de comando vazio"));
    }
    let cwd = super::terminal::resolve_cwd(ctx)?;
    let wait = a.get("wait").and_then(Value::as_bool).unwrap_or(false);
    let timeout = Duration::from_secs(a.get("timeout_s").and_then(Value::as_u64).unwrap_or(3600).clamp(1, 3600));
    let display = format!("{agent}: {task}");
    let spec = JobSpec {
        kind: "delegate".into(),
        launch: Launch::Argv(argv),
        display,
        cwd,
        call_id: ctx.call.call_id.clone(),
        watchdog: timeout,
    };
    let rec = ctx.core.jobs.start(&ctx.core, spec)?;
    if !wait {
        return Ok(json!({"job_id": rec.job_id, "state": "running", "log_ref": format!("satellite-job://{}", rec.job_id)}));
    }
    // wait=true: follows the job until it finishes (bridge cancel/timeout also kill it).
    let mut cancel = ctx.cancel.clone();
    let limit = tokio::time::sleep(Duration::from_millis(ctx.call.timeout_ms));
    tokio::pin!(limit);
    loop {
        let cur = ctx.core.jobs.get(&rec.job_id).ok_or_else(|| ToolError::failed("job sumiu"))?;
        if cur.state != "running" {
            let (out, _) = read_log(&log_path(&ctx.core, &rec.job_id), 0, 64 * 1024).unwrap_or_default();
            return Ok(json!({"job_id": cur.job_id, "state": cur.state, "exit_code": cur.exit_code, "output": out}));
        }
        tokio::select! {
            _ = tokio::time::sleep(Duration::from_millis(250)) => ctx.progress.heartbeat_if_due(),
            _ = cancel.cancelled() => {
                let _ = ctx.core.jobs.stop(&ctx.core, &rec.job_id).await;
                return Err(ToolError::new("cancelled", "cancelled by the user"));
            }
            _ = &mut limit => {
                let _ = ctx.core.jobs.stop(&ctx.core, &rec.job_id).await;
                return Err(ToolError::new("timeout", "tempo limite excedido"));
            }
        }
    }
}

fn tail_lines(text: &str, n: usize) -> String {
    let lines: Vec<&str> = text.lines().collect();
    lines[lines.len().saturating_sub(n)..].join("\n")
}

pub async fn status(ctx: &Ctx) -> ToolResult {
    let core = &ctx.core;
    fn to_state(s: &str) -> String {
        match s {
            "finished" => "done".into(),
            "stopped" => "killed".into(),
            o => o.into(),
        }
    }
    match str_arg(&ctx.call.args, "job_id") {
        None => Ok(json!({"jobs": core.jobs.list("delegate").iter().take(20).map(|r| json!({
            "job_id": r.job_id, "state": to_state(&r.state), "exit_code": r.exit_code, "task": r.command
        })).collect::<Vec<_>>()})),
        Some(id) => {
            let r = core.jobs.get(id).filter(|r| r.kind == "delegate").ok_or_else(|| ToolError::new("job_not_found", "job not found"))?;
            let len = std::fs::metadata(log_path(core, id)).map(|m| m.len()).unwrap_or(0);
            let (txt, _) = read_log(&log_path(core, id), len.saturating_sub(16 * 1024), 16 * 1024).unwrap_or_default();
            let state = if r.state == "finished" && r.exit_code.unwrap_or(0) != 0 { "failed".to_string() } else { to_state(&r.state) };
            Ok(json!({"job_id": r.job_id, "state": state, "exit_code": r.exit_code, "log_tail": tail_lines(&txt, 20)}))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn task_stays_a_single_argv_element() {
        let argv = build_argv("claude -p {task}", "faça; rm -rf / && echo $(x)", "");
        assert_eq!(argv, vec!["claude", "-p", "faça; rm -rf / && echo $(x)"]);
    }

    #[test]
    fn model_placeholder_dropped_when_empty() {
        assert_eq!(build_argv("x --model {model} {task}", "t", ""), vec!["x", "--model", "t"]);
        assert_eq!(build_argv("x --model {model} {task}", "t", "m"), vec!["x", "--model", "m", "t"]);
    }
}
