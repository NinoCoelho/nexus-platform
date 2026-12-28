// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { Button } from "../Button";
import { Dialog, toast } from "../ui";
import { useT } from "../../i18n";
import { meetings, type ActionItem, type Targets } from "./api";

/** Proposals only: nothing is created until the user ticks items, picks a destination and confirms. */
export default function ActionsDialog({ meetingId, items, onClose }: { meetingId: string; items: ActionItem[] | null; onClose: () => void }) {
  const { t } = useT();
  const [targets, setTargets] = useState<Targets>({ boards: [], calendars: [] });
  const [off, setOff] = useState<Set<number>>(new Set());
  const [lane, setLane] = useState("");
  const [calendar, setCalendar] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!items) return;
    setOff(new Set());
    meetings.targets().then(setTargets).catch((e) => toast((e as Error).message, "error"));
  }, [items]);

  const chosen = (items ?? []).filter((_, i) => !off.has(i));

  const send = async () => {
    const [board, laneId] = lane ? (JSON.parse(lane) as [string, string]) : [undefined, undefined];
    setBusy(true);
    try {
      const r = await meetings.send({ meeting_id: meetingId, items: chosen, board, lane: laneId, calendar: calendar || undefined });
      toast(t("meetings.actions.sent", { cards: r.cards, events: r.events }), r.errors.length ? "error" : "success");
      onClose();
    } catch (e) { toast((e as Error).message, "error"); } finally { setBusy(false); }
  };

  return (
    <Dialog
      open={!!items}
      title={t("meetings.actions.title")}
      onClose={onClose}
      actions={<>
        <Button variant="ghost" onClick={onClose}>{t("meetings.cancel")}</Button>
        <Button variant="primary" loading={busy} disabled={!chosen.length || !(lane || calendar)} onClick={() => void send()}>{t("meetings.actions.create")}</Button>
      </>}
    >
      {items?.length === 0 && <p className="mt-note">{t("meetings.actions.none")}</p>}
      <ul className="mt-items">
        {items?.map((it, i) => (
          <li key={i}>
            <label>
              <input type="checkbox" checked={!off.has(i)} onChange={() => setOff((s) => { const n = new Set(s); if (!n.delete(i)) n.add(i); return n; })} />
              <span>{it.title}{it.owner ? ` — ${it.owner}` : ""}{it.due ? ` (${it.due})` : ""}</span>
            </label>
          </li>
        ))}
      </ul>
      <label className="mt-field">
        <span>{t("meetings.actions.board")}</span>
        <select value={lane} onChange={(e) => setLane(e.target.value)}>
          <option value="">{t("meetings.actions.nowhere")}</option>
          {targets.boards.flatMap((b) => b.lanes.map((l) => (
            <option key={`${b.path}#${l.id}`} value={JSON.stringify([b.path, l.id])}>{b.title} › {l.title}</option>
          )))}
        </select>
      </label>
      <label className="mt-field">
        <span>{t("meetings.actions.calendar")}</span>
        <select value={calendar} onChange={(e) => setCalendar(e.target.value)}>
          <option value="">{t("meetings.actions.nowhere")}</option>
          {targets.calendars.map((c) => <option key={c.path} value={c.path}>{c.title}</option>)}
        </select>
      </label>
    </Dialog>
  );
}
