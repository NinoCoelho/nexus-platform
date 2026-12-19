// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Tool `filesystem` (read/write/list/stat) — SEMPRE dentro das pastas liberadas.

use super::{str_arg, Ctx, ToolError, ToolResult};
use serde_json::{json, Value};
use std::path::Path;

const READ_DEFAULT: usize = 256 * 1024;
const READ_MAX: usize = 1024 * 1024;
const WRITE_MAX: usize = 8 * 1024 * 1024;
const LIST_MAX: usize = 1000;

fn kind(m: &std::fs::Metadata) -> &'static str {
    if m.is_dir() {
        "dir"
    } else if m.is_file() {
        "file"
    } else if m.file_type().is_symlink() {
        "symlink"
    } else {
        "other"
    }
}

fn mtime(m: &std::fs::Metadata) -> Value {
    m.modified()
        .ok()
        .map(|t| json!(chrono::DateTime::<chrono::Utc>::from(t).to_rfc3339_opts(chrono::SecondsFormat::Secs, true)))
        .unwrap_or(Value::Null)
}

fn io(e: std::io::Error, path: &Path) -> ToolError {
    ToolError::failed(format!("{}: {e}", path.display()))
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let action = str_arg(a, "action").ok_or_else(|| ToolError::bad_args("'action' é obrigatório"))?;
    let raw = str_arg(a, "path").ok_or_else(|| ToolError::bad_args("'path' é obrigatório"))?;
    let path = ctx.core.paths().resolve(raw, None).map_err(|e| ToolError::failed(e.to_string()))?;
    match action {
        "stat" => match std::fs::symlink_metadata(&path) {
            Ok(m) => Ok(json!({"path": path, "exists": true, "kind": kind(&m), "size": m.len(), "modified": mtime(&m)})),
            Err(_) => Ok(json!({"path": path, "exists": false})),
        },
        "list" => {
            let mut entries = Vec::new();
            let rd = std::fs::read_dir(&path).map_err(|e| io(e, &path))?;
            let mut truncated = false;
            for ent in rd.flatten() {
                if entries.len() >= LIST_MAX {
                    truncated = true;
                    break;
                }
                if let Ok(m) = ent.metadata() {
                    entries.push(json!({"name": ent.file_name().to_string_lossy(), "kind": kind(&m),
                                        "size": m.len(), "modified": mtime(&m)}));
                }
            }
            entries.sort_by(|x, y| x["name"].as_str().cmp(&y["name"].as_str()));
            Ok(json!({"path": path, "entries": entries, "truncated": truncated}))
        }
        "read" => {
            let max = a.get("max_bytes").and_then(Value::as_u64).map(|m| m as usize).unwrap_or(READ_DEFAULT).min(READ_MAX);
            let offset = a.get("offset").and_then(Value::as_u64).unwrap_or(0);
            let meta = std::fs::metadata(&path).map_err(|e| io(e, &path))?;
            if !meta.is_file() {
                return Err(ToolError::failed("não é um arquivo regular"));
            }
            use std::io::{Read, Seek, SeekFrom};
            let mut f = std::fs::File::open(&path).map_err(|e| io(e, &path))?;
            f.seek(SeekFrom::Start(offset)).map_err(|e| io(e, &path))?;
            let mut buf = Vec::new();
            f.take(max as u64).read_to_end(&mut buf).map_err(|e| io(e, &path))?;
            let truncated = offset + (buf.len() as u64) < meta.len();
            Ok(json!({"path": path, "content": String::from_utf8_lossy(&buf), "size": meta.len(),
                      "offset": offset, "bytes_read": buf.len(), "truncated": truncated}))
        }
        "write" => {
            let content = a.get("content").and_then(Value::as_str).ok_or_else(|| ToolError::bad_args("'content' é obrigatório"))?;
            if content.len() > WRITE_MAX {
                return Err(ToolError::new("output_too_large", "conteúdo acima de 8 MiB"));
            }
            if a.get("create_dirs").and_then(Value::as_bool).unwrap_or(false) {
                if let Some(parent) = path.parent() {
                    std::fs::create_dir_all(parent).map_err(|e| io(e, parent))?;
                }
            }
            if a.get("append").and_then(Value::as_bool).unwrap_or(false) {
                use std::io::Write;
                let mut f = std::fs::OpenOptions::new().create(true).append(true).open(&path).map_err(|e| io(e, &path))?;
                f.write_all(content.as_bytes()).map_err(|e| io(e, &path))?;
            } else {
                std::fs::write(&path, content).map_err(|e| io(e, &path))?;
            }
            Ok(json!({"path": path, "bytes_written": content.len()}))
        }
        other => Err(ToolError::bad_args(format!("action '{other}' desconhecida (read|write|list|stat)"))),
    }
}
