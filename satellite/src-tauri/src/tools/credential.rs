// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `site_credentials` (action=fill) / `site_credential_fill`.
//!
//! The secret only reaches the satellite via a single-use ticket (bridge §8):
//! `POST /relay/credential/redeem` with the device Bearer. It is used and discarded:
//! nunca em disco, em log, em resultado ou em evento de UI.

use super::{browser, str_arg, Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

/// `credential_ticket` received per call_id. Only the ticket (not the secret) stays in memory.
fn tickets() -> &'static Mutex<HashMap<String, (String, String)>> {
    static T: OnceLock<Mutex<HashMap<String, (String, String)>>> = OnceLock::new();
    T.get_or_init(|| Mutex::new(HashMap::new()))
}

pub fn store_ticket(call_id: &str, ticket: &str, domain: &str) {
    if let Ok(mut t) = tickets().lock() {
        if t.len() > 64 {
            t.clear();
        }
        t.insert(call_id.to_string(), (ticket.to_string(), domain.to_string()));
    }
}

fn take_ticket(call_id: &str) -> Option<(String, String)> {
    tickets().lock().ok()?.remove(call_id)
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let action = str_arg(a, "action").unwrap_or("fill");
    if action != "fill" {
        return Err(ToolError::failed(
            "on the satellite only 'fill' is supported; listing/saving/deleting credentials is done on the server",
        ));
    }
    let site = str_arg(a, "domain").or_else(|| str_arg(a, "site")).ok_or_else(|| ToolError::bad_args("'site' is required"))?;
    let domain = browser::host_of(site);

    // O ticket pode chegar logo depois do tool_call: espera curta.
    let mut found = None;
    for _ in 0..50 {
        if let Some(t) = take_ticket(&ctx.call.call_id) {
            found = Some(t);
            break;
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    let (ticket, ticket_domain) =
        found.ok_or_else(|| ToolError::new("credential_denied", "the server did not issue a credential ticket for this call"))?;
    if browser::host_of(&ticket_domain) != domain {
        return Err(ToolError::new("credential_denied", "ticket domain differs from the call domain"));
    }

    let settings = ctx.core.settings();
    let server = settings.server.clone().ok_or_else(|| ToolError::failed("satellite not paired"))?;
    let token = crate::auth::access_token(&ctx.core, &server, false)
        .await
        .map_err(|e| ToolError::failed(format!("no valid device credential: {e:?}")))?;
    let resp = reqwest::Client::new()
        .post(format!("{server}/relay/credential/redeem"))
        .bearer_auth(token)
        .json(&json!({"ticket": ticket, "call_id": ctx.call.call_id, "domain": ticket_domain}))
        .timeout(Duration::from_secs(15))
        .send()
        .await
        .map_err(|e| ToolError::failed(format!("falha ao resgatar o ticket: {e}")))?;
    if !resp.status().is_success() {
        return Err(ToolError::new("credential_denied", format!("servidor negou o ticket (HTTP {})", resp.status().as_u16())));
    }
    let body: Value = resp.json().await.map_err(|e| ToolError::failed(e.to_string()))?;
    let username = body.get("username").and_then(Value::as_str).unwrap_or("").to_string();
    let password = body.get("password").and_then(Value::as_str).unwrap_or("").to_string();
    // Defense in depth: any accidental echo of the secret is masked.
    crate::redact::register_secret(&password);
    drop(body);
    let r = browser::fill_login(ctx, &domain, &username, &password).await;
    drop(password);
    let mut out = r?;
    out["domain"] = json!(domain);
    Ok(out)
}
