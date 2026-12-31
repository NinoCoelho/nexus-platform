# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Trigger catalog: per type, a config schema (with ``x-widget`` hints), the event
fields a step can reference as ``${trigger.event.<field>}``, and a sample payload.

Static on purpose: it mirrors ``model.py``/``triggers.py`` and a test keeps them in sync.
"""

from __future__ import annotations

from typing import Any

_S = "string"


def _t(label: str, desc: str, props: dict[str, Any], event: dict[str, str], sample: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "label": label, "description": desc,
        "config_schema": {"type": "object", "properties": props, "required": list(required)},
        "event_shape": event, "sample": sample,
    }


TRIGGERS: dict[str, dict[str, Any]] = {
    "manual": _t("Manual", "Started by a person with the Run button.", {}, {"input": "object"}, {"input": {}}),
    "api": _t("API call", "Started by an authenticated call to the workflows API.", {}, {"input": "object"}, {"input": {}}),
    "cron": _t("Schedule", "Runs on a schedule (delegated to heartbeats).",
               {"schedule": {"type": _S, "x-widget": "cron", "title": "Schedule"}}, {"at": "string"}, {"at": "2026-01-01T09:00:00Z"}, ("schedule",)),
    "webhook": _t("Webhook", "Runs when its secret URL receives a request.", {}, {"body": "object"}, {"body": {"example": True}}),
    "kanban": _t("Kanban card", "Runs when a card is created, moved or finishes.",
                 {"board": {"type": _S, "x-widget": "board", "title": "Board"},
                  "lane": {"type": _S, "x-widget": "lane", "title": "Lane"},
                  "event": {"type": _S, "enum": ["created", "moved", "failed", "done"], "title": "Event"}},
                 {"board": "string", "lane_title": "string", "card_id": "string", "title": "string"},
                 {"board": "boards/main.md", "lane_title": "Doing", "card_id": "c1", "title": "Example card"}),
    "vault": _t("Vault file", "Runs when a vault file matching a pattern changes.",
                {"path": {"type": _S, "x-widget": "vault-glob", "title": "Path pattern"}},
                {"path": "string"}, {"path": "notes/example.md"}, ("path",)),
    "flow": _t("Another workflow", "Runs when another workflow completes or fails.",
               {"workflow": {"type": _S, "x-widget": "workflow", "title": "Workflow"},
                "on": {"type": _S, "enum": ["any", "completed", "failed"], "title": "When"}},
               {"workflow": "string", "run_id": "string", "status": "string"},
               {"workflow": "other", "run_id": "r1", "status": "COMPLETED"}, ("workflow",)),
    "hook": _t("Hook", "Runs when a satellite delivers a named hook.",
               {"hook": {"type": _S, "x-widget": "hook-name", "title": "Hook name"},
                "device": {"type": _S, "x-widget": "device", "title": "Only from device"}},
               {"hook": "string", "source": "string", "body": "object"},
               {"hook": "deploy", "source": "satellite:laptop", "body": {}}, ("hook",)),
    "satellite": _t("Satellite sensor", "Runs when a satellite sensor fires or clears.",
                    {"device": {"type": _S, "x-widget": "device", "title": "Device"},
                     "sensor": {"type": _S, "x-widget": "sensor", "title": "Sensor"},
                     "state": {"type": _S, "enum": ["fired", "cleared", "any"], "title": "State"}},
                    {"hook": "string", "source": "string", "body.sensor": "string", "body.state": "string",
                     "body.value": "number", "body.metric": "string", "body.kind": "string", "body.at": "string"},
                    {"hook": "sensor-disk", "source": "satellite:laptop",
                     "body": {"sensor": "disk", "kind": "sys", "metric": "disk_pct", "state": "fired", "value": 91.2,
                              "at": "2026-01-01T09:00:00.000Z"}}, ("sensor",)),
    "m365": _t("Microsoft 365", "Runs when e-mail arrives or is sent, a calendar event is about to start, a Teams message is posted in a chat/channel you name, or a file changes in a SharePoint/OneDrive library (polled every few minutes; needs the Microsoft 365 connector; Teams needs the admin 'teams' feature).",
               {"event": {"type": _S, "enum": ["mail.received", "mail.sent", "calendar.upcoming", "teams.message", "file.changed"], "title": "Event"},
                "mailbox": {"type": _S, "title": "Shared mailbox e-mail (mail; empty = your own)"},
                "from": {"type": _S, "title": "Sender (glob; mail.received, teams.message)"},
                "to": {"type": _S, "title": "Recipient (glob; mail.sent)"},
                "subject": {"type": _S, "title": "Subject (glob; mail)"},
                "importance": {"type": _S, "enum": ["low", "normal", "high"], "title": "Importance (mail.received)"},
                "has_attachments": {"type": "boolean", "title": "Has attachments (mail)"},
                "minutes_before": {"type": "integer", "title": "Minutes before start (calendar.upcoming, default 10)"},
                "chat_id": {"type": _S, "title": "Chat id (teams.message; or team_id + channel_id)"},
                "team_id": {"type": _S, "title": "Team id (teams.message)"},
                "channel_id": {"type": _S, "title": "Channel id (teams.message)"},
                "mentions_me": {"type": "boolean", "title": "Only when I am @mentioned (teams.message)"},
                "drive_id": {"type": _S, "x-widget": "m365-drive", "title": "Library id or 'me' (file.changed)"},
                "folder": {"type": _S, "title": "Only inside this folder and its subfolders (file.changed)"},
                "kind": {"type": _S, "enum": ["created", "modified", "deleted"], "title": "Only when (file.changed; empty = any)"},
                "name": {"type": _S, "title": "File name (glob; file.changed)"},
                "include_own": {"type": "boolean", "title": "Also react to my own messages/changes (default false)"}},
               {"event": "string", "mailbox": "string", "id": "string", "subject": "string", "from_name": "string", "from_address": "string",
                "received_at": "string", "has_attachments": "boolean", "importance": "string", "is_read": "boolean",
                "start": "string", "end": "string", "location": "string", "organizer": "string",
                "is_online": "boolean", "minutes_before": "number", "to": "array", "to_count": "number",
                "sent_at": "string", "chat_id": "string", "team_id": "string", "channel_id": "string",
                "created_at": "string", "from_me": "boolean", "mentions_me": "boolean", "drive_id": "string",
                "name": "string", "change": "string", "kind": "string", "folder": "string", "modified_at": "string", "modified_by": "string",
                "by_me": "boolean", "size": "number", "link": "string"},
               {"event": "mail.received", "id": "AAMk...", "subject": "Example", "from_name": "Ana",
                "from_address": "ana@example.com", "received_at": "2026-01-01T09:00:00Z",
                "has_attachments": False, "importance": "normal", "is_read": False}, ("event",)),
    "google": _t("Google", "Runs when Gmail receives or sends a message, a Google Calendar event is about to start, or a file changes in Google Drive (polled every few minutes; needs a connected Google account).",
                 {"event": {"type": _S, "enum": ["mail.received", "mail.sent", "calendar.upcoming", "file.changed"], "title": "Event"},
                  "account": {"type": _S, "x-widget": "google-account", "title": "Google account (e-mail; empty = any connected account, required for file.changed)"},
                  "from": {"type": _S, "title": "Sender (glob; mail.received)"},
                  "to": {"type": _S, "title": "Recipient (glob; mail.sent)"},
                  "subject": {"type": _S, "title": "Subject (glob; mail)"},
                  "importance": {"type": _S, "enum": ["normal", "high"], "title": "Importance (mail.received; high = marked important by Gmail)"},
                  "has_attachments": {"type": "boolean", "title": "Has attachments (mail)"},
                  "minutes_before": {"type": "integer", "title": "Minutes before start (calendar.upcoming, default 10)"},
                  "drive_id": {"type": _S, "x-widget": "google-drive", "title": "Shared drive id or 'me' for My Drive (file.changed)"},
                  "folder": {"type": _S, "title": "Only inside this folder and its subfolders (file.changed)"},
                  "kind": {"type": _S, "enum": ["created", "modified", "deleted"], "title": "Only when (file.changed; empty = any)"},
                  "name": {"type": _S, "title": "File name (glob; file.changed)"},
                  "include_own": {"type": "boolean", "title": "Also react to my own changes (default false)"}},
                 {"event": "string", "account": "string", "id": "string", "subject": "string", "from_name": "string",
                  "from_address": "string", "received_at": "string", "has_attachments": "boolean", "importance": "string",
                  "is_read": "boolean", "conversation_id": "string", "to": "array", "to_count": "number", "sent_at": "string",
                  "start": "string", "end": "string", "location": "string", "organizer": "string", "is_online": "boolean",
                  "minutes_before": "number", "drive_id": "string", "name": "string", "change": "string", "kind": "string",
                  "folder": "string", "modified_at": "string", "modified_by": "string", "by_me": "boolean",
                  "size": "number", "link": "string"},
                 {"event": "mail.received", "account": "me@gmail.com", "id": "18c2...", "subject": "Example",
                  "from_name": "Ana", "from_address": "ana@example.com", "received_at": "2026-01-01T09:00:00Z",
                  "has_attachments": False, "importance": "normal", "is_read": False}, ("event",)),
}
