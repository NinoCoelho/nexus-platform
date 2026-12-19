// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! HUD do controle de desktop: uma barra sempre-visível enquanto há sessão ativa, com botão
//! Parar. É EXCLUÍDA das capturas de tela (o modelo não enxerga a própria barra) e o atalho
//! global `Ctrl+Alt+Shift+Esc` faz o mesmo que o botão.
//!
//! Por que não "duplo Esc": registrar Esc globalmente roubaria a tecla de todos os apps e
//! brigaria com o `key escape` do próprio agente.

use crate::core::{Core, UiEvent};
use crate::tools::desktop;
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const LABEL: &str = "hud";
const W: f64 = 540.0;
const H: f64 = 42.0;

/// Para tudo agora: trava as ações, encerra a sessão e atualiza bandeja/HUD.
pub fn stop(app: &AppHandle, core: &Arc<Core>) {
    crate::info!("desktop: parada pedida pelo usuário");
    desktop::halt();
    core.emit(UiEvent::Status);
    sync(app);
}

pub fn resume(app: &AppHandle, core: &Arc<Core>) {
    desktop::resume();
    core.emit(UiEvent::Status);
    sync(app);
}

/// Cria/fecha a barra conforme o estado da sessão.
pub fn sync(app: &AppHandle) {
    let want = desktop::session_active() && !desktop::is_halted();
    match (want, app.get_webview_window(LABEL)) {
        (true, None) => create(app),
        (false, Some(w)) => {
            // destroy, não close: não depende de nenhum tratador de CloseRequested.
            let _ = w.destroy();
        }
        _ => {}
    }
}

/// Vigia o relógio da sessão (expira sozinha) e mantém a barra em dia.
pub fn watch(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_millis(500)).await;
            sync(&app);
            // Modo ausente expira sozinho: avisa o gateway quando o estado muda.
            if let Some(core) = app.try_state::<std::sync::Arc<crate::core::Core>>() {
                core.sync_away(false);
            }
        }
    });
}

fn create(app: &AppHandle) {
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| ((m.size().width as f64 / m.scale_factor()) - W) / 2.0)
        .unwrap_or(100.0)
        .max(0.0);
    let built = WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("hud.html".into()))
        .title("Nexus")
        .inner_size(W, H)
        .position(x, 6.0)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        // A barra nunca tem foco: sem isto o 1º clique (que só ativaria o app) é engolido e o
        // botão Parar parece morto.
        .accept_first_mouse(true)
        .shadow(true)
        .visible_on_all_workspaces(true)
        .build();
    match built {
        Ok(win) => {
            // Fora de qualquer captura: sem isso o modelo veria (e poderia clicar) a própria barra.
            let w2 = win.clone();
            let _ = app.run_on_main_thread(move || exclude_from_capture(&w2));
        }
        Err(e) => crate::warn!("HUD do desktop não pôde ser criado: {e}"),
    }
}

#[cfg(target_os = "macos")]
pub(crate) fn exclude_from_capture(win: &WebviewWindow) {
    use objc2_app_kit::{NSWindow, NSWindowSharingType};
    if let Ok(p) = win.ns_window() {
        // SAFETY: ponteiro NSWindow válido, e estamos na main thread (run_on_main_thread).
        unsafe { (*(p as *const NSWindow)).setSharingType(NSWindowSharingType::None) };
    }
}

#[cfg(target_os = "windows")]
pub(crate) fn exclude_from_capture(win: &WebviewWindow) {
    const WDA_EXCLUDEFROMCAPTURE: u32 = 0x11;
    if let Ok(h) = win.hwnd() {
        // SAFETY: HWND válido pertencente a esta janela.
        unsafe {
            windows_sys::Win32::UI::WindowsAndMessaging::SetWindowDisplayAffinity(h.0 as _, WDA_EXCLUDEFROMCAPTURE);
        }
    }
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn exclude_from_capture(_win: &WebviewWindow) {}
