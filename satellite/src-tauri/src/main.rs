#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // owner commands on pinned scripts (do not start the app nor the daemon)
    if let Some(code) = nexus_satellite_lib::scripts::cli(&args) {
        std::process::exit(code);
    }
    // `hook send|list`: writes to the spool and exits (the running app/daemon delivers via relay)
    if let Some(code) = nexus_satellite_lib::hooks::cli(&args) {
        std::process::exit(code);
    }
    if let Some(code) = nexus_satellite_lib::sensors::cli(&args) {
        std::process::exit(code);
    }
    if args.iter().any(|a| a == "--headless") {
        std::process::exit(nexus_satellite_lib::headless::run(&args));
    }
    if args.iter().any(|a| a == "--version" || a == "-V") {
        println!("nexus-satellite {}", nexus_satellite_lib::protocol::APP_VERSION);
        return;
    }
    #[cfg(feature = "gui")]
    {
        nexus_satellite_lib::gui::run();
    }
    #[cfg(not(feature = "gui"))]
    {
        eprintln!("CLI binary (no GUI): use --headless --server URL [--code CODE]");
        std::process::exit(2);
    }
}
