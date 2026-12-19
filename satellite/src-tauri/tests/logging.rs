// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Secrets never reach the log file (separate process: `logx` is global).

#[test]
fn log_file_never_contains_secrets() {
    let dir = tempfile::tempdir().unwrap();
    nexus_satellite_lib::logx::init(dir.path());
    nexus_satellite_lib::redact::register_secret("S3nh4-Super-Secreta");
    nexus_satellite_lib::info!("preenchendo login: password=hunter2hunter2 e {}", "S3nh4-Super-Secreta");
    nexus_satellite_lib::info!("curl -H 'Authorization: Bearer abcdef0123456789xyz' https://x");
    nexus_satellite_lib::warn!("{{\"password\":\"outra-senha-123\",\"user\":\"ana\"}}");
    let log = std::fs::read_to_string(dir.path().join("satellite.log")).unwrap();
    for s in ["hunter2hunter2", "S3nh4-Super-Secreta", "abcdef0123456789xyz", "outra-senha-123"] {
        assert!(!log.contains(s), "vazou {s}: {log}");
    }
    assert!(log.contains("ana"), "non-sensitive text must remain");
}
