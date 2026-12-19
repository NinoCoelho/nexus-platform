#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // comandos do dono sobre scripts pinados (não sobem o app nem o daemon)
    if let Some(code) = nexus_satellite_lib::scripts::cli(&args) {
        std::process::exit(code);
    }
    // `hook send|list`: grava no spool e sai (o app/daemon em execução entrega pelo relay)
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
        eprintln!("binário CLI (sem GUI): use --headless --server URL [--code CÓDIGO]");
        std::process::exit(2);
    }
}
