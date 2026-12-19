// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! `--headless` mode: the same `Core`/bridge without a window or tray.
//!
//! Usage (tests and servers): `nexus-satellite --headless --server URL
//! [--code CODE | env NEXUS_SATELLITE_CODE] --data-dir DIR --allow-dir DIR…
//! [--auto-approve] [--keychain | --persist-token] [--unattended | --attended] [--require-signed | --allow-unsigned]`.
//! Without `--keychain`/`--persist-token` the token stays in memory ONLY.
//!
//! - `--unattended`: unattended mode for screenless servers. Live commands that change something
//!   run without confirming (always inside the `--allow-dir`s; requires at least one); operations left
//!   in the offline queue are refused automatically. `--attended` turns it off (the value stays in settings.json).
//! - `--profile interactive|autonomous|observer`: the device profile (`autonomous` = `--unattended`,
//!   `observer` = `--read-only`). `--policy FILE`: command policy of the autonomous profile (see `cmdpolicy.rs`);
//!   if the file is missing or invalid the satellite refuses everything (fail closed). Without `--policy` and without
//!   `<data-dir>/policy.json`, the autonomous profile runs any command inside the folders (warned in the log).
//! - `--read-only`: queries only (file reads, `net_check`, jobs); refuses `terminal`, writes and
//!   browser. Ideal for monitoring; `--read-write` turns it off. Combines with `--unattended`.
//! - `--persist-token`: stores the token in `<data-dir>/device-token.json` (0600) so the service
//!   can reconnect on its own after a restart (systemd/launchd) without a new pairing code.
//! - `--auto-approve`: approves EVERY local confirmation without asking (tests only).

use crate::config::{default_data_dir, logs_dir, FileStore, KeychainStore, MemoryStore, Settings, TokenStore};
use crate::core::{ConnState, Core, UiEvent};
use std::path::PathBuf;
use std::sync::atomic::Ordering;

fn arg_value(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn arg_values(args: &[String], name: &str) -> Vec<String> {
    args.iter().enumerate().filter(|(_, a)| *a == name).filter_map(|(i, _)| args.get(i + 1).cloned()).collect()
}

pub fn run(args: &[String]) -> i32 {
    let rt = match tokio::runtime::Builder::new_multi_thread().enable_all().build() {
        Ok(r) => r,
        Err(e) => {
            eprintln!("error creating the runtime: {e}");
            return 1;
        }
    };
    rt.block_on(async move { main(args).await })
}

async fn main(args: &[String]) -> i32 {
    crate::crypto::install_crypto_provider();
    let data_dir = arg_value(args, "--data-dir").map(PathBuf::from).unwrap_or_else(default_data_dir);
    let _ = std::fs::create_dir_all(&data_dir);
    crate::logx::init(&logs_dir(&data_dir));
    let mut settings = Settings::load(&data_dir);
    let allow = arg_values(args, "--allow-dir");
    if !allow.is_empty() {
        settings.allowed_dirs = allow;
    }
    if args.iter().any(|a| a == "--no-confirm-live") {
        settings.confirm_live_mutable = false;
    }
    // `--profile` first; the old flags (--unattended/--read-only) still apply on top.
    match arg_value(args, "--profile").as_deref() {
        None => {}
        Some("interactive") => (settings.unattended, settings.read_only) = (false, false),
        Some("autonomous") => (settings.unattended, settings.read_only) = (true, false),
        Some("observer") => (settings.unattended, settings.read_only) = (false, true),
        Some("edge") => (settings.unattended, settings.read_only, settings.edge) = (false, true, true),
        Some(other) => {
            eprintln!("--profile '{other}' unknown (use interactive, autonomous, observer or edge)");
            return 2;
        }
    }
    if let Some(p) = arg_value(args, "--policy") {
        let path = std::fs::canonicalize(&p).unwrap_or_else(|_| PathBuf::from(&p));
        match crate::cmdpolicy::load(&path, true) {
            crate::cmdpolicy::State::Loaded(pol) => {
                for w in pol.warnings(&settings.allowed_dirs) {
                    eprintln!("WARNING policy: {w}");
                }
                println!("POLICY rules={} file={}", pol.rule_count(), path.display());
            }
            crate::cmdpolicy::State::Broken(e) => {
                eprintln!("invalid --policy: {e}");
                return 2;
            }
            crate::cmdpolicy::State::Absent => unreachable!("required=true never returns Absent"),
        }
        settings.policy_path = path.to_string_lossy().into_owned();
    }
    if args.iter().any(|a| a == "--attended") {
        settings.unattended = false;
    }
    if args.iter().any(|a| a == "--unattended") {
        settings.unattended = true;
    }
    // applies to ANY path that turned on the autonomous profile (--profile, --unattended or settings.json)
    if settings.unattended && settings.allowed_dirs.is_empty() {
        eprintln!("the autonomous profile/--unattended requires at least one allowed folder (--allow-dir DIR): without it the mode has no defined limit");
        return 2;
    }
    if args.iter().any(|a| a == "--read-only") {
        settings.read_only = true;
    }
    if args.iter().any(|a| a == "--read-write") {
        settings.read_only = false;
    }
    let (req, off) = (args.iter().any(|a| a == "--require-signed"), args.iter().any(|a| a == "--allow-unsigned"));
    if req && off {
        eprintln!("use --require-signed OR --allow-unsigned, not both");
        return 2;
    }
    if req {
        settings.signed = crate::signing::SignedMode::Required;
    } else if off {
        settings.signed = crate::signing::SignedMode::Off;
        eprintln!("WARNING: --allow-unsigned: this device accepts commands without a gateway signature");
    } else if args.iter().any(|a| a == "--signed-auto") {
        settings.signed = crate::signing::SignedMode::Auto;
    }
    let keychain = args.iter().any(|a| a == "--keychain");
    let persist = args.iter().any(|a| a == "--persist-token");
    if keychain && persist {
        eprintln!("use --keychain OR --persist-token, not both");
        return 2;
    }
    let tokens: Box<dyn TokenStore> = if keychain {
        Box::new(KeychainStore)
    } else if persist {
        Box::new(FileStore::new(&data_dir))
    } else {
        Box::new(MemoryStore::default())
    };
    let core = Core::new(data_dir, settings, tokens, true);
    if args.iter().any(|a| a == "--auto-approve") {
        core.auto_approve.store(true, Ordering::Relaxed);
    }

    let server = arg_value(args, "--server");
    let code = arg_value(args, "--code").or_else(|| std::env::var("NEXUS_SATELLITE_CODE").ok());
    if let (Some(server), Some(code)) = (server, code) {
        if let Err(e) = crate::pairing::pair(&core, &server, &code).await {
            eprintln!("pairing failed: {e}");
            return 2;
        }
        println!("PAIRED device_id={}", core.settings().device_id.unwrap_or_default());
    } else if core.settings().server.is_some() && !keychain && !persist {
        eprintln!("settings.json has a server, but without --keychain/--persist-token the token does not persist: provide --server and --code");
        return 2;
    }

    {
        let st = core.settings();
        println!("SIGNED mode={:?} pinned={}", st.signed, st.server_key.as_ref().map_or("none", |k| k.kid.as_str()));
        if st.unattended && st.server_key.is_none() && st.signed != crate::signing::SignedMode::Off {
            eprintln!("WARNING: autonomous profile without a pinned gateway key: unsigned commands will be accepted until the key is obtained (--require-signed refuses)");
        }
    }
    let mut rx = core.events.subscribe();
    tokio::spawn(crate::bridge::run(core.clone()));
    tokio::spawn(crate::receiver::serve(core.clone()));
    tokio::spawn(crate::sensors::run(core.clone()));
    let c2 = core.clone();
    tokio::spawn(async move {
        let mut last = ConnState::Unpaired;
        while let Ok(ev) = rx.recv().await {
            if let UiEvent::Status = ev {
                let st = c2.conn_state();
                if st != last {
                    last = st;
                    println!("STATE {}", serde_json::to_string(&st).unwrap_or_default().trim_matches('"'));
                }
            }
        }
    });
    let _ = tokio::signal::ctrl_c().await;
    core.cancel_all();
    crate::tools::browser::close().await;
    0
}
