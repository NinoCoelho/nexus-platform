// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Real browser/CDP: headless Chrome with a dedicated profile + local page.
//! Skipped if Chrome is not installed (or NEXUS_SATELLITE_SKIP_INTEGRATION=1).

use nexus_satellite_lib::config::{MemoryStore, Settings};
use nexus_satellite_lib::core::Core;
use nexus_satellite_lib::dispatch::{self, Origin};
use nexus_satellite_lib::protocol::ToolCall;
use nexus_satellite_lib::tools::{browser, Ctx, Progress};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::TcpListener;
use tokio::sync::mpsc;

const PAGE: &str = "<!doctype html><html><head><title>Página de teste</title></head><body>\
<h1>Olá Nexus</h1><a href='/dois'>ir para dois</a>\
<form onsubmit='return false'><input id='u' name='user' type='text'><input id='p' name='pass' type='password'>\
<button id='b' type='button' onclick=\"document.title='clicado'\">Enviar</button></form></body></html>";

fn serve_page() -> u16 {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || {
        for s in l.incoming().flatten() {
            let mut s = s;
            let mut buf = [0u8; 2048];
            let _ = s.read(&mut buf);
            let body = PAGE.as_bytes();
            let head = format!("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
            let _ = s.write_all(head.as_bytes());
            let _ = s.write_all(body);
        }
    });
    port
}

async fn run_tool(core: &std::sync::Arc<Core>, rx: &mut mpsc::UnboundedReceiver<String>, id: &str, args: Value) -> Value {
    let c = ToolCall::from_value(&json!({"call_id": id, "tool": "browser", "args": args, "timeout_ms": 60000, "mutable": true})).unwrap();
    dispatch::handle(core.clone(), c, Origin::Live).await;
    while let Some(f) = rx.recv().await {
        let v: Value = serde_json::from_str(&f).unwrap();
        if v["type"] == "tool_result" {
            return v;
        }
    }
    unreachable!()
}

#[tokio::test(flavor = "multi_thread")]
async fn navigate_read_click_type_and_fill_login_on_dedicated_profile() {
    if std::env::var_os("NEXUS_SATELLITE_SKIP_INTEGRATION").is_some() || browser::find_chrome("").is_none() {
        eprintln!("SKIP: Chrome not found");
        return;
    }
    std::env::set_var("NEXUS_SATELLITE_CHROME_HEADLESS", "1");
    let dir = tempfile::tempdir().unwrap();
    let settings = Settings { confirm_live_mutable: false, ..Settings::default() };
    let core = Core::new(dir.path().join("data"), settings, Box::new(MemoryStore::default()), true);
    core.set_server_info(None, Some(vec!["browser".into()]));
    let (tx, mut rx) = mpsc::unbounded_channel();
    core.set_out(Some(tx));
    let port = serve_page();
    let url = format!("http://127.0.0.1:{port}/");

    let r = run_tool(&core, &mut rx, "b1", json!({"action": "navigate", "url": url})).await;
    assert_eq!(r["ok"], true, "{r}");
    assert_eq!(r["result"]["title"], "Página de teste");

    let r = run_tool(&core, &mut rx, "b2", json!({"action": "read"})).await;
    assert!(r["result"]["text"].as_str().unwrap().contains("Olá Nexus"), "{r}");
    assert!(r["result"]["links"].as_array().unwrap().iter().any(|l| l["text"] == "ir para dois"));

    let r = run_tool(&core, &mut rx, "b3", json!({"action": "type", "selector": "#u", "text": "ana"})).await;
    assert_eq!(r["ok"], true, "{r}");
    let r = run_tool(&core, &mut rx, "b4", json!({"action": "click", "text": "enviar"})).await;
    assert_eq!(r["ok"], true, "{r}");
    assert_eq!(r["result"]["page"]["title"], "clicado");

    // mismatched domain is refused; the exact one fills username and password
    let ctx = Ctx {
        core: core.clone(),
        call: ToolCall::from_value(&json!({"call_id": "b5", "tool": "browser", "args": {}})).unwrap(),
        cancel: core.register_cancel("b5"),
        progress: Progress::new(core.clone(), "b5"),
    };
    let denied = browser::fill_login(&ctx, "outro-site.com", "x", "y").await.unwrap_err();
    assert_eq!(denied.code, "credential_denied");
    let ok = browser::fill_login(&ctx, "127.0.0.1", "ana@exemplo.com", "s3nha-teste").await.unwrap();
    assert_eq!(ok["filled"], json!(["username", "password"]));
    assert!(!ok.to_string().contains("s3nha-teste"), "the result must not echo the secret");
    let cdp = browser::session(&ctx).await.unwrap();
    assert_eq!(cdp.eval("document.getElementById('p').value").await.unwrap(), "s3nha-teste");
    assert_eq!(cdp.eval("document.getElementById('u').value").await.unwrap(), "ana@exemplo.com");

    // actions outside the subset fail loudly; the profile is the dedicated one inside the data directory
    let r = run_tool(&core, &mut rx, "b6", json!({"action": "screenshot"})).await;
    assert_eq!(r["ok"], false);
    assert!(dir.path().join("data/chrome-profile").is_dir());
    browser::close().await;
}
