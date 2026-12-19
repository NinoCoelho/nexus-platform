// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Modo `--headless`: o mesmo `Core`/bridge sem janela nem bandeja.
//!
//! Uso (testes e servidores): `nexus-satellite --headless --server URL
//! [--code CÓDIGO | env NEXUS_SATELLITE_CODE] --data-dir DIR --allow-dir PASTA…
//! [--auto-approve] [--keychain | --persist-token] [--unattended | --attended] [--require-signed | --allow-unsigned]`.
//! Sem `--keychain`/`--persist-token` o token fica SÓ em memória.
//!
//! - `--unattended`: modo sem supervisão para servidores sem tela. Comandos ao vivo que alteram algo
//!   rodam sem confirmar (sempre dentro das `--allow-dir`; exige ao menos uma); operações que ficaram
//!   na fila offline são recusadas automaticamente. `--attended` desliga (o valor fica em settings.json).
//! - `--profile interactive|autonomous|observer`: o perfil do dispositivo (`autonomous` = `--unattended`,
//!   `observer` = `--read-only`). `--policy FILE`: política de comandos do perfil autônomo (ver `cmdpolicy.rs`);
//!   se o arquivo faltar ou for inválido o satélite recusa tudo (falha fechada). Sem `--policy` e sem
//!   `<data-dir>/policy.json`, o autônomo roda qualquer comando dentro das pastas (avisado no log).
//! - `--read-only`: só consultas (leitura de arquivos, `net_check`, jobs); recusa `terminal`, escrita e
//!   navegador. Ideal para monitoramento; `--read-write` desliga. Combina com `--unattended`.
//! - `--persist-token`: guarda o token em `<data-dir>/device-token.json` (0600) para o serviço
//!   reconectar sozinho após reiniciar (systemd/launchd) sem novo código de pareamento.
//! - `--auto-approve`: aprova TODA confirmação local sem perguntar (somente testes).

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
            eprintln!("erro ao criar o runtime: {e}");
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
    // `--profile` primeiro; as flags antigas (--unattended/--read-only) continuam valendo por cima.
    match arg_value(args, "--profile").as_deref() {
        None => {}
        Some("interactive") => (settings.unattended, settings.read_only) = (false, false),
        Some("autonomous") => (settings.unattended, settings.read_only) = (true, false),
        Some("observer") => (settings.unattended, settings.read_only) = (false, true),
        Some("edge") => (settings.unattended, settings.read_only, settings.edge) = (false, true, true),
        Some(other) => {
            eprintln!("--profile '{other}' desconhecido (use interactive, autonomous, observer ou edge)");
            return 2;
        }
    }
    if let Some(p) = arg_value(args, "--policy") {
        let path = std::fs::canonicalize(&p).unwrap_or_else(|_| PathBuf::from(&p));
        match crate::cmdpolicy::load(&path, true) {
            crate::cmdpolicy::State::Loaded(pol) => {
                for w in pol.warnings(&settings.allowed_dirs) {
                    eprintln!("AVISO política: {w}");
                }
                println!("POLICY rules={} file={}", pol.rule_count(), path.display());
            }
            crate::cmdpolicy::State::Broken(e) => {
                eprintln!("--policy inválida: {e}");
                return 2;
            }
            crate::cmdpolicy::State::Absent => unreachable!("required=true nunca devolve Absent"),
        }
        settings.policy_path = path.to_string_lossy().into_owned();
    }
    if args.iter().any(|a| a == "--attended") {
        settings.unattended = false;
    }
    if args.iter().any(|a| a == "--unattended") {
        settings.unattended = true;
    }
    // vale para QUALQUER caminho que ligou o perfil autônomo (--profile, --unattended ou settings.json)
    if settings.unattended && settings.allowed_dirs.is_empty() {
        eprintln!("o perfil autônomo/--unattended exige ao menos uma pasta liberada (--allow-dir PASTA): sem isso o modo não tem limite definido");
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
        eprintln!("use --require-signed OU --allow-unsigned, não os dois");
        return 2;
    }
    if req {
        settings.signed = crate::signing::SignedMode::Required;
    } else if off {
        settings.signed = crate::signing::SignedMode::Off;
        eprintln!("AVISO: --allow-unsigned: este dispositivo aceita comandos sem assinatura do gateway");
    } else if args.iter().any(|a| a == "--signed-auto") {
        settings.signed = crate::signing::SignedMode::Auto;
    }
    let keychain = args.iter().any(|a| a == "--keychain");
    let persist = args.iter().any(|a| a == "--persist-token");
    if keychain && persist {
        eprintln!("use --keychain OU --persist-token, não os dois");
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
            eprintln!("pareamento falhou: {e}");
            return 2;
        }
        println!("PAIRED device_id={}", core.settings().device_id.unwrap_or_default());
    } else if core.settings().server.is_some() && !keychain && !persist {
        eprintln!("settings.json tem um servidor, mas sem --keychain/--persist-token o token não persiste: informe --server e --code");
        return 2;
    }

    {
        let st = core.settings();
        println!("SIGNED mode={:?} pinned={}", st.signed, st.server_key.as_ref().map_or("none", |k| k.kid.as_str()));
        if st.unattended && st.server_key.is_none() && st.signed != crate::signing::SignedMode::Off {
            eprintln!("AVISO: perfil autônomo sem chave do gateway fixada: comandos sem assinatura serão aceitos até a chave ser obtida (--require-signed recusa)");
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
