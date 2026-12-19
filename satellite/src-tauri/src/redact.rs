// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Redação de segredos para logs e eventos de UI.
//!
//! Dois mecanismos: padrões genéricos (Bearer, password=, tokens `sk-…`) e uma
//! lista de segredos EXATOS registrados em memória (ex.: a senha resgatada via
//! ticket) que é mascarada onde quer que apareça. Nada disto vai para disco.

use regex::Regex;
use std::sync::{OnceLock, RwLock};

const MASK: &str = "«oculto»";

fn patterns() -> &'static Vec<Regex> {
    static P: OnceLock<Vec<Regex>> = OnceLock::new();
    P.get_or_init(|| {
        [
            r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{8,}",
            r"(?i)(authorization\s*[:=]\s*)\S+(\s+\S+)?",
            r#"(?i)(["']?(?:password|passwd|senha|secret|token|api[_-]?key|access[_-]?key)["']?\s*[:=]\s*["']?)[^\s"',;&]+"#,
            r"()\bsk-[A-Za-z0-9_\-]{12,}",
            r"()\b(?:ghp|gho|ghs|xox[abp])[_\-][A-Za-z0-9_\-]{12,}",
        ]
        .iter()
        .map(|p| Regex::new(p).expect("regex de redação"))
        .collect()
    })
}

fn secrets() -> &'static RwLock<Vec<String>> {
    static S: OnceLock<RwLock<Vec<String>>> = OnceLock::new();
    S.get_or_init(|| RwLock::new(Vec::new()))
}

/// Registra um segredo exato a ser mascarado (mín. 4 chars, para não destruir texto).
pub fn register_secret(s: &str) {
    if s.chars().count() >= 4 {
        if let Ok(mut g) = secrets().write() {
            if !g.iter().any(|x| x == s) {
                g.push(s.to_string());
                if g.len() > 64 {
                    g.remove(0);
                }
            }
        }
    }
}

pub fn redact(text: &str) -> String {
    let mut out = text.to_string();
    if let Ok(g) = secrets().read() {
        for s in g.iter() {
            out = out.replace(s.as_str(), MASK);
        }
    }
    for re in patterns() {
        out = re.replace_all(&out, format!("${{1}}{MASK}")).into_owned();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masks_bearer_and_authorization() {
        let r = redact("curl -H 'Authorization: Bearer abcdefghijkl123456' x");
        assert!(!r.contains("abcdefghijkl123456"), "{r}");
        assert!(r.contains(MASK));
    }

    #[test]
    fn masks_key_value_and_json_secrets() {
        for s in [
            "password=hunter2hunter2 ok",
            r#"{"password":"hunter2hunter2","user":"a"}"#,
            "API_KEY: hunter2hunter2",
            "token = hunter2hunter2",
        ] {
            let r = redact(s);
            assert!(!r.contains("hunter2hunter2"), "{r}");
        }
        assert!(redact(r#"{"user":"ana"}"#).contains("ana"));
    }

    #[test]
    fn masks_vendor_tokens() {
        assert!(!redact("sk-abcdefghijklmnop1234").contains("abcdefghijklmnop"));
    }

    #[test]
    fn masks_registered_exact_secrets_anywhere() {
        register_secret("correct horse battery");
        let r = redact("digitou correct horse battery no campo");
        assert!(!r.contains("horse"), "{r}");
    }

    #[test]
    fn leaves_plain_text() {
        assert_eq!(redact("ls -la /tmp"), "ls -la /tmp");
    }
}
