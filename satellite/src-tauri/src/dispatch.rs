// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Execution of a `tool_call`: idempotency, catalog, local confirmation,
//! execution with timeout/cancel and sending of the `tool_result` (bridge §5–§7).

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

/// Audit record (JSONL). `summary` is already redacted; `cwd` is the effective directory, if any.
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
    /// Command already rewritten to the immutable copy (`'<copy>' 'arg1' …`).
    command: String,
}

enum Pinned {
    Run(PinnedRun),
    /// The command is not an attempt to run a script (non-absolute program): the policy refusal stands.
    NotAScript,
    Refused { decision: &'static str, code: &'static str, message: String, audit: Option<serde_json::Value> },
}

/// A command outside the allowlist whose program is an ABSOLUTE path may be a script approved by hash.
fn pinned_script(core: &Core, argv: &[String]) -> Pinned {
    use crate::scripts::Auth;
    let prog = &argv[0];
    if !prog.starts_with('/') {
        return Pinned::NotAScript;
    }
    let hint = |path: &str, sha: &str| {
        format!("nexus-satellite --approve-script '{path}' --sha256 {sha}   (or in the app: Settings → Agent scripts)")
    };
    match core.scripts.authorize(prog, &core.paths()) {
        Auth::Run { copy, sha256, path, args } => {
            if !crate::cmdpolicy::args_match(&args, &argv[1..]) {
                return Pinned::Refused {
                    decision: "refused_script_args",
                    code: "command_not_allowed",
                    message: format!("script {path} is approved, but only with arguments matching '{args}'"),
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
            message: format!("script {path} was not approved by this computer's owner (sha256 {sha256}). Ask for approval, which is done on the machine: {}", hint(&path, &sha256)),
            audit: Some(json!({"path": path, "sha256": sha256})),
        },
        Auth::Changed { sha256, path, approved_sha256 } => Pinned::Refused {
            decision: "refused_script_changed",
            code: "script_changed",
            message: format!("script {path} changed after approval (approved {}…, now {sha256}). A new approval from the owner is required: {}", &approved_sha256[..12], hint(&path, &sha256)),
            audit: Some(json!({"path": path, "sha256": sha256, "approved_sha256": approved_sha256})),
        },
        Auth::CopyBroken { path } => Pinned::Refused {
            decision: "refused_script_copy_broken",
            code: "script_not_approved",
            message: format!("the approved copy of {path} is missing or was tampered with; the owner must approve again"),
            audit: Some(json!({"path": path})),
        },
        Auth::Missing(_) => Pinned::NotAScript,
    }
}

/// Signature gate (Tier C). `Auto` only requires it when a key is already pinned; `Required` always.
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
            crate::info!("call {} already executed: resending the cached result", call.call_id);
            if core.send(frame) {
                if let Ok(mut c) = core.calls.lock() {
                    c.mark_delivered(&call.call_id);
                }
            }
            return;
        }
        Ok(Begin::AlreadyRunning) => {
            crate::info!("call {} already running: ignoring redelivery", call.call_id);
            return;
        }
        Ok(Begin::Fresh) => {}
        Err(_) => return,
    }

    let started = Instant::now();
    let cancel = core.register_cancel(&call.call_id);
    let desc = tools::describe(&core, &call);
    let summary = tools::summarize(&call, &desc);
    crate::info!("call {} tool={} start: {}", call.call_id, call.tool, summary);

    let mut ack_sent = false;
    // Local audit: the decision (`audit_decision`) is filled in at each point of the flow.
    let mut audit_decision: &'static str = "unknown";
    let mut policy_timeout: Option<u64> = None;
    // pinned script: command rewritten to the immutable copy + data for the audit
    let mut rewritten_command: Option<String> = None;
    let mut script_audit: Option<serde_json::Value> = None;
    let mutable_local = effective_mutable(&call.tool, &call.args);
    let result: Result<serde_json::Value, ToolError> = async {
        let st = core.conn_state();
        if st == crate::core::ConnState::UpdateRequired {
            audit_decision = "refused_upgrade";
            return Err(ToolError::new("upgrade_required", "update the satellite app"));
        }
        // Tier C: before any local decision, the command must come from the paired gateway.
        if let Err(why) = verify_signature(&core, &call) {
            audit_decision = "refused_signature";
            return Err(ToolError::new("signature_invalid", format!("command refused: {why}")));
        }
        if !tools::SUPPORTED_TOOLS.contains(&call.tool.as_str()) || !catalog_allows(&core, &call.tool) {
            audit_decision = "refused_catalog";
            return Err(ToolError::new("unknown_tool", format!("tool '{}' outside this device's catalog", call.tool)));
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
        // Desktop (view/control the screen): local approval with a deadline, independent of the strict layer.
        let is_desktop = tools::desktop::is_desktop_tool(&call.tool);
        if is_desktop && settings.unattended {
            audit_decision = "refused_desktop_unattended";
            return Err(ToolError::new(
                "desktop_requires_presence",
                "desktop control requires someone at the computer to approve; unavailable in unattended mode",
            ));
        }
        let desk_bot = tools::desktop::bot_from_args(&call.args);
        // An approved session does not cover hard-to-undo clicks (send, delete, pay...): each one
        // asks again, and `unattended` was already refused above.
        let needs_desktop_confirm = is_desktop
            && (!tools::desktop::session_active_for(&desk_bot) || tools::desktop::needs_extra_confirm(&call.args, &desk_bot));
        let reason = if reason.is_none() && needs_desktop_confirm {
            Some(ConfirmReason::LocalStrict)
        } else {
            reason
        };
        let pending_op = if let Origin::Pending { op_id, .. } = &origin { Some(op_id.clone()) } else { None };
        // Edge profile: no remote tool, ever (not even reads).
        if settings.edge {
            audit_decision = "refused_edge";
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "edge_device",
                "this computer is a hooks receiver (edge profile): it does not run remote tools",
            ));
        }
        // Read-only mode: local decision, prior to any confirmation.
        if settings.read_only && !is_read_only_call(&call.tool, &call.args) {
            audit_decision = "refused_read_only";
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "read_only_device",
                "this computer is in read-only mode: only queries (file reads, net_check, jobs) are allowed",
            ));
        }
        // Autonomous profile: the local command policy is the limit (there is no human to ask).
        if settings.unattended {
            match core.command_policy() {
                crate::cmdpolicy::State::Absent => {}
                crate::cmdpolicy::State::Broken(why) => {
                    audit_decision = "refused_policy";
                    crate::error!("call {} refused: unusable local policy: {why}", call.call_id);
                    return Err(ToolError::new("policy_invalid", format!("this computer's local policy is invalid or missing; nothing runs without it: {why}")));
                }
                crate::cmdpolicy::State::Loaded(p) => {
                    use crate::cmdpolicy::Outcome;
                    match p.evaluate(&call.tool, &call.args) {
                        Outcome::Allow => {}
                        Outcome::Deny { code, message } => {
                            audit_decision = "refused_policy";
                            crate::warn!("call {} refused by the local policy: {message}", call.call_id);
                            return Err(ToolError::new(code, message));
                        }
                        // outside the list: only passes if it is a script the OWNER approved by hash
                        Outcome::NotListed { argv, message } => match pinned_script(&core, &argv) {
                            Pinned::Run(run) => {
                                crate::info!("call {} uses the pinned script {} ({})", call.call_id, run.path, &run.sha256[..12]);
                                script_audit = Some(json!({"path": run.path, "sha256": run.sha256}));
                                rewritten_command = Some(run.command);
                            }
                            Pinned::NotAScript => {
                                audit_decision = "refused_policy";
                                crate::warn!("call {} refused by the local policy: {message}", call.call_id);
                                return Err(ToolError::new("command_not_allowed", message));
                            }
                            Pinned::Refused { decision, code, message, audit } => {
                                audit_decision = decision;
                                script_audit = audit;
                                crate::warn!("call {} refused: {message}", call.call_id);
                                core.emit(crate::core::UiEvent::Status); // the app shows the pending request
                                return Err(ToolError::new(code, message));
                            }
                        },
                    }
                    policy_timeout = p.timeout_ms;
                }
            }
        }
        // Without supervision nobody can approve: what would still require confirmation (offline queue) is
        // refused on the spot — never executed by default and without holding the call for 24 h.
        if reason.is_some() && settings.unattended {
            audit_decision = "refused_unattended_queue";
            crate::warn!("call {} refused: unattended mode does not execute offline-queue operations", call.call_id);
            if let Some(op) = &pending_op {
                core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "rejected"})));
            }
            return Err(ToolError::new(
                "rejected_by_device",
                "unattended mode: operations left in the offline queue are not executed on this computer; redo the request now",
            ));
        }
        audit_decision = if rewritten_command.is_some() {
            "pinned_script"
        } else if reason.is_some() {
            "approved" // adjusted below if the owner denies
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
            // Away mode: the same request also goes to the gateway for approval via the phone.
            let remote = (is_desktop && tools::desktop::away_active()).then(|| {
                json!({
                    // the approver sees the FULL text of the action (not a prefix); the gateway accepts up to 4200
                    "summary": desc.command,
                    "bot": {"id": desk_bot.id, "name": desk_bot.name},
                    "app": call.args.get("app").and_then(|v| v.as_str()).map(str::to_string).or_else(tools::desktop::focused_app).unwrap_or_default(),
                    "destructive": tools::desktop::is_destructive_act(&call.args),
                })
            });
            let remote_too_big = remote.as_ref().is_some_and(|r| r["summary"].as_str().is_some_and(|s| s.chars().count() > 4200));
            let decision = if remote_too_big {
                // cannot show the whole action to someone approving remotely: only the Mac can decide
                core.confirm(view, cancel.clone()).await
            } else {
                core.confirm_with_remote(view, cancel.clone(), remote).await
            };
            if cancel.is_cancelled() {
                return Err(ToolError::new("cancelled", "cancelled before confirmation"));
            }
            if core.auto_approve.load(std::sync::atomic::Ordering::Relaxed) {
                audit_decision = "approved_by_auto_approve_flag";
            }
            if is_desktop {
                // whoever answered the popup moved the real mouse: not a takeover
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
                return Err(ToolError::new("rejected_by_device", "the user refused execution on this computer"));
            }
        }
        // Write-ahead: the record that it WILL execute exists before the execution. Without supervision
        // nobody else sees what runs, so without a record there is no execution (fail closed).
        if let Err(e) = core.audit.append(&with_script(audit_entry(&core, &call, &origin, "start", audit_decision, mutable, &summary, &desc.cwd), &script_audit)) {
            crate::error!("audit: could not write the start of {}: {e}", call.call_id);
            if settings.unattended {
                audit_decision = "refused_audit_unavailable";
                return Err(ToolError::new(
                    "audit_unavailable",
                    "could not write the local audit record; execution was refused",
                ));
            }
        }
        if let (Some(op), false) = (&pending_op, ack_sent) {
            core.send(protocol::frame("pending_ack", json!({"op_id": op, "decision": "executing"})));
        }
        let mut run_call = call.clone();
        if let Some(cmd) = &rewritten_command {
            run_call.args["command"] = json!(cmd); // runs the approved copy, never the agent's file
        }
        if let Some(limit) = policy_timeout {
            run_call.timeout_ms = run_call.timeout_ms.min(limit); // owner's limit: the server does not widen it
        }
        let ctx = Ctx {
            core: core.clone(),
            call: run_call,
            cancel: cancel.clone(),
            progress: Progress::new(core.clone(), &call.call_id),
        };
        // The real limit is enforced by each tool (which kills the process tree);
        // this is only the safety net in case a tool does not respect it.
        match tokio::time::timeout(Duration::from_millis(call.timeout_ms) + Duration::from_secs(15), tools::run(&ctx)).await {
            Ok(r) => r,
            Err(_) => Err(ToolError::new("timeout", "timeout exceeded")),
        }
    }
    .await;
    core.clear_cancel(&call.call_id);

    let mut error_code: Option<String> = None;
    let (frame, outcome) = match result {
        Ok(v) => {
            let f = protocol::tool_result_ok(&call, v);
            if f.len() > MAX_FRAME_BYTES {
                (protocol::tool_result_err(&call.call_id, &call.msg_id, "output_too_large", "result above 8 MiB"), "erro")
            } else {
                (f, "ok")
            }
        }
        Err(e) => {
            crate::warn!("call {} failed: {} — {}", call.call_id, e.code, e.message);
            error_code = Some(e.code.clone());
            (protocol::tool_result_err(&call.call_id, &call.msg_id, &e.code, &e.message), outcome_of(&e.code))
        }
    };
    // Rejection of pending op was already reported via pending_ack: do not duplicate.
    let skip_wire = ack_sent;
    let delivered = skip_wire || core.send(frame.clone());
    if let Ok(mut c) = core.calls.lock() {
        c.finish(&call.call_id, frame, delivered);
    }
    crate::info!("call {} end: {} ({} ms)", call.call_id, outcome, started.elapsed().as_millis());
    let mut end = with_script(audit_entry(&core, &call, &origin, "end", audit_decision, mutable_local, &summary, &desc.cwd), &script_audit);
    end["outcome"] = json!(outcome);
    end["duration_ms"] = json!(started.elapsed().as_millis() as u64);
    if let Some(code) = &error_code {
        end["error_code"] = json!(code);
    }
    if let Err(e) = core.audit.append(&end) {
        crate::error!("audit: could not write the end of {}: {e}", call.call_id);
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
