# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Nexus Platform — worker wrapper (thin): runs the nexus loop with a redirected HOME."""

from nexus_platform_worker.main import main

__all__ = ["main"]
