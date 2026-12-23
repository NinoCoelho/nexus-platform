# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""History comments for runs of cards assigned to a bot.

A card listener: when a card with a ``bot:<handle>`` assignee finishes (done / failed), the bot
leaves a short comment with the outcome and the session that ran it, so the card carries its own
history. Best-effort: a failing comment never touches the run.
"""

from __future__ import annotations

import logging

from .. import assignments

log = logging.getLogger(__name__)


def on_card_event(event: str, *, board: str = "", card_id: str = "", error: str | None = None,
                  **_: object) -> None:
    if event not in ("done", "failed") or not board or not card_id:
        return
    from .boards import read_board
    from .cards import _find_card, add_comment

    try:
        found = _find_card(read_board(board), card_id)
        if found is None:
            return
        card = found[1]
        handles = assignments.bot_refs(card.assignees)
        if not handles:
            return
        text = "✅ Execução concluída." if event == "done" else f"❌ Execução falhou ({error or 'erro'})."
        if card.session_id:
            text += f" Sessão: {card.session_id}"
        add_comment(board, card_id, text, f"bot:{handles[0]}")
    except Exception:  # noqa: BLE001
        log.warning("bot_runs: could not comment on card %s", card_id, exc_info=True)
