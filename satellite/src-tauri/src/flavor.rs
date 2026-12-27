// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! What differs between the two Mac apps built from this crate: the satellite (paired with a Nexus
//! server) and the standalone app (feature `standalone`: ships and runs its own server).
//!
//! Both may be installed on the same Mac, so nothing that identifies an app is shared.

pub const STANDALONE: bool = cfg!(feature = "standalone");

/// Same value as `identifier` in the matching `tauri*.conf.json`.
pub const BUNDLE_ID: &str =
    if STANDALONE { "br.com.opex.nexus-platform.standalone" } else { "br.com.opex.nexus-platform.satellite" };

pub const APP_NAME: &str = if STANDALONE { "Nexus" } else { "Nexus Satélite" };
