// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! macOS Accessibility (AX) hit-test: UI elements under a point, restricted to ONE app (so our
//! own overlay is never hit). Raw FFI on purpose: a handful of calls, no extra crate.
//! Coordinates: global points, top-left origin — the same space as `xcap` windows.

use super::hit::{Rect, Target};
use std::ffi::{c_char, c_void, CString};

type Cf = *const c_void;

#[link(name = "ApplicationServices", kind = "framework")]
extern "C" {
    fn AXUIElementCreateApplication(pid: i32) -> Cf;
    fn AXUIElementCopyElementAtPosition(app: Cf, x: f32, y: f32, out: *mut Cf) -> i32;
    fn AXUIElementCopyAttributeValue(el: Cf, attr: Cf, out: *mut Cf) -> i32;
    fn AXUIElementSetMessagingTimeout(el: Cf, secs: f32) -> i32;
    fn AXValueGetValue(v: Cf, ty: u32, out: *mut c_void) -> bool;
    fn AXIsProcessTrusted() -> bool;
}
#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: Cf);
    fn CFRetain(cf: Cf) -> Cf;
    fn CFArrayGetCount(a: Cf) -> isize;
    fn CFArrayGetValueAtIndex(a: Cf, i: isize) -> Cf;
    fn CFArrayGetTypeID() -> usize;
    fn CFStringCreateWithCString(alloc: Cf, s: *const c_char, enc: u32) -> Cf;
    fn CFStringGetCString(s: Cf, buf: *mut c_char, len: isize, enc: u32) -> bool;
    fn CFGetTypeID(cf: Cf) -> usize;
    fn CFStringGetTypeID() -> usize;
}

const UTF8: u32 = 0x0800_0100;
const AX_POINT: u32 = 1;
const AX_SIZE: u32 = 2;
const MAX_DEPTH: usize = 14;
const TEXT_MAX: usize = 400;
const TREE_DEPTH: usize = 8;
const TREE_NODES: usize = 400;
const TREE_CHARS: usize = 4000;
const TREE_BUDGET: std::time::Duration = std::time::Duration::from_millis(1500);

/// Owned CF object, released on drop.
struct Owned(Cf);
impl Drop for Owned {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: we own one retain count of this object.
            unsafe { CFRelease(self.0) }
        }
    }
}

fn cfstr(s: &str) -> Option<Owned> {
    let c = CString::new(s).ok()?;
    // SAFETY: valid NUL-terminated string; null allocator = default.
    let p = unsafe { CFStringCreateWithCString(std::ptr::null(), c.as_ptr(), UTF8) };
    (!p.is_null()).then_some(Owned(p))
}

fn attr(el: &Owned, name: &str) -> Option<Owned> {
    let key = cfstr(name)?;
    let mut out: Cf = std::ptr::null();
    // SAFETY: valid element + key; `out` receives an owned (+1) object on success.
    let err = unsafe { AXUIElementCopyAttributeValue(el.0, key.0, &mut out) };
    (err == 0 && !out.is_null()).then_some(Owned(out))
}

fn as_string(v: &Owned) -> Option<String> {
    // SAFETY: type is checked before treating it as a CFString.
    unsafe {
        if CFGetTypeID(v.0) != CFStringGetTypeID() {
            return None;
        }
        let mut buf = vec![0 as c_char; 2048];
        if !CFStringGetCString(v.0, buf.as_mut_ptr(), buf.len() as isize, UTF8) {
            return None;
        }
        Some(std::ffi::CStr::from_ptr(buf.as_ptr()).to_string_lossy().into_owned())
    }
}

fn attr_string(el: &Owned, name: &str) -> String {
    attr(el, name).and_then(|v| as_string(&v)).unwrap_or_default()
}

fn rect_of(el: &Owned) -> Option<Rect> {
    let pos = attr(el, "AXPosition")?;
    let size = attr(el, "AXSize")?;
    let (mut p, mut s) = ([0f64; 2], [0f64; 2]);
    // SAFETY: AXValue of CGPoint/CGSize = two f64 each.
    let ok = unsafe {
        AXValueGetValue(pos.0, AX_POINT, p.as_mut_ptr() as *mut c_void)
            && AXValueGetValue(size.0, AX_SIZE, s.as_mut_ptr() as *mut c_void)
    };
    ok.then(|| Rect { x: p[0] as i32, y: p[1] as i32, w: s[0] as i32, h: s[1] as i32 })
}

fn describe(el: &Owned, win: &Target) -> Option<Target> {
    let rect = rect_of(el)?;
    let role = attr_string(el, "AXRole");
    let role_out = role.clone();
    let secure = role == "AXSecureTextField" || attr_string(el, "AXSubrole") == "AXSecureTextField";
    let kind_label = attr_string(el, "AXRoleDescription");
    let title = attr_string(el, "AXTitle");
    let desc = attr_string(el, "AXDescription");
    let value = if secure { String::new() } else { attr_string(el, "AXValue") };
    let name = [title.as_str(), desc.as_str()].into_iter().find(|s| !s.is_empty()).unwrap_or("");
    let label = match (kind_label.is_empty(), name.is_empty()) {
        (false, false) => format!("{kind_label} “{name}”"),
        (false, true) => kind_label,
        (true, false) => name.to_string(),
        _ => role.trim_start_matches("AX").to_string(),
    };
    let mut text = [name, value.as_str()].into_iter().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" | ");
    if secure {
        text = "(secure field hidden)".into();
    }
    Some(Target {
        kind: "element",
        id: 0,
        role: role_out,
        app: win.app.clone(),
        title: crate::redact::redact(&label),
        text: crate::redact::redact(&text.chars().take(TEXT_MAX).collect::<String>()),
        pid: win.pid,
        rect,
    })
}

pub fn trusted() -> bool {
    // SAFETY: no arguments.
    unsafe { AXIsProcessTrusted() }
}

/// Accessibility elements under (x, y) in the window's app: leaf first, up to and including the
/// `AXWindow` when reached.
fn climb(win: &Target, x: i32, y: i32) -> Vec<Owned> {
    if !trusted() {
        return Vec::new();
    }
    // SAFETY: the app element is owned and released by `Owned`.
    let app = Owned(unsafe { AXUIElementCreateApplication(win.pid as i32) });
    if app.0.is_null() {
        return Vec::new();
    }
    // An unresponsive app must not freeze the hover.
    unsafe { AXUIElementSetMessagingTimeout(app.0, 0.25) };
    let mut leaf: Cf = std::ptr::null();
    // SAFETY: `leaf` receives an owned object on success.
    let err = unsafe { AXUIElementCopyElementAtPosition(app.0, x as f32, y as f32, &mut leaf) };
    if err != 0 || leaf.is_null() {
        return Vec::new();
    }
    let mut out = Vec::new();
    let mut cur = Owned(leaf);
    for _ in 0..MAX_DEPTH {
        let is_window = attr_string(&cur, "AXRole") == "AXWindow";
        let parent = if is_window { None } else { attr(&cur, "AXParent") };
        out.push(cur);
        match parent {
            Some(p) => cur = p,
            None => break,
        }
    }
    out
}

/// Elements under (x, y) in the window's app, most specific first (leaf → … → near the window).
pub fn elements_at(win: &Target, x: i32, y: i32) -> Vec<Target> {
    climb(win, x, y)
        .iter()
        .filter(|e| attr_string(e, "AXRole") != "AXWindow")
        .filter_map(|e| describe(e, win))
        .collect()
}

fn children(el: &Owned) -> Vec<Owned> {
    let Some(arr) = attr(el, "AXChildren") else { return Vec::new() };
    // SAFETY: type-checked CFArray; every child is retained so `Owned` can release it.
    unsafe {
        if CFGetTypeID(arr.0) != CFArrayGetTypeID() {
            return Vec::new();
        }
        (0..CFArrayGetCount(arr.0))
            .filter_map(|i| {
                let v = CFArrayGetValueAtIndex(arr.0, i);
                (!v.is_null()).then(|| Owned(CFRetain(v)))
            })
            .collect()
    }
}

fn node_text(el: &Owned) -> Option<String> {
    let role = attr_string(el, "AXRole");
    if role == "AXSecureTextField" || attr_string(el, "AXSubrole") == "AXSecureTextField" {
        return None;
    }
    ["AXValue", "AXTitle", "AXDescription"]
        .iter()
        .map(|k| attr_string(el, k))
        .map(|s| s.trim().to_string())
        .find(|s| !s.is_empty())
}

/// Visible text inside `root` (breadth-first, bounded by depth, node count, characters and time).
fn subtree_text(root: &Owned) -> String {
    let start = std::time::Instant::now();
    let (mut lines, mut chars, mut seen) = (Vec::<String>::new(), 0usize, 0usize);
    let mut level = vec![Owned(unsafe { CFRetain(root.0) })];
    'outer: for _ in 0..TREE_DEPTH {
        let mut next = Vec::new();
        for el in &level {
            seen += 1;
            if seen > TREE_NODES || start.elapsed() > TREE_BUDGET {
                break 'outer;
            }
            if let Some(t) = node_text(el) {
                let t: String = t.chars().take(500).collect();
                if lines.last() != Some(&t) {
                    chars += t.chars().count() + 1;
                    lines.push(t);
                    if chars >= TREE_CHARS {
                        break 'outer;
                    }
                }
            }
            next.extend(children(el));
        }
        if next.is_empty() {
            break;
        }
        level = next;
    }
    crate::redact::redact(&lines.join("\n").chars().take(TREE_CHARS).collect::<String>())
}

/// Text inside the chosen level (an element, or the whole window).
pub fn text_for(win: &Target, x: i32, y: i32, chosen: &Target) -> String {
    let chain = climb(win, x, y);
    let el = if chosen.kind == "window" {
        chain.iter().find(|e| attr_string(e, "AXRole") == "AXWindow").or(chain.last())
    } else {
        chain.iter().find(|e| rect_of(e) == Some(chosen.rect))
    };
    el.map(subtree_text).unwrap_or_default()
}
