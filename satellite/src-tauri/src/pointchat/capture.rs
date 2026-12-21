// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Point & Chat capture: the selected rectangle of the screen, as a JPEG.
//! The overlay and chat windows are excluded from captures by the OS, so what we get is what
//! the user was pointing at.

use super::hit::{Rect, Target};

const MAX_EDGE: u32 = 1568;
const JPEG_QUALITY: u8 = 80;
/// Small elements get some surrounding context.
const PAD: i32 = 8;

/// Pixel box (x, y, w, h) inside a monitor image for `rect` (in screen units).
/// `scale` = image pixels per screen unit. `None` when the rect does not touch the monitor.
pub fn crop_box(rect: Rect, mon: Rect, img: (u32, u32), scale: f64) -> Option<(u32, u32, u32, u32)> {
    let x0 = (rect.x - PAD).max(mon.x);
    let y0 = (rect.y - PAD).max(mon.y);
    let x1 = (rect.x + rect.w + PAD).min(mon.x + mon.w);
    let y1 = (rect.y + rect.h + PAD).min(mon.y + mon.h);
    if x1 <= x0 || y1 <= y0 {
        return None;
    }
    let px = (((x0 - mon.x) as f64) * scale).round() as u32;
    let py = (((y0 - mon.y) as f64) * scale).round() as u32;
    let pw = (((x1 - x0) as f64) * scale).round() as u32;
    let ph = (((y1 - y0) as f64) * scale).round() as u32;
    let (px, py) = (px.min(img.0.saturating_sub(1)), py.min(img.1.saturating_sub(1)));
    let (pw, ph) = (pw.min(img.0 - px).max(1), ph.min(img.1 - py).max(1));
    Some((px, py, pw, ph))
}

/// Selected window: its own pixels (not what happens to be on top of it). Anything else: the monitor
/// region. Both come back as a JPEG ≤ `MAX_EDGE`.
#[cfg(any(target_os = "macos", target_os = "windows"))]
pub fn capture(t: &Target) -> Result<(Vec<u8>, (u32, u32)), String> {
    use image::{imageops::FilterType, DynamicImage};
    use xcap::{Monitor, Window};

    crate::tools::desktop::ensure_dpi_aware();
    let own = (t.kind == "window" && t.id != 0)
        .then(|| Window::all().ok()?.into_iter().find(|w| w.id().ok() == Some(t.id))?.capture_image().ok())
        .flatten();
    let img = match own {
        Some(rgba) => DynamicImage::ImageRgba8(rgba),
        None => {
            let rect = t.rect;
            let monitors = Monitor::all().map_err(|e| e.to_string())?;
            let (cx, cy) = (rect.x + rect.w / 2, rect.y + rect.h / 2);
            let area = |m: &Monitor| Rect {
                x: m.x().unwrap_or(0),
                y: m.y().unwrap_or(0),
                w: m.width().unwrap_or(0) as i32,
                h: m.height().unwrap_or(0) as i32,
            };
            let mon = monitors.iter().find(|m| area(m).contains(cx, cy)).or_else(|| monitors.first()).ok_or("no_display")?;
            let rgba = mon.capture_image().map_err(|e| e.to_string())?;
            let mrect = area(mon);
            let scale = rgba.width() as f64 / mrect.w.max(1) as f64;
            let (x, y, w, h) = crop_box(rect, mrect, (rgba.width(), rgba.height()), scale).ok_or("rect_off_screen")?;
            DynamicImage::ImageRgba8(rgba).crop_imm(x, y, w, h)
        }
    };
    let (iw, ih) = crate::tools::desktop::fit_dims(img.width(), img.height(), MAX_EDGE);
    let img = if (iw, ih) != (img.width(), img.height()) { img.resize_exact(iw, ih, FilterType::Triangle) } else { img };
    let mut jpeg = Vec::new();
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut jpeg, JPEG_QUALITY)
        .encode_image(&img.to_rgb8())
        .map_err(|e| e.to_string())?;
    Ok((jpeg, (iw, ih)))
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
pub fn capture(_t: &Target) -> Result<(Vec<u8>, (u32, u32)), String> {
    Err("unsupported_platform".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn r(x: i32, y: i32, w: i32, h: i32) -> Rect {
        Rect { x, y, w, h }
    }

    #[test]
    fn crop_scales_to_pixels_and_pads() {
        // 2x Retina monitor at origin (0,0), 1000x600 points = 2000x1200 px
        let b = crop_box(r(100, 50, 200, 100), r(0, 0, 1000, 600), (2000, 1200), 2.0).unwrap();
        assert_eq!(b, (184, 84, 216 * 2, 116 * 2)); // padded by 8 on each side, then x2
    }

    #[test]
    fn crop_is_clamped_to_the_monitor_and_uses_its_origin() {
        // second monitor to the right: origin x=1000
        let b = crop_box(r(1000, 0, 1500, 700), r(1000, 0, 1000, 600), (1000, 600), 1.0).unwrap();
        assert_eq!(b, (0, 0, 1000, 600));
    }

    #[test]
    fn rect_outside_the_monitor_is_none() {
        assert!(crop_box(r(5000, 5000, 10, 10), r(0, 0, 100, 100), (100, 100), 1.0).is_none());
    }
}
