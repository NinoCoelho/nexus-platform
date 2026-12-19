# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""platform_core — core próprio do Nexus Platform (pivot §5.6).

Contém: (a) o MOTOR LEGADO transitório (árvore copiada do nexus, raiz
.nexus-platform, sob ratchet de conformidade) e (b) os módulos NOVOS
conformes (paths, sessions curado, events, llm_types, form_schema).
Invariante nº 13: raiz de estado `.nexus-platform`, sempre.
"""

from platform_core.paths import STATE_DIR_NAME, session_db_path, state_dir

__version__ = "0.17.0"

__all__ = ["__version__", "STATE_DIR_NAME", "session_db_path", "state_dir"]
