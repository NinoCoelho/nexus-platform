//! `desktop_observe`: captura a tela (JPEG reduzido) + janela ativa. SOMENTE LEITURA do desktop
//! (fase 1 do controle de desktop; `desktop_act` vem depois). Implementação própria sobre `xcap`.
//!
//! Privacidade: um screenshot pode conter segredos. A tool NÃO está em `is_read_only_call`, então
//! continua passando pela confirmação/política locais como qualquer tool de risco, e o JPEG nunca
//! é gravado em disco nem em log (só devolvido no resultado).
//!
//! Coordenadas: a imagem devolvida tem `image.width x image.height`; a tela tem
//! `screen.width x screen.height` (pixels lógicos/pontos). `scale` = screen / image, para a fase de
//! ação mapear (x, y) da imagem para a tela.

use super::{Ctx, ToolError, ToolResult};
use serde_json::{json, Value};

/// Maior lado da imagem enviada ao modelo.
const MAX_EDGE: u32 = 1280;
const JPEG_QUALITY: u8 = 70;

pub async fn run(ctx: &Ctx) -> ToolResult {
    let args = ctx.call.args.clone();
    let mut cancel = ctx.cancel.clone();
    let work = tokio::task::spawn_blocking(move || observe(&args));
    tokio::select! {
        r = work => r.map_err(|e| ToolError::failed(e.to_string()))?,
        _ = cancel.cancelled() => Err(ToolError::new("cancelled", "cancelado")),
    }
}

/// Dimensões de saída preservando a proporção, com o maior lado limitado a `max_edge`.
pub fn fit_dims(w: u32, h: u32, max_edge: u32) -> (u32, u32) {
    let long = w.max(h);
    if long <= max_edge || long == 0 {
        return (w.max(1), h.max(1));
    }
    let f = max_edge as f64 / long as f64;
    (((w as f64 * f).round() as u32).max(1), ((h as f64 * f).round() as u32).max(1))
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn observe(args: &Value) -> ToolResult {
    use base64::Engine;
    use image::{imageops::FilterType, DynamicImage};
    use xcap::{Monitor, Window};

    let monitors = Monitor::all().map_err(|e| permission_hint(&e.to_string()))?;
    if monitors.is_empty() {
        return Err(ToolError::new("no_display", "nenhum monitor encontrado"));
    }
    let want = args.get("display").and_then(Value::as_u64);
    let idx = match want {
        Some(i) if (i as usize) < monitors.len() => i as usize,
        Some(i) => return Err(ToolError::bad_args(format!("display {i} não existe (0..{})", monitors.len() - 1))),
        None => monitors.iter().position(|m| m.is_primary().unwrap_or(false)).unwrap_or(0),
    };
    let mon = &monitors[idx];

    let rgba = mon.capture_image().map_err(|e| permission_hint(&e.to_string()))?;
    let (iw, ih) = fit_dims(rgba.width(), rgba.height(), MAX_EDGE);
    let img = DynamicImage::ImageRgba8(rgba);
    let img = if (iw, ih) != (img.width(), img.height()) { img.resize_exact(iw, ih, FilterType::Triangle) } else { img };
    let mut jpeg = Vec::new();
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut jpeg, JPEG_QUALITY)
        .encode_image(&img.to_rgb8())
        .map_err(|e| ToolError::failed(format!("falha ao codificar JPEG: {e}")))?;

    let (sw, sh) = (mon.width().unwrap_or(iw), mon.height().unwrap_or(ih));
    let active = Window::all()
        .ok()
        .and_then(|ws| ws.into_iter().find(|w| w.is_focused().unwrap_or(false) && !w.is_minimized().unwrap_or(false)))
        .map(|w| {
            json!({
                "app": w.app_name().unwrap_or_default(),
                "title": crate::redact::redact(&w.title().unwrap_or_default()),
                "x": w.x().unwrap_or(0), "y": w.y().unwrap_or(0),
                "width": w.width().unwrap_or(0), "height": w.height().unwrap_or(0),
            })
        });

    Ok(json!({
        "display": idx,
        "displays": monitors.len(),
        "image": {
            "mime": "image/jpeg",
            "width": iw, "height": ih,
            "data_b64": base64::engine::general_purpose::STANDARD.encode(&jpeg),
        },
        "screen": {"width": sw, "height": sh, "origin_x": mon.x().unwrap_or(0), "origin_y": mon.y().unwrap_or(0)},
        "scale": {"x": sw as f64 / iw as f64, "y": sh as f64 / ih as f64},
        "active_window": active,
    }))
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
fn observe(_args: &Value) -> ToolResult {
    Err(ToolError::new("unsupported_platform", "desktop_observe só existe no macOS e no Windows"))
}

/// No macOS, sem permissão de Gravação de Tela a captura falha (ou sai vazia). Diz o que fazer.
#[cfg(any(target_os = "macos", target_os = "windows"))]
fn permission_hint(raw: &str) -> ToolError {
    let msg = if cfg!(target_os = "macos") {
        format!("falha ao capturar a tela ({raw}). Libere o Nexus Satélite em Ajustes do Sistema > Privacidade e Segurança > Gravação de Tela")
    } else {
        format!("falha ao capturar a tela ({raw})")
    };
    ToolError::new("capture_failed", msg)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fit_keeps_small_images() {
        assert_eq!(fit_dims(800, 600, 1280), (800, 600));
    }

    #[test]
    fn fit_scales_long_edge_and_keeps_ratio() {
        assert_eq!(fit_dims(2560, 1440, 1280), (1280, 720));
        assert_eq!(fit_dims(1440, 2560, 1280), (720, 1280));
        assert_eq!(fit_dims(3024, 1964, 1280), (1280, 831));
    }

    #[test]
    fn fit_never_returns_zero() {
        assert_eq!(fit_dims(0, 0, 1280), (1, 1));
        assert_eq!(fit_dims(10000, 1, 1280), (1280, 1));
    }
}
