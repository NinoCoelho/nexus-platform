//! Execução de um `tool_call`: idempotência, catálogo, confirmação local,
//! execução com timeout/cancel e envio do `tool_result` (bridge §5–§7).

use crate::calls::Begin;
use crate::core::{Activity, ConfirmView, Core, Decision};
use crate::policy::{effective_mutable, needs_confirmation, ConfirmInput, ConfirmReason};
use crate::protocol::{self, ToolCall, MAX_FRAME_BYTES};
use crate::tools::{self, Ctx, Progress, ToolError};
use serde_json::json;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
pub enum Origin {
    Live,
    Pending { op_id: String, parked_at: String, server_requires: bool },
}

fn catalog_allows(core: &Core, tool: &str) -> bool {
    let cat = core.catalog();
    let alias = match tool {
        "site_credential_fill" => "site_credentials",
        "site_credentials" => "site_credential_fill",
        _ => "",
    };
    cat.iter().any(|t| t == tool || (!alias.is_empty() && t == alias))
}

fn parked_seconds(parked_at: &str) -> Option<i64> {
    chrono::DateTime::parse_from_rfc3339(parked_at)
        .ok()
        .map(|t| (chrono::Utc::now() - t.with_timezone(&chrono::Utc)).num_seconds().max(0))
}

fn folder_trusted(core: &Core, cwd: &Option<String>) -> bool {
    let Some(cwd) = cwd else { return false };
    core.settings().trusted_dirs.iter().any(|t| Path::new(cwd).starts_with(t))
}

fn outcome_of(code: &str) -> &'static str {
    match code {
        "cancelled" => "cancelado",
        "timeout" => "tempo_esgotado",
        "rejected_by_device" => "negado",
        _ => "erro",
    }
}

pub async fn handle(core: Arc<Core>, call: ToolCall, origin: Origin) {
    match core.calls.lock().map(|mut c| c.begin(&call.call_id)) {
        Ok(Begin::Cached(frame)) => {
            crate::info!("call {} já executada: reenviando o resultado em cache", call.call_id);
            if core.send(frame) {
                if let Ok(mut c) = core.calls.lock() {
                    c.mark_delivered(&call.call_id);
                }
            }
            return;
        }
        Ok(Begin::AlreadyRunning) => {
            crate::info!("call {} já em execução: ignorando reentrega", call.call_id);
            return;
        }
        Ok(Begin::Fresh) => {}
        Err(_) => return,
    }

    let started = Instant::now();
    let cancel = core.register_cancel(&call.call_id);
    let desc = tools::describe(&core, &call);
    let summary = tools::summarize(&call, &desc);
    crate::info!("call {} tool={} início: {}", call.call_id, call.tool, summary);

    let mut ack_sent = false;
    let result: Result<serde_json::Value, ToolError> = async {
        let st = core.conn_state();
        if st == crate::core::ConnState::UpdateRequired {
            return Err(ToolError::new("upgrade_required", "atualize o app do satélite"));
        }
        if !tools::SUPPORTED_TOOLS.contains(&call.tool.as_str()) || !catalog_allows(&core, &call.tool) {
            return Err(ToolError::new("unknown_tool", format!("tool '{}' fora do catálogo deste device", call.tool)));
        }
        let mutable = effective_mutable(&call.tool, &call.args, call.mutable);
        let (from_pending, parked, server_requires) = match &origin {
            Origin::Live => (false, None, false),
            Origin::Pending { parked_at, server_requires, .. } => (true, parked_seconds(parked_at), *server_requires),
        };
        let settings = core.settings();
        let reason = needs_confirmation(&ConfirmInput {
            mutable,
            from_pending,
            parked_seconds: parked,
            server_requires,
            confirm_live_mutable: settings.confirm_live_mutable,
            folder_trusted: folder_trusted(&core, &desc.cwd),
        });
        let pending_op = if let Origin::Pending { op_id, .. } = &origin { Some(op_id.clone()) } else { None };
        if let Some(reason) = reason {
            let view = ConfirmView {
                id: uuid::Uuid::new_v4().simple().to_string(),
                call_id: call.call_id.clone(),
                tool: call.tool.clone(),
                command: desc.command.clone(),
                destination: format!(
                    "{}{}",
                    crate::i18n::tr(core.lang(), "confirm.thisComputer"),
                    if settings.device_name.is_empty() { String::new() } else { format!(" ({})", settings.device_name) }
                ),
                cwd: desc.cwd.clone(),
                reason,
                can_trust: reason == ConfirmReason::LocalStrict && desc.cwd.is_some(),
                created_at: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
                queued_offline: from_pending,
            };
            let decision = core.confirm(view, cancel.clone()).await;
            if cancel.is_cancelled() {
                return Err(ToolError::new("cancelled", "cancelado antes da confirmação"));
            }
            if decision == Decision::Deny {
                if let Some(op) = &pending_op {
                    core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
                    ack_sent = true;
                }
                return Err(ToolError::new("rejected_by_device", "o usuário recusou a execução neste computador"));
            }
        }
        if let (Some(op), false) = (&pending_op, ack_sent) {
            core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "executing"})));
        }
        let ctx = Ctx {
            core: core.clone(),
            call: call.clone(),
            cancel: cancel.clone(),
            progress: Progress::new(core.clone(), &call.call_id),
        };
        // O limite real é aplicado por cada tool (que mata a árvore de processos);
        // este é só a rede de segurança caso uma tool não o respeite.
        match tokio::time::timeout(Duration::from_millis(call.timeout_ms) + Duration::from_secs(15), tools::run(&ctx)).await {
            Ok(r) => r,
            Err(_) => Err(ToolError::new("timeout", "tempo limite excedido")),
        }
    }
    .await;
    core.clear_cancel(&call.call_id);

    let (frame, outcome) = match result {
        Ok(v) => {
            let f = protocol::tool_result_ok(&call, v);
            if f.len() > MAX_FRAME_BYTES {
                (protocol::tool_result_err(&call.call_id, &call.msg_id, "output_too_large", "resultado acima de 8 MiB"), "erro")
            } else {
                (f, "ok")
            }
        }
        Err(e) => {
            crate::warn!("call {} falhou: {} — {}", call.call_id, e.code, e.message);
            (protocol::tool_result_err(&call.call_id, &call.msg_id, &e.code, &e.message), outcome_of(&e.code))
        }
    };
    // Rejeição de op pendente já foi reportada via pending_ack: não duplica.
    let skip_wire = ack_sent;
    let delivered = skip_wire || core.send(frame.clone());
    if let Ok(mut c) = core.calls.lock() {
        c.finish(&call.call_id, frame, delivered);
    }
    crate::info!("call {} fim: {} ({} ms)", call.call_id, outcome, started.elapsed().as_millis());
    core.record(Activity {
        ts: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
        call_id: call.call_id.clone(),
        tool: call.tool.clone(),
        summary,
        outcome: outcome.into(),
        duration_ms: started.elapsed().as_millis() as u64,
    });
}
