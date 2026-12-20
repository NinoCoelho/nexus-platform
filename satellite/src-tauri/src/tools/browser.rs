// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Minimal browser via CDP: Chrome with a DEDICATED profile (never the personal profile),
//! debug port only on 127.0.0.1 and a random port.
//!
//! Actions: status, navigate, read, click, type, close. The rest of the
//! nexus browser action set returns an explicit error (never a silent no-op).

use super::{str_arg, Ctx, ToolError, ToolResult};
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::{mpsc, oneshot};
use tokio_tungstenite::tungstenite::Message;

type Pending = Arc<Mutex<HashMap<u64, oneshot::Sender<Value>>>>;

pub struct Cdp {
    tx: mpsc::UnboundedSender<String>,
    pending: Pending,
    next: AtomicU64,
}

impl Cdp {
    pub async fn connect(ws_url: &str) -> Result<Cdp, String> {
        let (ws, _) = tokio_tungstenite::connect_async(ws_url).await.map_err(|e| format!("CDP: {e}"))?;
        let (mut sink, mut stream) = ws.split();
        let (tx, mut rx) = mpsc::unbounded_channel::<String>();
        let pending: Pending = Arc::new(Mutex::new(HashMap::new()));
        tokio::spawn(async move {
            while let Some(m) = rx.recv().await {
                if sink.send(Message::Text(m.into())).await.is_err() {
                    break;
                }
            }
        });
        let p2 = pending.clone();
        tokio::spawn(async move {
            while let Some(Ok(msg)) = stream.next().await {
                if let Message::Text(t) = msg {
                    if let Ok(v) = serde_json::from_str::<Value>(t.as_str()) {
                        if let Some(id) = v.get("id").and_then(Value::as_u64) {
                            if let Some(s) = p2.lock().ok().and_then(|mut g| g.remove(&id)) {
                                let _ = s.send(v);
                            }
                        }
                    }
                }
            }
            // connection dropped: release whoever was waiting
            if let Ok(mut g) = p2.lock() {
                g.clear();
            }
        });
        Ok(Cdp { tx, pending, next: AtomicU64::new(1) })
    }

    pub fn alive(&self) -> bool {
        !self.tx.is_closed()
    }

    pub async fn call(&self, method: &str, params: Value) -> Result<Value, String> {
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        let (s, r) = oneshot::channel();
        self.pending.lock().map_err(|e| e.to_string())?.insert(id, s);
        self.tx
            .send(json!({"id": id, "method": method, "params": params}).to_string())
            .map_err(|_| "CDP desconectado".to_string())?;
        let v = tokio::time::timeout(Duration::from_secs(30), r)
            .await
            .map_err(|_| format!("CDP: {method} expirou"))?
            .map_err(|_| "CDP desconectado".to_string())?;
        if let Some(e) = v.get("error") {
            return Err(format!("CDP {method}: {}", e.get("message").and_then(Value::as_str).unwrap_or("erro")));
        }
        Ok(v.get("result").cloned().unwrap_or(Value::Null))
    }

    /// Evaluates JS in the page and returns the value (by value).
    pub async fn eval(&self, expr: &str) -> Result<Value, String> {
        let r = self
            .call("Runtime.evaluate", json!({"expression": expr, "returnByValue": true, "awaitPromise": true}))
            .await?;
        if let Some(ex) = r.get("exceptionDetails") {
            return Err(format!("page error: {}", ex.get("text").and_then(Value::as_str).unwrap_or("exception")));
        }
        Ok(r.pointer("/result/value").cloned().unwrap_or(Value::Null))
    }
}

struct Chrome {
    child: tokio::process::Child,
    port: u16,
    cdp: Arc<Cdp>,
}

fn slot() -> &'static tokio::sync::Mutex<Option<Chrome>> {
    static S: std::sync::OnceLock<tokio::sync::Mutex<Option<Chrome>>> = std::sync::OnceLock::new();
    S.get_or_init(|| tokio::sync::Mutex::new(None))
}

pub fn find_chrome(configured: &str) -> Option<String> {
    if !configured.is_empty() && std::path::Path::new(configured).exists() {
        return Some(configured.to_string());
    }
    [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
    ]
    .iter()
    .find(|p| std::path::Path::new(p).exists())
    .map(|s| s.to_string())
}

async fn page_ws(port: u16) -> Result<String, String> {
    let client = reqwest::Client::new();
    for _ in 0..50 {
        if let Ok(r) = client.get(format!("http://127.0.0.1:{port}/json/list")).send().await {
            if let Ok(list) = r.json::<Vec<Value>>().await {
                if let Some(ws) = list
                    .iter()
                    .find(|t| t.get("type").and_then(Value::as_str) == Some("page"))
                    .and_then(|t| t.get("webSocketDebuggerUrl").and_then(Value::as_str))
                {
                    return Ok(ws.to_string());
                }
            }
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    Err("Chrome did not respond on the debug port".into())
}

async fn launch(ctx: &Ctx) -> Result<Chrome, ToolError> {
    let bin = find_chrome(&ctx.core.settings().chrome_path)
        .ok_or_else(|| ToolError::failed("Chrome not found: install it or set the path in Settings"))?;
    let port = {
        let l = std::net::TcpListener::bind("127.0.0.1:0").map_err(|e| ToolError::failed(e.to_string()))?;
        l.local_addr().map_err(|e| ToolError::failed(e.to_string()))?.port()
    };
    let profile = ctx.core.data_dir.join("chrome-profile");
    let mut cmd = tokio::process::Command::new(bin);
    cmd.arg(format!("--remote-debugging-port={port}"))
        .arg("--remote-debugging-address=127.0.0.1")
        // Only the CDP endpoint's own origin (the native client sends no Origin header; a wildcard would let any web page drive the persistent profile).
        .arg(format!("--remote-allow-origins=http://127.0.0.1:{port},http://localhost:{port}"))
        .arg(format!("--user-data-dir={}", profile.display()))
        .args(["--no-first-run", "--no-default-browser-check", "about:blank"]);
    if std::env::var_os("NEXUS_SATELLITE_CHROME_HEADLESS").is_some() {
        cmd.arg("--headless=new");
    }
    cmd.stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .kill_on_drop(true);
    let child = cmd.spawn().map_err(|e| ToolError::failed(format!("falha ao abrir o Chrome: {e}")))?;
    let ws = page_ws(port).await.map_err(ToolError::failed)?;
    let cdp = Cdp::connect(&ws).await.map_err(ToolError::failed)?;
    let _ = cdp.call("Page.enable", json!({})).await;
    Ok(Chrome { child, port, cdp: Arc::new(cdp) })
}

/// Garante um Chrome vivo e devolve o cliente CDP da aba ativa.
pub async fn session(ctx: &Ctx) -> Result<Arc<Cdp>, ToolError> {
    let mut g = slot().lock().await;
    if let Some(ch) = g.as_mut() {
        let running = matches!(ch.child.try_wait(), Ok(None));
        if running && ch.cdp.alive() {
            return Ok(ch.cdp.clone());
        }
        if running {
            // aba fechada: reabre no mesmo Chrome
            if let Ok(ws) = page_ws(ch.port).await {
                if let Ok(c) = Cdp::connect(&ws).await {
                    ch.cdp = Arc::new(c);
                    return Ok(ch.cdp.clone());
                }
            }
        }
        *g = None;
    }
    let ch = launch(ctx).await?;
    let cdp = ch.cdp.clone();
    *g = Some(ch);
    Ok(cdp)
}

pub async fn close() {
    if let Some(mut ch) = slot().lock().await.take() {
        let _ = ch.child.kill().await;
    }
}

pub fn host_of(url_or_host: &str) -> String {
    let t = url_or_host.trim();
    let with = if t.contains("://") { t.to_string() } else { format!("https://{t}") };
    url::Url::parse(&with)
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_ascii_lowercase()))
        .unwrap_or_else(|| t.to_ascii_lowercase())
}

fn js_str(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())
}

async fn page_info(cdp: &Cdp) -> Value {
    cdp.eval("({url: location.href, title: document.title})").await.unwrap_or(Value::Null)
}

pub async fn run(ctx: &Ctx) -> ToolResult {
    let a = &ctx.call.args;
    let action = str_arg(a, "action").unwrap_or("read");
    if action == "close" {
        close().await;
        return Ok(json!({"closed": true}));
    }
    let cdp = session(ctx).await?;
    let mut cancel = ctx.cancel.clone();
    let work = async {
        match action {
            "status" => Ok(page_info(&cdp).await),
            "navigate" | "open" | "goto" => {
                let url = str_arg(a, "url").ok_or_else(|| ToolError::bad_args("'url' is required"))?;
                let parsed = url::Url::parse(url).map_err(|e| ToolError::bad_args(format!("url: {e}")))?;
                if !matches!(parsed.scheme(), "http" | "https") {
                    return Err(ToolError::bad_args("only http/https"));
                }
                cdp.call("Page.navigate", json!({"url": url})).await.map_err(ToolError::failed)?;
                for _ in 0..80 {
                    tokio::time::sleep(Duration::from_millis(250)).await;
                    if cdp.eval("document.readyState").await.ok().as_ref().and_then(Value::as_str) == Some("complete") {
                        break;
                    }
                }
                Ok(page_info(&cdp).await)
            }
            "read" | "snapshot" | "text" => {
                let max = a.get("max_chars").and_then(Value::as_u64).unwrap_or(12000).min(100_000);
                let js = format!(
                    "(()=>{{const t=(document.body?document.body.innerText:'');\
                     const links=[...document.querySelectorAll('a[href]')].slice(0,40).map(a=>({{text:(a.innerText||'').trim().slice(0,80),href:a.href}}));\
                     const inputs=[...document.querySelectorAll('input,textarea,select,button')].slice(0,40).map(e=>({{tag:e.tagName.toLowerCase(),type:e.type||'',name:e.name||e.id||'',text:(e.innerText||e.placeholder||'').slice(0,60)}}));\
                     return {{url:location.href,title:document.title,text:t.slice(0,{max}),truncated:t.length>{max},links,inputs}}}})()"
                );
                cdp.eval(&js).await.map_err(ToolError::failed)
            }
            "click" => {
                let js = if let Some(sel) = str_arg(a, "selector") {
                    format!("(()=>{{const e=document.querySelector({});if(!e)return false;e.scrollIntoView({{block:'center'}});e.click();return true}})()", js_str(sel))
                } else if let Some(t) = str_arg(a, "text") {
                    format!("(()=>{{const t={}.toLowerCase();const e=[...document.querySelectorAll('a,button,[role=button],input[type=submit]')].find(x=>((x.innerText||x.value||'').trim().toLowerCase()).includes(t));if(!e)return false;e.scrollIntoView({{block:'center'}});e.click();return true}})()", js_str(t))
                } else {
                    return Err(ToolError::bad_args("informe 'selector' ou 'text'"));
                };
                let ok = cdp.eval(&js).await.map_err(ToolError::failed)?;
                if ok != Value::Bool(true) {
                    return Err(ToolError::failed("element not found"));
                }
                tokio::time::sleep(Duration::from_millis(500)).await;
                Ok(json!({"clicked": true, "page": page_info(&cdp).await}))
            }
            "type" => {
                let sel = str_arg(a, "selector").ok_or_else(|| ToolError::bad_args("'selector' is required"))?;
                let text = a.get("text").and_then(Value::as_str).ok_or_else(|| ToolError::bad_args("'text' is required"))?;
                let submit = a.get("submit").and_then(Value::as_bool).unwrap_or(false);
                let js = set_value_js(&js_str(sel), &js_str(text), submit);
                let ok = cdp.eval(&js).await.map_err(ToolError::failed)?;
                if ok != Value::Bool(true) {
                    return Err(ToolError::failed("field not found"));
                }
                Ok(json!({"typed": true, "chars": text.chars().count()}))
            }
            other => Err(ToolError::failed(format!(
                "action '{other}' not supported on this satellite (supported: status, navigate, read, click, type, close)"
            ))),
        }
    };
    tokio::select! {
        r = work => r,
        _ = cancel.cancelled() => Err(ToolError::new("cancelled", "cancelled by the user")),
    }
}

/// JS that fills a field firing the events frameworks (React etc.) listen for.
fn set_value_js(sel_json: &str, text_json: &str, submit: bool) -> String {
    format!(
        "(()=>{{const e=document.querySelector({sel_json});if(!e)return false;e.focus();\
         const p=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;\
         const set=Object.getOwnPropertyDescriptor(p,'value').set;set.call(e,{text_json});\
         e.dispatchEvent(new Event('input',{{bubbles:true}}));e.dispatchEvent(new Event('change',{{bubbles:true}}));\
         if({submit}){{const f=e.form;if(f)(f.requestSubmit?f.requestSubmit():f.submit());}}return true}})()"
    )
}

/// Fills the login form of the CURRENT page (host must be exactly `domain`).
/// Secrets only travel over the local CDP websocket; nothing is logged or returned.
pub async fn fill_login(ctx: &Ctx, domain: &str, username: &str, password: &str) -> Result<Value, ToolError> {
    let cdp = session(ctx).await?;
    let page = page_info(&cdp).await;
    let host = host_of(page.get("url").and_then(Value::as_str).unwrap_or(""));
    if host != host_of(domain) {
        return Err(ToolError::new(
            "credential_denied",
            format!("the current page ({host}) is not the authorized domain ({}). Navigate to the site first.", host_of(domain)),
        ));
    }
    let js = format!(
        "(()=>{{const vis=e=>e.offsetParent!==null||e.getClientRects().length>0;\
         const pw=[...document.querySelectorAll('input[type=password]')].find(vis);if(!pw)return 'no_password_field';\
         const root=pw.form||document;\
         const us=[...root.querySelectorAll('input')].filter(i=>vis(i)&&['text','email','tel',''].includes(i.type)&&i!==pw);\
         const u=us.filter(i=>i.compareDocumentPosition(pw)&Node.DOCUMENT_POSITION_FOLLOWING).pop()||us[0];\
         const setv=(e,v)=>{{e.focus();Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,v);\
           e.dispatchEvent(new Event('input',{{bubbles:true}}));e.dispatchEvent(new Event('change',{{bubbles:true}}))}};\
         if(u)setv(u,{});setv(pw,{});return u?'both':'password_only'}})()",
        js_str(username),
        js_str(password)
    );
    let r = cdp.eval(&js).await.map_err(ToolError::failed)?;
    match r.as_str() {
        Some("both") => Ok(json!({"filled": ["username", "password"]})),
        Some("password_only") => Ok(json!({"filled": ["password"]})),
        _ => Err(ToolError::failed("no visible password field on the page")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn host_extraction() {
        assert_eq!(host_of("https://GitHub.com/login?x=1"), "github.com");
        assert_eq!(host_of("github.com"), "github.com");
        assert_eq!(host_of("http://a.b:8080/x"), "a.b");
    }

    #[test]
    fn js_strings_are_escaped() {
        let s = js_str("a\"b\\c</script>\n");
        assert!(s.starts_with('"') && s.contains("\\\"") && s.contains("\\n"));
    }
}
