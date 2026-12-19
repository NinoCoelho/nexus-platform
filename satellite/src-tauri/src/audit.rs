// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Auditoria local: um registro (JSONL) de TUDO que o satélite decidiu e executou, mantido NESTA máquina.
//!
//! - **append-only por construção**: o arquivo é aberto só com `append` (nunca truncado/reescrito pelo app),
//!   permissão 0600 no Unix. É o dono do computador quem lê; o servidor central não tem acesso.
//! - **write-ahead**: antes de executar escreve `phase:"start"` (a decisão e o que vai rodar); ao terminar,
//!   `phase:"end"` (resultado e duração). Chamada recusada gera só `end` com `decision:"refused_*"`.
//!   Uma queda no meio da execução deixa o `start` sem `end` — o rastro existe mesmo assim.
//! - **sem sessão do agente em texto aberto**: o resumo é o mesmo já redigido (`redact`) das atividades.
//! - Rotação por tamanho (`audit.log` → `.1` … `.N`); nada é apagado além do que passa do último arquivo.
//!
//! Limite honesto: protege contra esquecimento e contra o servidor, não contra quem tem acesso de
//! escrita ao disco (root/dono podem alterar o arquivo). Encadeamento por hash é um passo futuro.

use serde_json::Value;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const MAX_BYTES: u64 = 10 * 1024 * 1024;
const KEEP_ROTATED: u32 = 5;

pub struct Audit {
    path: PathBuf,
    max_bytes: u64,
    lock: Mutex<()>,
}

impl Audit {
    pub fn new(data_dir: &Path) -> Self {
        Self::with_limit(data_dir, MAX_BYTES)
    }

    pub fn with_limit(data_dir: &Path, max_bytes: u64) -> Self {
        Audit { path: data_dir.join("audit.log"), max_bytes, lock: Mutex::new(()) }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Acrescenta uma linha. `Err` = não foi possível gravar (o chamador decide se isso bloqueia).
    pub fn append(&self, entry: &Value) -> Result<(), String> {
        let _g = self.lock.lock().map_err(|e| e.to_string())?;
        if let Some(dir) = self.path.parent() {
            std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        }
        self.rotate_if_needed();
        let mut opts = std::fs::OpenOptions::new();
        opts.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(&self.path).map_err(|e| e.to_string())?;
        // uma única escrita por registro: linhas não se intercalam
        let mut line = serde_json::to_vec(entry).map_err(|e| e.to_string())?;
        line.push(b'\n');
        f.write_all(&line).map_err(|e| e.to_string())?;
        f.sync_data().map_err(|e| e.to_string())
    }

    fn rotate_if_needed(&self) {
        let big = std::fs::metadata(&self.path).map(|m| m.len() >= self.max_bytes).unwrap_or(false);
        if !big {
            return;
        }
        let numbered = |n: u32| PathBuf::from(format!("{}.{n}", self.path.display()));
        let _ = std::fs::remove_file(numbered(KEEP_ROTATED));
        for n in (1..KEEP_ROTATED).rev() {
            let _ = std::fs::rename(numbered(n), numbered(n + 1));
        }
        let _ = std::fs::rename(&self.path, numbered(1));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn lines(p: &Path) -> Vec<Value> {
        std::fs::read_to_string(p)
            .unwrap()
            .lines()
            .map(|l| serde_json::from_str(l).expect("cada linha é um JSON"))
            .collect()
    }

    #[test]
    fn appends_jsonl_never_rewrites_and_is_private() {
        let dir = tempfile::tempdir().unwrap();
        let a = Audit::new(dir.path());
        a.append(&json!({"phase": "start", "n": 1})).unwrap();
        // outra instância (reinício) continua o MESMO arquivo, sem truncar
        Audit::new(dir.path()).append(&json!({"phase": "end", "n": 2})).unwrap();
        let l = lines(a.path());
        assert_eq!(l.len(), 2);
        assert_eq!((l[0]["n"].as_i64(), l[1]["n"].as_i64()), (Some(1), Some(2)));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(a.path()).unwrap().permissions().mode() & 0o777, 0o600);
        }
    }

    #[test]
    fn rotates_by_size_and_keeps_a_bounded_history() {
        let dir = tempfile::tempdir().unwrap();
        let a = Audit::with_limit(dir.path(), 200);
        for i in 0..60 {
            a.append(&json!({"i": i, "pad": "x".repeat(40)})).unwrap();
        }
        let rotated: Vec<_> = (1..=KEEP_ROTATED + 2)
            .filter(|n| dir.path().join(format!("audit.log.{n}")).exists())
            .collect();
        assert_eq!(rotated, (1..=KEEP_ROTATED).collect::<Vec<_>>(), "no máximo KEEP arquivos antigos");
        // o mais recente está no arquivo corrente e a ordem é preservada
        let cur = lines(a.path());
        assert_eq!(cur.last().unwrap()["i"], 59);
    }

    #[test]
    fn write_failure_is_reported_not_swallowed() {
        let dir = tempfile::tempdir().unwrap();
        // o "arquivo" de auditoria é um diretório: abrir para append tem de falhar
        std::fs::create_dir(dir.path().join("audit.log")).unwrap();
        assert!(Audit::new(dir.path()).append(&json!({"x": 1})).is_err());
    }
}
