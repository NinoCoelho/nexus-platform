// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Point & Chat hit-test. Pure geometry plus a window snapshot (`xcap`).
//! Coordinates are in `enigo` space (points on macOS, physical pixels on Windows), the same
//! space `xcap` uses for windows.

use serde::Serialize;

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && py >= self.y && px < self.x + self.w && py < self.y + self.h
    }
}

#[derive(Clone, Debug, Default, Serialize)]
pub struct Target {
    pub kind: &'static str,
    /// OS window id (windows only); lets the capture grab the window itself even when others cover it.
    pub id: u32,
    /// Accessibility role (`AXButton`…); empty for windows.
    pub role: String,
    pub app: String,
    pub title: String,
    /// Text of the element (title/value) for the chat context; empty for windows.
    pub text: String,
    pub pid: u32,
    pub rect: Rect,
}

impl Target {
    pub fn label(&self) -> String {
        if self.kind == "element" {
            return self.title.clone();
        }
        match (self.app.is_empty(), self.title.is_empty()) {
            (false, false) => format!("{} — {}", self.app, self.title),
            (false, true) => self.app.clone(),
            (true, false) => self.title.clone(),
            _ => String::new(),
        }
    }
}

/// `targets` must be ordered front to back: the first one containing the point wins.
pub fn pick(targets: &[Target], x: i32, y: i32) -> Option<&Target> {
    targets.iter().find(|t| t.rect.contains(x, y))
}

/// Selectable levels under (x, y) inside `win`: most specific element first, the window last.
/// Without Accessibility permission (or off macOS) it is just `[window]`.
pub fn chain_at(win: &Target, x: i32, y: i32) -> Vec<Target> {
    #[cfg(target_os = "macos")]
    let raw = super::ax::elements_at(win, x, y);
    #[cfg(not(target_os = "macos"))]
    let raw: Vec<Target> = Vec::new();
    build_chain(raw, win)
}

/// Cleans a raw leaf→root element list: drops empty/duplicate rectangles and anything that is the
/// window itself, then appends the window as the last (widest) level.
pub fn build_chain(raw: Vec<Target>, win: &Target) -> Vec<Target> {
    let mut out: Vec<Target> = Vec::new();
    for e in raw {
        if e.rect.w <= 0 || e.rect.h <= 0 || e.rect == win.rect {
            continue;
        }
        if out.last().is_some_and(|p| p.rect == e.rect) {
            continue;
        }
        out.push(e);
    }
    out.push(win.clone());
    out
}

/// Everything the chat needs to know about a selection.
#[derive(Clone, Debug, Serialize)]
pub struct PointCtx {
    pub target: Target,
    /// The window that contains it (same as `target` for a window selection).
    pub window: Target,
    /// Broader levels above the target, nearest first (`["scroll area", "Mail — Inbox"]`).
    pub path: Vec<String>,
    pub pointer: (i32, i32),
    /// Text found inside the selection (accessibility subtree), capped.
    pub text: String,
}

/// Text inside the selected level (macOS accessibility subtree); empty elsewhere.
pub fn subtree_text(win: &Target, x: i32, y: i32, chosen: &Target) -> String {
    #[cfg(target_os = "macos")]
    {
        super::ax::text_for(win, x, y, chosen)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (win, x, y, chosen);
        String::new()
    }
}

/// Visible windows, front to back, without our own (overlay, chat, HUD) and without slivers.
#[cfg(any(target_os = "macos", target_os = "windows"))]
pub fn list_windows() -> Vec<Target> {
    let me = std::process::id();
    let mut all: Vec<xcap::Window> = xcap::Window::all().unwrap_or_default();
    // xcap returns front to back already; `z` (higher = in front) is only used to break ties stably.
    all.sort_by_key(|w| std::cmp::Reverse(w.z().unwrap_or(0)));
    // Only normal app windows (layer 0): menu bar, Dock and full-screen utility overlays are out.
    #[cfg(target_os = "macos")]
    let layers = super::cg::window_layers();
    all.into_iter()
        .filter(|w| w.pid().unwrap_or(0) != me)
        .filter(|w| {
            #[cfg(target_os = "macos")]
            {
                w.id().ok().and_then(|id| layers.get(&id).copied()).unwrap_or(0) == 0
            }
            #[cfg(not(target_os = "macos"))]
            {
                let _ = w;
                true
            }
        })
        .filter(|w| !w.is_minimized().unwrap_or(false))
        .filter(|w| w.width().unwrap_or(0) >= 40 && w.height().unwrap_or(0) >= 40)
        .map(|w| Target {
            kind: "window",
            id: w.id().unwrap_or(0),
            role: String::new(),
            pid: w.pid().unwrap_or(0),
            text: String::new(),
            app: w.app_name().unwrap_or_default(),
            title: crate::redact::redact(&w.title().unwrap_or_default()),
            rect: Rect {
                x: w.x().unwrap_or(0),
                y: w.y().unwrap_or(0),
                w: w.width().unwrap_or(0) as i32,
                h: w.height().unwrap_or(0) as i32,
            },
        })
        .collect()
}

#[cfg(not(any(target_os = "macos", target_os = "windows")))]
pub fn list_windows() -> Vec<Target> {
    Vec::new()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(app: &str, x: i32, y: i32, w: i32, h: i32) -> Target {
        Target { kind: "window", app: app.into(), pid: 1, rect: Rect { x, y, w, h }, ..Default::default() }
    }

    fn el(x: i32, y: i32, w: i32, h: i32) -> Target {
        Target { kind: "element", ..t("a", x, y, w, h) }
    }

    #[test]
    fn chain_drops_empty_and_duplicate_levels_and_ends_with_window() {
        let win = t("app", 0, 0, 800, 600);
        let raw = vec![el(10, 10, 50, 20), el(10, 10, 50, 20), el(0, 0, 0, 0), el(5, 5, 300, 200), el(0, 0, 800, 600)];
        let c = build_chain(raw, &win);
        let rects: Vec<_> = c.iter().map(|t| (t.rect.w, t.kind)).collect();
        assert_eq!(rects, vec![(50, "element"), (300, "element"), (800, "window")]);
    }

    #[test]
    fn chain_without_elements_is_just_the_window() {
        let win = t("app", 0, 0, 10, 10);
        assert_eq!(build_chain(vec![], &win).len(), 1);
    }

    #[test]
    fn frontmost_window_wins_on_overlap() {
        let v = vec![t("front", 100, 100, 200, 200), t("back", 0, 0, 1000, 1000)];
        assert_eq!(pick(&v, 150, 150).unwrap().app, "front");
        assert_eq!(pick(&v, 500, 500).unwrap().app, "back");
        assert!(pick(&v, 2000, 2000).is_none());
    }

    #[test]
    fn rect_edges_are_half_open() {
        let r = Rect { x: 10, y: 10, w: 10, h: 10 };
        assert!(r.contains(10, 10) && r.contains(19, 19));
        assert!(!r.contains(20, 10) && !r.contains(9, 10));
    }

    #[test]
    fn label_joins_app_and_title() {
        let mut x = t("Safari", 0, 0, 1, 1);
        assert_eq!(x.label(), "Safari");
        x.title = "Inbox".into();
        assert_eq!(x.label(), "Safari — Inbox");
    }
}
