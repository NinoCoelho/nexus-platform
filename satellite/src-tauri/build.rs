// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

fn main() {
    // tauri-build (frontend context/conf) is only needed in the GUI build (feature `gui`);
    // the CLI binary (--no-default-features) does not embed the frontend. The feature reaches the build
    // script via env (build-deps do not see the package's features directly).
    if std::env::var_os("CARGO_FEATURE_GUI").is_some() {
        tauri_build::build()
    }
}
