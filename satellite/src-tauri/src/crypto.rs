// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Provider de TLS do processo (rustls/ring). Compartilhado por GUI e headless;
//! definido fora de `gui` para o binário CLI (--no-default-features) usar também.

/// Um único provider de TLS no processo (reqwest e tokio-tungstenite usam rustls).
pub fn install_crypto_provider() {
    #[allow(deprecated)]
    let _ = rustls::crypto::ring::default_provider().install_default();
}
