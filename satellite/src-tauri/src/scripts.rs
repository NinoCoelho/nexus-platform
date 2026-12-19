// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Scripts **pinados por hash** do perfil autônomo.
//!
//! Problema: num servidor sem humano o agente precisa poder rodar um script que ELE mesmo (ou um skill)
//! criou, mas a allowlist de comandos não pode virar "execute qualquer arquivo que eu escrevi".
//!
//! Solução: o dono aprova UMA vez o conteúdo exato; depois disso executar esse conteúdo é automático e
//! qualquer alteração invalida a aprovação.
//!
//! - **Aprovar = copiar.** Ao aprovar, o conteúdo revisado é gravado em `<data-dir>/approved/<sha256>`
//!   (0500, dentro de uma pasta 0700). A execução usa ESSA cópia — nunca o arquivo original — então não
//!   há janela entre "conferi o hash" e "executei" para o agente trocar o arquivo (TOCTOU).
//! - **Aprovação presa ao caminho E ao hash.** O mesmo conteúdo em outro lugar não é aprovado.
//!   Caminhos são canonicalizados (symlink não engana: vale o conteúdo do destino, a cada chamada).
//! - **Fluxo.** O agente escreve o script, tenta rodar → recusa (`script_not_approved`) e o pedido fica
//!   em `pending` para o dono (app ou CLI). Editou depois de aprovado → `script_changed` + novo pedido.
//! - **O dono vê o que aprova.** CLI: `--approve-script P` mostra o conteúdo e o hash e sai; só
//!   `--approve-script P --sha256 H` aprova, e só se o arquivo ainda tiver aquele hash. No app o
//!   conteúdo é exibido antes do botão.
//! - Só o dono aprova (app/CLI na máquina). O servidor central não tem caminho para isto.
//!
//! Limites honestos: (1) o script aprovado roda SEM a allowlist (o dono o revisou) — revise-o como código;
//! (2) quem consegue escrever em `<data-dir>` forja aprovações: as ferramentas de arquivo bloqueiam essa
//! pasta, mas um comando permitido que escreva em disco com o mesmo usuário ainda poderia — rode o satélite
//! com um usuário dedicado e mantenha a pasta de dados 0700.

use crate::audit::Audit;
use crate::policy::PathPolicy;
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub const MAX_SCRIPT_BYTES: u64 = 1024 * 1024;
const MAX_PENDING: usize = 50;
const PREVIEW_BYTES: usize = 64 * 1024;

pub fn sha256_hex(data: &[u8]) -> String {
    Sha256::digest(data).iter().map(|b| format!("{b:02x}")).collect()
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Approved {
    pub path: String,
    pub sha256: String,
    /// Argumentos aceitos (mesma sintaxe das regras: `*`, `**`, prefixo). Padrão `**`; `""` = nenhum.
    pub args: String,
    pub approved_at: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Pending {
    pub path: String,
    pub sha256: String,
    pub size: u64,
    pub first_seen: String,
    pub last_seen: String,
    pub count: u32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Data {
    pub approved: Vec<Approved>,
    pub pending: Vec<Pending>,
}

#[derive(Debug, PartialEq)]
pub enum Auth {
    /// Aprovado e idêntico: executar `copy` (imutável) em vez do arquivo original.
    Run { copy: PathBuf, sha256: String, path: String, args: String },
    NotApproved { sha256: String, path: String },
    Changed { sha256: String, path: String, approved_sha256: String },
    /// A cópia imutável sumiu ou foi adulterada: nada roda até o dono aprovar de novo.
    CopyBroken { path: String },
    /// Não existe, não é arquivo regular ou passa do limite.
    Missing(String),
}

pub struct Scripts {
    dir: PathBuf,
    lock: Mutex<()>,
    audit: Audit,
}

fn now() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true)
}

/// Lê um script com os limites de segurança. Devolve o caminho canônico e o conteúdo.
fn read_script(path: &str) -> Result<(PathBuf, Vec<u8>), String> {
    let canon = std::fs::canonicalize(path).map_err(|e| format!("{path}: {e}"))?;
    let meta = std::fs::metadata(&canon).map_err(|e| format!("{}: {e}", canon.display()))?;
    if !meta.is_file() {
        return Err(format!("{} não é um arquivo regular", canon.display()));
    }
    if meta.len() > MAX_SCRIPT_BYTES {
        return Err(format!("{} passa de {} bytes", canon.display(), MAX_SCRIPT_BYTES));
    }
    let bytes = std::fs::read(&canon).map_err(|e| format!("{}: {e}", canon.display()))?;
    Ok((canon, bytes))
}

/// Aspas simples POSIX: `a'b` → `'a'\''b'`. O texto vira UMA palavra literal para o shell.
pub fn sh_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}

impl Scripts {
    pub fn new(data_dir: &Path) -> Self {
        Scripts { dir: data_dir.to_path_buf(), lock: Mutex::new(()), audit: Audit::new(data_dir) }
    }

    fn file(&self) -> PathBuf {
        self.dir.join("scripts.json")
    }

    fn copies_dir(&self) -> PathBuf {
        self.dir.join("approved")
    }

    pub fn copy_path(&self, sha: &str) -> PathBuf {
        self.copies_dir().join(sha)
    }

    fn load(&self) -> Data {
        std::fs::read_to_string(self.file()).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
    }

    fn save(&self, d: &Data) -> Result<(), String> {
        use std::io::Write;
        std::fs::create_dir_all(&self.dir).map_err(|e| e.to_string())?;
        let tmp = self.dir.join("scripts.json.tmp");
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(&tmp).map_err(|e| e.to_string())?;
        f.write_all(&serde_json::to_vec_pretty(d).unwrap_or_default()).map_err(|e| e.to_string())?;
        drop(f);
        std::fs::rename(&tmp, self.file()).map_err(|e| e.to_string())
    }

    pub fn list(&self) -> Data {
        let _g = self.lock.lock();
        self.load()
    }

    /// Grava a cópia imutável do conteúdo aprovado (idempotente; confere se a existente está íntegra).
    fn store_copy(&self, sha: &str, bytes: &[u8]) -> Result<(), String> {
        use std::io::Write;
        let dir = self.copies_dir();
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700));
        }
        let target = self.copy_path(sha);
        if std::fs::read(&target).map(|b| sha256_hex(&b) == sha).unwrap_or(false) {
            return Ok(());
        }
        let tmp = dir.join(format!("{sha}.tmp"));
        let _ = std::fs::remove_file(&tmp);
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o700); // precisa ser gravável só durante a escrita
        }
        let mut f = opts.open(&tmp).map_err(|e| e.to_string())?;
        f.write_all(bytes).map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
        drop(f);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o500)).map_err(|e| e.to_string())?;
        }
        std::fs::rename(&tmp, &target).map_err(|e| e.to_string())
    }

    /// Remove cópias que nenhuma aprovação referencia mais.
    fn gc_copies(&self, d: &Data) {
        let Ok(rd) = std::fs::read_dir(self.copies_dir()) else { return };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if !d.approved.iter().any(|a| a.sha256 == name) {
                let _ = std::fs::remove_file(e.path());
            }
        }
    }

    /// Decide se `raw` (caminho absoluto pedido pelo agente) pode rodar. Registra o pedido se não puder.
    pub fn authorize(&self, raw: &str, paths: &PathPolicy) -> Auth {
        let (canon, bytes) = match read_script(raw) {
            Ok(v) => v,
            Err(e) => return Auth::Missing(e),
        };
        let sha = sha256_hex(&bytes);
        let path = canon.to_string_lossy().into_owned();
        let _g = self.lock.lock();
        let mut data = self.load();
        let known = data.approved.iter().find(|a| a.path == path).cloned();
        if let Some(a) = &known {
            if a.sha256 == sha {
                let copy = self.copy_path(&sha);
                let intact = std::fs::read(&copy).map(|b| sha256_hex(&b) == sha).unwrap_or(false);
                return if intact { Auth::Run { copy, sha256: sha, path, args: a.args.clone() } } else { Auth::CopyBroken { path } };
            }
        }
        // Só vira pedido para o dono o que está nas pastas liberadas (o agente não "enumera" o disco).
        if paths.resolve(&path, None).is_ok() {
            let t = now();
            if let Some(p) = data.pending.iter_mut().find(|p| p.path == path) {
                (p.sha256, p.size, p.last_seen, p.count) = (sha.clone(), bytes.len() as u64, t, p.count.saturating_add(1));
            } else {
                data.pending.push(Pending { path: path.clone(), sha256: sha.clone(), size: bytes.len() as u64, first_seen: t.clone(), last_seen: t, count: 1 });
                if data.pending.len() > MAX_PENDING {
                    data.pending.remove(0);
                }
            }
            let _ = self.save(&data);
        }
        match known {
            Some(a) => Auth::Changed { sha256: sha, path, approved_sha256: a.sha256 },
            None => Auth::NotApproved { sha256: sha, path },
        }
    }

    /// Aprovação do DONO. Com `expected_sha`, só aprova se o conteúdo atual for exatamente esse.
    pub fn approve(&self, path: &str, expected_sha: Option<&str>, args: Option<&str>, via: &str) -> Result<Approved, String> {
        let (canon, bytes) = read_script(path)?;
        let sha = sha256_hex(&bytes);
        if let Some(e) = expected_sha {
            if !e.trim().eq_ignore_ascii_case(&sha) {
                return Err(format!("o arquivo mudou desde a revisão: sha256 atual {sha}, esperado {}. Revise de novo.", e.trim()));
            }
        }
        let _g = self.lock.lock();
        self.store_copy(&sha, &bytes)?;
        let mut data = self.load();
        let path_s = canon.to_string_lossy().into_owned();
        let args_s = args.map(str::to_string).or_else(|| data.approved.iter().find(|a| a.path == path_s).map(|a| a.args.clone())).unwrap_or_else(|| "**".into());
        data.approved.retain(|a| a.path != path_s);
        let item = Approved { path: path_s.clone(), sha256: sha.clone(), args: args_s, approved_at: now() };
        data.approved.push(item.clone());
        data.pending.retain(|p| p.path != path_s);
        self.save(&data)?;
        self.gc_copies(&data);
        let _ = self.audit.append(&json!({"v":1,"ts":now(),"phase":"owner","event":"script_approved","path":path_s,"sha256":sha,"args":item.args,"via":via}));
        Ok(item)
    }

    /// Revoga por caminho ou por sha256 (prefixo ≥ 8). Devolve quantas aprovações removeu.
    pub fn revoke(&self, selector: &str, via: &str) -> Result<usize, String> {
        let _g = self.lock.lock();
        let mut data = self.load();
        let canon = std::fs::canonicalize(selector).map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|_| selector.to_string());
        let by_sha = selector.len() >= 8 && selector.chars().all(|c| c.is_ascii_hexdigit());
        let gone: Vec<Approved> = data.approved.iter().filter(|a| a.path == canon || a.path == selector || (by_sha && a.sha256.starts_with(&selector.to_ascii_lowercase()))).cloned().collect();
        data.approved.retain(|a| !gone.contains(a));
        self.save(&data)?;
        self.gc_copies(&data);
        for a in &gone {
            let _ = self.audit.append(&json!({"v":1,"ts":now(),"phase":"owner","event":"script_revoked","path":a.path,"sha256":a.sha256,"via":via}));
        }
        Ok(gone.len())
    }

    /// "Recusar" um pedido pendente (ele volta se o agente tentar de novo).
    pub fn dismiss_pending(&self, path: &str) -> bool {
        let _g = self.lock.lock();
        let mut data = self.load();
        let before = data.pending.len();
        data.pending.retain(|p| p.path != path);
        let changed = data.pending.len() != before;
        if changed {
            let _ = self.save(&data);
        }
        changed
    }

    /// Texto que o dono revisa. Para pendentes lê o arquivo atual e exige o hash do pedido.
    pub fn preview(&self, path: &str, sha: &str) -> Result<String, String> {
        let bytes = match std::fs::read(self.copy_path(sha)) {
            Ok(b) if sha256_hex(&b) == sha => b,
            _ => {
                let (_, b) = read_script(path)?;
                if sha256_hex(&b) != sha {
                    return Err("o arquivo mudou desde o pedido: atualize a lista".into());
                }
                b
            }
        };
        let cut = bytes.len() > PREVIEW_BYTES;
        let mut text = String::from_utf8_lossy(&bytes[..bytes.len().min(PREVIEW_BYTES)]).into_owned();
        if cut {
            text.push_str("\n… (cortado: revise o arquivo inteiro antes de aprovar)");
        }
        Ok(text)
    }
}

// --- CLI do dono (`nexus-satellite --list-scripts | --approve-script | --revoke-script`) ---------

fn arg_value(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

/// `Some(exit_code)` se os argumentos eram um comando de scripts (o app/daemon não deve subir).
pub fn cli(args: &[String]) -> Option<i32> {
    let has = |f: &str| args.iter().any(|a| a == f);
    if !(has("--list-scripts") || has("--approve-script") || has("--revoke-script")) {
        return None;
    }
    let data_dir = arg_value(args, "--data-dir").map(PathBuf::from).unwrap_or_else(crate::config::default_data_dir);
    let s = Scripts::new(&data_dir);
    if has("--list-scripts") {
        let d = s.list();
        for a in &d.approved {
            println!("APPROVED\t{}\t{}\targs={}", a.sha256, a.path, a.args);
        }
        for p in &d.pending {
            println!("PENDING\t{}\t{}\t{} bytes\t{}x", p.sha256, p.path, p.size, p.count);
        }
        return Some(0);
    }
    if let Some(path) = arg_value(args, "--approve-script") {
        let Some(sha) = arg_value(args, "--sha256") else {
            // 1º passo: mostrar exatamente o que seria aprovado
            return Some(match read_script(&path) {
                Ok((canon, bytes)) => {
                    let h = sha256_hex(&bytes);
                    println!("{}", String::from_utf8_lossy(&bytes[..bytes.len().min(PREVIEW_BYTES)]));
                    eprintln!("\n--- {} ({} bytes)\nsha256 {h}\nRevise o conteúdo acima. Para aprovar EXATAMENTE isto:\n  nexus-satellite --approve-script '{}' --sha256 {h}", canon.display(), bytes.len(), canon.display());
                    3
                }
                Err(e) => {
                    eprintln!("{e}");
                    2
                }
            });
        };
        return Some(match s.approve(&path, Some(&sha), arg_value(args, "--script-args").as_deref(), "cli") {
            Ok(a) => {
                println!("APPROVED {} {}", a.sha256, a.path);
                0
            }
            Err(e) => {
                eprintln!("{e}");
                2
            }
        });
    }
    let sel = arg_value(args, "--revoke-script")?;
    Some(match s.revoke(&sel, "cli") {
        Ok(n) if n > 0 => {
            println!("REVOKED {n}");
            0
        }
        Ok(_) => {
            eprintln!("nenhuma aprovação encontrada para '{sel}'");
            1
        }
        Err(e) => {
            eprintln!("{e}");
            2
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Env {
        _t: tempfile::TempDir,
        data: PathBuf,
        work: PathBuf,
        s: Scripts,
        paths: PathPolicy,
    }

    fn env() -> Env {
        let t = tempfile::tempdir().unwrap();
        let root = std::fs::canonicalize(t.path()).unwrap();
        let (data, work) = (root.join("data"), root.join("work"));
        std::fs::create_dir_all(&data).unwrap();
        std::fs::create_dir_all(&work).unwrap();
        let paths = PathPolicy::new(&[work.to_str().unwrap()]);
        let s = Scripts::new(&data);
        Env { _t: t, data, work, s, paths }
    }

    fn write(e: &Env, name: &str, body: &str) -> String {
        let p = e.work.join(name);
        std::fs::write(&p, body).unwrap();
        p.to_string_lossy().into_owned()
    }

    #[test]
    fn unknown_script_is_refused_and_recorded_for_the_owner() {
        let e = env();
        let p = write(&e, "job.sh", "#!/bin/sh\necho hi\n");
        let Auth::NotApproved { sha256, path } = e.s.authorize(&p, &e.paths) else { panic!() };
        assert_eq!(sha256, sha256_hex(b"#!/bin/sh\necho hi\n"));
        let d = e.s.list();
        assert_eq!(d.pending.len(), 1);
        assert_eq!((d.pending[0].path.as_str(), d.pending[0].count), (path.as_str(), 1));
        e.s.authorize(&p, &e.paths);
        assert_eq!(e.s.list().pending[0].count, 2, "mesmo pedido só incrementa");
    }

    #[test]
    fn approval_requires_the_reviewed_hash_and_then_runs_the_immutable_copy() {
        let e = env();
        let p = write(&e, "job.sh", "#!/bin/sh\necho v1\n");
        let good = sha256_hex(b"#!/bin/sh\necho v1\n");
        assert!(e.s.approve(&p, Some(&"0".repeat(64)), None, "test").is_err(), "hash errado não aprova");
        let a = e.s.approve(&p, Some(&good), None, "test").unwrap();
        assert_eq!((a.args.as_str(), a.sha256.as_str()), ("**", good.as_str()));
        let Auth::Run { copy, sha256, .. } = e.s.authorize(&p, &e.paths) else { panic!() };
        assert_eq!(sha256, good);
        assert_eq!(copy, e.data.join("approved").join(&good));
        assert_eq!(std::fs::read(&copy).unwrap(), b"#!/bin/sh\necho v1\n");
        assert!(e.s.list().pending.is_empty(), "aprovar limpa o pedido");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&copy).unwrap().permissions().mode() & 0o777, 0o500);
        }
    }

    #[test]
    fn editing_after_approval_invalidates_it_and_the_copy_does_not_change() {
        let e = env();
        let p = write(&e, "job.sh", "echo v1\n");
        let v1 = sha256_hex(b"echo v1\n");
        e.s.approve(&p, Some(&v1), None, "test").unwrap();
        std::fs::write(&p, "echo v2; rm -rf /\n").unwrap(); // o agente edita
        let Auth::Changed { sha256, approved_sha256, .. } = e.s.authorize(&p, &e.paths) else { panic!() };
        assert_eq!(approved_sha256, v1);
        assert_ne!(sha256, v1);
        assert_eq!(e.s.list().pending[0].sha256, sha256, "o novo conteúdo vira pedido");
        assert_eq!(std::fs::read(e.s.copy_path(&v1)).unwrap(), b"echo v1\n", "a cópia aprovada segue intacta");
        // voltar ao conteúdo aprovado volta a valer
        std::fs::write(&p, "echo v1\n").unwrap();
        assert!(matches!(e.s.authorize(&p, &e.paths), Auth::Run { .. }));
    }

    #[test]
    fn approval_is_bound_to_the_path_and_symlinks_do_not_help() {
        let e = env();
        let p = write(&e, "job.sh", "echo ok\n");
        e.s.approve(&p, None, None, "test").unwrap();
        let other = write(&e, "copy.sh", "echo ok\n");
        assert!(matches!(e.s.authorize(&other, &e.paths), Auth::NotApproved { .. }), "mesmo conteúdo, outro caminho");
        #[cfg(unix)]
        {
            let link = e.work.join("link.sh");
            std::os::unix::fs::symlink(&p, &link).unwrap();
            // o symlink resolve para o arquivo aprovado: vale o destino
            assert!(matches!(e.s.authorize(link.to_str().unwrap(), &e.paths), Auth::Run { .. }));
            let evil = write(&e, "evil.sh", "echo evil\n");
            let link2 = e.work.join("link2.sh");
            std::os::unix::fs::symlink(&evil, &link2).unwrap();
            assert!(matches!(e.s.authorize(link2.to_str().unwrap(), &e.paths), Auth::NotApproved { .. }));
        }
    }

    #[test]
    fn tampered_or_missing_copy_blocks_execution() {
        let e = env();
        let p = write(&e, "job.sh", "echo ok\n");
        let a = e.s.approve(&p, None, None, "test").unwrap();
        let copy = e.s.copy_path(&a.sha256);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&copy, std::fs::Permissions::from_mode(0o700)).unwrap();
        }
        std::fs::write(&copy, "echo pwned\n").unwrap();
        assert!(matches!(e.s.authorize(&p, &e.paths), Auth::CopyBroken { .. }));
        std::fs::remove_file(&copy).unwrap();
        assert!(matches!(e.s.authorize(&p, &e.paths), Auth::CopyBroken { .. }));
    }

    #[test]
    fn only_paths_inside_allowed_folders_become_requests_and_limits_apply() {
        let e = env();
        let outside = e.data.join("x.sh");
        std::fs::write(&outside, "echo x\n").unwrap();
        assert!(matches!(e.s.authorize(outside.to_str().unwrap(), &e.paths), Auth::NotApproved { .. }));
        assert!(e.s.list().pending.is_empty(), "fora das pastas liberadas não vira pedido");
        assert!(matches!(e.s.authorize("/nao/existe.sh", &e.paths), Auth::Missing(_)));
        assert!(matches!(e.s.authorize(e.work.to_str().unwrap(), &e.paths), Auth::Missing(_)), "diretório");
        let big = e.work.join("big.sh");
        std::fs::write(&big, vec![b'a'; (MAX_SCRIPT_BYTES + 1) as usize]).unwrap();
        assert!(matches!(e.s.authorize(big.to_str().unwrap(), &e.paths), Auth::Missing(_)));
    }

    #[test]
    fn revoke_by_path_or_hash_and_gc_the_copy_and_audit_the_owner_actions() {
        let e = env();
        let p = write(&e, "job.sh", "echo ok\n");
        let a = e.s.approve(&p, None, Some("--dry-run"), "ui").unwrap();
        assert_eq!(e.s.revoke("nada", "cli").unwrap(), 0);
        assert_eq!(e.s.revoke(&a.sha256[..12], "cli").unwrap(), 1);
        assert!(e.s.list().approved.is_empty() && !e.s.copy_path(&a.sha256).exists(), "cópia removida");
        assert!(matches!(e.s.authorize(&p, &e.paths), Auth::NotApproved { .. }));
        e.s.approve(&p, None, None, "cli").unwrap();
        assert_eq!(e.s.revoke(&p, "cli").unwrap(), 1);
        let log = std::fs::read_to_string(e.data.join("audit.log")).unwrap();
        let events: Vec<_> = log.lines().map(|l| serde_json::from_str::<serde_json::Value>(l).unwrap()).map(|v| (v["event"].as_str().unwrap().to_string(), v["via"].as_str().unwrap().to_string())).collect();
        assert_eq!(events.iter().filter(|(ev, _)| ev == "script_approved").count(), 2);
        assert!(events.contains(&("script_revoked".into(), "cli".into())) && events.contains(&("script_approved".into(), "ui".into())));
    }

    #[test]
    fn re_approving_an_edited_file_replaces_the_old_hash_and_keeps_the_args_pattern() {
        let e = env();
        let p = write(&e, "job.sh", "echo v1\n");
        e.s.approve(&p, None, Some("--mode *"), "test").unwrap();
        std::fs::write(&p, "echo v2\n").unwrap();
        let a = e.s.approve(&p, None, None, "test").unwrap();
        assert_eq!(a.args, "--mode *", "sem novo padrão, mantém o anterior");
        assert_eq!(e.s.list().approved.len(), 1);
        assert!(!e.s.copy_path(&sha256_hex(b"echo v1\n")).exists(), "cópia antiga removida");
    }

    #[test]
    fn preview_shows_the_reviewed_text_and_rejects_a_changed_file() {
        let e = env();
        let p = write(&e, "job.sh", "echo ok\n");
        let sha = sha256_hex(b"echo ok\n");
        assert_eq!(e.s.preview(&p, &sha).unwrap(), "echo ok\n");
        std::fs::write(&p, "echo other\n").unwrap();
        assert!(e.s.preview(&p, &sha).is_err());
    }

    #[test]
    fn quoting_makes_every_word_literal() {
        assert_eq!(sh_quote("a b"), "'a b'");
        assert_eq!(sh_quote("it's"), "'it'\\''s'");
        assert_eq!(sh_quote(""), "''");
    }

    #[test]
    fn cli_two_step_approval_never_approves_blindly() {
        let e = env();
        let p = write(&e, "job.sh", "echo ok\n");
        let d = e.data.to_string_lossy().into_owned();
        let args = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(cli(&args(&["--headless"])), None);
        assert_eq!(cli(&args(&["--approve-script", &p, "--data-dir", &d])), Some(3), "sem --sha256 só mostra");
        assert!(e.s.list().approved.is_empty());
        assert_eq!(cli(&args(&["--approve-script", &p, "--sha256", &"f".repeat(64), "--data-dir", &d])), Some(2));
        let sha = sha256_hex(b"echo ok\n");
        assert_eq!(cli(&args(&["--approve-script", &p, "--sha256", &sha, "--data-dir", &d])), Some(0));
        assert_eq!(e.s.list().approved.len(), 1);
        assert_eq!(cli(&args(&["--revoke-script", &sha[..10], "--data-dir", &d])), Some(0));
        assert_eq!(cli(&args(&["--revoke-script", "naoexiste", "--data-dir", &d])), Some(1));
        assert_eq!(cli(&args(&["--list-scripts", "--data-dir", &d])), Some(0));
    }
}
