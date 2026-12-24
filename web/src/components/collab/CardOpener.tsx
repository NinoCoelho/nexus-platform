// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Opens one kanban card from anywhere in Collaboration (activity feed, team view).

import { useCallback, useEffect, useRef, useState } from "react";
import { useT } from "../../i18n";
import { CardDialog } from "../kanban/CardDialog";
import { kanban, type Board } from "../kanban/api";

export default function CardOpener({ path, cardId, onClose, onChanged, onMissing }: {
  path: string; cardId: string; onClose: () => void; onChanged?: () => void;
  /** The card is gone, moved to another board, or the access was removed. */
  onMissing: () => void;
}) {
  const { t } = useT();
  const [board, setBoard] = useState<Board | null>(null);
  const missing = useRef(onMissing);
  missing.current = onMissing;

  const load = useCallback(async () => {
    try {
      const b = await kanban.getBoard(path);
      if (b.lanes.some((l) => l.cards.some((c) => c.id === cardId))) setBoard(b);
      else missing.current();
    } catch {
      missing.current();
    }
  }, [path, cardId]);
  useEffect(() => { void load(); }, [load]);

  const hit = board?.lanes.flatMap((l) => l.cards.map((c) => ({ c, lane: l.id }))).find((x) => x.c.id === cardId);
  if (!board || !hit) return <p className="co-hint" role="status">{t("common.loading")}</p>;
  return (
    <CardDialog
      boardPath={path} lanes={board.lanes} card={hit.c} laneId={hit.lane} onClose={onClose}
      onChanged={async () => { await load(); onChanged?.(); }}
    />
  );
}
