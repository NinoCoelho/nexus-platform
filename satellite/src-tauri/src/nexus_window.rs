// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Standalone app: the Nexus web interface in its own window (the panel's "expand" button).
//!
//! The page comes from the local server and can show untrusted content, so its label is NOT in
//! `capabilities/default.json`: it has no access to native commands.

use crate::local_gateway::{self, Gateway};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Arc;
use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder};

pub const LABEL: &str = "nexus";
pub const POPUP_PREFIX: &str = "nexus-popup-";
/// Key the web app keeps its session under (`web/src/api.ts`).
const TOKEN_KEY: &str = "nxp_token";
static POPUPS: AtomicU32 = AtomicU32::new(0);

/// Same origin as the local server (scheme, host and port).
fn is_local(url: &Url) -> bool {
    Url::parse(&local_gateway::url()).is_ok_and(|base| base.origin() == url.origin())
}

/// Hands the session over before any script of the page runs, and only to our own origin.
fn session_script(token: &str) -> String {
    let (origin, key, token) = (
        serde_json::json!(local_gateway::url()),
        serde_json::json!(TOKEN_KEY),
        serde_json::json!(token),
    );
    format!("if (location.origin === {origin}) localStorage.setItem({key}, {token});")
}

fn open_in_browser(url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        let _ = std::process::Command::new("/usr/bin/open").arg(url.as_str()).spawn();
    }
}

#[tauri::command]
pub async fn open_nexus_window(app: AppHandle, gw: tauri::State<'_, Arc<Gateway>>) -> Result<(), String> {
    open(&app, &gw).await
}

pub async fn open(app: &AppHandle, gw: &Gateway) -> Result<(), String> {
    open_at(app, gw, None).await
}

/// Opens the window, or brings it forward, on the screen named by the URL fragment.
pub async fn open_at(app: &AppHandle, gw: &Gateway, fragment: Option<&str>) -> Result<(), String> {
    if let Some(w) = app.get_webview_window(LABEL) {
        if let Some(f) = fragment {
            let _ = w.eval(format!("location.hash = {};", serde_json::json!(f)));
        }
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
        crate::panel::hide(app);
        return Ok(());
    }
    let session = gw.local_post("session").await?;
    let token = session["token"].as_str().ok_or("no session")?;
    build(app, token, fragment).map_err(|e| e.to_string())?;
    crate::panel::dock_icon(app, true);
    crate::panel::hide(app);
    Ok(())
}

fn build(app: &AppHandle, token: &str, fragment: Option<&str>) -> tauri::Result<()> {
    let mut url: Url = local_gateway::url().parse().expect("constant URL");
    url.set_fragment(fragment);
    let popup_app = app.clone();
    let w = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::External(url))
        .title("Nexus")
        .inner_size(1280.0, 840.0)
        .min_inner_size(760.0, 520.0)
        .center()
        .initialization_script(session_script(token))
        .on_navigation(|url| {
            // The window only ever shows our server; anything else belongs in the browser.
            let ours = is_local(url) || matches!(url.scheme(), "about" | "blob" | "data");
            if !ours {
                open_in_browser(url);
            }
            ours
        })
        .on_new_window(move |url, features| {
            if !is_local(&url) && url.scheme() != "about" {
                open_in_browser(&url);
                return NewWindowResponse::Deny;
            }
            // Sign-in popups: opened blank, then sent to the provider; they talk back through
            // `window.opener`, so they must be real child windows.
            let label = format!("{POPUP_PREFIX}{}", POPUPS.fetch_add(1, Ordering::Relaxed));
            let blank = WebviewUrl::External("about:blank".parse().expect("constant URL"));
            match WebviewWindowBuilder::new(&popup_app, label, blank)
                .window_features(features)
                .title("Nexus")
                // where the user types a password: always show whose page it is
                .on_page_load(|w, p| {
                    let _ = w.set_title(p.url().host_str().unwrap_or("Nexus"));
                })
                .build()
            {
                Ok(window) => NewWindowResponse::Create { window },
                Err(e) => {
                    crate::warn!("popup could not be created: {e}");
                    NewWindowResponse::Deny
                }
            }
        })
        .on_download(|_, event| {
            if let DownloadEvent::Finished { path: Some(path), success: true, .. } = event {
                let _ = std::process::Command::new("/usr/bin/open").arg("-R").arg(path).spawn();
            }
            true
        })
        .build()?;
    w.set_focus()
}

/// The window is gone: back to a menu-bar app.
pub fn on_destroyed(app: &AppHandle) {
    crate::panel::dock_icon(app, false);
}

/// Closes the window (its session no longer exists); the user reopens it with a new one.
pub fn reset(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(LABEL) {
        let _ = w.destroy();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_local_server_is_ours() {
        let is = |s: &str| is_local(&s.parse().unwrap());
        assert!(is("http://127.0.0.1:18930/#/vault"));
        assert!(!is("http://127.0.0.1:18900/"));
        assert!(!is("https://127.0.0.1:18930/"));
        assert!(!is("http://127.0.0.1.evil.example:18930/"));
        assert!(!is("http://127.0.0.1:18930@evil.example/"));
    }

    #[test]
    fn the_session_is_escaped_and_bound_to_the_origin() {
        let s = session_script("a\"b");
        assert!(s.starts_with("if (location.origin === \"http://127.0.0.1:18930\")"));
        assert!(s.contains("\"a\\\"b\""));
    }

    #[test]
    fn the_page_has_no_native_capabilities() {
        let caps = include_str!("../capabilities/default.json");
        let v: serde_json::Value = serde_json::from_str(caps).unwrap();
        for w in v["windows"].as_array().unwrap() {
            let w = w.as_str().unwrap();
            assert!(w != "*" && !w.starts_with("nexus"), "{w}");
        }
        assert!(v.get("remote").is_none());
    }
}
