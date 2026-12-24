# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Errors raised by the backup engine."""


class BackupError(Exception):
    """A backup/restore step failed; the message is safe to show to the operator."""
