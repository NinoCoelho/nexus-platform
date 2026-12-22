# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Meeting mode: listen to a meeting (mic + system audio), transcribe it live, keep it in the vault."""

from .session import MeetingSession
from .transcript import TranscriptFile, new_meeting_id

__all__ = ["MeetingSession", "TranscriptFile", "new_meeting_id"]
