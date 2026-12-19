// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Verificação dos comandos assinados pelo gateway (Tier C).
//!
//! O satélite fixa (pin) a chave pública do gateway no pareamento e passa a aceitar só `tool_call`
//! cuja assinatura Ed25519 confere. A assinatura cobre: versão, kid, ESTE `device_id`, `call_id`,
//! tool, `timeout_ms`, `mutable`, `iat`, `exp`, nonce e o SHA-256 dos args. Prova origem,
//! integridade, destino, frescor e não-reapresentação; **não** prova a intenção do usuário (isso
//! continua sendo a confirmação/perfil/política locais) e não protege de um gateway que tenha a chave.
//!
//! `args` viaja como a string canônica assinada; conferimos a assinatura sobre esses bytes e depois
//! que `parse(string) == frame.args` — não dependemos de dois serializadores JSON concordarem.

use base64::Engine;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const VERSION: &str = "nexus-sig-v1";
/// Tolerância de relógio entre gateway e dispositivo.
const SKEW_S: i64 = 120;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServerKey {
    pub kid: String,
    /// Ed25519 público, 32 bytes em base64url sem padding.
    pub key: String,
}

/// Política local (decisão do dono, nunca do servidor).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum SignedMode {
    /// Exige assinatura assim que houver chave fixada; sem chave (servidor antigo), aceita.
    #[default]
    Auto,
    /// Exige sempre: sem chave fixada, recusa tudo (falha fechada).
    Required,
    /// Nunca verifica (`--allow-unsigned`): decisão explícita e auditada de quem opera a máquina.
    Off,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SigError {
    Missing,
    NoPin,
    Malformed(&'static str),
    UnknownKey,
    BadSignature,
    ArgsMismatch,
    NotYetValid,
    Expired,
    Replay,
}

impl SigError {
    pub fn describe(&self) -> String {
        match self {
            SigError::Missing => "comando sem assinatura do gateway".into(),
            SigError::NoPin => "chave do gateway ainda não fixada neste dispositivo".into(),
            SigError::Malformed(w) => format!("assinatura malformada ({w})"),
            SigError::UnknownKey => "assinado por uma chave diferente da fixada: pareie de novo se o gateway trocou de chave".into(),
            SigError::BadSignature => "assinatura inválida".into(),
            SigError::ArgsMismatch => "argumentos diferentes dos assinados".into(),
            SigError::NotYetValid => "assinatura com data no futuro (relógio?)".into(),
            SigError::Expired => "assinatura expirada".into(),
            SigError::Replay => "comando já apresentado (replay)".into(),
        }
    }
}

/// Dados do frame que a assinatura cobre (como o gateway enviou, antes de qualquer ajuste local).
pub struct Signed<'a> {
    pub call_id: &'a str,
    pub tool: &'a str,
    pub args: &'a Value,
    pub timeout_ms: u64,
    pub mutable: bool,
    pub sig: Option<&'a Value>,
}

pub fn b64(bytes: &[u8]) -> String {
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

fn unb64(s: &str) -> Option<Vec<u8>> {
    base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(s.trim_end_matches('=')).ok()
}

fn sha256_hex(s: &str) -> String {
    Sha256::digest(s.as_bytes()).iter().map(|b| format!("{b:02x}")).collect()
}

#[allow(clippy::too_many_arguments)]
pub fn signing_input(kid: &str, device_id: &str, call_id: &str, tool: &str, timeout_ms: u64, mutable: bool, iat: i64, exp: i64, nonce: &str, args_c: &str) -> Vec<u8> {
    [VERSION, kid, device_id, call_id, tool, &timeout_ms.to_string(), if mutable { "1" } else { "0" }, &iat.to_string(), &exp.to_string(), nonce, &sha256_hex(args_c)]
        .join("\n")
        .into_bytes()
}

/// Confere tudo MENOS o nonce (que é estado): ver `verify`.
fn check(c: &Signed, pin: &ServerKey, device_id: &str, now: i64) -> Result<(String, i64), SigError> {
    let sig = c.sig.ok_or(SigError::Missing)?;
    let s = |k: &str| sig.get(k).and_then(Value::as_str);
    let n = |k: &str| sig.get(k).and_then(Value::as_i64);
    if n("v") != Some(1) {
        return Err(SigError::Malformed("versão"));
    }
    let (kid, nonce, args_c, sig_b64) = (
        s("kid").ok_or(SigError::Malformed("kid"))?,
        s("nonce").filter(|x| (8..=128).contains(&x.len())).ok_or(SigError::Malformed("nonce"))?,
        s("args").ok_or(SigError::Malformed("args"))?,
        s("sig").ok_or(SigError::Malformed("sig"))?,
    );
    let (iat, exp) = (n("iat").ok_or(SigError::Malformed("iat"))?, n("exp").ok_or(SigError::Malformed("exp"))?);
    if kid != pin.kid {
        return Err(SigError::UnknownKey);
    }
    let pubkey = unb64(&pin.key).filter(|k| k.len() == 32).ok_or(SigError::Malformed("chave fixada"))?;
    let raw = unb64(sig_b64).ok_or(SigError::Malformed("sig"))?;
    let msg = signing_input(kid, device_id, c.call_id, c.tool, c.timeout_ms, c.mutable, iat, exp, nonce, args_c);
    ring::signature::UnparsedPublicKey::new(&ring::signature::ED25519, &pubkey).verify(&msg, &raw).map_err(|_| SigError::BadSignature)?;
    // só depois da assinatura: o que está assinado é confiável para comparar
    let signed_args: Value = serde_json::from_str(args_c).map_err(|_| SigError::Malformed("args json"))?;
    if &signed_args != c.args {
        return Err(SigError::ArgsMismatch);
    }
    if iat > now + SKEW_S {
        return Err(SigError::NotYetValid);
    }
    if now > exp + SKEW_S {
        return Err(SigError::Expired);
    }
    Ok((nonce.to_string(), exp))
}

pub fn verify(c: &Signed, pin: &ServerKey, device_id: &str, now: i64, nonces: &Nonces) -> Result<(), SigError> {
    let (nonce, exp) = check(c, pin, device_id, now)?;
    if nonces.seen_or_insert(&nonce, exp, now) {
        return Err(SigError::Replay);
    }
    Ok(())
}

/// Nonces já vistos, até o `exp` de cada um, persistidos (um replay não pode vencer um reinício).
pub struct Nonces {
    path: PathBuf,
    map: Mutex<BTreeMap<String, i64>>,
}

impl Nonces {
    pub fn new(data_dir: &Path) -> Nonces {
        let path = data_dir.join("seen-nonces.jsonl");
        let now = chrono::Utc::now().timestamp();
        let mut map = BTreeMap::new();
        if let Ok(text) = std::fs::read_to_string(&path) {
            for line in text.lines() {
                if let Ok(v) = serde_json::from_str::<Value>(line) {
                    if let (Some(n), Some(e)) = (v.get("n").and_then(Value::as_str), v.get("e").and_then(Value::as_i64)) {
                        if e + SKEW_S >= now {
                            map.insert(n.to_string(), e);
                        }
                    }
                }
            }
        }
        Nonces { path, map: Mutex::new(map) }
    }

    /// `true` = já tinha sido visto (replay). Senão registra (em memória e em disco).
    pub fn seen_or_insert(&self, nonce: &str, exp: i64, now: i64) -> bool {
        let Ok(mut m) = self.map.lock() else { return true }; // lock envenenado: falha fechada
        m.retain(|_, e| *e + SKEW_S >= now);
        if m.contains_key(nonce) {
            return true;
        }
        m.insert(nonce.to_string(), exp);
        if let Some(dir) = self.path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let mut opts = std::fs::OpenOptions::new();
        opts.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        if let Ok(mut f) = opts.open(&self.path) {
            let _ = writeln!(f, "{}", serde_json::json!({"n": nonce, "e": exp}));
        }
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ring::signature::{Ed25519KeyPair, KeyPair};
    use serde_json::json;

    struct Rig {
        kp: Ed25519KeyPair,
        pin: ServerKey,
    }

    fn rig() -> Rig {
        let rng = ring::rand::SystemRandom::new();
        let doc = Ed25519KeyPair::generate_pkcs8(&rng).unwrap();
        let kp = Ed25519KeyPair::from_pkcs8(doc.as_ref()).unwrap();
        let pin = ServerKey { kid: "kid1".into(), key: b64(kp.public_key().as_ref()) };
        Rig { kp, pin }
    }

    fn sign(r: &Rig, device: &str, call: &str, tool: &str, args: &Value, iat: i64, exp: i64, nonce: &str) -> Value {
        let args_c = serde_json::to_string(args).unwrap();
        let msg = signing_input("kid1", device, call, tool, 20000, true, iat, exp, nonce, &args_c);
        json!({"v":1,"kid":"kid1","iat":iat,"exp":exp,"nonce":nonce,"args":args_c,"sig":b64(r.kp.sign(&msg).as_ref())})
    }

    fn signed<'a>(args: &'a Value, sig: Option<&'a Value>, call: &'a str, tool: &'a str) -> Signed<'a> {
        Signed { call_id: call, tool, args, timeout_ms: 20000, mutable: true, sig }
    }

    const NOW: i64 = 1_800_000_000;

    #[test]
    fn valid_signature_passes_once_and_replay_is_refused() {
        let r = rig();
        let d = tempfile::tempdir().unwrap();
        let n = Nonces::new(d.path());
        let args = json!({"command": "df -h"});
        let sig = sign(&r, "dev-a", "c1", "terminal", &args, NOW, NOW + 100, "nonce-12345678");
        let c = signed(&args, Some(&sig), "c1", "terminal");
        assert_eq!(verify(&c, &r.pin, "dev-a", NOW, &n), Ok(()));
        assert_eq!(verify(&c, &r.pin, "dev-a", NOW + 1, &n), Err(SigError::Replay));
        // o replay também falha depois de reiniciar o processo
        let n2 = Nonces::new(d.path());
        assert_eq!(verify(&c, &r.pin, "dev-a", NOW + 2, &n2), Err(SigError::Replay));
    }

    #[test]
    fn every_bound_field_is_enforced() {
        let r = rig();
        let d = tempfile::tempdir().unwrap();
        let n = Nonces::new(d.path());
        let args = json!({"command": "ls"});
        let sig = sign(&r, "dev-a", "c1", "terminal", &args, NOW, NOW + 100, "nonce-aaaaaaaa");
        let ok = |a: &Value, call: &str, tool: &str, dev: &str, now: i64| verify(&signed(a, Some(&sig), call, tool), &r.pin, dev, now, &n);
        assert_eq!(ok(&json!({"command": "rm -rf /"}), "c1", "terminal", "dev-a", NOW), Err(SigError::ArgsMismatch));
        assert_eq!(ok(&args, "c2", "terminal", "dev-a", NOW), Err(SigError::BadSignature)); // outra chamada
        assert_eq!(ok(&args, "c1", "filesystem", "dev-a", NOW), Err(SigError::BadSignature)); // outra tool
        assert_eq!(ok(&args, "c1", "terminal", "dev-b", NOW), Err(SigError::BadSignature)); // outro dispositivo
        assert_eq!(ok(&args, "c1", "terminal", "dev-a", NOW + 100 + SKEW_S + 1), Err(SigError::Expired));
        assert_eq!(ok(&args, "c1", "terminal", "dev-a", NOW - SKEW_S - 1), Err(SigError::NotYetValid));
        // nenhuma das recusas gastou o nonce: o comando legítimo ainda passa
        assert_eq!(ok(&args, "c1", "terminal", "dev-a", NOW), Ok(()));
    }

    #[test]
    fn missing_foreign_key_and_forged_signature() {
        let r = rig();
        let other = rig();
        let d = tempfile::tempdir().unwrap();
        let n = Nonces::new(d.path());
        let args = json!({});
        assert_eq!(verify(&signed(&args, None, "c", "terminal"), &r.pin, "d", NOW, &n), Err(SigError::Missing));
        let forged = sign(&other, "d", "c", "terminal", &args, NOW, NOW + 50, "nonce-bbbbbbbb"); // mesmo kid, outra chave
        assert_eq!(verify(&signed(&args, Some(&forged), "c", "terminal"), &r.pin, "d", NOW, &n), Err(SigError::BadSignature));
        let mut wrong_kid = sign(&r, "d", "c", "terminal", &args, NOW, NOW + 50, "nonce-cccccccc");
        wrong_kid["kid"] = json!("kid-other");
        assert_eq!(verify(&signed(&args, Some(&wrong_kid), "c", "terminal"), &r.pin, "d", NOW, &n), Err(SigError::UnknownKey));
        let mut short = sign(&r, "d", "c", "terminal", &args, NOW, NOW + 50, "x");
        short["nonce"] = json!("x");
        assert_eq!(verify(&signed(&args, Some(&short), "c", "terminal"), &r.pin, "d", NOW, &n), Err(SigError::Malformed("nonce")));
    }
    /// Vetor gerado pelo `CommandSigner` do gateway (Python, `server/.../signing.py`) com semente
    /// fixa: garante que os dois lados concordam byte a byte (acentos, escapes, float, aninhamento).
    #[test]
    fn verifies_a_signature_produced_by_the_python_gateway() {
        let pin = ServerKey { kid: "fe812c12f3ab4ce6".into(), key: "6kpsY-KcUgq-9VB7Ey7F-ZVHdq6-vnuSQh7qaRRG0iw".into() };
        let args = json!({"command": "echo 'olá' && df -h", "cwd": "/srv", "timeout": 1.5, "n": 3, "flags": [true, null], "nested": {"b": 1, "a": "ç\n\"x\""}});
        let sig = json!({"v":1,"kid":"fe812c12f3ab4ce6","iat":1797507662,"exp":1797507962,"nonce":"uRcwWs4XJdMJXrMvA1ux1g",
          "args":"{\"command\":\"echo 'olá' && df -h\",\"cwd\":\"/srv\",\"flags\":[true,null],\"n\":3,\"nested\":{\"a\":\"ç\\n\\\"x\\\"\",\"b\":1},\"timeout\":1.5}",
          "sig":"2dHCodyyzG0Hy5Tx4FWjm8LAtlRMqOw8oeB4roFZJhAQSutj4Vqz_CNyyBiDiKog_y15dWJNwLG-gydCByJdBQ"});
        let d = tempfile::tempdir().unwrap();
        let n = Nonces::new(d.path());
        let c = Signed { call_id: "call-9", tool: "terminal", args: &args, timeout_ms: 45000, mutable: true, sig: Some(&sig) };
        assert_eq!(verify(&c, &pin, "dev-x1", 1797507700, &n), Ok(()));
        assert_eq!(verify(&c, &pin, "dev-x2", 1797507700, &n), Err(SigError::BadSignature));
    }
}
