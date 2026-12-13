"""platform_core — core próprio do Nexus Platform (extraído do nexus, refatorado).

Invariante nº 13: raiz de estado é `.nexus-platform`, SEMPRE. Home do usuário é
parâmetro — `Path.home()` e literal `.nexus` são proibidos (portão em
tests/test_conformance.py).
Invariante nº 14: zero superfície local-first (pair/ext/chrome-install/panel).
"""

from platform_core.paths import STATE_DIR_NAME, session_db_path, state_dir

__all__ = ["STATE_DIR_NAME", "session_db_path", "state_dir"]
