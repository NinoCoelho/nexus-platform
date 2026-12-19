// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Process-wide TLS provider (rustls/ring). Shared by GUI and headless;
//! defined outside `gui` so the CLI binary (--no-default-features) can use it too.

/// A single TLS provider in the process (reqwest and tokio-tungstenite use rustls).
pub fn install_crypto_provider() {
    #[allow(deprecated)]
    let _ = rustls::crypto::ring::default_provider().install_default();
}
