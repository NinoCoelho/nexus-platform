// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Nexus Satellite: local tool host of Nexus Platform (stateless, outbound-only).
//!
//! The logic (bridge, tools, policies) does not depend on Tauri: the binary runs with
//! `--headless` on the same `Core` that the window/tray use.

pub mod audit;
pub mod auth;
pub mod bridge;
pub mod calls;
pub mod cmdpolicy;
pub mod config;
pub mod core;
pub mod dispatch;
pub mod flavor;
#[cfg(feature = "standalone")]
pub mod local_gateway;
#[cfg(feature = "standalone")]
pub mod nexus_window;
#[cfg(feature = "gui")]
pub mod gui;
#[cfg(feature = "gui")]
pub mod hud;
#[cfg(feature = "gui")]
pub mod cursor;
#[cfg(feature = "gui")]
pub mod pointchat;
#[cfg(feature = "gui")]
pub mod panel;
#[cfg(feature = "gui")]
pub mod artifact;
#[cfg(feature = "gui")]
pub mod dock;
#[cfg(feature = "gui")]
pub mod voice;
#[cfg(feature = "gui")]
pub mod sysaudio;
#[cfg(feature = "gui")]
pub mod meeting;
#[cfg(feature = "gui")]
pub mod localstt;
pub mod crypto;
pub mod headless;
pub mod hooks;
pub mod receiver;
pub mod sensors;
pub mod i18n;
pub mod logx;
pub mod notices;
#[cfg(feature = "gui")]
pub mod notice_window;
pub mod pairing;
pub mod policy;
pub mod protocol;
pub mod redact;
pub mod scripts;
pub mod signing;
pub mod tools;
