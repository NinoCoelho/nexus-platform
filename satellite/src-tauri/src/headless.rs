//! Modo `--headless`: o mesmo `Core`/bridge sem janela nem bandeja.
//!
//! Uso (testes e servidores): `nexus-satellite --headless --server URL
//! [--code CÓDIGO | env NEXUS_SATELLITE_CODE] --data-dir DIR --allow-dir PASTA…
//! [--auto-approve] [--keychain]`. Sem `--keychain` o token fica SÓ em memória.
//! `--auto-approve` aprova confirmações locais sem perguntar (somente testes).

use crate::config::{default_data_dir, logs_dir, KeychainStore, MemoryStore, Settings, TokenStore};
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
            eprintln!("erro ao criar o runtime: {e}");
            return 1;
        }
    };
    rt.block_on(async move { main(args).await })
}

async fn main(args: &[String]) -> i32 {
    crate::gui::install_crypto_provider();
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
    let tokens: Box<dyn TokenStore> =
        if args.iter().any(|a| a == "--keychain") { Box::new(KeychainStore) } else { Box::new(MemoryStore::default()) };
    let core = Core::new(data_dir, settings, tokens, true);
    if args.iter().any(|a| a == "--auto-approve") {
        core.auto_approve.store(true, Ordering::Relaxed);
    }

    let server = arg_value(args, "--server");
    let code = arg_value(args, "--code").or_else(|| std::env::var("NEXUS_SATELLITE_CODE").ok());
    if let (Some(server), Some(code)) = (server, code) {
        if let Err(e) = crate::pairing::pair(&core, &server, &code).await {
            eprintln!("pareamento falhou: {e}");
            return 2;
        }
        println!("PAIRED device_id={}", core.settings().device_id.unwrap_or_default());
    } else if core.settings().server.is_some() && !args.iter().any(|a| a == "--keychain") {
        eprintln!("settings.json tem um servidor, mas sem --keychain o token não persiste: informe --server e --code");
        return 2;
    }

    let mut rx = core.events.subscribe();
    tokio::spawn(crate::bridge::run(core.clone()));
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
