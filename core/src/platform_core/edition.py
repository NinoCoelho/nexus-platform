# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Which product this process runs in.

The standalone Mac app is the whole platform for one person on their own Mac: tools act on that
Mac and there is no server sandbox. The app sets the variable; it is not a user setting.
"""

from __future__ import annotations

import os


def is_standalone() -> bool:
    return os.environ.get("NEXUS_PLATFORM_EDITION") == "standalone"


def by_edition(server: str, local: str) -> str:
    """Wording of a tool description; the edition does not change while a process runs."""
    return local if is_standalone() else server
