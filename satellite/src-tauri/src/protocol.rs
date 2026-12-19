// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Bridge frames (docs/bridge-protocol.md, protocol_version = 1).
//!
//! Every message carries `protocol_version`; unknown field is ignored,
//! unknown type is a no-op with a warning, different major => `protocol_mismatch`.

use base64::Engine;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

pub const PROTOCOL_VERSION: u32 = 1;
pub const SUPPORTED_PROTOCOLS: &[u32] = &[1];
/// Gateway frame limit (§2).
pub const MAX_FRAME_BYTES: usize = 8 * 1024 * 1024;
/// `chunk_b64` ≤ 256 KiB per chunk (§6.4).
pub const CHUNK_MAX_BYTES: usize = 256 * 1024;
/// Total output above this is "spill" (§6.4).
pub const SPILL_THRESHOLD: usize = 1024 * 1024;
pub const DEFAULT_TIMEOUT_MS: u64 = 600_000;
pub const MAX_TIMEOUT_MS: u64 = 3_600_000;

pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Debug, thiserror::Error, PartialEq)]
pub enum ProtoError {
    #[error("frame is not a JSON object")]
    NotObject,
    #[error("frame without protocol_version")]
    MissingVersion,
    #[error("protocol_version {0} not supported")]
    Mismatch(i64),
    #[error("frame without a 'type' field")]
    MissingType,
    #[error("invalid JSON: {0}")]
    BadJson(String),
}

/// Builds a frame with the common envelope (§4).
pub fn frame(kind: &str, fields: Value) -> String {
    frame_value(kind, fields).to_string()
}

pub fn frame_value(kind: &str, fields: Value) -> Value {
    let mut m = Map::new();
    m.insert("protocol_version".into(), json!(PROTOCOL_VERSION));
    m.insert("type".into(), json!(kind));
    m.insert("msg_id".into(), json!(uuid::Uuid::new_v4().simple().to_string()));
    m.insert(
        "ts".into(),
        json!(chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true)),
    );
    if let Value::Object(extra) = fields {
        for (k, v) in extra {
            m.insert(k, v);
        }
    }
    Value::Object(m)
}

/// Received frame, already validated for the envelope.
#[derive(Debug, Clone)]
pub struct Incoming {
    pub kind: String,
    pub msg_id: String,
    pub body: Value,
}

pub fn parse_incoming(raw: &str) -> Result<Incoming, ProtoError> {
    let v: Value = serde_json::from_str(raw).map_err(|e| ProtoError::BadJson(e.to_string()))?;
    let obj = v.as_object().ok_or(ProtoError::NotObject)?;
    let ver = obj
        .get("protocol_version")
        .and_then(Value::as_i64)
        .ok_or(ProtoError::MissingVersion)?;
    if !SUPPORTED_PROTOCOLS.contains(&(ver as u32)) || ver < 0 {
        return Err(ProtoError::Mismatch(ver));
    }
    let kind = obj
        .get("type")
        .and_then(Value::as_str)
        .ok_or(ProtoError::MissingType)?
        .to_string();
    let msg_id = obj.get("msg_id").and_then(Value::as_str).unwrap_or("").to_string();
    Ok(Incoming { kind, msg_id, body: v })
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolCall {
    pub call_id: String,
    pub tool: String,
    pub args: Value,
    pub timeout_ms: u64,
    pub mutable: bool,
    /// Original `tool_call` frame (used in `in_reply_to`).
    #[serde(default)]
    pub msg_id: String,
    /// Gateway signature (Tier C), as it came in the frame.
    #[serde(default)]
    pub sig: Option<Value>,
    /// `timeout_ms`/`mutable` EXACTLY as the gateway signed them (the rest of the app adjusts/ignores them).
    #[serde(default)]
    pub wire_timeout_ms: u64,
    #[serde(default = "default_true")]
    pub wire_mutable: bool,
}

fn default_true() -> bool {
    true
}

impl ToolCall {
    /// Accepts the whole frame (live `tool_call`) or the nested `call` of an op.
    pub fn from_value(v: &Value) -> Option<ToolCall> {
        let call_id = v.get("call_id")?.as_str()?.to_string();
        let tool = v.get("tool")?.as_str()?.to_string();
        if call_id.is_empty() || tool.is_empty() {
            return None;
        }
        let args = v.get("args").cloned().filter(Value::is_object).unwrap_or_else(|| json!({}));
        Some(ToolCall {
            call_id,
            tool,
            args,
            timeout_ms: clamp_timeout(v.get("timeout_ms").and_then(Value::as_u64)),
            mutable: v.get("mutable").and_then(Value::as_bool).unwrap_or(true),
            msg_id: v.get("msg_id").and_then(Value::as_str).unwrap_or("").to_string(),
            sig: v.get("sig").filter(|x| x.is_object()).cloned(),
            wire_timeout_ms: v.get("timeout_ms").and_then(Value::as_u64).unwrap_or(0),
            wire_mutable: v.get("mutable").and_then(Value::as_bool).unwrap_or(true),
        })
    }
}

pub fn clamp_timeout(requested: Option<u64>) -> u64 {
    match requested {
        None | Some(0) => DEFAULT_TIMEOUT_MS,
        Some(t) => t.min(MAX_TIMEOUT_MS),
    }
}

/// Op from `pending_dequeue` (pending-ops.md).
#[derive(Debug, Clone)]
pub struct PendingOp {
    pub op_id: String,
    pub call: ToolCall,
    pub parked_at: String,
    pub requires_confirmation: bool,
}

pub fn parse_pending_ops(body: &Value) -> Vec<PendingOp> {
    body.get("ops")
        .and_then(Value::as_array)
        .map(|ops| {
            ops.iter()
                .filter_map(|op| {
                    let call = ToolCall::from_value(op.get("call")?)?;
                    Some(PendingOp {
                        op_id: op.get("op_id")?.as_str()?.to_string(),
                        call,
                        parked_at: op.get("parked_at").and_then(Value::as_str).unwrap_or("").to_string(),
                        requires_confirmation: op
                            .get("requires_confirmation")
                            .and_then(Value::as_bool)
                            .unwrap_or(true),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

pub fn tool_result_ok(call: &ToolCall, result: Value) -> String {
    frame(
        "tool_result",
        json!({"call_id": call.call_id, "in_reply_to": call.msg_id, "ok": true, "result": result}),
    )
}

pub fn tool_result_err(call_id: &str, in_reply_to: &str, code: &str, message: &str) -> String {
    frame(
        "tool_result",
        json!({
            "call_id": call_id, "in_reply_to": in_reply_to, "ok": false,
            "error": {"code": code, "message": message}
        }),
    )
}

pub fn error_frame(code: &str, message: &str, in_reply_to: &str) -> String {
    frame("error", json!({"code": code, "message": message, "in_reply_to": in_reply_to}))
}

/// Splits `data` into base64 chunks of at most `CHUNK_MAX_BYTES` raw bytes.
pub fn chunk_b64(data: &[u8]) -> Vec<String> {
    data.chunks(CHUNK_MAX_BYTES)
        .map(|c| base64::engine::general_purpose::STANDARD.encode(c))
        .collect()
}

/// Compares "x.y.z" versions (non-numeric parts count as 0).
pub fn version_tuple(v: &str) -> Vec<u64> {
    let core = v.trim().trim_start_matches('v');
    let core = core.split(['-', '+']).next().unwrap_or("");
    let mut out: Vec<u64> = core
        .split('.')
        .map(|p| {
            p.chars()
                .take_while(char::is_ascii_digit)
                .collect::<String>()
                .parse()
                .unwrap_or(0)
        })
        .collect();
    while out.len() < 3 {
        out.push(0);
    }
    out
}

pub fn version_lt(a: &str, b: &str) -> bool {
    version_tuple(a) < version_tuple(b)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn envelope_has_required_fields() {
        let v: Value = serde_json::from_str(&frame("ping", json!({}))).unwrap();
        assert_eq!(v["protocol_version"], 1);
        assert_eq!(v["type"], "ping");
        assert!(v["msg_id"].as_str().unwrap().len() >= 16);
        assert!(v["ts"].as_str().unwrap().ends_with('Z'));
    }

    #[test]
    fn rejects_missing_and_foreign_versions() {
        assert_eq!(parse_incoming(r#"{"type":"ping"}"#).unwrap_err(), ProtoError::MissingVersion);
        assert_eq!(
            parse_incoming(r#"{"protocol_version":2,"type":"ping"}"#).unwrap_err(),
            ProtoError::Mismatch(2)
        );
        assert_eq!(parse_incoming("[1]").unwrap_err(), ProtoError::NotObject);
        assert!(matches!(parse_incoming("{"), Err(ProtoError::BadJson(_))));
        assert_eq!(parse_incoming(r#"{"protocol_version":1}"#).unwrap_err(), ProtoError::MissingType);
    }

    #[test]
    fn unknown_fields_and_types_still_parse() {
        let f = parse_incoming(r#"{"protocol_version":1,"type":"novo_tipo","extra":1}"#).unwrap();
        assert_eq!(f.kind, "novo_tipo");
    }

    #[test]
    fn tool_call_clamps_timeout_and_defaults() {
        let v = json!({"call_id":"c1","tool":"terminal","args":{"command":"ls"},"timeout_ms":99999999999u64});
        let c = ToolCall::from_value(&v).unwrap();
        assert_eq!(c.timeout_ms, MAX_TIMEOUT_MS);
        assert!(c.mutable);
        let v = json!({"call_id":"c1","tool":"terminal"});
        assert_eq!(ToolCall::from_value(&v).unwrap().timeout_ms, DEFAULT_TIMEOUT_MS);
        assert!(ToolCall::from_value(&json!({"tool":"x"})).is_none());
    }

    #[test]
    fn chunks_respect_256k_and_roundtrip() {
        let data = vec![7u8; CHUNK_MAX_BYTES * 2 + 10];
        let chunks = chunk_b64(&data);
        assert_eq!(chunks.len(), 3);
        let dec: Vec<u8> = chunks
            .iter()
            .flat_map(|c| base64::engine::general_purpose::STANDARD.decode(c).unwrap())
            .collect();
        assert_eq!(dec, data);
    }

    #[test]
    fn pending_ops_parse_nested_call() {
        let body = json!({"ops":[{"op_id":"o1","parked_at":"t","requires_confirmation":true,
            "call":{"call_id":"c9","tool":"terminal","args":{"command":"ls"},"mutable":true}}]});
        let ops = parse_pending_ops(&body);
        assert_eq!(ops.len(), 1);
        assert_eq!(ops[0].call.call_id, "c9");
        assert!(ops[0].requires_confirmation);
    }

    #[test]
    fn version_compare() {
        assert!(version_lt("0.1.0", "0.2.0"));
        assert!(version_lt("0.9.9", "0.10.0"));
        assert!(!version_lt("1.0.0", "1.0"));
        assert!(!version_lt("v1.2.3-beta", "1.2.3"));
    }
}
