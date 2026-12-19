// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Nexus Satélite: tool host local do Nexus Platform (stateless, outbound-only).
//!
//! A lógica (bridge, tools, políticas) não depende de Tauri: o binário roda com
//! `--headless` sobre o mesmo `Core` que a janela/bandeja usam.

pub mod audit;
pub mod auth;
pub mod bridge;
pub mod calls;
pub mod cmdpolicy;
pub mod config;
pub mod core;
pub mod dispatch;
#[cfg(feature = "gui")]
pub mod gui;
#[cfg(feature = "gui")]
pub mod hud;
#[cfg(feature = "gui")]
pub mod cursor;
pub mod crypto;
pub mod headless;
pub mod hooks;
pub mod receiver;
pub mod sensors;
pub mod i18n;
pub mod logx;
pub mod pairing;
pub mod policy;
pub mod protocol;
pub mod redact;
pub mod scripts;
pub mod signing;
pub mod tools;
