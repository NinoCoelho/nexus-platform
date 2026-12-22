// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

fn main() {
    // tauri-build (frontend context/conf) is only needed in the GUI build (feature `gui`);
    // the CLI binary (--no-default-features) does not embed the frontend. The feature reaches the build
    // script via env (build-deps do not see the package's features directly).
    if std::env::var_os("CARGO_FEATURE_GUI").is_some() {
        tauri_build::build();
        link_clang_rt();
    }
}

/// whisper.cpp's Metal backend uses `@available` checks, which clang lowers to `___isPlatformVersionAtLeast` from its
/// runtime; rustc links with `-nodefaultlibs` and does not bring that library, so the final link fails without this.
fn link_clang_rt() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("macos") {
        return;
    }
    let out = std::process::Command::new("xcrun").args(["clang", "--print-resource-dir"]).output();
    if let Ok(o) = out {
        let dir = String::from_utf8_lossy(&o.stdout).trim().to_string();
        if !dir.is_empty() {
            println!("cargo:rustc-link-search=native={dir}/lib/darwin");
            println!("cargo:rustc-link-lib=static=clang_rt.osx");
        }
    }
}
