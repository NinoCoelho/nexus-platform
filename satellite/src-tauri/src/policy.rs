// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Local policies: path allowlist and confirmation rule.

use serde::Serialize;
use std::path::{Component, Path, PathBuf};

#[derive(Debug, thiserror::Error, PartialEq)]
pub enum PathError {
    #[error("no allowed folder: add one in Settings")]
    NoRoots,
    #[error("path outside the allowed folders: {0}")]
    Outside(String),
    #[error("invalid path: {0}")]
    Invalid(String),
}

pub fn expand_home(p: &str) -> PathBuf {
    if p == "~" || p.starts_with("~/") {
        if let Some(home) = std::env::var_os("HOME") {
            return Path::new(&home).join(p.trim_start_matches('~').trim_start_matches('/'));
        }
    }
    PathBuf::from(p)
}

/// Normalizes `.` and `..` lexically (without touching the disk).
fn lexical_normalize(p: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for c in p.components() {
        match c {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => {}
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Canonicalizes the deepest existing ancestor (resolves symlinks) and
/// re-attaches the remainder — so `resolve` also works for new files.
fn canonicalize_lenient(p: &Path) -> std::io::Result<PathBuf> {
    let mut existing = p.to_path_buf();
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    loop {
        match std::fs::canonicalize(&existing) {
            Ok(c) => {
                let mut out = c;
                for t in tail.iter().rev() {
                    out.push(t);
                }
                return Ok(out);
            }
            Err(_) => match (existing.file_name().map(|s| s.to_os_string()), existing.parent()) {
                (Some(name), Some(parent)) => {
                    tail.push(name);
                    existing = parent.to_path_buf();
                }
                _ => return Err(std::io::Error::from(std::io::ErrorKind::NotFound)),
            },
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct PathPolicy {
    roots: Vec<PathBuf>,
    /// Subtrees ALWAYS forbidden, even inside an allowed folder (the satellite's own data folder:
    /// approvals, audit, policy).
    deny: Vec<PathBuf>,
}

impl PathPolicy {
    pub fn new<S: AsRef<str>>(roots: &[S]) -> Self {
        let roots = roots
            .iter()
            .filter_map(|r| std::fs::canonicalize(expand_home(r.as_ref())).ok())
            .collect();
        PathPolicy { roots, deny: vec![] }
    }

    pub fn with_deny(mut self, deny: &[PathBuf]) -> Self {
        self.deny = deny.iter().filter_map(|d| std::fs::canonicalize(d).ok()).collect();
        self
    }

    pub fn roots(&self) -> &[PathBuf] {
        &self.roots
    }

    /// Resolves `path` (relative to `base`, if any) and ensures it stays INSIDE
    /// an allowed folder, even via `..` or symlink.
    pub fn resolve(&self, path: &str, base: Option<&Path>) -> Result<PathBuf, PathError> {
        if self.roots.is_empty() {
            return Err(PathError::NoRoots);
        }
        if path.contains('\0') {
            return Err(PathError::Invalid("byte nulo".into()));
        }
        let mut p = expand_home(path);
        if p.is_relative() {
            let b = base.map(Path::to_path_buf).unwrap_or_else(|| self.roots[0].clone());
            p = b.join(p);
        }
        let norm = lexical_normalize(&p);
        let canon = canonicalize_lenient(&norm).map_err(|e| PathError::Invalid(e.to_string()))?;
        if self.deny.iter().any(|d| canon.starts_with(d)) {
            return Err(PathError::Outside(path.to_string()));
        }
        if self.roots.iter().any(|r| canon.starts_with(r)) {
            Ok(canon)
        } else {
            Err(PathError::Outside(path.to_string()))
        }
    }

    pub fn contains(&self, p: &Path) -> bool {
        self.roots.iter().any(|r| p.starts_with(r))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ConfirmReason {
    /// Bridge §7: queued offline / parked > 120 s. NEVER dismissible.
    Parked,
    /// Strict local configuration (`confirm_live_mutable`). Dismissible per folder.
    LocalStrict,
}

pub const PARK_CONFIRM_SECS: i64 = 120;

pub struct ConfirmInput {
    pub mutable: bool,
    /// The call came from `pending_dequeue` (queued while the satellite was offline).
    pub from_pending: bool,
    pub parked_seconds: Option<i64>,
    pub server_requires: bool,
    pub confirm_live_mutable: bool,
    /// Folder (effective cwd) already marked as "always in this folder".
    pub folder_trusted: bool,
    /// Unattended mode: nobody is there to confirm live calls.
    pub unattended: bool,
}

/// `requires_confirmation = mutable AND (offline_queued OR parked > 120s)` (§7),
/// plus the strict local layer. Read-only never confirms.
pub fn needs_confirmation(i: &ConfirmInput) -> Option<ConfirmReason> {
    if !i.mutable {
        return None;
    }
    if i.from_pending || i.server_requires || i.parked_seconds.is_some_and(|s| s > PARK_CONFIRM_SECS) {
        return Some(ConfirmReason::Parked);
    }
    // Without supervision the strict layer has nobody to ask: the limit becomes just the
    // folder allowlist (enforced by each tool). The offline queue (above) still has NO exception.
    if i.confirm_live_mutable && !i.folder_trusted && !i.unattended {
        return Some(ConfirmReason::LocalStrict);
    }
    None
}

/// Effective mutability: the catalog flags it; for tools whose `action` the
/// satellite defines, the local per-action classification is the authority (§14: in
/// `terminal_job` only `start` is mutable).
/// Calls that provably do NOT alter the computer. LOCAL decision (read-only mode does not
/// trust the frame's `mutable`): everything outside this list is treated as a write.
pub fn is_read_only_call(tool: &str, args: &serde_json::Value) -> bool {
    let action = args.get("action").and_then(|a| a.as_str()).unwrap_or("");
    match tool {
        "net_check" | "sys_check" | "delegate_status" => true,
        "filesystem" => matches!(action, "read" | "list" | "stat"),
        "terminal_job" => matches!(action, "list" | "logs"),
        _ => false,
    }
}

pub fn effective_mutable(tool: &str, args: &serde_json::Value) -> bool {
    let action = args.get("action").and_then(|a| a.as_str()).unwrap_or("");
    match tool {
        "terminal_job" => action == "start",
        "filesystem" => !matches!(action, "read" | "list" | "stat"),
        "net_check" | "sys_check" | "delegate_status" => false,
        // terminal, browser, agent_delegate, site_credentials… and any future tool: the classification
        // is LOCAL and conservative. The frame's `mutable` (comes from the server) never loosens the policy.
        _ => true,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn inp(mutable: bool) -> ConfirmInput {
        ConfirmInput {
            mutable,
            from_pending: false,
            parked_seconds: None,
            server_requires: false,
            confirm_live_mutable: false,
            folder_trusted: false,
            unattended: false,
        }
    }

    #[test]
    fn unattended_skips_live_strict_but_never_the_offline_queue() {
        let mut i = inp(true);
        i.confirm_live_mutable = true;
        i.unattended = true;
        assert_eq!(needs_confirmation(&i), None, "live runs without asking");
        i.from_pending = true;
        assert_eq!(needs_confirmation(&i), Some(ConfirmReason::Parked), "fila offline continua exigindo");
        i.from_pending = false;
        i.parked_seconds = Some(500);
        assert_eq!(needs_confirmation(&i), Some(ConfirmReason::Parked));
        i.parked_seconds = None;
        i.mutable = false;
        assert_eq!(needs_confirmation(&i), None);
    }

    #[test]
    fn read_only_never_confirms() {
        let mut i = inp(false);
        i.from_pending = true;
        i.server_requires = true;
        i.confirm_live_mutable = true;
        assert_eq!(needs_confirmation(&i), None);
    }

    #[test]
    fn mutable_live_without_strict_runs() {
        assert_eq!(needs_confirmation(&inp(true)), None);
    }

    #[test]
    fn mutable_queued_offline_always_confirms_even_if_folder_trusted() {
        let mut i = inp(true);
        i.from_pending = true;
        i.folder_trusted = true;
        assert_eq!(needs_confirmation(&i), Some(ConfirmReason::Parked));
    }

    #[test]
    fn parked_over_120s_confirms_boundary() {
        let mut i = inp(true);
        i.parked_seconds = Some(120);
        assert_eq!(needs_confirmation(&i), None);
        i.parked_seconds = Some(121);
        assert_eq!(needs_confirmation(&i), Some(ConfirmReason::Parked));
    }

    #[test]
    fn strict_mode_confirms_unless_folder_trusted() {
        let mut i = inp(true);
        i.confirm_live_mutable = true;
        assert_eq!(needs_confirmation(&i), Some(ConfirmReason::LocalStrict));
        i.folder_trusted = true;
        assert_eq!(needs_confirmation(&i), None);
    }

    #[test]
    fn read_only_allowlist_is_local_and_strict() {
        assert!(is_read_only_call("net_check", &json!({"action":"http"})));
        assert!(is_read_only_call("filesystem", &json!({"action":"read"})));
        assert!(is_read_only_call("terminal_job", &json!({"action":"logs"})));
        assert!(!is_read_only_call("filesystem", &json!({"action":"write"})));
        assert!(!is_read_only_call("filesystem", &json!({})));
        assert!(!is_read_only_call("terminal_job", &json!({"action":"stop"})));
        assert!(!is_read_only_call("terminal_job", &json!({"action":"start"})));
        // a shell is not likely to be read-only, even if the server says `mutable:false`
        assert!(!is_read_only_call("terminal", &json!({"command":"ls"})));
        assert!(!is_read_only_call("browser", &json!({})));
        assert!(!is_read_only_call("coisa_nova", &json!({})));
        assert!(!effective_mutable("net_check", &json!({})));
        assert!(is_read_only_call("sys_check", &json!({"action":"top"})) && !effective_mutable("sys_check", &json!({})));
        // the server saying `mutable:false` cannot loosen anything: risky tools are always mutable
        for t in ["terminal", "browser", "agent_delegate", "site_credentials", "desktop_observe", "tool_nova"] {
            assert!(effective_mutable(t, &json!({})), "{t}");
        }
    }

    #[test]
    fn terminal_job_only_start_is_mutable() {
        assert!(effective_mutable("terminal_job", &json!({"action":"start"})));
        assert!(!effective_mutable("terminal_job", &json!({"action":"logs"})));
        assert!(!effective_mutable("filesystem", &json!({"action":"read"})));
        assert!(effective_mutable("filesystem", &json!({"action":"write"})));
        assert!(effective_mutable("terminal", &json!({})));
    }

    #[test]
    fn denied_subtree_is_blocked_even_inside_an_allowed_root() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("home");
        let data = root.join(".local/share/nexus-satellite");
        std::fs::create_dir_all(&data).unwrap();
        std::fs::create_dir_all(root.join("proj")).unwrap();
        let pol = PathPolicy::new(&[root.to_str().unwrap()]).with_deny(&[data.clone()]);
        assert!(pol.resolve(root.join("proj/a.txt").to_str().unwrap(), None).is_ok());
        for p in [data.to_str().unwrap().to_string(), data.join("scripts.json").to_string_lossy().into_owned(), data.join("novo/arquivo").to_string_lossy().into_owned()] {
            assert!(matches!(pol.resolve(&p, None), Err(PathError::Outside(_))), "{p}");
        }
        // `..` and symlink into the denied folder too
        assert!(pol.resolve(root.join("proj/../.local/share/nexus-satellite/audit.log").to_str().unwrap(), None).is_err());
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(&data, root.join("proj/atalho")).unwrap();
            assert!(pol.resolve(root.join("proj/atalho/scripts.json").to_str().unwrap(), None).is_err());
        }
    }

    #[test]
    fn path_allowlist_blocks_escape_and_symlink() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("proj");
        std::fs::create_dir_all(root.join("sub")).unwrap();
        let outside = dir.path().join("fora");
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::write(outside.join("x.txt"), "x").unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink(&outside, root.join("link")).unwrap();

        let pol = PathPolicy::new(&[root.to_str().unwrap()]);
        assert!(pol.resolve("sub", Some(&root)).is_ok());
        assert!(pol.resolve("novo/arquivo.txt", Some(&root)).is_ok());
        assert!(matches!(pol.resolve("../fora/x.txt", Some(&root)), Err(PathError::Outside(_))));
        assert!(matches!(pol.resolve("/etc/passwd", Some(&root)), Err(PathError::Outside(_))));
        assert!(matches!(pol.resolve("sub/../../fora", Some(&root)), Err(PathError::Outside(_))));
        #[cfg(unix)]
        assert!(matches!(pol.resolve("link/x.txt", Some(&root)), Err(PathError::Outside(_))));
        // "sibling" prefix does not pass: /proj-evil is not inside /proj
        let evil = dir.path().join("proj-evil");
        std::fs::create_dir_all(&evil).unwrap();
        assert!(matches!(pol.resolve(evil.to_str().unwrap(), None), Err(PathError::Outside(_))));
    }

    #[test]
    fn no_roots_denies_everything() {
        let pol = PathPolicy::new::<&str>(&[]);
        assert_eq!(pol.resolve("/tmp", None), Err(PathError::NoRoots));
    }
}
