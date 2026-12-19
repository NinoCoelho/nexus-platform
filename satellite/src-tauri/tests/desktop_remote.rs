// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Away mode: confirmation request sent to the gateway and remote decision (first answer wins).

use nexus_satellite_lib::config::{MemoryStore, Settings};
use nexus_satellite_lib::core::{ConfirmView, Core, Decision};
use nexus_satellite_lib::policy::ConfirmReason;
use serde_json::{json, Value};
use std::time::Duration;
use tokio::sync::mpsc;

fn view(id: &str) -> ConfirmView {
    ConfirmView {
        id: id.into(),
        call_id: format!("call-{id}"),
        tool: "desktop_act".into(),
        command: "key enter".into(),
        destination: "este computador".into(),
        cwd: None,
        reason: ConfirmReason::LocalStrict,
        can_trust: true,
        created_at: "2026-01-01T00:00:00Z".into(),
        queued_offline: false,
    }
}

fn rig() -> (std::sync::Arc<Core>, mpsc::UnboundedReceiver<String>, tempfile::TempDir) {
    let dir = tempfile::tempdir().unwrap();
    let core = Core::new(dir.path().join("data"), Settings::default(), Box::new(MemoryStore::default()), true);
    let (tx, rx) = mpsc::unbounded_channel();
    core.set_out(Some(tx));
    (core, rx, dir)
}

async fn frame(rx: &mut mpsc::UnboundedReceiver<String>, kind: &str) -> Value {
    loop {
        let raw = tokio::time::timeout(Duration::from_secs(5), rx.recv()).await.expect("frame").expect("canal");
        let v: Value = serde_json::from_str(&raw).unwrap();
        if v["type"] == kind {
            return v;
        }
    }
}

fn body(v: &Value) -> &Value {
    v.get("body").unwrap_or(v)
}

#[tokio::test]
async fn remote_approval_resolves_the_local_confirm_and_closes_the_request() {
    let (core, mut rx, _d) = rig();
    let cancel = core.register_cancel("call-a1");
    let c2 = core.clone();
    let h = tokio::spawn(async move {
        c2.confirm_with_remote(view("a1"), cancel, Some(json!({"summary": "key enter", "bot": {"id": "main", "name": "Main"}, "app": "BBEdit", "destructive": true})))
            .await
    });
    let sent = frame(&mut rx, "confirm_remote").await;
    let b = body(&sent);
    assert_eq!(b["id"], "a1");
    assert_eq!(b["tool"], "desktop_act");
    assert_eq!(b["app"], "BBEdit");
    assert!(b["expires_at"].as_str().is_some());

    assert!(!core.resolve_remote("desconhecido", true), "an id we did not send is ignored");
    assert!(core.resolve_remote("a1", true));
    assert_eq!(h.await.unwrap(), Decision::Approve);
    let done = frame(&mut rx, "confirm_remote_done").await;
    assert_eq!(body(&done)["outcome"], "remote_approved");
    assert!(!core.resolve_remote("a1", true), "a repeated decision does not count");
}

#[tokio::test]
async fn remote_deny_and_local_answer_each_close_with_their_outcome() {
    let (core, mut rx, _d) = rig();
    let cancel = core.register_cancel("call-b1");
    let c2 = core.clone();
    let h = tokio::spawn(async move { c2.confirm_with_remote(view("b1"), cancel, Some(json!({"summary": "x"}))).await });
    frame(&mut rx, "confirm_remote").await;
    assert!(core.resolve_remote("b1", false));
    assert_eq!(h.await.unwrap(), Decision::Deny);
    assert_eq!(body(&frame(&mut rx, "confirm_remote_done").await)["outcome"], "remote_denied");

    let cancel = core.register_cancel("call-b2");
    let c3 = core.clone();
    let h = tokio::spawn(async move { c3.confirm_with_remote(view("b2"), cancel, Some(json!({"summary": "x"}))).await });
    frame(&mut rx, "confirm_remote").await;
    assert!(core.resolve_confirm("b2", Decision::Approve), "o Mac responde primeiro");
    assert_eq!(h.await.unwrap(), Decision::Approve);
    assert_eq!(body(&frame(&mut rx, "confirm_remote_done").await)["outcome"], "local_approved");
    assert!(!core.resolve_remote("b2", true), "a resposta remota chegou tarde: ignorada");
}

#[tokio::test]
async fn without_remote_payload_nothing_is_sent_to_the_gateway() {
    let (core, mut rx, _d) = rig();
    let cancel = core.register_cancel("call-c1");
    let c2 = core.clone();
    let h = tokio::spawn(async move { c2.confirm(view("c1"), cancel).await });
    tokio::time::sleep(Duration::from_millis(150)).await;
    assert!(core.resolve_confirm("c1", Decision::Deny));
    assert_eq!(h.await.unwrap(), Decision::Deny);
    while let Ok(raw) = rx.try_recv() {
        let v: Value = serde_json::from_str(&raw).unwrap();
        assert_ne!(v["type"], "confirm_remote");
        assert_ne!(v["type"], "confirm_remote_done");
    }
}
