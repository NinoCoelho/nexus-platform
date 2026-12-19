// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Execução de um `tool_call`: idempotência, catálogo, confirmação local,
//! execução com timeout/cancel e envio do `tool_result` (bridge §5–§7).

use crate::calls::Begin;
use crate::core::{Activity, ConfirmView, Core, Decision};
use crate::policy::{effective_mutable, is_read_only_call, needs_confirmation, ConfirmInput, ConfirmReason};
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

/// Registro de auditoria (JSONL). `summary` já vem redigido; `cwd` é o diretório efetivo, se houver.
#[allow(clippy::too_many_arguments)]
fn audit_entry(
    core: &Core,
    call: &ToolCall,
    origin: &Origin,
    phase: &str,
    decision: &str,
    mutable: bool,
    summary: &str,
    cwd: &Option<String>,
) -> serde_json::Value {
    let s = core.settings();
    json!({
        "v": 1,
        "ts": chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true),
        "phase": phase,
        "call_id": call.call_id,
        "tool": call.tool,
        "origin": match origin { Origin::Live => "live", Origin::Pending { .. } => "pending_queue" },
        "mutable": mutable,
        "decision": decision,
        "summary": summary,
        "cwd": cwd,
        "mode": {"read_only": s.read_only, "unattended": s.unattended},
        "profile": s.profile(),
    })
}

fn with_script(mut entry: serde_json::Value, script: &Option<serde_json::Value>) -> serde_json::Value {
    if let Some(s) = script {
        entry["script"] = s.clone();
    }
    entry
}

struct PinnedRun {
    path: String,
    sha256: String,
    /// Comando já reescrito para a cópia imutável (`'<cópia>' 'arg1' …`).
    command: String,
}

enum Pinned {
    Run(PinnedRun),
    /// O comando não é uma tentativa de rodar um script (programa não absoluto): vale a recusa da política.
    NotAScript,
    Refused { decision: &'static str, code: &'static str, message: String, audit: Option<serde_json::Value> },
}

/// Um comando fora da allowlist cujo programa é um caminho ABSOLUTO pode ser um script aprovado por hash.
fn pinned_script(core: &Core, argv: &[String]) -> Pinned {
    use crate::scripts::Auth;
    let prog = &argv[0];
    if !prog.starts_with('/') {
        return Pinned::NotAScript;
    }
    let hint = |path: &str, sha: &str| {
        format!("nexus-satellite --approve-script '{path}' --sha256 {sha}   (ou no app: Configurações → Scripts do agente)")
    };
    match core.scripts.authorize(prog, &core.paths()) {
        Auth::Run { copy, sha256, path, args } => {
            if !crate::cmdpolicy::args_match(&args, &argv[1..]) {
                return Pinned::Refused {
                    decision: "refused_script_args",
                    code: "command_not_allowed",
                    message: format!("o script {path} está aprovado, mas só com argumentos que casem com '{args}'"),
                    audit: Some(json!({"path": path, "sha256": sha256})),
                };
            }
            let mut command = crate::scripts::sh_quote(&copy.to_string_lossy());
            for a in &argv[1..] {
                command.push(' ');
                command.push_str(&crate::scripts::sh_quote(a));
            }
            Pinned::Run(PinnedRun { path, sha256, command })
        }
        Auth::NotApproved { sha256, path } => Pinned::Refused {
            decision: "refused_script_not_approved",
            code: "script_not_approved",
            message: format!("o script {path} não foi aprovado pelo dono deste computador (sha256 {sha256}). Peça a aprovação, que se faz na máquina: {}", hint(&path, &sha256)),
            audit: Some(json!({"path": path, "sha256": sha256})),
        },
        Auth::Changed { sha256, path, approved_sha256 } => Pinned::Refused {
            decision: "refused_script_changed",
            code: "script_changed",
            message: format!("o script {path} mudou depois de aprovado (aprovado {}…, agora {sha256}). Uma nova aprovação do dono é necessária: {}", &approved_sha256[..12], hint(&path, &sha256)),
            audit: Some(json!({"path": path, "sha256": sha256, "approved_sha256": approved_sha256})),
        },
        Auth::CopyBroken { path } => Pinned::Refused {
            decision: "refused_script_copy_broken",
            code: "script_not_approved",
            message: format!("a cópia aprovada de {path} está ausente ou foi adulterada; o dono precisa aprovar de novo"),
            audit: Some(json!({"path": path})),
        },
        Auth::Missing(_) => Pinned::NotAScript,
    }
}

/// Gate de assinatura (Tier C). `Auto` só exige quando já há chave fixada; `Required` sempre.
fn verify_signature(core: &Core, call: &ToolCall) -> Result<(), String> {
    use crate::signing::{verify, SigError, Signed, SignedMode};
    let st = core.settings();
    let required = match st.signed {
        SignedMode::Off => return Ok(()),
        SignedMode::Required => true,
        SignedMode::Auto => st.server_key.is_some(),
    };
    if !required {
        return Ok(());
    }
    let Some(pin) = st.server_key.as_ref() else { return Err(SigError::NoPin.describe()) };
    let device_id = st.device_id.clone().unwrap_or_default();
    let c = Signed {
        call_id: &call.call_id, tool: &call.tool, args: &call.args,
        timeout_ms: call.wire_timeout_ms, mutable: call.wire_mutable, sig: call.sig.as_ref(),
    };
    verify(&c, pin, &device_id, chrono::Utc::now().timestamp(), &core.nonces).map_err(|e| e.describe())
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
    // Auditoria local: a decisão (`audit_decision`) é preenchida em cada ponto do fluxo.
    let mut audit_decision: &'static str = "unknown";
    let mut policy_timeout: Option<u64> = None;
    // script pinado: comando reescrito para a cópia imutável + dados para a auditoria
    let mut rewritten_command: Option<String> = None;
    let mut script_audit: Option<serde_json::Value> = None;
    let mutable_local = effective_mutable(&call.tool, &call.args);
    let result: Result<serde_json::Value, ToolError> = async {
        let st = core.conn_state();
        if st == crate::core::ConnState::UpdateRequired {
            audit_decision = "refused_upgrade";
            return Err(ToolError::new("upgrade_required", "atualize o app do satélite"));
        }
        // Tier C: antes de qualquer decisão local, o comando tem de vir do gateway pareado.
        if let Err(why) = verify_signature(&core, &call) {
            audit_decision = "refused_signature";
            return Err(ToolError::new("signature_invalid", format!("comando recusado: {why}")));
        }
        if !tools::SUPPORTED_TOOLS.contains(&call.tool.as_str()) || !catalog_allows(&core, &call.tool) {
            audit_decision = "refused_catalog";
            return Err(ToolError::new("unknown_tool", format!("tool '{}' fora do catálogo deste device", call.tool)));
        }
        let mutable = mutable_local;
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
            unattended: settings.unattended,
        });
        // Desktop (ver/controlar a tela): aprovação local com prazo, independente da camada estrita.
        let is_desktop = tools::desktop::is_desktop_tool(&call.tool);
        if is_desktop && settings.unattended {
            audit_decision = "refused_desktop_unattended";
            return Err(ToolError::new(
                "desktop_requires_presence",
                "o controle do desktop exige alguém na frente do computador para aprovar; indisponível no modo sem supervisão",
            ));
        }
        let desk_bot = tools::desktop::bot_from_args(&call.args);
        // Sessão aprovada não cobre cliques difíceis de desfazer (enviar, apagar, pagar...): cada um
        // pergunta de novo, e `unattended` já foi recusado acima.
        let needs_desktop_confirm = is_desktop
            && (!tools::desktop::session_active_for(&desk_bot) || tools::desktop::needs_extra_confirm(&call.args, &desk_bot));
        let reason = if reason.is_none() && needs_desktop_confirm {
            Some(ConfirmReason::LocalStrict)
        } else {
            reason
        };
        let pending_op = if let Origin::Pending { op_id, .. } = &origin { Some(op_id.clone()) } else { None };
        // Perfil de borda: nenhuma tool remota, nunca (nem leitura).
        if settings.edge {
            audit_decision = "refused_edge";
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "edge_device",
                "este computador é um receptor de hooks (perfil edge): não executa ferramentas remotas",
            ));
        }
        // Modo só leitura: decisão local e anterior a qualquer confirmação.
        if settings.read_only && !is_read_only_call(&call.tool, &call.args) {
            audit_decision = "refused_read_only";
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "read_only_device",
                "este computador está em modo só leitura: só consultas (leitura de arquivos, net_check, jobs) são permitidas",
            ));
        }
        // Perfil autônomo: a política local de comandos é o limite (não há humano para perguntar).
        if settings.unattended {
            match core.command_policy() {
                crate::cmdpolicy::State::Absent => {}
                crate::cmdpolicy::State::Broken(why) => {
                    audit_decision = "refused_policy";
                    crate::error!("call {} recusada: política local inutilizável: {why}", call.call_id);
                    return Err(ToolError::new("policy_invalid", format!("a política local deste computador está inválida ou ausente; nada roda sem ela: {why}")));
                }
                crate::cmdpolicy::State::Loaded(p) => {
                    use crate::cmdpolicy::Outcome;
                    match p.evaluate(&call.tool, &call.args) {
                        Outcome::Allow => {}
                        Outcome::Deny { code, message } => {
                            audit_decision = "refused_policy";
                            crate::warn!("call {} recusada pela política local: {message}", call.call_id);
                            return Err(ToolError::new(code, message));
                        }
                        // fora da lista: só passa se for um script que o DONO aprovou por hash
                        Outcome::NotListed { argv, message } => match pinned_script(&core, &argv) {
                            Pinned::Run(run) => {
                                crate::info!("call {} usa o script pinado {} ({})", call.call_id, run.path, &run.sha256[..12]);
                                script_audit = Some(json!({"path": run.path, "sha256": run.sha256}));
                                rewritten_command = Some(run.command);
                            }
                            Pinned::NotAScript => {
                                audit_decision = "refused_policy";
                                crate::warn!("call {} recusada pela política local: {message}", call.call_id);
                                return Err(ToolError::new("command_not_allowed", message));
                            }
                            Pinned::Refused { decision, code, message, audit } => {
                                audit_decision = decision;
                                script_audit = audit;
                                crate::warn!("call {} recusada: {message}", call.call_id);
                                core.emit(crate::core::UiEvent::Status); // o app mostra o pedido pendente
                                return Err(ToolError::new(code, message));
                            }
                        },
                    }
                    policy_timeout = p.timeout_ms;
                }
            }
        }
        // Sem supervisão não há quem aprove: o que ainda exigiria confirmação (fila offline) é
        // recusado na hora — jamais executado por omissão e sem prender a chamada por 24 h.
        if reason.is_some() && settings.unattended {
            audit_decision = "refused_unattended_queue";
            crate::warn!("call {} recusada: modo sem supervisão não executa operações da fila offline", call.call_id);
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "rejected_by_device",
                "modo sem supervisão: operações que ficaram na fila offline não são executadas neste computador; refaça o pedido agora",
            ));
        }
        audit_decision = if rewritten_command.is_some() {
            "pinned_script"
        } else if reason.is_some() {
            "approved" // ajustado abaixo se o dono negar
        } else if !mutable {
            "read"
        } else if settings.unattended {
            "unattended"
        } else {
            "no_confirmation_required"
        };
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
                can_trust: (reason == ConfirmReason::LocalStrict && desc.cwd.is_some()) || is_desktop,
                created_at: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
                queued_offline: from_pending,
            };
            // Modo ausente: o mesmo pedido também vai ao gateway para aprovação pelo celular.
            let remote = (is_desktop && tools::desktop::away_active()).then(|| {
                json!({
                    // o aprovador vê o texto COMPLETO da ação (não um prefixo); o gateway aceita até 4200
                    "summary": desc.command,
                    "bot": {"id": desk_bot.id, "name": desk_bot.name},
                    "app": call.args.get("app").and_then(|v| v.as_str()).map(str::to_string).or_else(tools::desktop::focused_app).unwrap_or_default(),
                    "destructive": tools::desktop::is_destructive_act(&call.args),
                })
            });
            let remote_too_big = remote.as_ref().is_some_and(|r| r["summary"].as_str().is_some_and(|s| s.chars().count() > 4200));
            let decision = if remote_too_big {
                // não dá para mostrar a ação inteira a quem aprova de longe: só o Mac pode decidir
                core.confirm(view, cancel.clone()).await
            } else {
                core.confirm_with_remote(view, cancel.clone(), remote).await
            };
            if cancel.is_cancelled() {
                return Err(ToolError::new("cancelled", "cancelado antes da confirmação"));
            }
            if core.auto_approve.load(std::sync::atomic::Ordering::Relaxed) {
                audit_decision = "approved_by_auto_approve_flag";
            }
            if is_desktop {
                // quem respondeu ao popup mexeu no mouse real: não é takeover
                tools::desktop::rebase_pointer();
            }
            if is_desktop && decision != Decision::Deny && !from_pending {
                tools::desktop::grant_session_for(&desk_bot);
                if decision == Decision::Always {
                    tools::desktop::trust_session_for(&desk_bot);
                }
            }
            if decision == Decision::Deny {
                audit_decision = "denied";
                if let Some(op) = &pending_op {
                    core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
                    ack_sent = true;
                }
                return Err(ToolError::new("rejected_by_device", "o usuário recusou a execução neste computador"));
            }
        }
        // Write-ahead: o registro de que VAI executar existe antes da execução. Sem supervisão
        // ninguém mais vê o que roda, então sem registro não há execução (falha fechada).
        if let Err(e) = core.audit.append(&with_script(audit_entry(&core, &call, &origin, "start", audit_decision, mutable, &summary, &desc.cwd), &script_audit)) {
            crate::error!("auditoria: não foi possível gravar o início de {}: {e}", call.call_id);
            if settings.unattended {
                audit_decision = "refused_audit_unavailable";
                return Err(ToolError::new(
                    "audit_unavailable",
                    "não foi possível gravar o registro de auditoria local; a execução foi recusada",
                ));
            }
        }
        if let (Some(op), false) = (&pending_op, ack_sent) {
            core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "executing"})));
        }
        let mut run_call = call.clone();
        if let Some(cmd) = &rewritten_command {
            run_call.args["command"] = json!(cmd); // roda a cópia aprovada, nunca o arquivo do agente
        }
        if let Some(limit) = policy_timeout {
            run_call.timeout_ms = run_call.timeout_ms.min(limit); // limite do dono: o servidor não o amplia
        }
        let ctx = Ctx {
            core: core.clone(),
            call: run_call,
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

    let mut error_code: Option<String> = None;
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
            error_code = Some(e.code.clone());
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
    let mut end = with_script(audit_entry(&core, &call, &origin, "end", audit_decision, mutable_local, &summary, &desc.cwd), &script_audit);
    end["outcome"] = json!(outcome);
    end["duration_ms"] = json!(started.elapsed().as_millis() as u64);
    if let Some(code) = &error_code {
        end["error_code"] = json!(code);
    }
    if let Err(e) = core.audit.append(&end) {
        crate::error!("auditoria: não foi possível gravar o fim de {}: {e}", call.call_id);
    }
    core.record(Activity {
        ts: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
        call_id: call.call_id.clone(),
        tool: call.tool.clone(),
        summary,
        outcome: outcome.into(),
        duration_ms: started.elapsed().as_millis() as u64,
    });
}
