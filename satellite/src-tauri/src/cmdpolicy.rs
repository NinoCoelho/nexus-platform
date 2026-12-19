// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Política local de comandos do perfil **autônomo** (`unattended`).
//!
//! Vive num arquivo da MÁQUINA (`<data-dir>/policy.json`, ou `--policy FILE`): só o dono altera, o servidor
//! central nunca ampliou nem amplia. Sem ninguém para confirmar, o controle real é esta allowlist.
//!
//! ```json
//! { "version": 1,
//!   "tools": ["terminal", "filesystem:read", "net_check"],
//!   "commands": { "allow": ["df -h", "uptime", "systemctl status *", "docker ps **", "tail -n * /var/log/*"],
//!                 "deny":  ["docker ps -a"] },
//!   "limits": { "timeout_ms": 60000 } }
//! ```
//!
//! **Regras** (uma por linha, separadas por espaço): token literal; `*` = exatamente um argumento; `**` no
//! FIM = zero ou mais argumentos; token terminado em `*` (ex.: `/var/log/*`) = argumento com esse prefixo.
//! `deny` vence `allow`.
//!
//! **Por que a string do comando é tão restrita.** O `terminal` roda `shell -l -c "<string>"`: o que parece um
//! `df -h` pode ser `df -h; rm -rf ~`. Para a allowlist significar o que diz, o comando precisa ser EXATAMENTE
//! o que parece: sem `; & | < > ( ) { }`, sem `$`/crase (expansão), sem glob/`~` fora de aspas, sem `\`, sem
//! quebra de linha e sem atribuição `VAR=x cmd`. Qualquer um disso é recusado (não "interpretado").
//! Também: sem `..` em argumentos, sem `env` na chamada (poderia trocar `PATH`/`LD_PRELOAD`), programa só por
//! nome simples (PATH) ou caminho absoluto, e nunca interpretadores/escalonamento (`bash`, `env`, `sudo`…).
//!
//! Limite conhecido: uma regra que permita um executável dentro de uma pasta que o agente consegue ESCREVER
//! (via `filesystem`) permite trocá-lo. `warnings()` avisa; a solução definitiva são scripts por hash (A2).

use serde::Deserialize;
use serde_json::Value;
use std::path::{Path, PathBuf};

/// Programas que nunca passam, nem por regra do dono: executam OUTRA coisa ou elevam privilégio.
const NEVER: &[&str] = &[
    "sudo", "su", "doas", "pkexec", "sh", "bash", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "env", "xargs",
    "eval", "exec", "source",
];

/// Ferramentas liberadas quando o arquivo existe mas não tem `tools`. Navegador, credenciais e
/// `agent_delegate` (que executa outro agente) exigem ser listados de propósito.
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

/// Como `Verdict`, mas distingue o que foi **proibido** (deny/NEVER/sintaxe) do que apenas **não está
/// na lista**: só este último pode ser um script pinado por hash (`scripts.rs`).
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
        return Err(format!("o programa não pode ter curinga: '{text}'"));
    }
    if tokens[..tokens.len() - 1].iter().any(|t| t == "**") {
        return Err(format!("'**' só pode ser o último token: '{text}'"));
    }
    Ok(Rule { tokens })
}

impl Policy {
    pub fn parse(json: &str) -> Result<Policy, String> {
        let f: File = serde_json::from_str(json).map_err(|e| format!("policy.json inválido: {e}"))?;
        if f.version.is_some_and(|v| v != 1) {
            return Err(format!("versão de política não suportada: {}", f.version.unwrap_or(0)));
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

    /// Decide se a chamada pode rodar sem humano. Só o que NÃO é `Allow` é recusado.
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
            return deny("tool_not_allowed", format!("a política local deste computador não libera a ferramenta '{tool}'"));
        }
        let runs_command = tool == "terminal" || (tool == "terminal_job" && args.get("action").and_then(Value::as_str) == Some("start"));
        if !runs_command {
            return Outcome::Allow;
        }
        if args.get("env").and_then(Value::as_object).is_some_and(|m| !m.is_empty()) {
            return deny("command_not_allowed", "a política local não aceita `env` na chamada".into());
        }
        let command = args.get("command").and_then(Value::as_str).unwrap_or("");
        let argv = match parse_command(command) {
            Ok(a) => a,
            Err(why) => return deny("command_not_allowed", format!("comando recusado pela política local: {why}")),
        };
        let prog = &argv[0];
        let base = prog.rsplit('/').next().unwrap_or(prog);
        if NEVER.contains(&base) {
            return deny("command_not_allowed", format!("'{base}' nunca é permitido (interpretador ou escalonamento de privilégio)"));
        }
        if self.deny.iter().any(|r| r.matches(&argv)) {
            return deny("command_not_allowed", format!("comando bloqueado pela política local: {}", argv.join(" ")));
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
            message: format!("comando fora da lista permitida deste computador. Permitidos: {}", if shown.is_empty() { "(nenhum)".into() } else { shown.join(" | ") }),
        }
    }

    /// Avisos para o dono (não bloqueiam): brechas que a allowlist sozinha não fecha.
    pub fn warnings(&self, allowed_dirs: &[String]) -> Vec<String> {
        let mut w = Vec::new();
        let writable_fs = self.tools.iter().any(|t| t == "filesystem");
        for r in &self.allow {
            let prog = &r.tokens[0];
            if writable_fs && prog.starts_with('/') && allowed_dirs.iter().any(|d| Path::new(prog).starts_with(d)) {
                w.push(format!("a regra '{}' permite um executável DENTRO de uma pasta liberada e o agente pode escrever lá (filesystem): ele poderia trocá-lo. Use 'filesystem:read' ou mova o executável.", r.tokens.join(" ")));
            }
            if r.tokens.last().is_some_and(|t| t == "**") && r.tokens.len() == 2 {
                w.push(format!("a regra '{}' aceita QUALQUER argumento — confira se '{}' não executa outros programas.", r.tokens.join(" "), prog));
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
                // programa: nome simples (via PATH) ou caminho absoluto idêntico à regra; nunca relativo com '/'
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

/// `padrão` (mesma sintaxe dos argumentos de uma regra: `*`, `**` no fim, prefixo`*`) casa com `args`?
/// Padrão vazio = nenhum argumento. Usado pelos scripts pinados.
pub fn args_match(pattern: &str, args: &[String]) -> bool {
    let Ok(r) = rule(&format!("x {pattern}")) else { return false };
    let mut argv = vec!["x".to_string()];
    argv.extend_from_slice(args);
    r.matches(&argv)
}

/// Lê o comando como o shell o leria SE ele fosse só palavras. Qualquer construção que o shell trataria
/// de outro modo (operadores, expansões, globs) é recusada em vez de interpretada.
pub fn parse_command(cmd: &str) -> Result<Vec<String>, String> {
    let mut words: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut in_word = false;
    let mut chars = cmd.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\0' | '\n' | '\r' => return Err("quebra de linha/caractere de controle".into()),
            ' ' | '\t' => {
                if in_word {
                    words.push(std::mem::take(&mut cur));
                    in_word = false;
                }
            }
            ';' | '&' | '|' | '<' | '>' | '(' | ')' | '{' | '}' => return Err(format!("operador de shell '{c}'")),
            '`' | '$' => return Err("expansão de comando/variável".into()),
            '\\' => return Err("barra invertida".into()),
            '#' if !in_word => return Err("comentário '#'".into()),
            '*' | '?' | '[' | ']' => return Err(format!("glob '{c}' fora de aspas")),
            // o bash também expande `~` depois de `=` (`echo a=~/x`): recusa em qualquer posição
            '~' => return Err("expansão de '~' fora de aspas".into()),
            '\'' => {
                in_word = true;
                loop {
                    match chars.next() {
                        Some('\'') => break,
                        Some('\0') | None => return Err("aspas simples sem fechar".into()),
                        Some(ch) => cur.push(ch),
                    }
                }
            }
            '"' => {
                in_word = true;
                loop {
                    match chars.next() {
                        Some('"') => break,
                        Some('$') | Some('`') | Some('\\') => return Err("expansão dentro de aspas duplas".into()),
                        Some('\0') | None => return Err("aspas duplas sem fechar".into()),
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
    let Some(first) = words.first() else { return Err("comando vazio".into()) };
    if is_assignment(first) {
        return Err("atribuição de variável antes do comando".into());
    }
    if first.contains('/') && !first.starts_with('/') {
        return Err("programa por caminho relativo".into());
    }
    if words.iter().any(|w| w.split('/').any(|seg| seg == "..")) {
        return Err("'..' em argumento".into());
    }
    Ok(words)
}

fn is_assignment(w: &str) -> bool {
    match w.split_once('=') {
        Some((name, _)) => !name.is_empty() && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') && !name.chars().next().unwrap().is_ascii_digit(),
        None => false,
    }
}

// --- carga do arquivo --------------------------------------------------------------------

/// Estado do arquivo de política no momento da chamada (relido a cada vez: o dono edita sem reiniciar).
pub enum State {
    /// Nenhum arquivo e nenhuma política exigida: comportamento do modo sem supervisão "puro".
    Absent,
    /// Política carregada.
    Loaded(Box<Policy>),
    /// Arquivo ilegível/inválido, ou exigido (`--policy`) e ausente: tudo é recusado (falha fechada).
    Broken(String),
}

pub fn default_path(data_dir: &Path) -> PathBuf {
    data_dir.join("policy.json")
}

/// `required` = o dono apontou um arquivo (`--policy`): ausência vira erro, não "sem política".
pub fn load(path: &Path, required: bool) -> State {
    match std::fs::read_to_string(path) {
        Ok(s) => match Policy::parse(&s) {
            Ok(p) => State::Loaded(Box::new(p)),
            Err(e) => State::Broken(e),
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && !required => State::Absent,
        Err(e) => State::Broken(format!("não foi possível ler {}: {e}", path.display())),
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
        assert!(!allowed(&p, "df -h /"), "sem ** nada além do que a regra diz");
        assert!(!allowed(&p, "df"));
        assert!(allowed(&p, "systemctl status nginx"));
        assert!(!allowed(&p, "systemctl status"), "* exige um argumento");
        assert!(!allowed(&p, "systemctl restart nginx"));
        assert!(allowed(&p, "docker ps"));
        assert!(allowed(&p, "docker ps --format json"));
        assert!(!allowed(&p, "docker ps -a"), "deny vence allow");
        assert!(allowed(&p, "tail -n 50 /var/log/syslog"));
        assert!(!allowed(&p, "tail -n 50 /etc/shadow"), "prefixo restringe o caminho");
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
        // as mesmas construções entre aspas SIMPLES são texto literal e passam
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
        assert!(!allowed(&p, "uptime"), "regra absoluta não casa por nome");
        assert!(!allowed(&p, "/usr/bin/df -h"), "regra por nome não casa caminho absoluto");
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
        assert!(matches!(load(&f, true), State::Broken(_)), "exigida e ausente = falha fechada");
        std::fs::write(&f, "{ nope").unwrap();
        assert!(matches!(load(&f, false), State::Broken(_)), "inválida nunca vira permissiva");
        std::fs::write(&f, r#"{"commands":{"allow":["df -h"]}}"#).unwrap();
        let State::Loaded(p) = load(&f, false) else { panic!() };
        assert_eq!(p.rule_count(), 1);
    }
}
