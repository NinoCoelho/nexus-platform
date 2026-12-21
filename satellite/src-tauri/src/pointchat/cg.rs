// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! macOS window layers (CoreGraphics). `xcap` does not expose them, and without them the picker
//! hits full-screen utility overlays (screenshot tools, menu bar, Dock) instead of app windows.
//! Layer 0 = normal app windows; menu bar, Dock, overlays and floating panels have layer ≠ 0.

use std::collections::HashMap;
use std::ffi::{c_char, c_void, CString};

type Cf = *const c_void;

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGWindowListCopyWindowInfo(option: u32, relative_to: u32) -> Cf;
}
#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: Cf);
    fn CFArrayGetCount(a: Cf) -> isize;
    fn CFArrayGetValueAtIndex(a: Cf, i: isize) -> Cf;
    fn CFDictionaryGetValue(d: Cf, k: Cf) -> Cf;
    fn CFNumberGetValue(n: Cf, ty: i32, out: *mut c_void) -> bool;
    fn CFStringCreateWithCString(alloc: Cf, s: *const c_char, enc: u32) -> Cf;
}

const ON_SCREEN_ONLY: u32 = 1;
const EXCLUDE_DESKTOP_ELEMENTS: u32 = 1 << 4;
const SINT32: i32 = 3;
const UTF8: u32 = 0x0800_0100;

fn key(s: &str) -> Cf {
    let c = CString::new(s).unwrap_or_default();
    // SAFETY: valid NUL-terminated string. Leaked on purpose: two tiny constants, called per pick.
    unsafe { CFStringCreateWithCString(std::ptr::null(), c.as_ptr(), UTF8) }
}

fn int(d: Cf, k: Cf) -> Option<i32> {
    // SAFETY: `d` is a CFDictionary from the array below; the value (if any) is a CFNumber.
    unsafe {
        let n = CFDictionaryGetValue(d, k);
        if n.is_null() {
            return None;
        }
        let mut v = 0i32;
        CFNumberGetValue(n, SINT32, &mut v as *mut i32 as *mut c_void).then_some(v)
    }
}

/// `kCGWindowNumber` → `kCGWindowLayer` for every on-screen window.
pub fn window_layers() -> HashMap<u32, i32> {
    let mut out = HashMap::new();
    // SAFETY: standard CF array/dictionary traversal; the array is released at the end.
    unsafe {
        let arr = CGWindowListCopyWindowInfo(ON_SCREEN_ONLY | EXCLUDE_DESKTOP_ELEMENTS, 0);
        if arr.is_null() {
            return out;
        }
        let (k_num, k_layer) = (key("kCGWindowNumber"), key("kCGWindowLayer"));
        for i in 0..CFArrayGetCount(arr) {
            let d = CFArrayGetValueAtIndex(arr, i);
            if let (Some(id), Some(layer)) = (int(d, k_num), int(d, k_layer)) {
                out.insert(id as u32, layer);
            }
        }
        CFRelease(k_num);
        CFRelease(k_layer);
        CFRelease(arr);
    }
    out
}
