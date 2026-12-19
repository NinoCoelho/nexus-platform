// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! BACKGROUND input (macOS): events delivered to ONE process, without moving the real mouse or
//! stealing the user's focus. Complements the normal mode (which uses the real pointer and keyboard).
//!
//! - Click: Accessibility (`AXPress` on the element under the point) and, if the element does not respond,
//!   mouse events sent to the process (`CGEventPostToPid`).
//! - Text/key: keyboard events sent to the process (`CGEventPostToPid`).
//! - Replace the focused field's text: `replace_focused_text` (`AXValue` → selection via AX →
//!   Cmd+A + type; each path only counts if the read-back confirms).
//! - Scrolling: scroll event with the target window's position.
//!
//! C APIs only (CoreGraphics/ApplicationServices/CoreFoundation): no new crates. Needs the same
//! Accessibility permission as the normal mode. Apps that ignore synthetic events do not respond.

use std::ffi::{c_char, c_void, CString};

type CFTypeRef = *const c_void;
type CGEventRef = *mut c_void;

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
struct CGPoint {
    x: f64,
    y: f64,
}

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGEventCreateKeyboardEvent(source: *const c_void, virtual_key: u16, key_down: bool) -> CGEventRef;
    fn CGEventKeyboardSetUnicodeString(ev: CGEventRef, len: usize, s: *const u16);
    fn CGEventSetFlags(ev: CGEventRef, flags: u64);
    fn CGEventPostToPid(pid: i32, ev: CGEventRef);
    fn CGEventCreateMouseEvent(source: *const c_void, kind: u32, pos: CGPoint, button: u32) -> CGEventRef;
    fn CGEventSetIntegerValueField(ev: CGEventRef, field: u32, value: i64);
    fn CGEventSetLocation(ev: CGEventRef, p: CGPoint);
    fn CGEventCreateScrollWheelEvent2(
        source: *const c_void,
        units: u32,
        wheel_count: u32,
        w1: i32,
        w2: i32,
        w3: i32,
    ) -> CGEventRef;
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: CFTypeRef);
    fn CFStringCreateWithCString(alloc: *const c_void, c: *const c_char, encoding: u32) -> CFTypeRef;
    fn CFStringGetLength(s: CFTypeRef) -> isize;
    fn CFStringGetCString(s: CFTypeRef, buf: *mut c_char, size: isize, encoding: u32) -> bool;
    fn CFGetTypeID(cf: CFTypeRef) -> usize;
    fn CFStringGetTypeID() -> usize;
    fn CFRetain(cf: CFTypeRef) -> CFTypeRef;
    fn CFArrayGetCount(a: CFTypeRef) -> isize;
    fn CFArrayGetValueAtIndex(a: CFTypeRef, i: isize) -> CFTypeRef;
}

#[link(name = "ApplicationServices", kind = "framework")]
extern "C" {
    fn AXUIElementCreateApplication(pid: i32) -> CFTypeRef;
    fn AXUIElementCopyElementAtPosition(app: CFTypeRef, x: f32, y: f32, out: *mut CFTypeRef) -> i32;
    fn AXUIElementPerformAction(el: CFTypeRef, action: CFTypeRef) -> i32;
    fn AXUIElementCopyAttributeValue(el: CFTypeRef, attr: CFTypeRef, out: *mut CFTypeRef) -> i32;
    fn AXUIElementSetAttributeValue(el: CFTypeRef, attr: CFTypeRef, value: CFTypeRef) -> i32;
    fn AXValueCreate(kind: u32, v: *const c_void) -> CFTypeRef;
    fn AXValueGetValue(v: CFTypeRef, kind: u32, out: *mut c_void) -> bool;
}

const UTF8: u32 = 0x0800_0100; // kCFStringEncodingUTF8
const K_AX_OK: i32 = 0;

// CGEventType
const LEFT_DOWN: u32 = 1;
const LEFT_UP: u32 = 2;
const RIGHT_DOWN: u32 = 3;
const RIGHT_UP: u32 = 4;
const MOUSE_MOVED: u32 = 5;
// CGEventField
const FIELD_CLICK_STATE: u32 = 1;

/// Flags de modificador (CGEventFlags).
pub const FLAG_SHIFT: u64 = 0x0002_0000;
pub const FLAG_CTRL: u64 = 0x0004_0000;
pub const FLAG_ALT: u64 = 0x0008_0000;
pub const FLAG_CMD: u64 = 0x0010_0000;

/// Rectangle of the target window in screen points.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

/// Ponto na imagem da janela (pixels) → ponto global de tela (pontos). `None` fora da imagem.
pub fn map_window_point(ix: f64, iy: f64, img: (u32, u32), win: Rect) -> Option<(f64, f64)> {
    let (iw, ih) = (img.0 as f64, img.1 as f64);
    if iw <= 0.0 || ih <= 0.0 || ix < 0.0 || iy < 0.0 || ix >= iw || iy >= ih {
        return None;
    }
    Some((win.x + ix * win.w / iw, win.y + iy * win.h / ih))
}

/// Virtual key code (ANSI/US layout) of a character; only what is needed for shortcuts.
pub fn vk_for_char(c: char) -> Option<u16> {
    Some(match c.to_ascii_lowercase() {
        'a' => 0, 's' => 1, 'd' => 2, 'f' => 3, 'h' => 4, 'g' => 5, 'z' => 6, 'x' => 7, 'c' => 8, 'v' => 9,
        'b' => 11, 'q' => 12, 'w' => 13, 'e' => 14, 'r' => 15, 'y' => 16, 't' => 17,
        '1' => 18, '2' => 19, '3' => 20, '4' => 21, '6' => 22, '5' => 23, '=' => 24, '9' => 25, '7' => 26,
        '-' => 27, '8' => 28, '0' => 29, ']' => 30, 'o' => 31, 'u' => 32, '[' => 33, 'i' => 34, 'p' => 35,
        'l' => 37, 'j' => 38, '\'' => 39, 'k' => 40, ';' => 41, '\\' => 42, ',' => 43, '/' => 44,
        'n' => 45, 'm' => 46, '.' => 47, '`' => 50, ' ' => 49,
        _ => return None,
    })
}

/// Virtual key code of a named key (the same ones as `parse_combo`).
pub fn vk_for_named(name: &str) -> Option<u16> {
    Some(match name {
        "enter" => 36, "tab" => 48, "space" => 49, "backspace" => 51, "escape" => 53, "delete" => 117,
        "left" => 123, "right" => 124, "down" => 125, "up" => 126,
        "home" => 115, "end" => 119, "pageup" => 116, "pagedown" => 121,
        "f1" => 122, "f2" => 120, "f3" => 99, "f4" => 118, "f5" => 96, "f6" => 97, "f7" => 98,
        "f8" => 100, "f9" => 101, "f10" => 109, "f11" => 103, "f12" => 111,
        _ => return None,
    })
}

fn cfstr(s: &str) -> Option<CFTypeRef> {
    let c = CString::new(s).ok()?;
    // SAFETY: `c` is a valid C string; the return value (which WE release) is a CFString or null.
    let r = unsafe { CFStringCreateWithCString(std::ptr::null(), c.as_ptr(), UTF8) };
    (!r.is_null()).then_some(r)
}

/// Reads a CFString as a `String` (without releasing `s`).
fn cfstring_to_string(s: CFTypeRef) -> Option<String> {
    // SAFETY: `s` is a valid CF reference; we only read the type and copy the bytes into our own buffer.
    unsafe {
        if s.is_null() || CFGetTypeID(s) != CFStringGetTypeID() {
            return None;
        }
        let cap = CFStringGetLength(s) * 4 + 1;
        let mut buf = vec![0u8; cap as usize];
        if !CFStringGetCString(s, buf.as_mut_ptr().cast(), cap, UTF8) {
            return None;
        }
        let n = buf.iter().position(|b| *b == 0).unwrap_or(buf.len());
        String::from_utf8(buf[..n].to_vec()).ok()
    }
}

fn post(pid: i32, ev: CGEventRef) -> Result<(), String> {
    if ev.is_null() {
        return Err("could not create the event".into());
    }
    // SAFETY: `ev` is a freshly created, non-null CGEvent; we post and release it once.
    unsafe {
        CGEventPostToPid(pid, ev);
        CFRelease(ev as CFTypeRef);
    }
    Ok(())
}

/// Types `text` into process `pid` (short unicode chunks, works with any layout).
pub fn type_text(pid: i32, text: &str) -> Result<(), String> {
    let units: Vec<u16> = text.encode_utf16().collect();
    for chunk in units.chunks(16) {
        for down in [true, false] {
            // SAFETY: events created here are consumed by `post`; `chunk` lives for the duration of the call.
            let ev = unsafe { CGEventCreateKeyboardEvent(std::ptr::null(), 0, down) };
            if !ev.is_null() {
                unsafe { CGEventKeyboardSetUnicodeString(ev, chunk.len(), chunk.as_ptr()) };
            }
            post(pid, ev)?;
        }
        std::thread::sleep(std::time::Duration::from_millis(8));
    }
    Ok(())
}

/// Presses a key (with modifiers) in process `pid`.
pub fn press_key(pid: i32, vk: u16, flags: u64) -> Result<(), String> {
    for down in [true, false] {
        // SAFETY: ver `type_text`.
        let ev = unsafe { CGEventCreateKeyboardEvent(std::ptr::null(), vk, down) };
        if !ev.is_null() {
            unsafe { CGEventSetFlags(ev, flags) };
        }
        post(pid, ev)?;
    }
    Ok(())
}

fn mouse(pid: i32, kind: u32, p: (f64, f64), button: u32, click_state: i64) -> Result<(), String> {
    // SAFETY: ver `type_text`.
    let ev = unsafe { CGEventCreateMouseEvent(std::ptr::null(), kind, CGPoint { x: p.0, y: p.1 }, button) };
    if !ev.is_null() {
        unsafe { CGEventSetIntegerValueField(ev, FIELD_CLICK_STATE, click_state) };
    }
    post(pid, ev)
}

/// Clique por eventos enviados ao processo (`count` = 1 clique, 2 duplo).
pub fn click_events(pid: i32, p: (f64, f64), right: bool, count: u32) -> Result<(), String> {
    let (down, up, button) = if right { (RIGHT_DOWN, RIGHT_UP, 1) } else { (LEFT_DOWN, LEFT_UP, 0) };
    mouse(pid, MOUSE_MOVED, p, 0, 0)?;
    for n in 1..=count.max(1) {
        mouse(pid, down, p, button, n as i64)?;
        mouse(pid, up, p, button, n as i64)?;
        std::thread::sleep(std::time::Duration::from_millis(40));
    }
    Ok(())
}

/// Scroll at position `p` (lines; `dy` > 0 scrolls up).
pub fn scroll(pid: i32, p: (f64, f64), dy: i32, dx: i32) -> Result<(), String> {
    // SAFETY: see `type_text`; the event location is the target window, not the user's real pointer.
    let ev = unsafe { CGEventCreateScrollWheelEvent2(std::ptr::null(), 1, 2, dy, dx, 0) };
    if !ev.is_null() {
        unsafe { CGEventSetLocation(ev, CGPoint { x: p.0, y: p.1 }) };
    }
    post(pid, ev)
}

/// Aciona o controle sob o ponto (`action` = "AXPress", "AXShowMenu"...). `Ok(true)` = o app executou;
/// `Ok(false)` = no element responded (the caller falls back to mouse events).
pub fn ax_action_at(pid: i32, p: (f64, f64), action: &str) -> Result<bool, String> {
    let act = cfstr(action).ok_or("invalid action")?;
    // SAFETY: all CF refs created/received here are released before returning.
    unsafe {
        let app = AXUIElementCreateApplication(pid);
        if app.is_null() {
            CFRelease(act);
            return Err("could not open the app via Accessibility".into());
        }
        let mut el: CFTypeRef = std::ptr::null();
        let e = AXUIElementCopyElementAtPosition(app, p.0 as f32, p.1 as f32, &mut el);
        let mut done = false;
        if e == K_AX_OK && !el.is_null() {
            done = AXUIElementPerformAction(el, act) == K_AX_OK;
            CFRelease(el);
        }
        CFRelease(app);
        CFRelease(act);
        Ok(done)
    }
}

/// Copies an AX attribute (you own the returned ref: release it with `CFRelease`).
fn ax_attr(el: CFTypeRef, name: &str) -> Option<CFTypeRef> {
    let k = cfstr(name)?;
    let mut out: CFTypeRef = std::ptr::null();
    // SAFETY: `el` is a valid AX ref; `out` is only used when the return value is K_AX_OK.
    let e = unsafe { AXUIElementCopyAttributeValue(el, k, &mut out) };
    unsafe { CFRelease(k) };
    (e == K_AX_OK && !out.is_null()).then_some(out)
}

fn ax_string(el: CFTypeRef, name: &str) -> Option<String> {
    let v = ax_attr(el, name)?;
    let s = cfstring_to_string(v);
    // SAFETY: `v` veio de `ax_attr` (nossa).
    unsafe { CFRelease(v) };
    s
}

/// Children of a menu bar node (if the first child is an AXMenu, descends into its items).
/// Returns RETAINED refs (ours): release each one.
fn menu_children(node: CFTypeRef) -> Vec<CFTypeRef> {
    let Some(arr) = ax_attr(node, "AXChildren") else { return vec![] };
    let mut out = Vec::new();
    // SAFETY: `arr` is our own CFArray; the elements are borrowed and retained before the array is released.
    unsafe {
        for i in 0..CFArrayGetCount(arr) {
            out.push(CFRetain(CFArrayGetValueAtIndex(arr, i)));
        }
        CFRelease(arr);
    }
    if out.len() == 1 && ax_string(out[0], "AXRole").as_deref() == Some("AXMenu") {
        let menu = out.remove(0);
        let inner = menu_children(menu);
        // SAFETY: `menu` foi retido acima.
        unsafe { CFRelease(menu) };
        return inner;
    }
    out
}

/// Aperta um item da barra de menus do app por TITLE (e.g. ["Edit", "Select All"]), without activating the
/// app. Titles are in the app's language; comparison is case-insensitive. `Ok(false)` = not found.
pub fn ax_menu_press(pid: i32, path: &[&str]) -> Result<bool, String> {
    if path.is_empty() {
        return Err("caminho de menu vazio".into());
    }
    // SAFETY: refs retained/created here are released on every path.
    unsafe {
        let app = AXUIElementCreateApplication(pid);
        if app.is_null() {
            return Err("could not open the app via Accessibility".into());
        }
        let Some(bar) = ax_attr(app, "AXMenuBar") else {
            CFRelease(app);
            return Ok(false);
        };
        let mut node = bar;
        let mut pressed = false;
        for (i, want) in path.iter().enumerate() {
            let kids = menu_children(node);
            let want_l = want.trim().to_lowercase();
            let hit = kids.iter().position(|k| ax_string(*k, "AXTitle").is_some_and(|t| t.trim().to_lowercase() == want_l));
            let next = hit.map(|h| CFRetain(kids[h]));
            for k in kids {
                CFRelease(k);
            }
            CFRelease(node);
            let Some(n) = next else {
                node = std::ptr::null();
                break;
            };
            node = n;
            if i + 1 == path.len() {
                let act = cfstr("AXPress");
                if let Some(a) = act {
                    pressed = AXUIElementPerformAction(node, a) == K_AX_OK;
                    CFRelease(a);
                }
            }
        }
        if !node.is_null() {
            CFRelease(node);
        }
        CFRelease(app);
        Ok(pressed)
    }
}

/// Text attribute of the focused element of the app (`AXValue` = content, `AXSelectedText` = selection).
pub fn focused_attr(pid: i32, attr: &str) -> Option<String> {
    // SAFETY: refs liberadas antes de sair.
    unsafe {
        let app = AXUIElementCreateApplication(pid);
        if app.is_null() {
            return None;
        }
        let out = ax_attr(app, "AXFocusedUIElement").and_then(|el| {
            let t = ax_string(el, attr);
            CFRelease(el);
            t
        });
        CFRelease(app);
        out
    }
}

/// Primeiro caminho de `replace_focused_text`: escreve `AXValue` direto no campo em foco do app,
/// without activating the app. `Ok(false)` = the field did not accept the write (try the other paths).
pub fn set_focused_value(pid: i32, text: &str) -> Result<bool, String> {
    let (key, val) = (cfstr("AXValue").ok_or("invalid attribute")?, cfstr(text).ok_or("invalid text (contains NUL?)")?);
    // SAFETY: refs liberadas antes de sair.
    unsafe {
        let app = AXUIElementCreateApplication(pid);
        let mut ok = false;
        if !app.is_null() {
            if let Some(el) = ax_attr(app, "AXFocusedUIElement") {
                ok = AXUIElementSetAttributeValue(el, key, val) == K_AX_OK;
                CFRelease(el);
            }
            CFRelease(app);
        }
        CFRelease(key);
        CFRelease(val);
        Ok(ok)
    }
}

/// Content of the focused text field, to check the result of typing.
pub fn focused_text(pid: i32) -> Option<String> {
    focused_attr(pid, "AXValue")
}

/// `kAXValueCFRangeType` (AX values that wrap an NSRange) and the `CFRange` it carries.
const AX_VALUE_CF_RANGE: u32 = 3;

#[repr(C)]
struct CFRange {
    location: isize,
    length: isize,
}

/// Escreve `value` num atributo AX e responde se o app aceitou.
fn ax_set(el: CFTypeRef, attr: &str, value: CFTypeRef) -> bool {
    let Some(k) = cfstr(attr) else { return false };
    // SAFETY: `el` is a valid AX ref; `value` lives for the duration of the call and is released by its owner.
    let ok = unsafe { AXUIElementSetAttributeValue(el, k, value) } == K_AX_OK;
    unsafe { CFRelease(k) };
    ok
}

/// Reads the element's `AXSelectedTextRange` as (location, length) in UTF-16 units.
fn ax_selected_range(el: CFTypeRef) -> Option<(isize, isize)> {
    let v = ax_attr(el, "AXSelectedTextRange")?;
    let mut r = CFRange { location: 0, length: 0 };
    // SAFETY: `v` is our own AXValue; `r` lives for the duration of the call and is read only if the copy succeeded.
    let ok = unsafe { AXValueGetValue(v, AX_VALUE_CF_RANGE, &mut r as *mut CFRange as *mut c_void) };
    unsafe { CFRelease(v) };
    ok.then_some((r.location, r.length))
}

/// Selects ALL the text of the focused field and replaces the selection with `text` (`AXSelectedTextRange`
/// with the range in UTF-16 units + `AXSelectedText`). Only returns `true` if the app CONFIRMS the
/// selection by reading the range back — inactive apps accept the write and silently ignore it.
fn replace_via_selection(pid: i32, text: &str) -> bool {
    let Some(val) = cfstr(text) else { return false };
    // SAFETY: CF refs created here are released on every path.
    let ok = unsafe {
        let app = AXUIElementCreateApplication(pid);
        let mut done = false;
        if !app.is_null() {
            if let Some(el) = ax_attr(app, "AXFocusedUIElement") {
                // AX text ranges are counted in UTF-16, not in chars.
                let len = focused_text(pid).map_or(0, |t| t.encode_utf16().count()) as isize;
                let range = CFRange { location: 0, length: len };
                let rv = AXValueCreate(AX_VALUE_CF_RANGE, &range as *const CFRange as *const c_void);
                if !rv.is_null() {
                    // Some apps need a moment to apply the range; check before replacing.
                    for _ in 0..5 {
                        if !ax_set(el, "AXSelectedTextRange", rv) {
                            break;
                        }
                        std::thread::sleep(std::time::Duration::from_millis(60));
                        if ax_selected_range(el) == Some((0, len)) {
                            done = ax_set(el, "AXSelectedText", val);
                            break;
                        }
                    }
                    CFRelease(rv);
                }
                CFRelease(el);
            }
            CFRelease(app);
        }
        done
    };
    // SAFETY: `val` foi criado por `cfstr` acima (nosso).
    unsafe { CFRelease(val) };
    ok
}

/// Selects all and types via keyboard events sent to the process (fallback for apps that
/// refuse writes via Accessibility).
fn select_all_and_type(pid: i32, text: &str) -> Result<(), String> {
    press_key(pid, vk_for_char('a').ok_or("Cmd+A shortcut unavailable")?, FLAG_CMD)?;
    std::thread::sleep(std::time::Duration::from_millis(80));
    type_text(pid, text)
}

/// Replaces ALL the content of the focused field of app `pid` with `text`, without activating the app. Tries in
/// order: write `AXValue` → select all via AX and replace the selection → Cmd+A by PID + type.
/// EACH path only counts if reading `AXValue` back confirms the text; returns which one worked.
pub fn replace_focused_text(pid: i32, text: &str) -> Result<&'static str, String> {
    if set_focused_value(pid, text).unwrap_or(false) && focused_text(pid).as_deref() == Some(text) {
        eprintln!("[bg] replace_focused_text: ok via ax_value");
        return Ok("ax_value");
    }
    if replace_via_selection(pid, text) && focused_text(pid).as_deref() == Some(text) {
        eprintln!("[bg] replace_focused_text: ok via ax_selected_text");
        return Ok("ax_selected_text");
    }
    select_all_and_type(pid, text)?;
    if focused_text(pid).as_deref() == Some(text) {
        eprintln!("[bg] replace_focused_text: ok via keyboard");
        return Ok("keyboard");
    }
    Err(format!(
        "nenhum caminho substituiu o texto (tentados: {:?}); leitura de volta={:?}",
        ["ax_value", "ax_selected_text", "keyboard"],
        focused_text(pid)
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn window_points_map_to_screen_points_and_reject_outside() {
        let win = Rect { x: 100.0, y: 50.0, w: 400.0, h: 300.0 };
        // retina image: 800x600 px for 400x300 pt
        assert_eq!(map_window_point(0.0, 0.0, (800, 600), win), Some((100.0, 50.0)));
        assert_eq!(map_window_point(400.0, 300.0, (800, 600), win), Some((300.0, 200.0)));
        assert_eq!(map_window_point(800.0, 10.0, (800, 600), win), None, "right edge is outside");
        assert_eq!(map_window_point(-1.0, 10.0, (800, 600), win), None);
        assert_eq!(map_window_point(1.0, 1.0, (0, 0), win), None);
    }

    #[test]
    fn key_tables_cover_shortcuts_and_named_keys() {
        assert_eq!(vk_for_char('a'), Some(0));
        assert_eq!(vk_for_char('C'), Some(8));
        assert_eq!(vk_for_char('v'), Some(9));
        assert_eq!(vk_for_char('ç'), None);
        assert_eq!(vk_for_named("enter"), Some(36));
        assert_eq!(vk_for_named("escape"), Some(53));
        assert_eq!(vk_for_named("f12"), Some(111));
        assert_eq!(vk_for_named("nada"), None);
    }

    fn app_pid(name: &str) -> Option<i32> {
        xcap::Window::all().ok()?.into_iter().find(|w| w.app_name().unwrap_or_default() == name).and_then(|w| w.pid().ok()).map(|p| p as i32)
    }

    /// Name of the foreground app (via System Events), to check that the focus did not change.
    fn frontmost_app() -> String {
        use std::process::Command;
        Command::new("osascript")
            .args(["-e", "tell application \"System Events\" to get name of first process whose frontmost is true"])
            .output()
            .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
            .unwrap_or_default()
    }

    /// Lock between LIVE tests: both drive the SAME TextEdit (the process's focused field), and
    /// in parallel the typing of one lands in the other's document. The guard removes the lock on exit
    /// (including on panic); a stale lock (left over from a hard crash) expires after 2 minutes.
    struct LiveLock;

    impl LiveLock {
        fn acquire() -> Self {
            let path = std::env::temp_dir().join("nexus-satellite-bg-live.lock");
            for _ in 0..600 {
                match std::fs::OpenOptions::new().write(true).create_new(true).open(&path) {
                    Ok(_) => return LiveLock,
                    Err(_) if path.metadata().ok().and_then(|m| m.modified().ok()).and_then(|t| t.elapsed().ok()).map(|e| e.as_secs() > 120).unwrap_or(false) => {
                        let _ = std::fs::remove_file(&path);
                    }
                    Err(_) => std::thread::sleep(std::time::Duration::from_millis(200)),
                }
            }
            panic!("could not acquire the live-tests lock ({path:?})");
        }
    }

    impl Drop for LiveLock {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(std::env::temp_dir().join("nexus-satellite-bg-live.lock"));
        }
    }

    /// Opens TextEdit in the BACKGROUND (`open -g`) with an empty document `name` and waits for the pid.
    /// Returns the temp directory guard (keeps the file alive) and the TextEdit pid.
    fn open_bg_textedit(name: &str) -> (tempfile::TempDir, i32) {
        use std::process::Command;
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join(name);
        std::fs::write(&file, "").unwrap();
        assert!(Command::new("open").args(["-g", "-a", "TextEdit"]).arg(&file).status().unwrap().success());
        let mut pid = None;
        for _ in 0..40 {
            if let Some(p) = app_pid("TextEdit") {
                pid = Some(p);
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(250));
        }
        let pid = pid.expect("TextEdit did not open");
        std::thread::sleep(std::time::Duration::from_millis(1200));
        (dir, pid)
    }

    /// Fecha SÓ o documento de teste, sem salvar (nunca outros documentos do TextEdit).
    fn close_bg_textedit(name: &str) {
        use std::process::Command;
        let _ = Command::new("osascript")
            .args(["-e", &format!("tell application \"TextEdit\" to close (first document whose name is \"{name}\") saving no")])
            .status();
    }

    /// LIVE test (needs Accessibility for the terminal/IDE running `cargo test`): opens TextEdit in the
    /// background (`open -g`, without taking focus), types by PID and reads the text back. Does not touch the
    /// real mouse or keyboard. Only closes the document created here, never other TextEdit ones.
    #[test]
    #[ignore]
    fn live_type_into_a_background_textedit_without_touching_focus() {
        let _lock = LiveLock::acquire();
        let front_before = frontmost_app();
        let (_dir, pid) = open_bg_textedit("bgtest.txt");
        type_text(pid, "ola em segundo plano — çãõ").unwrap();
        // Replace the content: menu items (and Cmd+A) in an inactive app are not reliable; the
        // replacement tries AXValue → AX selection → keyboard by PID and confirms by READING back.
        let via = replace_focused_text(pid, "texto final via pid").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(300));
        type_text(pid, " + digitado").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(500));
        let got = focused_text(pid);
        let front_after = frontmost_app();
        close_bg_textedit("bgtest.txt");
        eprintln!("foco antes={front_before:?} depois={front_after:?} caminho={via} texto={got:?}");
        assert_eq!(got.as_deref(), Some("texto final via pid + digitado"), "AXValue replaced the text and typing continued at the end");
        assert_eq!(front_before, front_after, "the user's focus did not change");
    }

    /// LIVE test of the FALLBACK paths of the replacement. Behavior MEASURED in TextEdit in the
    /// background: the AX selection is silently REFUSED (the app accepts the write and ignores it) and
    /// Cmd+A by PID does not select (keyboard shortcuts only apply in an active app) — which is why each path
    /// only counts if the read-back confirms. Here we check the honest contract: refusal WITHOUT
    /// corrupting the text, and typing by PID reaching the field.
    #[test]
    #[ignore]
    fn live_fallback_replacement_paths_work_in_background_textedit() {
        let _lock = LiveLock::acquire();
        let (_dir, pid) = open_bg_textedit("bgfallback.txt");
        type_text(pid, "conteudo inicial abc").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(300));
        // TextEdit capitalizes the 1st letter at the start of the document; the starting point is what the APP
        // reports, not what we typed.
        let baseline = focused_text(pid).expect("field has no text after typing");
        // Path 2: AX selection must be refused (checks the range back) WITHOUT altering the text.
        let sel_ok = replace_via_selection(pid, "via selecao");
        std::thread::sleep(std::time::Duration::from_millis(300));
        let got_sel = focused_text(pid);
        // Path 3: Cmd+A + type by PID — the typing arrives; the replacement is NOT promised.
        let kb = select_all_and_type(pid, "via teclado");
        std::thread::sleep(std::time::Duration::from_millis(500));
        let got_kb = focused_text(pid);
        close_bg_textedit("bgfallback.txt");
        eprintln!("selection ok={sel_ok} text={got_sel:?}; keyboard {kb:?} text={got_kb:?}");
        assert!(!sel_ok, "an inactive app must not pretend it selected");
        assert_eq!(got_sel.as_deref(), Some(baseline.as_str()), "refusing the selection does not corrupt the text");
        let kb_text = got_kb.expect("field has no text after the keyboard path");
        // TextEdit capitalizes the 1st typed letter at the start of a sentence (autocapitalize), so we compare
        // case-insensitively — what matters is that the typing by PID reaches the field.
        assert!(kb_text.to_lowercase().contains("via teclado"), "typing by PID reached the field: {kb_text:?}");
    }
}
