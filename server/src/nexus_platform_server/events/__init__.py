# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Durable queue between the event producers (pollers) and the workflows that consume them.

A producer only inserts into ``events``; the dispatcher turns each event into one
``deliveries`` row per matching workflow and tracks it to the end. Lives in its own
``<home>/events.db`` so another process can produce into it."""
