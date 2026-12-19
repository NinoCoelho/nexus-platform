// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Log em arquivo (`<data_dir>/logs/satellite.log`), sempre redigido.

use std::io::Write;
use std::path::Path;
use std::sync::{Mutex, OnceLock};

static FILE: OnceLock<Mutex<Option<std::fs::File>>> = OnceLock::new();
const MAX_BYTES: u64 = 5 * 1024 * 1024;

pub fn init(logs_dir: &Path) {
    let _ = std::fs::create_dir_all(logs_dir);
    let path = logs_dir.join("satellite.log");
    if std::fs::metadata(&path).map(|m| m.len() > MAX_BYTES).unwrap_or(false) {
        let _ = std::fs::rename(&path, logs_dir.join("satellite.log.1"));
    }
    let f = std::fs::OpenOptions::new().create(true).append(true).open(path).ok();
    let cell = FILE.get_or_init(|| Mutex::new(None));
    if let Ok(mut g) = cell.lock() {
        *g = f;
    }
}

pub fn log(level: &str, msg: &str) {
    let line = format!(
        "{} {level:<5} {}",
        chrono::Local::now().format("%Y-%m-%d %H:%M:%S%.3f"),
        crate::redact::redact(msg)
    );
    if std::env::var_os("NEXUS_SATELLITE_STDERR").is_some() {
        eprintln!("{line}");
    }
    if let Some(cell) = FILE.get() {
        if let Ok(mut g) = cell.lock() {
            if let Some(f) = g.as_mut() {
                let _ = writeln!(f, "{line}");
            }
        }
    }
}

#[macro_export]
macro_rules! info { ($($a:tt)*) => { $crate::logx::log("INFO", &format!($($a)*)) } }
#[macro_export]
macro_rules! warn { ($($a:tt)*) => { $crate::logx::log("WARN", &format!($($a)*)) } }
#[macro_export]
macro_rules! error { ($($a:tt)*) => { $crate::logx::log("ERROR", &format!($($a)*)) } }
