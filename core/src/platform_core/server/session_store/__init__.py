# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Session store package — re-exports ``SessionStore`` for backwards compatibility.

All importers that used ``from platform_core.server.session_store import SessionStore``
continue to work without modification.
"""

from .models import Session, SessionSummary
from .store import SessionStore

__all__ = ["SessionStore", "Session", "SessionSummary"]
