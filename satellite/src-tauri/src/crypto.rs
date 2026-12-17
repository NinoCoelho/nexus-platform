//! Provider de TLS do processo (rustls/ring). Compartilhado por GUI e headless;
//! definido fora de `gui` para o binário CLI (--no-default-features) usar também.

/// Um único provider de TLS no processo (reqwest e tokio-tungstenite usam rustls).
pub fn install_crypto_provider() {
    #[allow(deprecated)]
    let _ = rustls::crypto::ring::default_provider().install_default();
}
