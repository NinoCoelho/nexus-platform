# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""platform_core — Nexus Platform's own core (pivot §5.6).

Contains: (a) the transitional LEGACY ENGINE (tree copied from nexus, root
.nexus-platform, under a conformance ratchet) and (b) the NEW modules
conformant (paths, curated sessions, events, llm_types, form_schema).
Invariant no. 13: state root `.nexus-platform`, always.
"""

from platform_core.paths import STATE_DIR_NAME, session_db_path, state_dir

__version__ = "0.17.0"

__all__ = ["__version__", "STATE_DIR_NAME", "session_db_path", "state_dir"]
