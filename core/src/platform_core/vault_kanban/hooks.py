# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Lane-change hook — module-level slot to avoid circular imports."""

from __future__ import annotations

from typing import Callable

# Hook fired after a successful cross-lane move. The server registers a
# callback that auto-dispatches the destination lane's prompt (with a
# loop/depth guard) so the agent's tool-driven moves get the same auto-run
# behavior as a UI drag-drop. Kept as a module-level slot to avoid a circular
# import between vault_kanban and the server layer.
LaneChangeHook = Callable[..., None]
_lane_change_hook: LaneChangeHook | None = None


def set_lane_change_hook(fn: LaneChangeHook | None) -> None:
    """Register a callback fired by ``move_card`` after a cross-lane move.

    The callback receives kwargs: ``path``, ``card_id``, ``src_lane_id``,
    ``dst_lane_id``, ``dst_lane_prompt`` (may be None — caller decides
    whether to act).
    """
    global _lane_change_hook
    _lane_change_hook = fn


# Fired after a card gains a ``bot:<handle>`` assignee: the server makes that bot run the
# card (regardless of the lane's prompt/automation). Separate slot from the lane-change one
# so neither can displace the other. Kwargs: ``path``, ``card_id``, ``bot``.
BotAssignHook = Callable[..., None]
_bot_assign_hook: BotAssignHook | None = None


def set_bot_assign_hook(fn: BotAssignHook | None) -> None:
    global _bot_assign_hook
    _bot_assign_hook = fn


# Additional, independent observers of card events (created / moved / failed /
# done). Separate from the single lane-change slot above, which the server owns
# for lane auto-dispatch; listeners here must never be able to displace it.
CardListener = Callable[..., None]
_card_listeners: list[CardListener] = []


def add_card_listener(fn: CardListener) -> None:
    if fn not in _card_listeners:
        _card_listeners.append(fn)


def remove_card_listener(fn: CardListener) -> None:
    if fn in _card_listeners:
        _card_listeners.remove(fn)


def notify_card_event(event: str, **info: object) -> None:
    """Best-effort fan-out; a failing listener never breaks the board write."""
    for fn in list(_card_listeners):
        try:
            fn(event, **info)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("card listener raised on %s", event)
