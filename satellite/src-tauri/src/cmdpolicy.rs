// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Local command policy of the **autonomous** profile (`unattended`).
//!
//! Lives in a file on the MACHINE (`<data-dir>/policy.json`, or `--policy FILE`): only the owner changes it, the central
//! server never widened it and never will. With nobody to confirm, the real control is this allowlist.
//!
//! ```json
//! { "version": 1,
//!   "tools": ["terminal", "filesystem:read", "net_check"],
//!   "commands": { "allow": ["df -h", "uptime", "systemctl status *", "docker ps **", "tail -n * /var/log/*"],
//!                 "deny":  ["docker ps -a"] },
//!   "limits": { "timeout_ms": 60000 } }
//! ```
//!
//! **Rules** (one per line, space-separated): literal token; `*` = exactly one argument; `**` at the
//! END = zero or more arguments; token ending in `*` (e.g. `/var/log/*`) = argument with that prefix.
//! `deny` wins over `allow`.
//!
//! **Why the command string is so restricted.** `terminal` runs `shell -l -c "<string>"`: what looks like a
//! `df -h` may be `df -h; rm -rf ~`. For the allowlist to mean what it says, the command must be EXACTLY
//! what it looks like: no `; & | < > ( ) { }`, no `$`/backtick (expansion), no glob/`~` outside quotes, no `\`, no
//! line breaks and no `VAR=x cmd` assignment. Any of these is refused (not "interpreted").
//! Also: no `..` in arguments, no `env` in the call (it could swap `PATH`/`LD_PRELOAD`), program only by
//! plain name (PATH) or absolute path, and never interpreters/escalation (`bash`, `env`, `sudo`…).
//!
//! Known limit: a rule that allows an executable inside a folder the agent can WRITE to
//! (via `filesystem`) allows swapping it. `warnings()` warns; the definitive solution is scripts by hash (A2).

use serde::Deserialize;
use serde_json::Value;
use std::path::{Path, PathBuf};

/// Programs that never pass, not even by an owner rule: they execute SOMETHING ELSE or escalate privilege.
const NEVER: &[&str] = &[
    "sudo", "su", "doas", "pkexec", "sh", "bash", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "env", "xargs",
    "eval", "exec", "source",
];

/// Tools allowed when the file exists but has no `tools`. Browser, credentials and
/// `agent_delegate` (which runs another agent) must be listed on purpose.
const DEFAULT_TOOLS: &[&str] = &["terminal", "terminal_job", "filesystem", "net_check", "sys_check", "delegate_status"];

#[derive(Debug, Clone, PartialEq)]
pub struct Rule {
    tokens: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct Policy {
    tools: Vec<String>,
    allow: Vec<Rule>,
    deny: Vec<Rule>,
    pub timeout_ms: Option<u64>,
    allow_text: Vec<String>,
}

#[derive(Debug, PartialEq)]
pub enum Verdict {
    Allow,
    Deny { code: &'static str, message: String },
}

/// Like `Verdict`, but distinguishes what was **forbidden** (deny/NEVER/syntax) from what is merely **not
/// on the list**: only the latter can be a script pinned by hash (`scripts.rs`).
#[derive(Debug, PartialEq)]
pub enum Outcome {
    Allow,
    Deny { code: &'static str, message: String },
    NotListed { argv: Vec<String>, message: String },
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct File {
    version: Option<u32>,
    tools: Option<Vec<String>>,
    commands: Commands,
    limits: Limits,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct Commands {
    allow: Vec<String>,
    deny: Vec<String>,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct Limits {
    timeout_ms: Option<u64>,
}

fn rule(text: &str) -> Result<Rule, String> {
    let tokens: Vec<String> = text.split_whitespace().map(str::to_string).collect();
    if tokens.is_empty() {
        return Err("regra vazia".into());
    }
    if tokens[0].contains('*') {
        return Err(format!("the program cannot have a wildcard: '{text}'"));
    }
    if tokens[..tokens.len() - 1].iter().any(|t| t == "**") {
        return Err(format!("'**' can only be the last token: '{text}'"));
    }
    Ok(Rule { tokens })
}

impl Policy {
    pub fn parse(json: &str) -> Result<Policy, String> {
        let f: File = serde_json::from_str(json).map_err(|e| format!("invalid policy.json: {e}"))?;
        if f.version.is_some_and(|v| v != 1) {
            return Err(format!("unsupported policy version: {}", f.version.unwrap_or(0)));
        }
        let parse = |v: &[String], what: &str| -> Result<Vec<Rule>, String> {
            v.iter().map(|r| rule(r).map_err(|e| format!("commands.{what}: {e}"))).collect()
        };
        Ok(Policy {
            tools: f.tools.unwrap_or_else(|| DEFAULT_TOOLS.iter().map(|s| s.to_string()).collect()),
            allow: parse(&f.commands.allow, "allow")?,
            deny: parse(&f.commands.deny, "deny")?,
            timeout_ms: f.limits.timeout_ms.filter(|t| *t > 0),
            allow_text: f.commands.allow,
        })
    }

    pub fn rule_count(&self) -> usize {
        self.allow.len()
    }

    fn tool_allowed(&self, tool: &str, args: &Value) -> bool {
        let tool = if tool == "site_credential_fill" { "site_credentials" } else { tool };
        if self.tools.iter().any(|t| t == tool) {
            return true;
        }
        let action = args.get("action").and_then(Value::as_str).unwrap_or("");
        tool == "filesystem"
            && matches!(action, "read" | "list" | "stat")
            && self.tools.iter().any(|t| t == "filesystem:read")
    }

    /// Decides whether the call may run without a human. Only what is NOT `Allow` is refused.
    pub fn check(&self, tool: &str, args: &Value) -> Verdict {
        match self.evaluate(tool, args) {
            Outcome::Allow => Verdict::Allow,
            Outcome::Deny { code, message } => Verdict::Deny { code, message },
            Outcome::NotListed { message, .. } => Verdict::Deny { code: "command_not_allowed", message },
        }
    }

    pub fn evaluate(&self, tool: &str, args: &Value) -> Outcome {
        let deny = |code: &'static str, message: String| Outcome::Deny { code, message };
        if !self.tool_allowed(tool, args) {
            return deny("tool_not_allowed", format!("this computer's local policy does not allow the tool '{tool}'"));
        }
        let runs_command = tool == "terminal" || (tool == "terminal_job" && args.get("action").and_then(Value::as_str) == Some("start"));
        if !runs_command {
            return Outcome::Allow;
        }
        if args.get("env").and_then(Value::as_object).is_some_and(|m| !m.is_empty()) {
            return deny("command_not_allowed", "the local policy does not accept `env` in the call".into());
        }
        let command = args.get("command").and_then(Value::as_str).unwrap_or("");
        let argv = match parse_command(command) {
            Ok(a) => a,
            Err(why) => return deny("command_not_allowed", format!("command refused by the local policy: {why}")),
        };
        let prog = &argv[0];
        let base = prog.rsplit('/').next().unwrap_or(prog);
        if NEVER.contains(&base) {
            return deny("command_not_allowed", format!("'{base}' is never allowed (interpreter or privilege escalation)"));
        }
        if self.deny.iter().any(|r| r.matches(&argv)) {
            return deny("command_not_allowed", format!("command blocked by the local policy: {}", argv.join(" ")));
        }
        if self.allow.iter().any(|r| r.matches(&argv)) {
            return Outcome::Allow;
        }
        let mut shown: Vec<&str> = self.allow_text.iter().take(20).map(String::as_str).collect();
        if self.allow_text.len() > 20 {
            shown.push("…");
        }
        Outcome::NotListed {
            argv,
            message: format!("command outside this computer's allowed list. Allowed: {}", if shown.is_empty() { "(none)".into() } else { shown.join(" | ") }),
        }
    }

    /// Warnings for the owner (they do not block): gaps the allowlist alone does not close.
    pub fn warnings(&self, allowed_dirs: &[String]) -> Vec<String> {
        let mut w = Vec::new();
        let writable_fs = self.tools.iter().any(|t| t == "filesystem");
        for r in &self.allow {
            let prog = &r.tokens[0];
            if writable_fs && prog.starts_with('/') && allowed_dirs.iter().any(|d| Path::new(prog).starts_with(d)) {
                w.push(format!("rule '{}' allows an executable INSIDE an allowed folder and the agent can write there (filesystem): it could swap it. Use 'filesystem:read' or move the executable.", r.tokens.join(" ")));
            }
            if r.tokens.last().is_some_and(|t| t == "**") && r.tokens.len() == 2 {
                w.push(format!("rule '{}' accepts ANY argument — check that '{}' does not execute other programs.", r.tokens.join(" "), prog));
            }
        }
        w
    }
}

impl Rule {
    fn matches(&self, argv: &[String]) -> bool {
        let t = &self.tokens;
        let (fixed, rest_ok) = if t.last().is_some_and(|x| x == "**") { (&t[..t.len() - 1], true) } else { (&t[..], false) };
        if argv.len() < fixed.len() || (!rest_ok && argv.len() != fixed.len()) {
            return false;
        }
        fixed.iter().zip(argv).enumerate().all(|(i, (pat, arg))| {
            if i == 0 {
                // program: plain name (via PATH) or absolute path identical to the rule; never relative with '/'
                return pat == arg;
            }
            if pat == "*" {
                true
            } else if let Some(prefix) = pat.strip_suffix('*') {
                arg.starts_with(prefix)
            } else {
                pat == arg
            }
        })
    }
}

/// `pattern` (same syntax as a rule's arguments: `*`, trailing `**`, prefix`*`) matches `args`?
/// Empty pattern = no arguments. Used by pinned scripts.
pub fn args_match(pattern: &str, args: &[String]) -> bool {
    let Ok(r) = rule(&format!("x {pattern}")) else { return false };
    let mut argv = vec!["x".to_string()];
    argv.extend_from_slice(args);
    r.matches(&argv)
}

/// Reads the command as the shell would read it IF it were only words. Any construct the shell would treat
/// differently (operators, expansions, globs) is refused instead of interpreted.
pub fn parse_command(cmd: &str) -> Result<Vec<String>, String> {
    let mut words: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut in_word = false;
    let mut chars = cmd.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\0' | '\n' | '\r' => return Err("line break/control character".into()),
            ' ' | '\t' => {
                if in_word {
                    words.push(std::mem::take(&mut cur));
                    in_word = false;
                }
            }
            ';' | '&' | '|' | '<' | '>' | '(' | ')' | '{' | '}' => return Err(format!("shell operator '{c}'")),
            '`' | '$' => return Err("command/variable expansion".into()),
            '\\' => return Err("backslash".into()),
            '#' if !in_word => return Err("comment '#'".into()),
            '*' | '?' | '[' | ']' => return Err(format!("glob '{c}' outside quotes")),
            // bash also expands `~` after `=` (`echo a=~/x`): refuse in any position
            '~' => return Err("'~' expansion outside quotes".into()),
            '\'' => {
                in_word = true;
                loop {
                    match chars.next() {
                        Some('\'') => break,
                        Some('\0') | None => return Err("unclosed single quote".into()),
                        Some(ch) => cur.push(ch),
                    }
                }
            }
            '"' => {
                in_word = true;
                loop {
                    match chars.next() {
                        Some('"') => break,
                        Some('$') | Some('`') | Some('\\') => return Err("expansion inside double quotes".into()),
                        Some('\0') | None => return Err("unclosed double quote".into()),
                        Some(ch) => cur.push(ch),
                    }
                }
            }
            other => {
                in_word = true;
                cur.push(other);
            }
        }
    }
    if in_word {
        words.push(cur);
    }
    let Some(first) = words.first() else { return Err("empty command".into()) };
    if is_assignment(first) {
        return Err("variable assignment before the command".into());
    }
    if first.contains('/') && !first.starts_with('/') {
        return Err("program by relative path".into());
    }
    if words.iter().any(|w| w.split('/').any(|seg| seg == "..")) {
        return Err("'..' in argument".into());
    }
    Ok(words)
}

fn is_assignment(w: &str) -> bool {
    match w.split_once('=') {
        Some((name, _)) => !name.is_empty() && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') && !name.chars().next().unwrap().is_ascii_digit(),
        None => false,
    }
}

// --- file loading --------------------------------------------------------------------

/// State of the policy file at the time of the call (re-read each time: the owner edits without restarting).
pub enum State {
    /// No file and no policy required: behavior of "pure" unattended mode.
    Absent,
    /// Policy loaded.
    Loaded(Box<Policy>),
    /// File unreadable/invalid, or required (`--policy`) and missing: everything is refused (fail closed).
    Broken(String),
}

pub fn default_path(data_dir: &Path) -> PathBuf {
    data_dir.join("policy.json")
}

/// `required` = the owner pointed to a file (`--policy`): absence becomes an error, not "no policy".
pub fn load(path: &Path, required: bool) -> State {
    match std::fs::read_to_string(path) {
        Ok(s) => match Policy::parse(&s) {
            Ok(p) => State::Loaded(Box::new(p)),
            Err(e) => State::Broken(e),
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && !required => State::Absent,
        Err(e) => State::Broken(format!("could not read {}: {e}", path.display())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn pol(allow: &[&str], deny: &[&str]) -> Policy {
        Policy::parse(&json!({"commands": {"allow": allow, "deny": deny}}).to_string()).unwrap()
    }
    fn term(c: &str) -> Value {
        json!({"command": c})
    }
    fn allowed(p: &Policy, c: &str) -> bool {
        p.check("terminal", &term(c)) == Verdict::Allow
    }

    #[test]
    fn rules_match_literals_wildcards_and_rest() {
        let p = pol(&["df -h", "systemctl status *", "docker ps **", "tail -n * /var/log/*"], &["docker ps -a"]);
        assert!(allowed(&p, "df -h"));
        assert!(!allowed(&p, "df -h /"), "without ** nothing beyond what the rule says");
        assert!(!allowed(&p, "df"));
        assert!(allowed(&p, "systemctl status nginx"));
        assert!(!allowed(&p, "systemctl status"), "* requires one argument");
        assert!(!allowed(&p, "systemctl restart nginx"));
        assert!(allowed(&p, "docker ps"));
        assert!(allowed(&p, "docker ps --format json"));
        assert!(!allowed(&p, "docker ps -a"), "deny wins over allow");
        assert!(allowed(&p, "tail -n 50 /var/log/syslog"));
        assert!(!allowed(&p, "tail -n 50 /etc/shadow"), "prefix restricts the path");
        assert!(allowed(&p, "systemctl status 'my unit'"), "aspas simples agrupam");
    }

    #[test]
    fn shell_tricks_are_refused_not_interpreted() {
        let p = pol(&["df **", "echo **", "ls **"], &[]);
        for bad in [
            "df -h; rm -rf /tmp/x", "df -h && id", "df -h || id", "df -h | tee x", "df -h & id", "df -h > /etc/x",
            "echo $(id)", "echo `id`", "echo $HOME", "echo \"$HOME\"", "echo \"$(id)\"", "ls *", "ls ?", "ls [a]",
            "ls ~/x", "echo a=~/x", "FOO=1 df -h", "df -h\nid", "df -h # x", "echo {a,b}", "echo a\\ b", "echo 'abc", "echo \"abc",
            "( df -h )", "ls ../x", "ls /var/../etc", "./df", "bin/df", "",
        ] {
            assert!(matches!(p.check("terminal", &term(bad)), Verdict::Deny { .. }), "deveria recusar: {bad:?}");
        }
        // the same constructs inside SINGLE quotes are literal text and pass
        assert!(allowed(&p, "echo 'a;b $x *'"));
        assert!(allowed(&p, "echo \"a;b *\""));
    }

    #[test]
    fn interpreters_and_privilege_never_pass_even_with_a_rule() {
        let p = pol(&["bash **", "sudo **", "env **", "xargs **", "/bin/sh **", "df -h"], &[]);
        for c in ["bash -c id", "sudo df -h", "env FOO=1 df", "xargs rm", "/bin/sh -c id", "/usr/bin/sudo id"] {
            assert!(!allowed(&p, c), "{c}");
        }
        assert!(allowed(&p, "df -h"));
    }

    #[test]
    fn program_must_be_plain_or_exact_absolute() {
        let p = pol(&["/usr/bin/uptime", "df -h"], &[]);
        assert!(allowed(&p, "/usr/bin/uptime"));
        assert!(!allowed(&p, "/tmp/uptime"));
        assert!(!allowed(&p, "uptime"), "absolute rule does not match by name");
        assert!(!allowed(&p, "/usr/bin/df -h"), "name rule does not match absolute path");
    }

    #[test]
    fn env_in_the_call_is_refused() {
        let p = pol(&["df -h"], &[]);
        assert!(matches!(p.check("terminal", &json!({"command": "df -h", "env": {"PATH": "/tmp"}})), Verdict::Deny { .. }));
        assert_eq!(p.check("terminal", &json!({"command": "df -h", "env": {}})), Verdict::Allow);
    }

    #[test]
    fn tools_default_and_explicit() {
        let p = pol(&["df -h"], &[]);
        assert_eq!(p.check("net_check", &json!({"action": "tcp"})), Verdict::Allow);
        assert_eq!(p.check("sys_check", &json!({"action": "all"})), Verdict::Allow);
        assert_eq!(p.check("filesystem", &json!({"action": "write"})), Verdict::Allow);
        for t in ["browser", "agent_delegate", "site_credentials", "site_credential_fill", "tool_nova"] {
            assert!(matches!(p.check(t, &json!({})), Verdict::Deny { code: "tool_not_allowed", .. }), "{t}");
        }
        let only_read = Policy::parse(r#"{"tools":["filesystem:read","net_check"],"commands":{"allow":[]}}"#).unwrap();
        assert_eq!(only_read.check("filesystem", &json!({"action": "read"})), Verdict::Allow);
        assert!(matches!(only_read.check("sys_check", &json!({"action": "cpu"})), Verdict::Deny { code: "tool_not_allowed", .. }));
        assert!(matches!(only_read.check("filesystem", &json!({"action": "write"})), Verdict::Deny { .. }));
        assert!(matches!(only_read.check("terminal", &term("df -h")), Verdict::Deny { code: "tool_not_allowed", .. }));
    }

    #[test]
    fn terminal_job_only_start_is_command_checked_and_empty_allow_means_nothing() {
        let p = pol(&["python3 -m http.server *"], &[]);
        assert_eq!(p.check("terminal_job", &json!({"action": "logs", "job_id": "x"})), Verdict::Allow);
        assert_eq!(p.check("terminal_job", &json!({"action": "start", "command": "python3 -m http.server 8000"})), Verdict::Allow);
        assert!(matches!(p.check("terminal_job", &json!({"action": "start", "command": "python3 evil.py"})), Verdict::Deny { .. }));
        let none = pol(&[], &[]);
        assert!(!allowed(&none, "df -h"));
    }

    #[test]
    fn refusal_lists_what_is_allowed_so_the_agent_can_adapt() {
        let p = pol(&["df -h", "uptime"], &[]);
        let Verdict::Deny { message, .. } = p.check("terminal", &term("rm -rf x")) else { panic!() };
        assert!(message.contains("df -h") && message.contains("uptime"), "{message}");
    }

    #[test]
    fn parse_errors_and_warnings() {
        assert!(Policy::parse("{").is_err());
        assert!(Policy::parse(r#"{"version":2}"#).is_err());
        assert!(Policy::parse(r#"{"commands":{"allow":["* x"]}}"#).is_err());
        assert!(Policy::parse(r#"{"commands":{"allow":["a ** b"]}}"#).is_err());
        assert!(Policy::parse(r#"{"commands":{"allow":[""]}}"#).is_err());
        let p = Policy::parse(r#"{"commands":{"allow":["/srv/app/run.sh","rsync **"]},"limits":{"timeout_ms":5000}}"#).unwrap();
        assert_eq!(p.timeout_ms, Some(5000));
        let w = p.warnings(&["/srv/app".to_string()]);
        assert_eq!(w.len(), 2, "{w:?}");
        let ro = Policy::parse(r#"{"tools":["filesystem:read","terminal"],"commands":{"allow":["/srv/app/run.sh"]}}"#).unwrap();
        assert!(ro.warnings(&["/srv/app".to_string()]).is_empty());
    }

    #[test]
    fn load_states() {
        let dir = tempfile::tempdir().unwrap();
        let f = dir.path().join("policy.json");
        assert!(matches!(load(&f, false), State::Absent));
        assert!(matches!(load(&f, true), State::Broken(_)), "required and missing = fail closed");
        std::fs::write(&f, "{ nope").unwrap();
        assert!(matches!(load(&f, false), State::Broken(_)), "invalid never becomes permissive");
        std::fs::write(&f, r#"{"commands":{"allow":["df -h"]}}"#).unwrap();
        let State::Loaded(p) = load(&f, false) else { panic!() };
        assert_eq!(p.rule_count(), 1);
    }
}
